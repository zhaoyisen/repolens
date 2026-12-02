"""Shared public GitHub evidence, request coalescing and upstream cooldown."""
from contextlib import suppress
from datetime import timezone
from email.utils import parsedate_to_datetime
from functools import lru_cache
import hashlib
import json
import logging
import os
import secrets
import threading
import time


class CacheUnavailable(ValueError):
    pass


class HiddenRepository(ValueError):
    pass


@lru_cache(maxsize=2)
def _redis(url):
    import redis
    return redis.Redis.from_url(url, socket_timeout=3, socket_connect_timeout=3)


def client():
    url = os.getenv("REPOLENS_REDIS_URL")
    return _redis(url) if url else None


_lock = threading.Lock()
_local_reset = 0
TTLS = {"meta": 300, "tree": 604800, "file": 604800, "compare": 604800}


def _prefix():
    return os.getenv("REPOLENS_REDIS_NAMESPACE", "repolens") + ":github:v1:"


def _ttl(kind):
    return max(1, int(os.getenv("REPOLENS_CACHE_" + kind.upper() + "_TTL", TTLS[kind])))


def _repo_prefix(slug):
    return _prefix() + slug.lower() + ":"


def metric(name, amount=1):
    redis = client()
    if redis is not None:
        redis.hincrby(_prefix() + "metrics", name, amount)


def metrics():
    redis = client()
    if redis is None:
        return {}
    counts = {k.decode(): int(v) for k, v in redis.hgetall(_prefix() + "metrics").items()}
    hits = sum(counts.get(kind + "_hit", 0) for kind in TTLS)
    misses = sum(counts.get(kind + "_miss", 0) for kind in TTLS)
    counts["cacheHitRate"] = hits / (hits + misses) if hits + misses else None
    retry_at = redis.get(_prefix() + "retry_at")
    counts["githubRetryAt"] = int(retry_at) if retry_at else None
    return counts


def ranking_snapshot():
    try:
        redis = client()
        if redis is not None:
            payload, attempt = redis.hmget(_prefix() + "ranking", "payload", "attempt")
            if payload and attempt:
                return {"payload": payload, "attempt": int(attempt)}
    except Exception as error:
        logging.getLogger(__name__).warning("Ranking cache read unavailable (%s)", type(error).__name__)
    return None


def cache_ranking(payload, attempt):
    if not payload:
        return
    try:
        redis = client()
        if redis is not None:
            redis.eval("""local old = redis.call('HGET',KEYS[1],'attempt')
                if not old or tonumber(old) <= tonumber(ARGV[2]) then
                    redis.call('HSET', KEYS[1], 'payload', ARGV[1], 'attempt', ARGV[2])
                    redis.call('EXPIRE', KEYS[1], ARGV[3])
                end return 1""", 1, _prefix() + "ranking", payload, attempt,
                       max(1, int(os.getenv("REPOLENS_CACHE_RANKING_TTL", "3600"))))
    except Exception as error:
        logging.getLogger(__name__).warning("Ranking cache write unavailable (%s)", type(error).__name__)


def hide(slug):
    redis = client()
    if redis is not None:
        prefix = _repo_prefix(slug)
        with redis.pipeline() as pipe:
            pipe.set(prefix + "hidden", 1, ex=_ttl("meta"))
            key = _key(prefix, "meta", "")
            pipe.delete(key, key + ":owner")
            pipe.execute()


def check_public(slug):
    redis = client()
    if redis is not None and redis.exists(_repo_prefix(slug) + "hidden"):
        raise HiddenRepository("仓库已删除或当前不可公开访问。")


def observe_public_head(slug, version, observed):
    """An independent scheduler observation can expire stale metadata immediately."""
    redis = client()
    if redis is None:
        return
    key = _key(_repo_prefix(slug), "meta", "")
    redis.eval("""local data = redis.call('GET',KEYS[1])
        if data then
            local meta = cjson.decode(data)
            if meta.version ~= ARGV[1] and tonumber(meta.observedAt or 0) <= tonumber(ARGV[2]) then
                redis.call('DEL',KEYS[1],KEYS[2])
            end
        end return 1""", 2, key, key + ":owner", version, observed)


