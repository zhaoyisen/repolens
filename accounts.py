"""Private RepoLens account data. Initialize once before serving requests."""

import hashlib
import hmac
import json
import os
import re
import secrets
import sqlite3
import time
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlsplit

from cryptography.fernet import Fernet

import database

_database = None
_cipher = None
SESSION_SECONDS = 7 * 86400
_MODEL_FIELDS = "id, name, model, endpoint, provider"
_RUN_FIELDS = "id,slug,modelId,modelName,modelCode,version,at"
STATE_RUN_LIMIT = 100


@contextmanager
def transaction(write=False):
    if database.mysql_enabled():
        import pymysql
        with closing(database.mysql_connection()) as conn:
            try:
                if write:
                    with conn.cursor() as cursor:
                        cursor.execute("SET TRANSACTION ISOLATION LEVEL READ COMMITTED")
                conn.begin()
                yield database.Session(conn, mysql=True)
                conn.commit()
            except pymysql.err.IntegrityError as exc:
                conn.rollback()
                if exc.args[0] == 1062 and any(index in str(exc) for index in
                                               ("account_aliases.", "users.name_key", "users.email")):
                    raise ValueError("账号名或邮箱已被使用。") from exc
                if exc.args[0] == 1062 and "users.openid" in str(exc):
                    raise ValueError("微信已关联账号，请重新授权。") from exc
                raise
            except BaseException:
                conn.rollback()
                raise
        return
    with closing(sqlite3.connect(_database, timeout=15)) as conn:
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA foreign_keys=ON")
        with conn:
            conn.execute("BEGIN IMMEDIATE" if write else "BEGIN")
            yield database.Session(conn)


def init(directory: Path):
    global _database, _cipher
    key = os.environ.get("REPOLENS_FERNET_KEY")
    if database.mysql_enabled():
        if not key:
            raise RuntimeError("MySQL requires a shared REPOLENS_FERNET_KEY")
        cipher = Fernet(key.encode("ascii"))
        database.require_migrations()
        _database, _cipher = None, cipher
        return
    directory = Path(directory)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    _database = directory / "accounts.sqlite3"
    with transaction(write=True) as db:
        for statement in (
            """CREATE TABLE IF NOT EXISTS users (
                id TEXT PRIMARY KEY, name TEXT NOT NULL, name_key TEXT NOT NULL UNIQUE,
                email TEXT UNIQUE, password BLOB, salt BLOB,
                openid TEXT UNIQUE, default_model TEXT NOT NULL DEFAULT '')""",
            """CREATE TABLE IF NOT EXISTS sessions (
                digest BLOB PRIMARY KEY, uid TEXT NOT NULL REFERENCES users(id), expires INTEGER NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS oauth (
                digest BLOB PRIMARY KEY, uid TEXT REFERENCES users(id), expires INTEGER NOT NULL)""",
            """CREATE TABLE IF NOT EXISTS models (
                id TEXT PRIMARY KEY, uid TEXT NOT NULL REFERENCES users(id), name TEXT NOT NULL,
                model TEXT NOT NULL, endpoint TEXT NOT NULL, provider TEXT NOT NULL, credential BLOB)""",
            """CREATE TABLE IF NOT EXISTS favorites (
                uid TEXT NOT NULL REFERENCES users(id), slug TEXT COLLATE NOCASE NOT NULL,
                version TEXT NOT NULL, at TEXT NOT NULL, PRIMARY KEY(uid, slug))""",
            """CREATE TABLE IF NOT EXISTS runs (
                id TEXT PRIMARY KEY, uid TEXT NOT NULL REFERENCES users(id),
                slug TEXT NOT NULL, modelId TEXT NOT NULL, modelName TEXT NOT NULL,
                modelCode TEXT NOT NULL, version TEXT NOT NULL, at TEXT NOT NULL,
                body TEXT NOT NULL, sources TEXT NOT NULL)""",
            "CREATE INDEX IF NOT EXISTS runs_user ON runs(uid)",
            "CREATE INDEX IF NOT EXISTS runs_user_slug ON runs(uid,slug COLLATE NOCASE)",
            "CREATE INDEX IF NOT EXISTS models_user ON models(uid)",
        ):
            db.execute(statement)
        if key:
            _cipher = Fernet(key.encode("ascii"))
            return
        path = directory / "model-keys.fernet"
        if not path.exists():
            if db.execute("SELECT 1 FROM models WHERE credential IS NOT NULL LIMIT 1").fetchone():
                raise RuntimeError("模型加密密钥文件缺失，请从备份恢复。")
            if (db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='analysis_jobs'").fetchone()
                    and db.execute("SELECT 1 FROM analysis_jobs WHERE snapshot IS NOT NULL LIMIT 1").fetchone()):
                raise RuntimeError("任务加密密钥文件缺失，请从备份恢复。")
            key = Fernet.generate_key()
            with os.fdopen(os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600), "wb") as f:
                f.write(key)
                f.flush()
                os.fsync(f.fileno())
        _cipher = Fernet(path.read_bytes())


