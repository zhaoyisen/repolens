"""Hourly public GitHub discovery, observed star totals and favorite revisions."""
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from html import unescape
import json
import logging
from http.client import HTTPException
import os
from pathlib import Path
import re
import sqlite3
import threading
import time
from urllib.error import HTTPError
from urllib.parse import urlencode, urljoin, urlsplit
from urllib.request import Request, urlopen
import requests
import database
import github_transport
import shared_cache

TRENDING = "https://github.com/trending?since=weekly"
API = "https://api.github.com"
HOUR = 3600
SEARCH_LIMIT = 100
REVISION_LIMIT = 35
SLUG = re.compile(r"[A-Za-z0-9-]+/[A-Za-z0-9_.-]+")
NOTE = ("每小时采集 GitHub 全语言周榜，以及公开搜索中活跃仓库和新仓库各前 100 项。"
        "热门榜优先展示最近 24 小时比前 24 小时加速升星的项目，随后是官方周榜及按总 Star 数排序的搜索候选。"
        "升星榜按相隔 168 小时的两次采样的 Star 总数差排序，窗口内新建仓库起点按 0 计。"
        "缺失对照的项目暂不进入升星榜。")
_db = None
_worker = None
_start_lock = threading.Lock()
log = logging.getLogger(__name__)


def _iso(epoch):
    return datetime.fromtimestamp(epoch, timezone.utc).isoformat()


def _epoch(value):
    if value:
        return int(datetime.fromisoformat(value.replace("Z", "+00:00")).timestamp())
    return None


def _slug_ok(slug):
    return isinstance(slug, str) and SLUG.fullmatch(slug) and slug.split("/")[1] not in (".", "..")


def _connect():
    conn = sqlite3.connect(_db, timeout=10)
    conn.row_factory = sqlite3.Row
    return conn


@contextmanager
def _session():
    mysql = database.mysql_enabled()
    with closing(database.mysql_connection() if mysql else _connect()) as conn:
        yield database.Session(conn, mysql)
        conn.commit()


def init(directory):
    global _db
    if database.mysql_enabled():
        database.require_migrations()
        return
    folder = Path(directory)
    folder.mkdir(parents=True, exist_ok=True)
    _db = folder / "rankings.sqlite3"
    with closing(_connect()) as db, db:
        db.executescript("""
            PRAGMA journal_mode=WAL;
            CREATE TABLE IF NOT EXISTS totals (
                hour INTEGER, slug TEXT COLLATE NOCASE, stars INTEGER, observed INTEGER,
                github_id INTEGER, PRIMARY KEY(hour, slug));
            CREATE TABLE IF NOT EXISTS rank_state (
                singleton INTEGER PRIMARY KEY CHECK(singleton=1), payload TEXT, attempt INTEGER);
            CREATE TABLE IF NOT EXISTS revisions (
                slug TEXT COLLATE NOCASE PRIMARY KEY, sha TEXT, checked REAL, observed REAL,
                scheduled INTEGER DEFAULT 0, first_seen REAL);
            CREATE TABLE IF NOT EXISTS scheduler_state (
                singleton INTEGER PRIMARY KEY, completed_hour INTEGER, completed_at INTEGER);
        """)
        if "observed" not in {col[1] for col in db.execute("PRAGMA table_info(revisions)")}:
            db.execute("ALTER TABLE revisions ADD COLUMN observed REAL")
            db.execute("UPDATE revisions SET observed=checked WHERE sha IS NOT NULL")
        if "scheduled" not in {col[1] for col in db.execute("PRAGMA table_info(revisions)")}:
            db.execute("ALTER TABLE revisions ADD COLUMN scheduled INTEGER DEFAULT 0")
        if "first_seen" not in {col[1] for col in db.execute("PRAGMA table_info(revisions)")}:
            db.execute("ALTER TABLE revisions ADD COLUMN first_seen REAL")
            db.execute("UPDATE revisions SET first_seen=checked")


