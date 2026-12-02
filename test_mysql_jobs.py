"""Run with REPOLENS_TEST_MYSQL_URL pointing at a dedicated repolens_test_* MySQL 8 schema."""

import os
import secrets
import time
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from urllib.parse import unquote, urlsplit
from unittest.mock import patch

from cryptography.fernet import Fernet

import accounts
import database
import jobs


@unittest.skipUnless(os.environ.get("REPOLENS_TEST_MYSQL_URL"), "Set REPOLENS_TEST_MYSQL_URL to a disposable MySQL 8 database")
class MySQLJobIntegration(unittest.TestCase):
    def test_submit_claim_finish_fanout_and_post_dispatch_recovery(self):
        url = os.environ["REPOLENS_TEST_MYSQL_URL"]
        schema = unquote(urlsplit(url).path.lstrip("/"))
        self.assertRegex(schema, r"^repolens_test_[a-zA-Z0-9_]+\Z", "Use a dedicated repolens_test_* schema")
        suffix = secrets.token_hex(5)
        settings = dict(REPOLENS_MYSQL_URL=url, REPOLENS_FERNET_KEY=Fernet.generate_key().decode("ascii"),
                        REPOLENS_WORKER_CONCURRENCY="2", REPOLENS_USER_CONCURRENCY="1")
        with patch.dict(os.environ, settings):
            database.migrate()
            accounts.init(Path("."))
            jobs.init()
            before = jobs.metrics()
            self.assertEqual(before["queued"] + before["running"], 0, "Test requires exclusive use of an idle queue")
            users = []
            for label in ("alice", "bob"):
                name = label + suffix
                uid = accounts.user_id(accounts.register(name, name + "@example.org", "test-password"))
                model_id = accounts.save_model(uid, dict(name="Stored model", model="stored-v1", provider="OpenAI",
                        endpoint="https://example.org/v1", key="test-only-key"))
                users.append((uid, model_id))
            (uid, model), (bob, b_model) = users
            slug = "owner/test-" + suffix
            observed = time.time() + 1
            a, b = "a"*40, "b"*40
            accounts.favorite(bob, slug, a, True)
            with ThreadPoolExecutor(4) as pool:
                submitted = list(pool.map(lambda _: jobs.enqueue(uid, slug, model), range(4)))
            self.assertEqual(len({job["id"] for job in submitted}), 1)
            jobs.enqueue(bob, slug, b_model)
            with ThreadPoolExecutor(4) as pool:
                claims = [j for j in pool.map(lambda _: jobs.claim(), range(4)) if j]
            self.assertEqual({j["uid"] for j in claims}, {uid, bob})
            owned = {j["uid"]: j for j in claims}
            alice_job = owned[uid]
            jobs.renew(alice_job, before_dispatch=True)
            report = dict(slug=slug, version=b, body="MySQL report [1]", sources=[])
            with patch.object(jobs, "_notify", side_effect=RuntimeError("injected rollback")):
                with self.assertRaises(RuntimeError):
                    jobs.finish(alice_job, report=report)
            self.assertIsNone(accounts.latest_run(uid, slug))
            jobs.finish(alice_job, report=report)
            jobs.observe_revision(slug, b, observed)
            jobs.observe_revision(slug, b, observed)
            self.assertEqual(jobs.get_job(uid, alice_job["id"])["status"], "succeeded")
            self.assertEqual([n["kind"] for n in jobs.notifications(uid)], ["summary_ready"])
            jobs.renew(owned[bob], before_dispatch=True)
            with accounts.transaction(write=True) as db:
                db.execute("UPDATE analysis_jobs SET leaseUntil=0 WHERE uid=? AND id=?", (bob, owned[bob]["id"]))
            self.assertIsNone(jobs.claim())
            notices = jobs.notification_page(bob, 1, 20)
            self.assertEqual(notices["total"], 2)
            self.assertCountEqual([n["kind"] for n in notices["items"]], ["repo_updated", "summary_failed"])
            self.assertEqual(jobs.mark_read(bob), 2)
            self.assertEqual(jobs.unread_count(bob), 0)
            self.assertEqual(jobs.unread_count(uid), 1)
            self.assertEqual(jobs.job_page(uid, 1, 20)["total"], 1)
