"""Durable summary jobs, worker leases and private in-app notifications."""

import hashlib
import math
import os
import secrets
import time
from datetime import datetime, timedelta, timezone

import accounts
import analysis_service
import database


JOB_FIELDS = "id,slug,modelId,modelName,modelCode,status,createdAt,startedAt,finishedAt,runId,error"
NOTICE_FIELDS = "id,kind,slug,jobId,runId,version,fromVersion,message,createdAt,isRead"
LEASE_SECONDS = 90


def init():
    if database.mysql_enabled():
        # accounts.init verifies the versioned production migrations.
        return
    with accounts.transaction(write=True) as db:
        for statement in (
            """CREATE TABLE IF NOT EXISTS analysis_jobs (
               id TEXT PRIMARY KEY, uid TEXT NOT NULL REFERENCES users(id), slug TEXT NOT NULL,
               modelId TEXT NOT NULL, modelName TEXT NOT NULL, modelCode TEXT NOT NULL, snapshot BLOB,
               status TEXT NOT NULL, activeSlot INTEGER, createdAt TEXT NOT NULL, startedAt TEXT,
               finishedAt TEXT, runId TEXT REFERENCES runs(id), error TEXT, leaseToken TEXT,
               leaseUntil INTEGER, dispatched INTEGER NOT NULL DEFAULT 0, UNIQUE(uid,slug,activeSlot))""",
            "CREATE INDEX IF NOT EXISTS jobs_queue ON analysis_jobs(status,createdAt,id)",
            "CREATE INDEX IF NOT EXISTS jobs_user_status ON analysis_jobs(uid,status)",
            "CREATE INDEX IF NOT EXISTS jobs_user_time ON analysis_jobs(uid,createdAt,id)",
            "CREATE TABLE IF NOT EXISTS worker_capacity (id INTEGER PRIMARY KEY)",
            "INSERT OR IGNORE INTO worker_capacity VALUES (1)",
            """CREATE TABLE IF NOT EXISTS notifications (
               id TEXT PRIMARY KEY, uid TEXT NOT NULL REFERENCES users(id), kind TEXT NOT NULL,
               slug TEXT NOT NULL, jobId TEXT, runId TEXT, version TEXT, fromVersion TEXT,
               message TEXT NOT NULL, createdAt TEXT NOT NULL, isRead INTEGER NOT NULL DEFAULT 0,
               eventKey TEXT NOT NULL, UNIQUE(uid,eventKey))""",
            "CREATE INDEX IF NOT EXISTS notice_user_time ON notifications(uid,createdAt,id)",
            "CREATE INDEX IF NOT EXISTS notice_unread ON notifications(uid,isRead)",
            """CREATE TABLE IF NOT EXISTS notification_revisions (
               slug TEXT PRIMARY KEY, version TEXT, observed REAL NOT NULL)""",
        ):
            db.execute(statement)


def _lock(db):
    return " FOR UPDATE" if db.mysql else ""


def enqueue(uid, slug, model_id):
    if not analysis_service._valid_slug(slug):
        raise ValueError("项目名须使用 owner/repo 格式。")
    slug = slug.lower()
    with accounts.transaction(write=True) as db:
        db.execute("SELECT id FROM users WHERE id=?" + _lock(db), (uid,)).fetchone()
        active = db.execute(f"SELECT {JOB_FIELDS} FROM analysis_jobs WHERE uid=? AND slug=? AND activeSlot=1",
                            (uid, slug)).fetchone()
        if active:
            return dict(active)
        model = accounts.model_secret_in(db, uid, model_id)
        job_id = secrets.token_hex(16)
        db.execute("""INSERT INTO analysis_jobs
                      (id,uid,slug,modelId,modelName,modelCode,snapshot,status,activeSlot,createdAt)
                      VALUES (?,?,?,?,?,?,?,'queued',1,?)""",
                   (job_id, uid, slug, model["id"], model["name"], model["model"],
                    accounts.encrypt_snapshot(model), accounts._timestamp()))
        return dict(db.execute(f"SELECT {JOB_FIELDS} FROM analysis_jobs WHERE id=?", (job_id,)).fetchone())


def get_job(uid, job_id):
    with accounts.transaction() as db:
        row = db.execute(f"SELECT {JOB_FIELDS} FROM analysis_jobs WHERE uid=? AND id=?", (uid, job_id)).fetchone()
        return dict(row) if row else None


def _items(db, uid, notices, limit, offset):
    fields, table = (NOTICE_FIELDS, "notifications") if notices else (JOB_FIELDS, "analysis_jobs")
    rows = db.execute(f"""SELECT {fields} FROM {table} WHERE uid=?
                         ORDER BY createdAt DESC,id DESC LIMIT ? OFFSET ?""", (uid, limit, offset)).fetchall()
    items = [dict(row) for row in rows]
    if notices:
        for item in items:
            item["read"] = bool(item.pop("isRead"))
    return items


