"""Run the hourly discovery and tracked-repository checks outside the web process."""
import argparse
import logging
import os
from pathlib import Path
import signal
import tempfile
import threading
import time

import accounts
import jobs
import ranks
import shared_cache


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path(os.getenv("REPOLENS_DATA", str(Path.home() / ".repolens"))))
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--healthcheck", action="store_true")
    args = parser.parse_args()
    heartbeat = Path(tempfile.gettempdir()) / "repolens-scheduler.heartbeat"
    if args.healthcheck:
        return 0 if heartbeat.is_file() and time.time() - heartbeat.stat().st_mtime < 75 else 1
    logging.basicConfig(level=logging.INFO)
    accounts.init(args.data)
    jobs.init()
    ranks.init(args.data)
    if args.once:
        ranks.run_hour(accounts.tracked_slugs, jobs.observe_revision)
        return 0
    stop = threading.Event()
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: stop.set())
    while not stop.is_set():
        try:
            heartbeat.touch()
            completed = ranks.run_hour(accounts.tracked_slugs, jobs.observe_revision, beat=heartbeat.touch)
            wait = shared_cache.cooldown() or ranks.HOUR - time.time() % ranks.HOUR
            if not completed:
                # A sibling may own the current round. Recheck in case its process dies.
                wait = min(wait, 30)
            until = time.monotonic() + wait
            while not stop.is_set() and time.monotonic() < until:
                heartbeat.touch()
                stop.wait(min(30, max(0, until - time.monotonic())))
        except Exception as exc:
            logging.error("Scheduler round failed (%s)", type(exc).__name__)
            stop.wait(20)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
