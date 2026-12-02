import json
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import accounts


class AccountTests(unittest.TestCase):
    def setUp(self):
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
        self.assertEqual(accounts.state(self.uid)["runs"], [run])
        self.assertEqual(run["sources"], src)
        accounts.favorite(self.uid, "OWNER/REPO", "", False)
        self.assertEqual(accounts.tracked_slugs(), ["owner/repo"])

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