def encrypt_snapshot(data):
    return _cipher.encrypt(json.dumps(data, ensure_ascii=False).encode("utf-8"))


def decrypt_snapshot(token):
    return json.loads(_cipher.decrypt(token))


def _string(value, limit, required=True):
    if not isinstance(value, str) or len(value) > limit or "\x00" in value:
        raise ValueError("输入值无效或超长。")
    result = value.strip()
    if required and not result:
        raise ValueError("请填写必填字段。")
    return result


def _digest(token):
    if not isinstance(token, str) or not token.isascii() or len(token) > 256:
        return None
    return hashlib.sha256(token.encode("ascii")).digest()


def _password_bytes(value):
    if not isinstance(value, str) or not 6 <= len(value) <= 1024:
        raise ValueError("密码长度须为 6 至 1024 个字符。")
    return value.encode("utf-8")


def _hash(password, salt):
    return hashlib.pbkdf2_hmac("sha256", password, salt, 600000)


def _profile(name, email, password):
    name = _string(name, 32)
    email = _string(email, 254).casefold()
    if len(email) > 254 or not re.fullmatch(r"[^\s@]+@[^\s@]+\.[^\s@]+", email):
        raise ValueError("请输入有效的邮箱。")
    salt = secrets.token_bytes(16)
    return name, name.casefold(), email, _hash(_password_bytes(password), salt), salt


def _check_aliases(db, profile, uid=""):
    names = profile[1:3]
    if db.execute("SELECT 1 FROM users WHERE id != ? AND (name_key IN (?,?) OR email IN (?,?))",
                  (uid, *names, *names)).fetchone():
        raise ValueError("账号名或邮箱已被使用。")


def _reserve_aliases(db, uid, aliases):
    # InnoDB's unique index also covers concurrent name-vs-email collisions.
    if db.mysql:
        db.execute("DELETE FROM account_aliases WHERE uid=?", (uid,))
        for alias in sorted(set(aliases)):
            db.execute("INSERT INTO account_aliases(alias,uid) VALUES (?,?)", (alias, uid))


def _lock_user(db, uid):
    if db.mysql:
        db.execute("SELECT id FROM users WHERE id=? FOR UPDATE", (uid,)).fetchone()


def _session(db, uid):
    token = secrets.token_urlsafe(32)
    now = int(time.time())
    db.execute("DELETE FROM sessions WHERE expires <= ?", (now,))
    db.execute("INSERT INTO sessions VALUES (?,?,?)", (_digest(token), uid, now + SESSION_SECONDS))
    return token


def register(name, email, password):
    profile = _profile(name, email, password)
    uid = secrets.token_hex(16)
    with transaction(write=True) as db:
        _check_aliases(db, profile)
        db.execute("INSERT INTO users (id,name,name_key,email,password,salt) VALUES (?,?,?,?,?,?)",
                   (uid, *profile))
        _reserve_aliases(db, uid, profile[1:3])
        return _session(db, uid)