def _read_with_proxy(req, options):
    """Use Requests' TLS-capable CONNECT transport for a configured GitHub proxy."""
    url = req.full_url
    origin = urlsplit(url).netloc
    headers = dict(req.header_items())
    try:
        for _ in range(10):
            with requests.get(url, headers=headers, timeout=9, stream=True, allow_redirects=False,
                              auth=lambda request: request, **options) as response:
                if response.is_redirect:
                    target = urljoin(url, response.headers["Location"])
                    dest = urlsplit(target)
                    if dest.scheme == "https" and dest.netloc == origin:
                        # Match urllib's unredirected Authorization header for renamed repos.
                        headers = dict(req.headers)
                        url = target
                        continue
                if not 200 <= response.status_code < 300:
                    raise HTTPError(url, response.status_code, "GitHub HTTP error", response.headers, None)
                data = bytearray()
                for chunk in response.iter_content(32_768):
                    data.extend(chunk)
                    if len(data) > 3_000_000:
                        break
                return data
        raise ValueError("Too many GitHub redirects")
    except requests.RequestException:
        # refresh() logs exceptions. Keep proxy credentials and upstream messages out of logs.
        raise OSError("GitHub proxy connection failed") from None


def _read(url):
    if url.startswith(API + "/") and shared_cache.cooldown():
        raise ValueError("GitHub rate limit cooldown")
    req = Request(url, headers={"User-Agent": "GitHub-Project-Library/1.0",
                                "Accept": "application/vnd.github+json" if url.startswith(API) else "text/html"})
    token = os.getenv("REPOLENS_GITHUB_TOKEN")
    if token and url.startswith(API + "/"):
        req.add_unredirected_header("Authorization", "Bearer " + token)
    try:
        options = github_transport.proxy_options(url)
        if options:
            raw = _read_with_proxy(req, options)
        else:
            with urlopen(req, timeout=9) as response:
                raw = response.read(3_000_001)
    except HTTPError as error:
        error.close()
        if url.startswith(API + "/"):
            shared_cache.throttle(error.code, error.headers or {})
        raise
    if len(raw) > 3_000_000:
        raise ValueError("GitHub response exceeded the expected size")
    return raw.decode("utf-8")


def _plain(markup):
    return " ".join(unescape(re.sub(r"<[^>]*>", " ", markup)).split())


def _trending(markup):
    result = []
    for card in re.findall(r"<article\b[^>]*>(.*?)</article>", markup, re.S | re.I):
        stars = re.search(r'<a\b[^>]*?href="/([^"/]+/[^"/]+)/stargazers"[^>]*>(.*?)</a>', card, re.S)
        if not stars or not _slug_ok(stars[1]):
            continue
        total = _plain(stars[2]).replace(",", "")
        if not total.isdigit():
            continue
        lang = re.search(r'<span\b[^>]*itemprop="programmingLanguage"[^>]*>(.*?)</span>', card, re.S)
        desc = re.search(r"<p\b[^>]*>(.*?)</p>", card, re.S)
        week = re.search(r"([\d,]+)\s+stars? this week", _plain(card))
        result.append(dict(slug=stars[1], language=_plain(lang[1]) if lang else "",
                           description=_plain(desc[1]) if desc else "", stars=int(total),
                           trendingRank=len(result) + 1, trendingWeek=int(week[1].replace(",", "")) if week else None))
    if not result:
        raise ValueError("GitHub Trending returned no readable entries")
    return result


def _search(qualifier, since):
    query = f"is:public fork:true {qualifier}:>={_iso(since)[:10]}"
    args = urlencode(dict(q=query, sort="stars", order="desc", per_page=SEARCH_LIMIT))
    payload = json.loads(_read(API + "/search/repositories?" + args))
    rows = []
    for repo in payload["items"]:
        slug = repo.get("full_name")
        if not _slug_ok(slug) or repo.get("private") is not False or not isinstance(repo.get("stargazers_count"), int):
            continue
        rows.append(dict(slug=slug, language=repo.get("language") or "",
                         description=repo.get("description") or "", stars=repo["stargazers_count"],
                         githubId=repo["id"], created=_epoch(repo.get("created_at"))))
    return rows


def _avatar(slug):
    return "https://github.com/" + slug.split("/")[0] + ".png?size=64"


