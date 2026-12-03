"""Local service startup configuration shared by the web server and worker."""
import os
from pathlib import Path

from dotenv import dotenv_values


ROOT = Path(__file__).resolve().parent


def load_local_env():
    values = dotenv_values(ROOT / ".env", encoding="utf-8-sig", interpolate=False)
    for name, value in values.items():
        if not value or name in os.environ:
            continue
        if name == "REPOLENS_DATA":
            # The two services can start in different working directories.
            value = str(ROOT / value)
        os.environ[name] = value
