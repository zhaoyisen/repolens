"""Hourly public GitHub discovery, observed star totals and favorite revisions."""
from contextlib import closing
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
from urllib.parse import urlencode
from urllib.request import Request, urlopen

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
    return sqlite3.connect(_db, timeout=10)


def init(directory):
    global _db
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
                slug TEXT COLLATE NOCASE PRIMARY KEY, sha TEXT, checked INTEGER, observed REAL);
        """)
        if "observed" not in {col[1] for col in db.execute("PRAGMA table_info(revisions)")}:
            db.execute("ALTER TABLE revisions ADD COLUMN observed REAL")
            db.execute("UPDATE revisions SET observed=checked WHERE sha IS NOT NULL")


def _read(url):
    req = Request(url, headers={"User-Agent": "GitHub-Project-Library/1.0",
                                "Accept": "application/vnd.github+json" if url.startswith(API) else "text/html"})
    token = os.getenv("REPOLENS_GITHUB_TOKEN")
    if token and url.startswith(API + "/"):
        req.add_unredirected_header("Authorization", "Bearer " + token)
    with urlopen(req, timeout=9) as response:
        raw = response.read(3_000_001)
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
    with closing(_connect()) as db, db:
        history = {}
        for slot, slug, stars, timestamp, github_id in db.execute(
                "SELECT hour,slug,stars,observed,github_id FROM totals WHERE hour IN (?,?,?)",
                (hour - 168, hour - 24, hour - 48)):
            history[(slot, slug.lower())] = stars, timestamp, github_id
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
            db.execute("INSERT OR REPLACE INTO totals VALUES (?,?,?,?,?)",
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
        db.execute("INSERT OR REPLACE INTO rank_state VALUES (1,?,?)",
                   (json.dumps(view, ensure_ascii=False), observed))
        db.execute("DELETE FROM totals WHERE hour < ?", (hour - 169,))


def _bootstrap():
    # Use only the literal fields of the checked-in, timestamped source snapshot.
    path = Path(__file__).with_name("sample-data.js")
    markup = path.read_text(encoding="utf-8") if path.exists() else ""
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
    with closing(_connect()) as db:
        row = db.execute("SELECT payload,attempt FROM rank_state WHERE singleton=1").fetchone()
    if not row or not row[0]:
        return _bootstrap()
    view = json.loads(row[0])
    captured = _epoch(view["captured"])
    if row[1] > captured or time.time() - captured > 2 * HOUR:
        view["status"] = "cached"
        view["note"] = "当前显示最近一次成功采集的缓存，请以快照时间为准。" + view["note"]
    return view


def refresh():
    now = int(time.time())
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
        with closing(_connect()) as db, db:
            db.execute("INSERT INTO rank_state VALUES(1,NULL,?) ON CONFLICT(singleton) DO UPDATE SET "
                       "attempt=MAX(excluded.attempt, COALESCE(attempt,0)+1)", (now,))


def revisions():
    with closing(_connect()) as db:
        return dict(db.execute("SELECT lower(slug),sha FROM revisions WHERE sha IS NOT NULL"))


def _record_revision(slug, sha, checked, observed):
    with closing(_connect()) as db, db:
        db.execute("""
            INSERT INTO revisions(slug,sha,checked,observed) VALUES (?,?,?,?)
            ON CONFLICT(slug) DO UPDATE SET checked=MAX(checked,excluded.checked),
                sha=CASE WHEN excluded.observed>COALESCE(observed,0) THEN excluded.sha ELSE sha END,
                observed=CASE WHEN excluded.observed>COALESCE(observed,0) THEN excluded.observed ELSE observed END
        """, (slug.lower(), sha, checked, observed))


def note_revision(slug, sha, observed_at):
    """Record a default-branch SHA from a verified public repository response."""
    if _slug_ok(slug) and isinstance(sha, str) and re.fullmatch(r"[0-9a-f]{40}", sha):
        _record_revision(slug, sha, observed_at, observed_at)


def _check_revisions(slugs, now):
    tracked = {slug.lower() for slug in slugs if _slug_ok(slug)}
    with closing(_connect()) as db, db:
        checks = dict(db.execute("SELECT slug,checked FROM revisions"))
        db.executemany("DELETE FROM revisions WHERE slug=? AND checked<?",
                       [(s, now - 168 * HOUR) for s in checks.keys() - tracked])
    due = sorted((s for s in tracked if checks.get(s, 0) // HOUR < now // HOUR),
                 key=lambda s: (checks.get(s, 0), s))
    for slug in due[:REVISION_LIMIT]:
        sha = None
        clear = False
        try:
            # A configured token might also have private repository access.
            if os.getenv("REPOLENS_GITHUB_TOKEN"):
                repo = json.loads(_read(f"{API}/repos/{slug}"))
                clear = repo.get("private") is not False or repo.get("visibility", "public") != "public"
            data = [] if clear else json.loads(_read(f"{API}/repos/{slug}/commits?per_page=1"))
            if data and re.fullmatch(r"[0-9a-f]{40}", str(data[0].get("sha"))):
                sha = data[0]["sha"]
        except HTTPError as error:
            if error.code in (403, 429):
                break
            clear = error.code in (404, 409, 410)
        except (OSError, HTTPException, ValueError, KeyError, TypeError):
            pass
        _record_revision(slug, sha, now, now if sha or clear else None)


def start(directory, tracked_slugs):
    global _worker
    with _start_lock:
        if _worker is not None and _worker.is_alive():
            return _worker
        init(directory)

        def run():
            while True:
                try:
                    with closing(_connect()) as db:
                        last = db.execute("SELECT attempt FROM rank_state WHERE singleton=1 AND payload IS NOT NULL").fetchone()
                    if not last or last[0] // HOUR < int(time.time()) // HOUR:
                        refresh()
                except Exception:
                    log.exception("GitHub ranking collection failed")
                try:
                    _check_revisions(tracked_slugs(), int(time.time()))
                except Exception:
                    log.exception("GitHub favorite revision check failed")
                time.sleep(HOUR - time.time() % HOUR)

        _worker = threading.Thread(target=run, name="github-hourly-collector", daemon=True)
        _worker.start()
        return _worker