def _page(uid, page, size, notices):
    if type(page) is not int or type(size) is not int or not 1 <= page <= 10**9 or not 1 <= size <= 100:
        raise ValueError("页码或每页数量无效。")
    table = "notifications" if notices else "analysis_jobs"
    with accounts.transaction() as db:
        total = db.execute(f"SELECT COUNT(*) AS n FROM {table} WHERE uid=?", (uid,)).fetchone()["n"]
        return {"items": _items(db, uid, notices, size, (page - 1) * size), "total": total}


def job_page(uid, page, size=20):
    return _page(uid, page, size, False)


def notification_page(uid, page, size=20):
    return _page(uid, page, size, True)


def list_jobs(uid, limit=50):
    with accounts.transaction() as db:
        return _items(db, uid, False, limit, 0)


def notifications(uid, limit=50):
    with accounts.transaction() as db:
        return _items(db, uid, True, limit, 0)


def unread_count(uid):
    with accounts.transaction() as db:
        return db.execute("SELECT COUNT(*) AS n FROM notifications WHERE uid=? AND isRead=0", (uid,)).fetchone()["n"]


def metrics():
    """Aggregate queue metrics for local operators; no repository or account details."""
    now = datetime.now(timezone.utc)
    counts = dict(queued=0, running=0, succeeded=0, failed=0)
    with accounts.transaction() as db:
        for row in db.execute("SELECT status,COUNT(*) AS n FROM analysis_jobs GROUP BY status").fetchall():
            counts[row["status"]] = row["n"]
        oldest = db.execute("SELECT MIN(createdAt) AS oldest FROM analysis_jobs WHERE status='queued'").fetchone()["oldest"]
        counts["oldestQueuedSeconds"] = max(0, int((now - datetime.fromisoformat(oldest)).total_seconds())) if oldest else 0
        counts["failedLast24h"] = db.execute("SELECT COUNT(*) AS n FROM analysis_jobs WHERE status='failed' AND finishedAt>=?",
            ((now - timedelta(days=1)).isoformat(timespec="milliseconds"),)).fetchone()["n"]
        counts["unreadNotifications"] = db.execute("SELECT COUNT(*) AS n FROM notifications WHERE isRead=0").fetchone()["n"]
    return counts


def mark_read(uid, notification_id=None):
    with accounts.transaction(write=True) as db:
        sql = "UPDATE notifications SET isRead=1 WHERE uid=? AND isRead=0"
        if notification_id is None:
            return db.execute(sql, (uid,)).rowcount
        return db.execute(sql + " AND id=?", (uid, notification_id)).rowcount


def _notify(db, uid, kind, slug, event, message, job_id=None, run_id=None, version=None, previous=None):
    event_key = hashlib.sha256(event.encode("utf-8")).hexdigest()
    suffix = (" ON DUPLICATE KEY UPDATE eventKey=eventKey" if db.mysql
              else " ON CONFLICT(uid,eventKey) DO NOTHING")
    db.execute("""INSERT INTO notifications
                  (id,uid,kind,slug,eventKey,message,jobId,runId,version,fromVersion,createdAt)
                  VALUES (?,?,?,?,?,?,?,?,?,?,?)""" + suffix,
               (secrets.token_hex(16), uid, kind, slug, event_key, message, job_id, run_id,
                version, previous, accounts._timestamp()))


def observe_revision(slug, version, observed):
    """Serialize observations per repository, including changes first seen after migration."""
    if not analysis_service._valid_slug(slug) or not analysis_service.SHA.fullmatch(version or ""):
        return
    if not isinstance(observed, (int, float)) or not math.isfinite(observed) or observed <= 0:
        return
    slug = slug.lower()
    with accounts.transaction(write=True) as db:
        suffix = " ON DUPLICATE KEY UPDATE slug=slug" if db.mysql else " ON CONFLICT(slug) DO NOTHING"
        db.execute("INSERT INTO notification_revisions(slug,observed) VALUES (?,0)" + suffix, (slug,))
        old = db.execute("SELECT version,observed FROM notification_revisions WHERE slug=?" + _lock(db),
                         (slug,)).fetchone()
        if old["observed"] >= observed:
            return
        db.execute("UPDATE notification_revisions SET version=?,observed=? WHERE slug=?", (version, observed, slug))
        if old["version"] == version:
            return
        # Prefer each reader's last analyzed commit, then the commit at favorite time.
        baselines = {r["uid"]: r for r in db.execute(
            "SELECT uid,version,at FROM favorites WHERE slug=?", (slug,)).fetchall()}
        sequence = "seq" if db.mysql else "rowid"
        slug_match = "slug=?" if db.mysql else "slug=? COLLATE NOCASE"
        latest = db.execute(f"""SELECT uid,version,at FROM (
            SELECT uid,version,at,ROW_NUMBER() OVER (PARTITION BY uid ORDER BY {sequence} DESC) AS pos
            FROM runs WHERE {slug_match}) AS user_runs WHERE pos=1""", (slug,)).fetchall()
        for row in latest:
            baselines[row["uid"]] = row
        for uid, baseline in baselines.items():
            previous = old["version"] or baseline["version"]
            if not analysis_service.SHA.fullmatch(previous or "") or previous == version:
                continue
            if baseline["version"] == version and datetime.fromisoformat(baseline["at"]).timestamp() >= old["observed"]:
                continue
            event = f"revision/{slug}/{previous}/{version}/{observed}"
            _notify(db, uid, "repo_updated", slug, event, f"{slug} 的版本已变为 {version[:12]}。",
                    version=version, previous=previous)