def _publish(rows, observed, partial=False):
    hour = observed // HOUR
    with _session() as db:
        history = {}
        for previous in db.execute(
                "SELECT hour,slug,stars,observed,github_id FROM totals WHERE hour IN (?,?,?)",
                (hour - 168, hour - 24, hour - 48)):
            history[(previous["hour"], previous["slug"].lower())] = (
                previous["stars"], previous["observed"], previous["github_id"])
        items = []
        for row in rows:
            slug = row["slug"]
            item = dict(row, avatar=_avatar(slug))
            item["trendingWeek"] = row.get("trendingWeek")
            item.update(week=None, day=None, previousDay=None, acceleration=None, baselineAt=None)
            offsets = {}
            for hours in (168, 24, 48):
                previous = history.get((hour - hours, slug.lower()))
                target_time = observed - hours * HOUR
                if target_time < (row.get("created") or 0) <= observed:
                    if hours == 168:
                        offsets[hours] = 0
                        item["baselineAt"] = _iso(target_time)
                elif (previous and previous[1] == target_time and
                        (not previous[2] or not row.get("githubId") or previous[2] == row["githubId"])):
                    offsets[hours] = previous[0]
                    if hours == 168:
                        item["baselineAt"] = _iso(previous[1])
            if 168 in offsets:
                item["week"] = row["stars"] - offsets[168]
            if 24 in offsets and 48 in offsets:
                item["day"] = row["stars"] - offsets[24]
                item["previousDay"] = offsets[24] - offsets[48]
                item["acceleration"] = item["day"] - item["previousDay"]
            items.append(item)
            db.execute("REPLACE INTO totals(hour,slug,stars,observed,github_id) VALUES (?,?,?,?,?)",
                       (hour, slug, row["stars"], observed, row.get("githubId")))
        growth = sorted((r for r in items if r["week"] is not None),
                        key=lambda r: (-r["week"], r["slug"].lower()))
        fast = sorted((r for r in items if (r["acceleration"] or 0) > 0 and r["day"] > 0),
                      key=lambda r: (-r["acceleration"], -r["day"], r["slug"].lower()))
        used = {r["slug"].lower() for r in fast}
        rest = sorted((r for r in items if r["slug"].lower() not in used),
                      key=lambda r: (r.get("trendingRank") or 10000, -r["stars"], r["slug"].lower()))
        view = dict(captured=_iso(observed), items=fast + rest, growthItems=growth,
                    measuredCount=len(growth), candidateCount=len(items), acceleratedCount=len(fast),
                    status="partial" if partial else "live", source=TRENDING, note=NOTE,
                    windowHours=168, intervalHours=1)
        if partial:
            view["note"] = "部分 GitHub 数据源暂时不可用，当前仅列出本轮采集成功的项目。" + NOTE
        payload = json.dumps(view, ensure_ascii=False)
        db.execute("REPLACE INTO rank_state(singleton,payload,attempt) VALUES (1,?,?)", (payload, observed))
        db.execute("DELETE FROM totals WHERE hour < ?", (hour - 169,))
    shared_cache.cache_ranking(payload, observed)


def _bootstrap():
    # Use only the literal fields of the checked-in, timestamped source snapshot.
    path = Path(__file__).with_name("sample-data.js")
    markup = path.read_text(encoding="utf-8") if not database.mysql_enabled() and path.exists() else ""
    stamp = re.search(r"captured:\s*'([^']+)'", markup)
    items = []
    for match in re.finditer(r"slug:\s*'([^']+)',\s*description:\s*'([^']*)',\s*category:\s*'[^']*',"
                             r"\s*language:\s*'([^']*)',\s*stars:\s*(\d+),\s*week:\s*(\d+)", markup):
        slug, desc, lang, stars, gain = match.groups()
        if _slug_ok(slug):
            items.append(dict(slug=slug, description=desc, language=lang, stars=int(stars), week=None,
                              trendingWeek=int(gain), trendingRank=len(items)+1, acceleration=None,
                              avatar=_avatar(slug)))
    return dict(captured=stamp[1] if stamp else None, items=items, growthItems=[], source=TRENDING,
                status="bootstrap" if items else "empty", measuredCount=0, acceleratedCount=0,
                candidateCount=len(items), windowHours=168, intervalHours=1,
                note=("首次联网采集尚未完成，正在展示随附的 GitHub 官方周榜历史快照。" if items else "") + NOTE)


def ranking():
    row = shared_cache.ranking_snapshot()
    if row is None:
        with _session() as db:
            row = db.execute("SELECT payload,attempt FROM rank_state WHERE singleton=1").fetchone()
        if row:
            shared_cache.cache_ranking(row["payload"], row["attempt"])
    if not row or not row["payload"]:
        return _bootstrap()
    view = json.loads(row["payload"])
    captured = _epoch(view["captured"])
    if row["attempt"] > captured or time.time() - captured > 2 * HOUR:
        view["status"] = "cached"
        view["note"] = "当前显示最近一次成功采集的缓存，请以快照时间为准。" + view["note"]
    return view