def login(login, password):
    alias = _string(login, 254).casefold()
    with transaction() as db:
        user = db.execute("SELECT id,password,salt FROM users WHERE name_key=? OR email=?",
                          (alias, alias)).fetchone()
    raw = _password_bytes(password)
    salt = user["salt"] if user and user["salt"] else bytes(16)
    candidate = _hash(raw, salt)
    if not user or not user["password"] or not hmac.compare_digest(candidate, user["password"]):
        raise ValueError("账号或密码不正确。")
    with transaction(write=True) as db:
        return _session(db, user["id"])


def user_id(token):
    if not token:
        return None
    with transaction() as db:
        row = db.execute("SELECT uid FROM sessions WHERE digest=? AND expires>?",
                         (_digest(token), int(time.time()))).fetchone()
        return row["uid"] if row else None


def logout(token):
    with transaction(write=True) as db:
        db.execute("DELETE FROM sessions WHERE digest=?", (_digest(token),))


def begin_wechat(uid=None):
    nonce = secrets.token_hex(24)
    now = int(time.time())
    with transaction(write=True) as db:
        db.execute("DELETE FROM oauth WHERE expires<=?", (now,))
        db.execute("INSERT INTO oauth VALUES (?,?,?)", (_digest(nonce), uid, now + 600))
    return nonce


def finish_wechat(state, openid, current_uid=None):
    """Call only with the openid returned by WeChat for this app and a browser-verified state."""
    openid = _string(openid, 256)
    with transaction(write=True) as db:
        lock = " FOR UPDATE" if db.mysql else ""
        request = db.execute("SELECT uid FROM oauth WHERE digest=? AND expires>?" + lock,
                             (_digest(state), int(time.time()))).fetchone()
        if not request or request["uid"] != current_uid:
            raise ValueError("微信授权无效或已过期，请重新发起授权。")
        owner = db.execute("SELECT id FROM users WHERE openid=?", (openid,)).fetchone()
        if current_uid:
            if owner and owner["id"] != current_uid:
                raise ValueError("微信已关联其他账号。")
            updated = db.execute("UPDATE users SET openid=? WHERE id=? AND (openid IS NULL OR openid=?)",
                                 (openid, current_uid, openid))
            if not updated.rowcount:
                raise ValueError("此账号已关联其他微信。")
            uid = current_uid
        elif owner:
            uid = owner["id"]
        else:
            uid = secrets.token_hex(16)
            name = "微信用户-" + uid[:16]
            db.execute("INSERT INTO users(id,name,name_key,openid) VALUES (?,?,?,?)",
                       (uid, name, name.casefold(), openid))
            _reserve_aliases(db, uid, [name.casefold()])
        db.execute("DELETE FROM oauth WHERE digest=?", (_digest(state),))
        return _session(db, uid)


def complete_profile(uid, name, email, password):
    profile = _profile(name, email, password)
    with transaction(write=True) as db:
        _check_aliases(db, profile, uid)
        saved = db.execute("""UPDATE users SET name=?,name_key=?,email=?,password=?,salt=?
                              WHERE id=? AND openid IS NOT NULL AND password IS NULL""", (*profile, uid))
        if not saved.rowcount:
            raise ValueError("当前账号无需补全资料。")
        _reserve_aliases(db, uid, profile[1:3])


def wechat_recipient(uid):
    with transaction() as db:
        row = db.execute("SELECT openid FROM users WHERE id=?", (uid,)).fetchone()
        return row["openid"] if row else None


def _model(db, uid, mid):
    row = db.execute(f"SELECT {_MODEL_FIELDS}, credential FROM models WHERE uid=? AND id=?",
                     (uid, mid)).fetchone()
    if not row:
        raise ValueError("模型配置不存在。")
    return row