def concurrency():
    total = int(os.getenv("REPOLENS_WORKER_CONCURRENCY", "2"))
    per_user = int(os.getenv("REPOLENS_USER_CONCURRENCY", "1"))
    if total <= 0 or per_user <= 0:
        raise ValueError("Worker concurrency must be positive")
    return total, per_user


def _now(db):
    if db.mysql:
        return db.execute("SELECT UNIX_TIMESTAMP() AS ts").fetchone()["ts"]
    return int(time.time())


def _terminal(db, job, status, run_id=None, error=None):
    db.execute("""UPDATE analysis_jobs SET status=?,finishedAt=?,runId=?,error=?,activeSlot=NULL,
                  leaseToken=NULL,leaseUntil=NULL,snapshot=NULL WHERE id=?""",
               (status, accounts._timestamp(), run_id, error, job["id"]))
    kind = "summary_ready" if status == "succeeded" else "summary_failed"
    message = f"{job['slug']} 的总结已完成。" if run_id else f"{job['slug']} 的总结失败。{error}"
    _notify(db, job["uid"], kind, job["slug"], "job/" + job["id"], message, job["id"], run_id)


def claim():
    total, per_user = concurrency()
    with accounts.transaction(write=True) as db:
        # All replicas allocate from the same capacity. The lock ends before any network I/O.
        db.execute("SELECT id FROM worker_capacity WHERE id=1" + _lock(db)).fetchone()
        now = _now(db)
        stale = db.execute("SELECT id FROM analysis_jobs WHERE status='running' AND leaseUntil<=?", (now,)).fetchall()
        for candidate in stale:
            # Lock the individual task only. InnoDB range locks here could block submitters.
            job = db.execute("""SELECT id,uid,slug,dispatched FROM analysis_jobs WHERE id=?
                                AND status='running' AND leaseUntil<=?""" + _lock(db),
                             (candidate["id"], now)).fetchone()
            if not job:
                continue
            if job["dispatched"]:
                _terminal(db, job, "failed", error="模型请求可能已计费，任务中断。请确认后手动重试。")
            else:
                db.execute("""UPDATE analysis_jobs SET status='queued',leaseToken=NULL,
                              leaseUntil=NULL,startedAt=NULL WHERE id=?""", (job["id"],))
        used = db.execute("SELECT COUNT(*) AS n FROM analysis_jobs WHERE status='running'").fetchone()["n"]
        if used >= total:
            return None
        job = db.execute("""SELECT id,uid,slug,modelId,modelName,modelCode,snapshot FROM analysis_jobs AS j
                            WHERE j.status='queued' AND (SELECT COUNT(*) FROM analysis_jobs AS active_jobs
                            WHERE active_jobs.uid=j.uid AND active_jobs.status='running') < ?
                            ORDER BY createdAt,id LIMIT 1""", (per_user,)).fetchone()
        if not job:
            return None
        token = secrets.token_hex(16)
        db.execute("""UPDATE analysis_jobs SET status='running',startedAt=?,leaseToken=?,leaseUntil=?
                      WHERE id=?""", (accounts._timestamp(), token, now + LEASE_SECONDS, job["id"]))
        return {**dict(job), "token": token}


class LeaseLost(Exception):
    pass


def renew(job, before_dispatch=False):
    with accounts.transaction(write=True) as db:
        now = _now(db)
        update = "leaseUntil=?,dispatched=1" if before_dispatch else "leaseUntil=?"
        extra = " AND dispatched=0" if before_dispatch else ""
        changed = db.execute(f"""UPDATE analysis_jobs SET {update} WHERE id=? AND leaseToken=?
                                 AND status='running' AND leaseUntil>?""" + extra,
                             (now + LEASE_SECONDS, job["id"], job["token"], now))
        if changed.rowcount != 1:
            raise LeaseLost


def finish(job, report=None, error=None):
    with accounts.transaction(write=True) as db:
        owner = db.execute("""SELECT id FROM analysis_jobs WHERE id=? AND leaseToken=? AND status='running'
                              AND leaseUntil>?""" + _lock(db), (job["id"], job["token"], _now(db))).fetchone()
        if not owner:
            raise LeaseLost
        if error is not None:
            _terminal(db, job, "failed", error=error[:500])
            return
        run = accounts.insert_run(db, job["uid"], {**report, "modelId": job["modelId"],
                                  "modelName": job["modelName"], "modelCode": job["modelCode"]})
        _terminal(db, job, "succeeded", run_id=run["id"])
