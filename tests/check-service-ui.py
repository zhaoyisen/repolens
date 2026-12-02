"""Run the private-account browser journey against isolated SQLite data and upstream fixtures."""
import os
import subprocess
import sys
import tempfile
import threading
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import server
import worker
from test_environment import LOCAL_SETTINGS
from test_analysis_service import AnalysisTests


def main():
    fixture = AnalysisTests()
    fixture.setUp()
    fixture.summary = "项目用途\nAtlas 绘制地图。 [1]\n\n功能与示例\n绘制等高线。 [2]"
    with tempfile.TemporaryDirectory() as directory:
        app = server.create_server("127.0.0.1", 0, Path(directory), scheduler=False)
        with patch("analysis_service.requests.request", fixture.handle):
            threading.Thread(target=app.serve_forever, daemon=True).start()
            stop = threading.Event()
            def consume():
                while not stop.wait(.2):
                    worker.run_once()
            consumer = threading.Thread(target=consume, daemon=True)
            consumer.start()
            try:
                subprocess.run(["node", str(ROOT / "tests/check-service-ui.cjs"), app.origin],
                               check=True, timeout=100)
            finally:
                stop.set()
                consumer.join(timeout=10)
                app.shutdown()
                app.server_close()
        assert any(url.endswith("/chat/completions") for url, _ in fixture.requests)


if __name__ == "__main__":
    with patch.dict(os.environ, LOCAL_SETTINGS):
        os.environ.pop("REPOLENS_PUBLIC_ORIGIN")
        main()
