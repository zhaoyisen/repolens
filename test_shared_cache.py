"""Run Redis checks with REPOLENS_TEST_REDIS_URL pointing to an isolated Redis 7."""
from concurrent.futures import ThreadPoolExecutor
from collections import Counter
import os
import threading
import tempfile
import time
import unittest
from test_environment import LocalTestCase
from unittest.mock import patch
import uuid

import analysis_service
import ranks
import shared_cache
import test_analysis_service as fixtures


@unittest.skipUnless(os.getenv("REPOLENS_TEST_REDIS_URL"), "requires a disposable Redis 7 instance")
class RedisEvidenceTests(LocalTestCase):
    def setUp(self):
        self.prefix = "repolens-test-" + uuid.uuid4().hex
        config = {"REPOLENS_REDIS_URL": os.environ["REPOLENS_TEST_REDIS_URL"],
                  "REPOLENS_REDIS_NAMESPACE": self.prefix}
        env = patch.dict(os.environ, config)
        env.start()
        self.addCleanup(env.stop)
        self.redis = shared_cache.client()
        def clean():
            keys = list(self.redis.scan_iter(self.prefix + ":*"))
            if keys:
                self.redis.delete(*keys)
        self.addCleanup(clean)

    def test_two_users_one_upstream_fetch_per_evidence_item_and_two_model_calls(self):
        fixture = fixtures.AnalysisTests()
        fixture.setUp()
        barrier = threading.Barrier(2)
        def upstream(method, url, **kwargs):
            if method == "GET":
                time.sleep(0.02)
            return fixture.handle(method, url, **kwargs)
        def analyze(key):
            barrier.wait(4)
            return analysis_service.generate("acme/atlas", dict(fixture.model, key=key),
                                             {"slug": "acme/atlas", "version": fixtures.OLD})
        with patch("analysis_service.requests.request", upstream), ThreadPoolExecutor(max_workers=2) as pool:
            reports = list(pool.map(analyze, ("first-private-key", "second-private-key")))
        self.assertEqual([fixtures.SHA] * 2, [r["version"] for r in reports])
        counts = Counter(url for url, _ in fixture.requests)
        self.assertTrue(all(n == 1 for url, n in counts.items() if "github.com" in url or "githubusercontent.com" in url))
        model_headers = [args["headers"]["Authorization"] for url, args in fixture.requests if url.endswith("/chat/completions")]
        self.assertCountEqual(model_headers, ["Bearer first-private-key", "Bearer second-private-key"])
        self.assertGreaterEqual(shared_cache.metrics()["meta_wait"], 1)
        for key in self.redis.scan_iter(self.prefix + ":*"):
            if self.redis.type(key) == b"string":
                self.assertNotIn(b"private-key", self.redis.get(key))
        for kind in ("tree", "file", "compare"):
            keys = list(self.redis.scan_iter(self.prefix + ":github:v1:acme/atlas:" + kind + ":*"))
            self.assertTrue(keys)
            self.assertGreater(self.redis.ttl(keys[0]), 604790)
        self.assertGreater(self.redis.ttl(next(self.redis.scan_iter(self.prefix + ":github:v1:acme/atlas:meta:*"))), 290)

    def test_new_head_uses_new_files_and_hidden_repository_blocks_cached_evidence(self):
        cache = lambda version, text: shared_cache.cached("Owner/Repo", "file", version + "/README.md", lambda: text)
        self.assertEqual("old", cache("a" * 40, "old"))
        self.assertEqual("new", cache("b" * 40, "new"))
        shared_cache.cached("Owner/Repo", "meta", "", lambda: {"version": "a" * 40, "observedAt": 1})
        shared_cache.observe_public_head("Owner/Repo", "b" * 40, 2)
        self.assertEqual("b" * 40, shared_cache.cached("Owner/Repo", "meta", "", lambda: {"version": "b" * 40})["version"])
        shared_cache.hide("owner/repo")
        with self.assertRaises(shared_cache.HiddenRepository):
            cache("a" * 40, "old")
        with patch("analysis_service.requests.request") as get, self.assertRaises(analysis_service.AnalysisError):
            analysis_service.repo_info("Owner/Repo")
        get.assert_not_called()

    def test_failures_can_retry_and_quota_reset_suppresses_next_request(self):
        def down():
            raise OSError("upstream unavailable")
        with self.assertRaises(OSError):
            shared_cache.cached("a/b", "tree", "sha", down)
        self.assertEqual({}, shared_cache.cached("a/b", "tree", "sha", dict))
        reset = int(time.time()) + 140
        shared_cache.throttle(403, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset": str(reset)})
        self.assertGreater(shared_cache.cooldown(), 135)
        with patch("analysis_service.requests.request") as http, self.assertRaises(analysis_service.AnalysisError):
            analysis_service.repo_info("other/project")
        http.assert_not_called()

    def test_privileged_token_cannot_expose_warm_cache_after_visibility_changes(self):
        fixture = fixtures.AnalysisTests()
        fixture.setUp()
        with patch("analysis_service.requests.request", fixture.handle):
            self.assertTrue(analysis_service.public_skill_catalog("acme/atlas")["skills"])
        def private(method, url, **kwargs):
            self.assertEqual(("HEAD", "https://github.com/acme/atlas"), (method, url))
            self.assertNotIn("Authorization", kwargs["headers"])
            return fixtures.Response("", status=404)
        with patch.dict(os.environ, REPOLENS_GITHUB_TOKEN="privileged"), patch("analysis_service.requests.request", private):
            with self.assertRaises(analysis_service.AnalysisError):
                analysis_service.public_skill_catalog("acme/atlas")
            with self.assertRaises(shared_cache.HiddenRepository):
                shared_cache.check_public("acme/atlas")

    def test_ranking_prefers_redis_and_survives_cache_or_database_outage(self):
        with tempfile.TemporaryDirectory() as folder:
            ranks.init(folder)
            now = int(time.time())
            ranks._publish([dict(slug="A/B", stars=12)], now)
            with patch.object(ranks, "_session", side_effect=RuntimeError("database down")):
                self.assertEqual(ranks.ranking()["items"][0]["stars"], 12)
            with patch.object(shared_cache, "client", side_effect=ConnectionError("Redis down")):
                self.assertEqual(ranks.ranking()["items"][0]["stars"], 12)
            with patch.object(ranks, "_read", side_effect=OSError("GitHub down")):
                ranks.refresh(now + 1)
            with patch.object(ranks, "_session", side_effect=RuntimeError("database down")):
                result = ranks.ranking()
                self.assertEqual(result["status"], "cached")
                self.assertEqual(result["items"][0]["stars"], 12)