def save_model(uid, data):
    name = _string(data.get("name"), 80)
    model = _string(data.get("model"), 256)
    provider = _string(data.get("provider"), 80)
    endpoint = _string(data.get("endpoint"), 2048).rstrip("/")
    url = urlsplit(endpoint)
    if (url.scheme not in {"http", "https"} or not url.hostname or url.username is not None
            or url.password is not None or url.query or url.fragment or "\\" in endpoint
            or any(c.isspace() or ord(c) < 32 for c in endpoint)):
        raise ValueError("请输入不含凭据或查询参数的 HTTP(S) 模型地址。")
    key = _string(data.get("key", ""), 16384, required=False)
    if re.search(r"[\x00-\x1f\x7f]", key):
        raise ValueError("API Key 无效。")
    credential = _cipher.encrypt(key.encode("utf-8")) if key else None
    mid = data.get("id")
    with transaction(write=True) as db:
        _lock_user(db, uid)
        if mid:
            old = _model(db, uid, _string(mid, 128))
            if not key and old["credential"]:
                if (old["provider"], old["endpoint"]) != (provider, endpoint):
                    raise ValueError("更换服务商或模型地址后请重新填写 API Key。")
                credential = old["credential"]
            db.execute("""UPDATE models SET name=?,model=?,endpoint=?,provider=?,credential=?
                          WHERE uid=? AND id=?""", (name, model, endpoint, provider, credential, uid, mid))
        else:
            if not key:
                raise ValueError("请填写 API Key。")
            mid = secrets.token_hex(16)
            db.execute("INSERT INTO models (id,uid,name,model,endpoint,provider,credential) VALUES (?,?,?,?,?,?,?)",
                       (mid, uid, name, model, endpoint, provider, credential))
        db.execute("UPDATE users SET default_model=? WHERE id=? AND (default_model='' OR ?)",
                   (mid, uid, data.get("isDefault") is True))
    return mid


def model_secret(uid, mid):
    with transaction() as db:
        return model_secret_in(db, uid, mid)


def model_secret_in(db, uid, mid):
    result = dict(_model(db, uid, mid))
    encrypted = result.pop("credential")
    result["key"] = _cipher.decrypt(encrypted).decode("utf-8") if encrypted else ""
    return result


def set_default(uid, mid):
    with transaction(write=True) as db:
        _lock_user(db, uid)
        _model(db, uid, mid)
        db.execute("UPDATE users SET default_model=? WHERE id=?", (mid, uid))


def delete_model(uid, mid):
    with transaction(write=True) as db:
        _lock_user(db, uid)
        _model(db, uid, mid)
        db.execute("DELETE FROM models WHERE uid=? AND id=?", (uid, mid))
        order = "seq" if db.mysql else "rowid"
        db.execute(f"""UPDATE users SET default_model=COALESCE(
                      (SELECT id FROM models WHERE uid=? ORDER BY {order} LIMIT 1),'')
                      WHERE id=? AND default_model=?""", (uid, uid, mid))


def _slug(value):
    value = _string(value, 180)
    if not re.fullmatch(r"[a-zA-Z0-9-]+/[a-zA-Z0-9._-]+", value) or value.split("/")[1] in {".",".."}:
        raise ValueError("项目名须使用 owner/repo 格式。")
    return value


def _timestamp():
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def favorite(uid, slug, version, enabled):
    slug = _slug(slug)
    if type(enabled) is not bool:
        raise ValueError("收藏状态无效。")
    with transaction(write=True) as db:
        if enabled:
            conflict = (" ON DUPLICATE KEY UPDATE version=favorites.version" if db.mysql else
                        " ON CONFLICT(uid,slug) DO NOTHING")
            db.execute("INSERT INTO favorites(uid,slug,version,at) VALUES (?,?,?,?)" + conflict,
                       (uid, slug, _string(version, 256, required=False), _timestamp()))
        else:
            db.execute("DELETE FROM favorites WHERE uid=? AND slug=?", (uid, slug))


def tracked_slugs():
    with transaction() as db:
        return [row["slug"] for row in db.execute("SELECT lower(slug) AS slug FROM favorites "
                                                  "UNION SELECT lower(slug) FROM runs ORDER BY 1")]