def refresh(now=None):
    now = int(time.time()) if now is None else now
    rows = {}
    partial = False
    for load in (lambda: _trending(_read(TRENDING)), lambda: _search("pushed", now - 168 * HOUR),
                 lambda: _search("created", now - 168 * HOUR)):
        try:
            for row in load():
                rows.setdefault(row["slug"].lower(), {}).update(row)
        except (OSError, HTTPException, ValueError, KeyError, TypeError) as error:
            log.warning("GitHub discovery source unavailable: %s", error)
            partial = True
    if rows:
        _publish(rows.values(), now, partial)
    else:
        with _session() as db:
            suffix = ("ON DUPLICATE KEY UPDATE attempt=GREATEST(?, COALESCE(attempt,0)+1)" if db.mysql else
                      "ON CONFLICT(singleton) DO UPDATE SET attempt=MAX(?, COALESCE(attempt,0)+1)")
            db.execute("INSERT INTO rank_state(singleton,payload,attempt) VALUES(1,NULL,?) " + suffix, (now, now))
            prior = db.execute("SELECT payload,attempt FROM rank_state WHERE singleton=1").fetchone()
        shared_cache.cache_ranking(prior["payload"], prior["attempt"])


def revisions(slugs=None):
    query = "SELECT slug,sha FROM revisions WHERE sha IS NOT NULL"
    with _session() as db:
        if slugs is None:
            return {row["slug"].lower(): row["sha"] for row in db.execute(query)}
        keys = sorted({slug.lower() for slug in slugs if _slug_ok(slug)})
        result = {}
        for offset in range(0, len(keys), 256):
            chunk = keys[offset:offset + 256]
            marks = ",".join("?" for _ in chunk)
            result.update((r["slug"].lower(), r["sha"]) for r in db.execute(query + f" AND slug IN ({marks})", chunk))
        return result


def _record_revision(slug, sha, checked, observed, scheduled=0):
    with _session() as db:
        if db.mysql:
            update = """ON DUPLICATE KEY UPDATE checked=GREATEST(checked,VALUES(checked)),
                scheduled=GREATEST(scheduled,VALUES(scheduled)),
                sha=IF(VALUES(observed)>COALESCE(observed,0),VALUES(sha),sha),
                observed=IF(VALUES(observed)>COALESCE(observed,0),VALUES(observed),observed)"""
        else:
            update = """ON CONFLICT(slug) DO UPDATE SET checked=MAX(checked,excluded.checked),
                scheduled=MAX(scheduled,excluded.scheduled),
                sha=CASE WHEN excluded.observed>COALESCE(observed,0) THEN excluded.sha ELSE sha END,
                observed=CASE WHEN excluded.observed>COALESCE(observed,0) THEN excluded.observed ELSE observed END
            """
        db.execute("INSERT INTO revisions(slug,sha,checked,observed,scheduled,first_seen) VALUES (?,?,?,?,?,?) " + update,
                   (slug.lower(), sha, checked, observed, scheduled, checked))


def note_revision(slug, sha, observed_at):
    """Record a default-branch SHA from a verified public repository response."""
    if _slug_ok(slug) and isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{40}", sha):
        _record_revision(slug, sha, observed_at, observed_at)


