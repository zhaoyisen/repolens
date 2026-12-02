import json
import os
import tempfile
import time
import unittest
from test_environment import LocalTestCase
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import patch

import accounts
import analysis_service
import jobs
import worker


class JobTests(LocalTestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.directory = Path(self.temp.name)
        accounts.init(self.directory)
        jobs.init()
        self.uid, self.model = self._user("alice")

    def _user(self, name):
        uid = accounts.user_id(accounts.register(name, name + "@example.org", "test-password"))
        mid = accounts.save_model(uid, dict(name="Original", model="model-v1", provider="OpenAI",
                                            endpoint="https://example.org/v1", key=name + "-private-key"))
        return uid, mid

    def test_concurrent_submit_and_private_snapshot_survives_model_deletion(self):
        with ThreadPoolExecutor(6) as pool:
            result = list(pool.map(lambda _: jobs.enqueue(self.uid, "OWNER/Repo", self.model), range(6)))
        job = result[0]
        self.assertEqual({r["id"] for r in result}, {job["id"]})
        self.assertEqual(job["status"], "queued")
        self.assertNotIn("snapshot", job)
        accounts.delete_model(self.uid, self.model)
        accounts.init(self.directory)
        jobs.init()
        self.assertNotIn(b"alice-private-key", (self.directory / "accounts.sqlite3").read_bytes())
        def generate(slug, model, previous, before_model):
            self.assertEqual((slug, model["key"], model["model"], previous),
                             ("owner/repo", "alice-private-key", "model-v1", None))
            before_model()
            return dict(slug=slug, version="a" * 40, body="source [1]", sources=[])

        with patch.object(analysis_service, "generate", side_effect=generate), patch.object(worker.ranks, "note_revision"):
            self.assertTrue(worker.run_once())
            self.assertFalse(worker.run_once())
        stored = jobs.get_job(self.uid, job["id"])
        report = accounts.run(self.uid, stored["runId"])
        self.assertEqual((stored["status"], report["modelName"], report["version"]), ("succeeded", "Original", "a" * 40))
        notice, = jobs.notifications(self.uid)
        self.assertEqual((notice["kind"], notice["jobId"], notice["runId"]), ("summary_ready", job["id"], report["id"]))
        bob, _ = self._user("bob")
        self.assertIsNone(jobs.get_job(bob, job["id"]))
        self.assertEqual(jobs.notifications(bob), [])
        self.assertEqual(jobs.mark_read(bob, notice["id"]), 0)
        self.assertEqual(jobs.unread_count(self.uid), 1)
        self.assertEqual(jobs.mark_read(self.uid, notice["id"]), 1)
        self.assertEqual(jobs.mark_read(self.uid), 0)
        self.assertNotIn("key", json.dumps(jobs.job_page(self.uid, 1)))
        with accounts.transaction() as db:
            self.assertIsNone(db.execute("SELECT snapshot FROM analysis_jobs").fetchone()["snapshot"])

    def test_two_global_one_per_user_claimed_across_workers_and_configurable(self):
        bob, other = self._user("bob")
        jobs.enqueue(self.uid, "owner/a", self.model)
        jobs.enqueue(self.uid, "owner/b", self.model)
        jobs.enqueue(bob, "owner/c", other)
        with patch.dict(os.environ, REPOLENS_WORKER_CONCURRENCY="2", REPOLENS_USER_CONCURRENCY="1"):
            with ThreadPoolExecutor(4) as pool:
                claimed = [j for j in pool.map(lambda _: jobs.claim(), range(4)) if j]
            self.assertCountEqual([j["uid"] for j in claimed], [self.uid, bob])
            self.assertIsNone(jobs.claim())
        with patch.dict(os.environ, REPOLENS_WORKER_CONCURRENCY="3", REPOLENS_USER_CONCURRENCY="2"):
            self.assertEqual(jobs.claim()["uid"], self.uid)
        self.assertEqual(jobs.metrics()["running"], 3)

    def test_expired_leases_requeue_only_before_dispatch_and_fence_old_worker(self):
        job = jobs.enqueue(self.uid, "owner/a", self.model)
        old = jobs.claim()
        def expire():
            with accounts.transaction(write=True) as db:
                db.execute("UPDATE analysis_jobs SET leaseUntil=0 WHERE id=?", (job["id"],))
        expire()
        fresh = jobs.claim()
        self.assertEqual(fresh["id"], old["id"])
        self.assertNotEqual(fresh["token"], old["token"])
        with self.assertRaises(jobs.LeaseLost):
            jobs.renew(old, before_dispatch=True)
        jobs.renew(fresh, before_dispatch=True)
        with self.assertRaises(jobs.LeaseLost):
            jobs.renew(fresh, before_dispatch=True)
        expire()
        self.assertIsNone(jobs.claim())
        self.assertIsNone(jobs.claim())
        with self.assertRaises(jobs.LeaseLost):
            jobs.finish(fresh, error="late failure")
        terminal = jobs.get_job(self.uid, job["id"])
        self.assertEqual(terminal["status"], "failed")
        self.assertIn("计费", terminal["error"])
        self.assertEqual([n["kind"] for n in jobs.notifications(self.uid)], ["summary_failed"])
        self.assertNotEqual(jobs.enqueue(self.uid, "OWNER/A", self.model)["id"], job["id"])
        self.assertEqual(jobs.metrics()["failedLast24h"], 1)

    def test_atomic_report_job_notification_and_revision(self):
        job = jobs.enqueue(self.uid, "owner/a", self.model)
        claimed = jobs.claim()
        jobs.renew(claimed, before_dispatch=True)
        report = dict(slug="owner/a", version="a"*40, body="Good [1]", sources=[])
        with patch.object(jobs, "_notify", side_effect=RuntimeError("simulated notification write failure")):
            with self.assertRaises(RuntimeError):
                jobs.finish(claimed, report=report)
        self.assertEqual(jobs.get_job(self.uid, job["id"])["status"], "running")
        self.assertIsNone(accounts.latest_run(self.uid, "owner/a"))
        jobs.finish(claimed, report=report)
        with self.assertRaises(jobs.LeaseLost):
            jobs.finish(claimed, report=report)
        observed = time.time() + 1
        with patch.object(jobs, "_notify", side_effect=RuntimeError("simulated fanout interruption")):
            with self.assertRaises(RuntimeError):
                jobs.observe_revision("owner/a", "b"*40, observed)
        jobs.observe_revision("owner/a", "b"*40, observed)
        self.assertEqual(jobs.unread_count(self.uid), 2)

    def test_first_observation_multiple_users_force_push_dedup_and_stale_reads(self):
        a, b, c = "a"*40, "b"*40, "c"*40
        bob, _ = self._user("bob")
        jane, _ = self._user("jane")
        accounts.favorite(self.uid, "Owner/R", a, True)
        accounts.favorite(bob, "owner/r", b, True)
        accounts.add_run(jane, dict(slug="Owner/R", modelId="legacy", modelName="M", modelCode="m",
                                    version=c, body="old", sources=[]))
        observed = time.time() + 1
        jobs.observe_revision("owner/r", b, observed)
        jobs.observe_revision("owner/r", a, observed - 1)
        jobs.observe_revision("owner/r", b, observed + 1)
        self.assertEqual([n["fromVersion"] for n in jobs.notifications(self.uid)], [a])
        self.assertEqual(jobs.notifications(bob), [])
        self.assertEqual([n["fromVersion"] for n in jobs.notifications(jane)], [c])
        jobs.observe_revision("owner/r", a, observed + 2)
        jobs.observe_revision("owner/r", b, observed + 3)
        jobs.observe_revision("owner/r", b, observed + 4)
        user_notices = jobs.notifications(self.uid)
        self.assertCountEqual([(n["fromVersion"], n["version"]) for n in user_notices], [(a,b), (b,a), (a,b)])
        first = jobs.notification_page(self.uid, 1, 2)
        second = jobs.notification_page(self.uid, 2, 2)
        self.assertEqual((first["total"], second["total"]), (3,3))
        self.assertEqual(first["items"] + second["items"], user_notices)
        self.assertEqual(jobs.mark_read(self.uid), 3)
        self.assertEqual(jobs.unread_count(self.uid), 0)
        self.assertEqual(jobs.unread_count(bob), 2)

    def test_reader_who_subscribed_at_new_commit_skips_existing_change(self):
        a, b = "a" * 40, "b" * 40
        observed = time.time() - 5
        jobs.observe_revision("owner/a", a, observed)
        accounts.favorite(self.uid, "owner/a", b, True)
        jobs.observe_revision("owner/a", b, observed + 6)
        self.assertEqual(jobs.notifications(self.uid), [])


if __name__ == "__main__":
    unittest.main()