def insert_run(db, uid, data):
    sources = data.get("sources", [])
    if not isinstance(sources, list) or not all(isinstance(source, dict) for source in sources):
        raise ValueError("分析来源格式无效。")
    run = {"id":secrets.token_hex(16), "slug":_slug(data.get("slug")),
           "modelId":_string(data.get("modelId"), 128), "modelName":_string(data.get("modelName"), 80),
           "modelCode":_string(data.get("modelCode"), 256), "version":_string(data.get("version", ""), 256, False),
           "at":_timestamp(), "body":_string(data.get("body"), 1000000), "sources":sources}
    db.execute("""INSERT INTO runs(id,uid,slug,modelId,modelName,modelCode,version,at,body,sources)
                  VALUES (?,?,?,?,?,?,?,?,?,?)""",
               (run["id"], uid, run["slug"], run["modelId"], run["modelName"], run["modelCode"],
                run["version"], run["at"], run["body"], json.dumps(sources, ensure_ascii=False)))
    return run


def add_run(uid, data):
    with transaction(write=True) as db:
        return insert_run(db, uid, data)


def _decode_run(row):
    if row is None:
        return None
    record = dict(row)
    record["sources"] = json.loads(record["sources"])
    return record


def run(uid, run_id):
    with transaction() as db:
        return _decode_run(db.execute(f"SELECT {_RUN_FIELDS},body,sources FROM runs WHERE uid=? AND id=?",
                                      (uid, run_id)).fetchone())


def latest_run(uid, slug):
    with transaction() as db:
        order = "seq" if db.mysql else "rowid"
        column = "slug" if db.mysql else "slug COLLATE NOCASE"
        row = db.execute(f"SELECT {_RUN_FIELDS},body,sources FROM runs WHERE uid=? AND {column}=? "
                         f"ORDER BY {order} DESC LIMIT 1", (uid, _slug(slug))).fetchone()
        return _decode_run(row)


def history(uid, page=1, size=20, slug=None):
    if type(page) is not int or not 1 <= page <= 2**31-1 or type(size) is not int or not 1 <= size <= 100:
        raise ValueError("页码应为正整数，每页最多 100 条。")
    with transaction() as db:
        order = "seq" if db.mysql else "rowid"
        condition = "uid=?"
        params = (uid,)
        if slug is not None:
            condition += " AND slug=?" if db.mysql else " AND slug COLLATE NOCASE=?"
            params += (_slug(slug),)
        total = db.execute(f"SELECT COUNT(*) AS n FROM runs WHERE {condition}", params).fetchone()["n"]
        rows = db.execute(f"SELECT {_RUN_FIELDS} FROM runs WHERE {condition} ORDER BY {order} DESC LIMIT ? OFFSET ?",
                          (*params, size, (page-1)*size))
        return {"items":[dict(row) for row in rows], "total":total}


def state(uid):
    with transaction() as db:
        row = db.execute("SELECT id,name,email,openid IS NOT NULL AS wechat,default_model FROM users WHERE id=?",
                         (uid,)).fetchone()
        if not row:
            raise ValueError("账号不存在。")
        user = {"id":row["id"], "name":row["name"], "email":row["email"] or "", "wechat":bool(row["wechat"])}
        order = "seq" if db.mysql else "rowid"
        models = [dict(r) for r in db.execute(f"SELECT {_MODEL_FIELDS} FROM models WHERE uid=? ORDER BY {order}", (uid,))]
        favorites = [dict(r) for r in db.execute("SELECT slug,version,at FROM favorites WHERE uid=? ORDER BY at DESC,slug",
                                                 (uid,))]
        group = "slug" if db.mysql else "slug COLLATE NOCASE"
        runs = [dict(r) for r in db.execute(f"""SELECT {_RUN_FIELDS} FROM runs
                    WHERE uid=? AND {order} IN (SELECT MAX({order}) FROM runs WHERE uid=? GROUP BY {group})
                    ORDER BY {order} DESC LIMIT ?""", (uid, uid, STATE_RUN_LIMIT))]
        count = db.execute("SELECT COUNT(*) AS n FROM runs WHERE uid=?", (uid,)).fetchone()["n"]
        return {"user":user, "favorites":favorites, "models":models, "runs":runs,
                "runCount":count, "defaultId":row["default_model"]}