def _check_revisions(slugs, now, notify=None, clock=None, beat=None):
    tracked = {slug.lower() for slug in slugs if _slug_ok(slug)}
    with _session() as db:
        checks = {row["slug"]: (row["scheduled"], row["first_seen"]) for row in
                  db.execute("SELECT slug,scheduled,first_seen FROM revisions")}
        ignore = "INSERT IGNORE" if db.mysql else "INSERT OR IGNORE"
        missing = sorted(tracked - checks.keys())
        for offset in range(0, len(missing), 256):
            chunk = missing[offset:offset + 256]
            marks = ",".join("(?,0,0,?)" for _ in chunk)
            db.execute(ignore + " INTO revisions(slug,checked,scheduled,first_seen) VALUES " + marks,
                       [v for s in chunk for v in (s, now)])
        untracked = sorted(checks.keys() - tracked)
        for offset in range(0, len(untracked), 256):
            chunk = untracked[offset:offset + 256]
            marks = ",".join("?" for _ in chunk)
            db.execute(f"DELETE FROM revisions WHERE slug IN ({marks}) AND checked<?", [*chunk, now - 168 * HOUR])
    due = []
    for slug in tracked:
        last, first = checks.get(slug, (0, now))
        if last // HOUR < now // HOUR:
            due.append(((last // HOUR + 1) * HOUR if last else first or now, slug))
    due.sort()
    for _, slug in due[:REVISION_LIMIT]:
        if beat is not None:
            beat()
        if shared_cache.cooldown():
            break
        sha = None
        clear = False
        observed = clock() if clock else now
        try:
            # A configured token might also have private repository access.
            if os.getenv("REPOLENS_GITHUB_TOKEN"):
                repo = json.loads(_read(f"{API}/repos/{slug}"))
                clear = repo.get("private") is not False or repo.get("visibility", "public") != "public"
            data = [] if clear else json.loads(_read(f"{API}/repos/{slug}/commits?per_page=1"))
            if data and re.fullmatch(r"[0-9a-f]{40}", str(data[0].get("sha"))):
                sha = data[0]["sha"]
        except HTTPError as error:
            if error.code == 429 or shared_cache.cooldown():
                break
            clear = error.code in (404, 409, 410)
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            pass
        if clear:
            shared_cache.hide(slug)
        if sha:
            shared_cache.observe_public_head(slug, sha, observed)
            if notify is not None:
                notify(slug, sha, observed)
        _record_revision(slug, sha, observed, observed if sha or clear else None, scheduled=now)


@contextmanager
def _round_lock():
    # MySQL named locks release on disconnect, including abrupt scheduler termination.
    if database.mysql_enabled():
        with closing(database.mysql_connection()) as conn, conn.cursor() as cur:
            cur.execute("SELECT GET_LOCK(CONCAT('rank:',LEFT(SHA2(DATABASE(),256),48)),0) AS acquired")
            yield cur.fetchone()["acquired"] == 1
    else:
        # Use a separate SQLite file so web connections can publish direct observations.
        with closing(sqlite3.connect(_db.with_name("scheduler-lock.sqlite3"), timeout=0)) as lock:
            try:
                lock.execute("BEGIN IMMEDIATE")
            except sqlite3.OperationalError as exc:
                if "locked" not in str(exc).lower():
                    raise
                yield False
            else:
                yield True


def run_hour(tracked_slugs, notify=None, beat=None):
    with _round_lock() as acquired:
        if not acquired:
            return False
        now = int(time.time())
        hour = now // HOUR
        with _session() as db:
            state = db.execute("SELECT completed_hour FROM scheduler_state WHERE singleton=1").fetchone()
            last = db.execute("SELECT attempt FROM rank_state WHERE singleton=1").fetchone()
        if state and state["completed_hour"] >= hour:
            return False
        if not last or last["attempt"] // HOUR < hour:
            refresh(now)
        _check_revisions(tracked_slugs(), now, notify, time.time, beat)
        if shared_cache.cooldown():
            return False
        with _session() as db:
            db.execute("REPLACE INTO scheduler_state(singleton,completed_hour,completed_at) VALUES (1,?,?)",
                       (hour, int(time.time())))
        return True


def scheduler_metrics():
    import accounts
    now = int(time.time())
    tracked = set(accounts.tracked_slugs())
    with _session() as db:
        latest = db.execute("SELECT completed_hour,completed_at FROM scheduler_state WHERE singleton=1").fetchone()
        snapshot = db.execute("SELECT payload FROM rank_state WHERE singleton=1").fetchone()
        checked = {row["slug"]: (row["scheduled"], row["first_seen"]) for row in
                   db.execute("SELECT slug,scheduled,first_seen FROM revisions")}
    waits = []
    for slug in tracked:
        last, first = checked.get(slug, (0, now))
        if last // HOUR < now // HOUR:
            waits.append(max(0, now - ((last // HOUR + 1) * HOUR if last else first or now)))
    captured = _epoch(json.loads(snapshot["payload"])["captured"]) if snapshot and snapshot["payload"] else None
    return dict(lastCompletedHour=latest["completed_hour"] if latest else None,
                lastCompletedAt=latest["completed_at"] if latest else None, lastSnapshotAt=captured,
                nextScheduledAt=(now // HOUR + 1) * HOUR, snapshotAgeSeconds=now - captured if captured else None,
                pendingRepositories=len(waits), oldestWaitSeconds=int(max(waits, default=0)))


def start(directory, tracked_slugs):
    import jobs
    global _worker
    with _start_lock:
        if _worker is not None and _worker.is_alive():
            return _worker
        init(directory)

        def run():
            while True:
                try:
                    run_hour(tracked_slugs, jobs.observe_revision)
                except Exception:
                    log.exception("GitHub hourly collection failed")
                delay = shared_cache.cooldown() or HOUR - time.time() % HOUR
                time.sleep(delay)

        _worker = threading.Thread(target=run, name="github-hourly-collector", daemon=True)
        _worker.start()
        return _worker
