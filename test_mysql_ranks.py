"""Optional hourly collector contract against a dedicated repolens_test_* schema."""
import os
import time
import unittest
from unittest.mock import Mock, patch
import uuid

import database
import ranks
from test_ranks import project


@unittest.skipUnless(os.getenv("REPOLENS_TEST_MYSQL_URL"), "requires disposable MySQL 8 schema")
class MySQLRankTests(unittest.TestCase):
    def test_hourly_snapshots_and_idempotent_observations_on_mysql(self):
        url = os.environ["REPOLENS_TEST_MYSQL_URL"]
        self.assertRegex(database._mysql_options(url)["database"], r"^repolens_test_[A-Za-z0-9_]+\Z")
        slug = "rank/test-" + uuid.uuid4().hex
        with patch.dict(os.environ, REPOLENS_MYSQL_URL=url, REPOLENS_REDIS_URL="", REPOLENS_GITHUB_TOKEN=""):
            database.migrate()
            ranks.init(".")
            # Each test run advances a disposable schema's clock by a complete week.
            with ranks._session() as db:
                previous = db.execute("SELECT MAX(attempt) AS attempt FROM rank_state").fetchone()["attempt"] or 0
                completed = db.execute("SELECT MAX(completed_hour) AS hour FROM scheduler_state").fetchone()["hour"] or 0
            now = max(int(time.time()), max(previous, completed * ranks.HOUR) + 169 * ranks.HOUR)
            ranks._publish([project(slug, 5)], now - 168 * ranks.HOUR)
            sha = "d" * 40
            notify = Mock()
            def publish(ts):
                ranks._publish([project(slug, 55)], ts)
            with patch.object(ranks.time, "time", return_value=now), patch.object(ranks, "refresh", side_effect=publish), patch.object(
                    ranks, "_read", return_value='[{"sha":"' + sha + '"}]'):
                with ranks._round_lock() as acquired:
                    self.assertTrue(acquired)
                    self.assertFalse(ranks.run_hour(lambda: [slug], notify))
                ranks.note_revision(slug, sha, now - 1)
                self.assertTrue(ranks.run_hour(lambda: [slug], notify))
                self.assertFalse(ranks.run_hour(lambda: [slug], notify))
                self.assertEqual(ranks.ranking()["growthItems"][0]["week"], 50)
                self.assertEqual(ranks.revisions([slug]), {slug: sha})
                notify.assert_called_once_with(slug, sha, now)
