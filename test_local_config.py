import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


# Exercise the server CLI and full initialization without opening a socket or polling GitHub.
SERVER_PROBE = """
import runpy
from unittest.mock import patch

def capture_bind(server, address, handler):
    print(*address)
    server.server_port = address[1]

with patch('socketserver.TCPServer.__init__', capture_bind), \
     patch('http.server.ThreadingHTTPServer.serve_forever'), patch('ranks.start'):
    runpy.run_module('server', run_name='__main__')
"""


class LocalConfigTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.workdir = Path(tmp.name)
        self.project = self.workdir / "project"
        self.project.mkdir()
        for source in Path(__file__).resolve().parent.glob("*.py"):
            if not source.name.startswith("test_"):
                shutil.copy2(source, self.project)
        self.data = self.project / "shared data"
        (self.project / ".env").write_text(
            "REPOLENS_DATA='shared data'\n"
            "REPOLENS_HOST=localhost\nREPOLENS_PORT=19001\n", encoding="utf-8-sig"
        )
        (self.workdir / ".env").write_text("REPOLENS_PORT=19002\n", encoding="utf-8")
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("REPOLENS_")}
        self.env.update(PYTHONPATH=str(self.project), HOME=tmp.name, USERPROFILE=tmp.name,
                        REPOLENS_WORKER_HEARTBEAT=str(self.workdir / "heartbeat"))

    def launch(self, *args):
        result = subprocess.run([sys.executable, *args], cwd=self.workdir, env=self.env,
                                capture_output=True, text=True, timeout=20)
        self.assertEqual(result.returncode, 0, result.stderr)
        return result.stdout.strip()

    def test_server_and_worker_use_project_dotenv_from_another_directory(self):
        self.launch(str(self.project / "worker.py"), "--once")
        self.assertTrue((self.data / "accounts.sqlite3").is_file())
        self.assertTrue((self.workdir / "heartbeat").is_file())
        self.assertEqual(self.launch("-c", SERVER_PROBE), "localhost 19001")
        self.assertFalse((self.workdir / ".repolens").exists())

    def test_environment_and_command_line_take_precedence(self):
        self.env["REPOLENS_PORT"] = "19003"
        self.assertEqual(self.launch("-c", SERVER_PROBE), "localhost 19003")
        self.assertEqual(self.launch("-c", SERVER_PROBE, "--port", "19004"), "localhost 19004")

    def test_imports_leave_process_environment_untouched(self):
        self.launch("-c", "import os, server, worker; assert 'REPOLENS_PORT' not in os.environ")