def _key(prefix, kind, identity):
    return prefix + kind + ":" + hashlib.sha256(identity.encode()).hexdigest()


_RELEASE = """if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('DEL', KEYS[1]) end return 0"""
_EXTEND = """if redis.call('GET', KEYS[1]) == ARGV[1] then
    return redis.call('EXPIRE', KEYS[1], 60) end return 0"""
_SAVE = """if redis.call('GET', KEYS[1]) == ARGV[1] and redis.call('EXISTS', KEYS[3]) == 0 then
    redis.call('SET', KEYS[2], ARGV[2], 'EX', ARGV[3])
    redis.call('DEL', KEYS[1]) return 1 end return 0"""


def cached(slug, kind, identity, loader):
    """Only JSON-compatible, validated public data reaches this function's value store."""
    redis = client()
    if redis is None:
        return loader()
    prefix = _repo_prefix(slug)
    key = _key(prefix, kind, identity)
    owner = key + ":owner"
    token = secrets.token_hex(16)
    deadline = time.monotonic() + 65
    waited = False
    while True:
        hidden, value = redis.mget(prefix + "hidden", key)
        if hidden:
            raise HiddenRepository("仓库已删除或当前不可公开访问。")
        if value is not None:
            metric(kind + "_hit")
            return json.loads(value)
        if redis.set(owner, token, nx=True, ex=60):
            stop = threading.Event()
            def renew():
                while not stop.wait(15):
                    try:
                        if not redis.eval(_EXTEND, 1, owner, token):
                            return
                    except Exception:
                        # Publication checks the owner again if the connection recovers.
                        return
            try:
                # Another worker may have published between MGET and SET NX.
                hidden, value = redis.mget(prefix + "hidden", key)
                if hidden:
                    raise HiddenRepository("仓库已删除或当前不可公开访问。")
                if value is not None:
                    metric(kind + "_hit")
                    return json.loads(value)
                metric(kind + "_miss")
                threading.Thread(target=renew, name="github-cache-lease", daemon=True).start()
                value = loader()
                saved = redis.eval(_SAVE, 3, owner, key, prefix + "hidden", token,
                                   json.dumps(value, ensure_ascii=False, separators=(",", ":")), _ttl(kind))
                if not saved:
                    check_public(slug)
                    raise CacheUnavailable("取证缓存租约已过期，请稍后重试。")
                return value
            finally:
                stop.set()
                redis.eval(_RELEASE, 1, owner, token)
        if not waited:
            metric(kind + "_wait")
            waited = True
        if time.monotonic() >= deadline:
            raise CacheUnavailable("同一份 GitHub 资料仍在读取，请稍后重试。")
        time.sleep(0.1)


def cooldown():
    redis = client()
    until = redis.get(_prefix() + "retry_at") if redis is not None else _local_reset
    return max(0, int(until or 0) - int(time.time()))


def throttle(status, headers):
    """Record GitHub's primary/secondary rate limits across processes."""
    if status != 429 and not (status == 403 and
            (headers.get("X-RateLimit-Remaining") == "0" or headers.get("Retry-After"))):
        return
    now = int(time.time())
    delays = []
    retry = headers.get("Retry-After", "")
    if retry.isdigit():
        delays.append(now + int(retry))
    elif retry:
        with suppress(ValueError, TypeError, OverflowError):
            delays.append(int(parsedate_to_datetime(retry).astimezone(timezone.utc).timestamp()))
    reset = headers.get("X-RateLimit-Reset", "")
    if reset.isdigit():
        delays.append(int(reset))
    until = max(now + 1, max(delays, default=now + 60))
    redis = client()
    if redis is None:
        global _local_reset
        with _lock:
            _local_reset = max(_local_reset, until)
    else:
        redis.eval("""if tonumber(redis.call('GET',KEYS[1]) or '0') < tonumber(ARGV[1]) then
            redis.call('SET',KEYS[1],ARGV[1],'EX',ARGV[2]) end return 1""",
                   1, _prefix() + "retry_at", until, until - now)
    metric("rate_limited")
