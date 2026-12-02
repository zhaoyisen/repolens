import os
import re
import secrets
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from cryptography.fernet import Fernet

import accounts
import database


class ConfigurationTests(unittest.TestCase):
    def test_production_requires_mysql_and_a_shared_key(self):
        with patch.dict(os.environ, REPOLENS_ENV="production", REPOLENS_MYSQL_URL="", REPOLENS_FERNET_KEY=""):
            with self.assertRaisesRegex(RuntimeError, "REPOLENS_MYSQL_URL"):
                database.mysql_enabled()
            os.environ["REPOLENS_MYSQL_URL"] = "mysql://app:pw@localhost/repolens"
            self.assertTrue(database.mysql_enabled())
            with self.assertRaisesRegex(RuntimeError, "REPOLENS_FERNET_KEY"):
                accounts.init(Path("."))

    def test_credential_encoding_and_driver_options(self):
        settings = database._mysql_options("mysql://local:p%40ss%2Fword@127.0.0.1:3307/repolens")
        self.assertEqual(settings["password"], "p@ss/word")
        self.assertEqual(settings["port"], 3307)
        self.assertEqual(settings["database"], "repolens")
        with self.assertRaises(ValueError):
            database._mysql_options("mysql://local:pw@127.0.0.1/")


@unittest.skipUnless(os.getenv("REPOLENS_TEST_MYSQL_URL"), "requires a disposable MySQL 8 test database")
class MySQLAccountIntegration(unittest.TestCase):
    def setUp(self):
        url = os.environ["REPOLENS_TEST_MYSQL_URL"]
        if not re.fullmatch(r"repolens_test_[A-Za-z0-9_]+", database._mysql_options(url)["database"]):
            self.fail("REPOLENS_TEST_MYSQL_URL must point to a dedicated repolens_test_* database")
        env = patch.dict(os.environ, REPOLENS_ENV="production", REPOLENS_MYSQL_URL=url,
                         REPOLENS_FERNET_KEY=Fernet.generate_key().decode("ascii"))
        env.start()
        self.addCleanup(env.stop)
        with closing(database.mysql_connection()) as conn, conn.cursor() as cursor:
            cursor.execute("SELECT VERSION() AS version")
            self.assertRegex(cursor.fetchone()["version"], r"^8\.")
        database.migrate()
        database.migrate()
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        accounts.init(Path(self.tmp.name))

    def test_models_reports_sessions_and_ownership(self):
        name = "account-" + secrets.token_hex(8)
        password = "smoke-test-password"
        token = accounts.register(name, name + "@example.org", password)
        uid = accounts.user_id(token)
        self.assertEqual(accounts.user_id(accounts.login(name.upper(), password)), uid)
        other = accounts.user_id(accounts.register("b" + name, "b" + name + "@example.org", password))
        config = dict(name="Smoke", model="example", provider="example", endpoint="https://example.org/v1", key="local-key")
        mid = accounts.save_model(uid, config)
        other_mid = accounts.save_model(uid, dict(config, name="second", isDefault=True))
        accounts.set_default(uid, mid)
        self.assertEqual(accounts.model_secret(uid, mid)["key"], config["key"])
        with self.assertRaises(ValueError):
            accounts.model_secret(other, mid)
        accounts.favorite(uid, "owner/Repo", "v1", True)
        accounts.favorite(uid, "OWNER/REPO", "v2", True)
        report = dict(slug="owner/Repo", modelId=mid, modelName="Smoke", modelCode="example",
                      version="v1", body="private report", sources=[{"url":"README"}])
        first = accounts.add_run(uid, report)
        second = accounts.add_run(uid, dict(report, slug="owner/repo", version="v2"))
        with self.assertRaises(ValueError):
            with accounts.transaction(write=True) as db:
                accounts.insert_run(db, uid, report)
                raise ValueError("rollback")
        accounts.delete_model(uid, mid)
        state = accounts.state(uid)
        self.assertEqual((state["runCount"], state["defaultId"]), (2, other_mid))
        self.assertEqual([r["id"] for r in state["runs"]], [second["id"]])
        self.assertEqual([r["version"] for r in state["favorites"]], ["v1"])
        self.assertNotIn("body", state["runs"][0])
        self.assertEqual(accounts.latest_run(uid, "OWNER/REPO"), second)
        self.assertEqual(accounts.run(uid, first["id"]), first)
        self.assertIsNone(accounts.run(other, first["id"]))
        self.assertEqual(accounts.history(uid, 2, 1, "owner/REPO")["items"][0]["id"], first["id"])
        accounts.favorite(uid, "OWNER/REPO", "", False)
        self.assertEqual(accounts.state(uid)["favorites"], [])
        nonce = accounts.begin_wechat(uid)
        self.assertEqual(accounts.user_id(accounts.finish_wechat(nonce, name, uid)), uid)
        with self.assertRaises(ValueError):
            accounts.finish_wechat(nonce, name, uid)
        accounts.logout(token)
        self.assertIsNone(accounts.user_id(token))
        self.assertEqual(list(Path(self.tmp.name).iterdir()), [])

    def test_concurrent_registration_cannot_claim_same_alias_twice(self):
        name = secrets.token_hex(8)
        alias = name + "@example.org"
        candidates = [(alias, name + "-a@example.org"), (name, alias)]

        def register(candidate):
            try:
                return bool(accounts.register(*candidate, "smoke-test-password"))
            except ValueError:
                return False

        with ThreadPoolExecutor(max_workers=2) as pool:
            self.assertEqual(sorted(pool.map(register, candidates)), [False, True])
