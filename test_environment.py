"""Unit tests always use their temporary SQLite databases and local request fixtures."""
import os
import unittest
from unittest.mock import patch

LOCAL_SETTINGS = dict(REPOLENS_ENV="test", REPOLENS_MYSQL_URL="", REPOLENS_REDIS_URL="",
                      REPOLENS_FERNET_KEY="", REPOLENS_GITHUB_TOKEN="", REPOLENS_GITHUB_PROXY="", REPOLENS_ENABLE_WECHAT="0",
                      REPOLENS_PUBLIC_ORIGIN="")


class LocalTestCase(unittest.TestCase):
    def run(self,result=None):
        settings = dict(LOCAL_SETTINGS)
        # A missing origin selects the test server's ephemeral port.
        with patch.dict(os.environ, settings):
            os.environ.pop("REPOLENS_PUBLIC_ORIGIN")
            return super().run(result)
