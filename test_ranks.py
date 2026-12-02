import importlib.util
import tempfile
import unittest
from test_environment import LocalTestCase
from datetime import datetime, timezone
from unittest.mock import Mock, patch
from urllib.error import URLError

ranks = __import__("ranks") if importlib.util.find_spec("ranks") else None
HOUR = 3600
NOW = 1900000800


def project(slug, stars, created=0, trend=None):
    return dict(slug=slug, stars=stars, created=created, trendingRank=trend,
                trendingWeek=350 if trend else None, language="Python", description="demo")


class RankingTests(LocalTestCase):
    def setUp(self):
        self.assertIsNotNone(ranks, "The live ranking collector is missing")
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        ranks.init(directory.name)

    def test_week_is_signed_difference_at_168_hours_or_zero_before_creation(self):
        ranks._publish([project("A/Old", 200), project("B/Gap", 60)], NOW - 169 * HOUR)
        ranks._publish([project("A/Old", 100)], NOW - 168 * HOUR)
        ranks._publish([project("A/Old", 95), project("B/Gap", 70, trend=1),
                        project("C/New", 80, NOW - HOUR)], NOW)
        view = ranks.ranking()
        self.assertEqual([(r["slug"], r["week"]) for r in view["growthItems"]],
                         [("C/New", 80), ("A/Old", -5)])
        self.assertEqual(view["items"][0]["slug"], "B/Gap")
        self.assertIsNone(view["items"][0]["week"])

    def test_hot_acceleration_precedes_trending_when_two_day_baselines_exist(self):
        ranks._publish([project("D/Boost", 200)], NOW - 48 * HOUR)
        ranks._publish([project("D/Boost", 210)], NOW - 24 * HOUR)
        ranks._publish([project("A/Trend", 3200, trend=1), project("D/Boost", 315)], NOW)
        hot = ranks.ranking()["items"]
        self.assertEqual([(r["slug"], r["acceleration"]) for r in hot],
                         [("D/Boost", 95), ("A/Trend", None)])

    def test_restart_at_different_minute_cannot_supply_exact_week_baseline(self):
        ranks._publish([project("A/Old", 125)], NOW - 168 * HOUR + 300)
        ranks._publish([project("A/Old", 140)], NOW)
        self.assertEqual(ranks.ranking()["growthItems"], [])

    def test_reused_slug_cannot_inherit_deleted_repository_stars(self):
        ranks._publish([project("Loose/Name", 9000)], NOW - 168 * HOUR)
        ranks._publish([project("Loose/Name", 40, NOW - 10 * HOUR)], NOW)
        self.assertEqual(ranks.ranking()["growthItems"][0]["week"], 40)

    def test_failed_refresh_keeps_last_success_and_bootstrap_is_labeled(self):
        first = ranks.ranking()
        self.assertEqual(first["status"], "bootstrap")
        self.assertTrue(first["captured"] and first["items"])
        self.assertIn("随附", first["note"])
        self.assertEqual(first["growthItems"], [])
        ranks._publish([project("A/One", 123)], NOW)
        with patch.object(ranks, "_read", side_effect=URLError("offline")):
            ranks.refresh()
        view = ranks.ranking()
        self.assertEqual(view["status"], "cached")
        self.assertIn("缓存", view["note"])
        self.assertEqual(view["items"][0]["stars"], 123)
        self.assertEqual(view["captured"], datetime.fromtimestamp(NOW, timezone.utc).isoformat())

    def test_real_trending_fields_tolerate_svg_commas_and_entities(self):
        markup = """<article class="Box-row"><h2><a href="/An/Example">An / Example</a></h2>
          <p>Research &amp; tools.</p><span itemprop="programmingLanguage">C++</span>
          <a href="/An/Example/stargazers"><svg><path></path></svg>1,234</a>
          <span><svg></svg>31 stars this week</span></article>"""
        rows = ranks._trending(markup)
        self.assertEqual(len(rows), 1)
        self.assertEqual([rows[0][k] for k in ("slug", "stars", "trendingWeek", "language", "description")],
                         ["An/Example", 1234, 31, "C++", "Research & tools."])

    def test_revisions_keep_valid_sha_across_transient_failure(self):
        sha = "ab" * 20
        with patch.object(ranks, "_read", return_value='[{"sha":"' + sha + '"}]'):
            ranks._check_revisions(["Owner/Example"], NOW)
        self.assertEqual(ranks.revisions(), {"owner/example": sha})
        with patch.object(ranks, "_read", side_effect=URLError("offline")):
            ranks._check_revisions(["OWNER/EXAMPLE"], NOW + HOUR)
        self.assertEqual(ranks.revisions(), {"owner/example": sha})

    def test_direct_and_scheduled_revision_observations_never_move_backwards(self):
        newer = "a" * 40
        older = "b" * 40
        ranks.note_revision("Owner/Repo", newer, NOW)
        ranks.note_revision("OWNER/Repo", older, NOW - 1)
        self.assertEqual(ranks.revisions(), {"owner/repo": newer})
        def earlier_request_finishes_late(url):
            ranks.note_revision("owner/repo", newer, NOW + HOUR + 1)
            return '[{"sha":"' + older + '"}]'
        with patch.object(ranks, "_read", side_effect=earlier_request_finishes_late):
            ranks._check_revisions(["owner/repo"], NOW + HOUR)
        self.assertEqual(ranks.revisions(), {"owner/repo": newer})

    def test_hourly_restart_and_web_observation_do_not_duplicate_or_suppress_notification(self):
        sha = "f" * 40
        ranks.note_revision("owner/repo", sha, NOW - 1)
        notify = Mock()
        def publish(now):
            ranks._publish([project("owner/repo", 30)], now)
        with patch.object(ranks.time, "time", return_value=NOW), patch.object(ranks, "refresh", side_effect=publish) as refresh, patch.object(
                ranks, "_read", return_value='[{"sha":"' + sha + '"}]'):
            with ranks._round_lock() as acquired:
                self.assertTrue(acquired)
                self.assertFalse(ranks.run_hour(lambda: ["owner/repo"], notify))
            self.assertTrue(ranks.run_hour(lambda: ["owner/repo"], notify))
            self.assertFalse(ranks.run_hour(lambda: ["owner/repo"], notify))
        refresh.assert_called_once()
        notify.assert_called_once_with("owner/repo", sha, NOW)

    def test_failed_notification_is_retried_without_republishing_rankings(self):
        sha = "f" * 40
        notify = Mock(side_effect=[RuntimeError("simulated transaction failure"), None])
        def publish(now):
            ranks._publish([project("owner/repo", 30)], now)
        with patch.object(ranks.time, "time", return_value=NOW), patch.object(ranks, "refresh", side_effect=publish) as refresh, patch.object(
                ranks, "_read", return_value='[{"sha":"' + sha + '"}]'):
            with self.assertRaises(RuntimeError):
                ranks.run_hour(lambda: ["owner/repo"], notify)
            self.assertTrue(ranks.run_hour(lambda: ["owner/repo"], notify))
        refresh.assert_called_once()
        self.assertEqual(notify.call_count, 2)

    def test_scheduler_metrics_report_starvation_and_filtered_revisions(self):
        slugs = ["one/repo", "two/repo"]
        with patch.object(ranks, "REVISION_LIMIT", 1), patch.object(ranks, "_read", return_value='[{"sha":"' + "d"*40 + '"}]'):
            ranks._check_revisions(slugs, NOW)
        with patch("accounts.tracked_slugs", return_value=slugs), patch.object(ranks.time, "time", return_value=NOW + 20):
            metrics = ranks.scheduler_metrics()
        self.assertEqual((metrics["pendingRepositories"], metrics["oldestWaitSeconds"]), (1, 20))
        self.assertEqual(ranks.revisions(["ONE/Repo"]), {"one/repo": "d"*40})
        self.assertEqual(ranks.revisions([]), {})
