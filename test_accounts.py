import json
import os
import tempfile
import time
import unittest
from test_environment import LocalTestCase
from pathlib import Path
from unittest.mock import patch

import accounts


class AccountTests(LocalTestCase):
    def setUp(self):
        env = patch.dict(os.environ, REPOLENS_ENV="development", REPOLENS_MYSQL_URL="", REPOLENS_FERNET_KEY="")
        env.start()
        self.addCleanup(env.stop)
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.directory = Path(temp.name)
        accounts.init(self.directory)
        self.password = "test account password"
        self.token = accounts.register("Alice", "alice@example.org", self.password)
        self.uid = accounts.user_id(self.token)
        self.model = dict(name="Writing", provider="OpenAI", endpoint="https://example.org/v1",
                          model="model-v1", key="private-test-key")

    def test_sessions_expire_and_credential_secrets_are_absent_on_disk(self):
        token = accounts.login("ALICE@EXAMPLE.ORG", self.password)
        self.assertEqual(accounts.user_id(token), self.uid)
        with self.assertRaises(ValueError):
            accounts.login("alice", "invalid")
        with self.assertRaises(ValueError):
            accounts.register("ALICE", "other@example.org", self.password)
        accounts.logout(self.token)
        self.assertIsNone(accounts.user_id(self.token))
        with patch.object(time, "time", return_value=time.time() + 8 * 86400):
            self.assertIsNone(accounts.user_id(token))
        for file in self.directory.iterdir():
            raw = file.read_bytes()
            for secret in (self.password, token, self.token):
                self.assertNotIn(secret.encode(), raw)

    def test_saved_model_survives_restart_without_disclosing_key(self):
        with self.assertRaises(ValueError):
            accounts.save_model(self.uid, dict(self.model, key=""))
        mid = accounts.save_model(self.uid, self.model)
        accounts.init(self.directory)
        public = accounts.state(self.uid)
        self.assertEqual(public["defaultId"], mid)
        self.assertEqual(set(public["models"][0]), {"id","name","model","endpoint","provider"})
        self.assertNotIn(self.model["key"], json.dumps(public))
        for file in self.directory.iterdir():
            self.assertNotIn(self.model["key"].encode(), file.read_bytes())
        accounts.save_model(self.uid, dict(self.model, id=mid, key="", name="New name"))
        self.assertEqual(accounts.model_secret(self.uid, mid)["key"], self.model["key"])
        for change in ({"endpoint":"https://elsewhere.example"}, {"provider":"Claude"}):
            with self.assertRaises(ValueError):
                accounts.save_model(self.uid, dict(self.model, id=mid, key="", **change))
        self.assertEqual(accounts.model_secret(self.uid, mid)["endpoint"], self.model["endpoint"])

    def test_private_data_isolated_and_history_outlives_model(self):
        bob = accounts.user_id(accounts.register("Bob", "b@example.org", self.password))
        mid = accounts.save_model(self.uid, self.model)
        second = accounts.save_model(self.uid, dict(self.model, name="Two", isDefault=True))
        self.assertEqual(accounts.state(self.uid)["defaultId"], second)
        accounts.set_default(self.uid, mid)
        accounts.favorite(self.uid, "owner/Repo", "v1", True)
        accounts.favorite(self.uid, "owner/repo", "v2", True)
        self.assertEqual(len(accounts.tracked_slugs()), 1)
        src = [{"label":"README","url":"https://github.com/owner/Repo"}]
        report = dict(slug="owner/Repo", modelId=mid, modelName="Writing", modelCode="model-v1",
                      version="v1", body="Real report body", sources=src)
        run = accounts.add_run(self.uid, report)
        for action in (lambda: accounts.model_secret(bob, mid), lambda: accounts.set_default(bob, mid),
                       lambda: accounts.delete_model(bob, mid),
                       lambda: accounts.save_model(bob, dict(self.model, id=mid))):
            with self.assertRaises(ValueError):
                action()
        for key in ("favorites","runs","models"):
            self.assertEqual(accounts.state(bob)[key], [])
        accounts.delete_model(self.uid, mid)
        self.assertEqual(accounts.state(self.uid)["defaultId"], second)
        summary = {k:v for k, v in run.items() if k not in {"body", "sources"}}
        self.assertEqual(accounts.state(self.uid)["runs"], [summary])
        self.assertEqual(accounts.run(self.uid, run["id"]), run)
        self.assertIsNone(accounts.run(bob, run["id"]))
        self.assertEqual(run["sources"], src)
        accounts.favorite(self.uid, "OWNER/REPO", "", False)
        self.assertEqual(accounts.tracked_slugs(), ["owner/repo"])

    def test_history_pages_latest_summaries_and_transaction_rollback(self):
        report = dict(modelId="deleted-model", modelName="Writing", modelCode="v1",
                      body="private body", sources=[{"url":"README"}])
        with accounts.transaction(write=True) as db:
            old, other, new = [accounts.insert_run(db, self.uid, dict(report, slug=slug))
                               for slug in ["Owner/Repo", "Owner/Next", "owner/repo"]]
        with self.assertRaises(ZeroDivisionError):
            with accounts.transaction(write=True) as db:
                accounts.insert_run(db, self.uid, dict(report, slug="owner/rolled-back"))
                raise ZeroDivisionError
        with patch.object(accounts, "STATE_RUN_LIMIT", 1):
            state = accounts.state(self.uid)
        self.assertEqual([r["id"] for r in state["runs"]], [new["id"]])
        self.assertEqual(state["runCount"], 3)
        self.assertEqual(accounts.latest_run(self.uid, "OWNER/REPO"), new)
        self.assertIsNone(accounts.latest_run(self.uid, "OWNER/MISSING"))
        page = accounts.history(self.uid, 2, 1)
        self.assertEqual((page["total"], page["items"][0]["id"]), (3, other["id"]))
        selected = accounts.history(self.uid, 2, 1, "OWNER/REPO")
        self.assertEqual((selected["total"], selected["items"][0]["id"]), (2, old["id"]))
        self.assertNotIn("body", selected["items"][0])
        self.assertNotIn("sources", selected["items"][0])
        self.assertEqual(accounts.history(self.uid, 5, 1), {"total":3, "items":[]})
        for args in [(0, 1), (1, 101), (True, 1)]:
            with self.assertRaises(ValueError):
                accounts.history(self.uid, *args)

    def test_snapshot_is_encrypted_and_readable_after_restart(self):
        token = accounts.encrypt_snapshot(self.model)
        self.assertNotIn(self.model["key"].encode(), token)
        accounts.init(self.directory)
        self.assertEqual(accounts.decrypt_snapshot(token), self.model)

    def test_wechat_state_is_single_use_expiring_and_bound_to_actor(self):
        bind = accounts.begin_wechat(self.uid)
        with self.assertRaises(ValueError):
            accounts.finish_wechat(bind, "openid-1", None)
        bind = accounts.begin_wechat(self.uid)
        self.assertEqual(accounts.user_id(accounts.finish_wechat(bind, "openid-1", self.uid)), self.uid)
        self.assertEqual(accounts.wechat_recipient(self.uid), "openid-1")
        with self.assertRaises(ValueError):
            accounts.finish_wechat(bind, "openid-1", self.uid)
        token = accounts.finish_wechat(accounts.begin_wechat(), "openid-1")
        self.assertEqual(accounts.user_id(token), self.uid)
        wx_user = accounts.user_id(accounts.finish_wechat(accounts.begin_wechat(), "openid-2"))
        with self.assertRaises(ValueError):
            accounts.finish_wechat(accounts.begin_wechat(wx_user), "openid-1", wx_user)
        accounts.complete_profile(wx_user, "Charlie", "c@example.org", self.password)
        self.assertEqual(accounts.user_id(accounts.login("charlie", self.password)), wx_user)
        self.assertTrue(accounts.state(wx_user)["user"]["wechat"])
        oauth_state = accounts.begin_wechat()
        with patch.object(time, "time", return_value=time.time() + 3600):
            with self.assertRaises(ValueError):
                accounts.finish_wechat(oauth_state, "openid-3")


if __name__ == "__main__":
    unittest.main()
