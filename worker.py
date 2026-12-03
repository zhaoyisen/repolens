"""Run summary jobs independently of the web server."""

import argparse
import logging
import os
import signal
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import accounts
import analysis_service
import jobs
import ranks
from local_config import load_local_env


log = logging.getLogger("repolens.worker")
HEARTBEAT_SECONDS = 15


def heartbeat_path():
    return Path(os.getenv("REPOLENS_WORKER_HEARTBEAT", str(Path(tempfile.gettempdir()) / "repolens-worker-heartbeat")))


def _keep_lease(job, stop, beat):
    while not stop.wait(HEARTBEAT_SECONDS):
        try:
            jobs.renew(job)
            if beat:
                beat()
        except jobs.LeaseLost:
            return
        except Exception as exc:
            log.warning("Lease renewal failed for job %s (%s)", job["id"], type(exc).__name__)


def run_once(beat=None):
    job = jobs.claim()
    if beat:
        beat()
    if not job:
        return False
    stop = threading.Event()
    keeper = threading.Thread(target=_keep_lease, args=(job, stop, beat), daemon=True)
    keeper.start()
    try:
        try:
            model = accounts.decrypt_snapshot(job["snapshot"])
            previous = accounts.latest_run(job["uid"], job["slug"])
            observed = time.time()
            report = analysis_service.generate(job["slug"], model, previous,
                                                before_model=lambda: jobs.renew(job, before_dispatch=True))
        except analysis_service.AnalysisError as exc:
            jobs.finish(job, error=str(exc))
            return True
        except jobs.LeaseLost:
            raise
        except Exception as exc:
            log.error("Summary generation failed for job %s (%s)", job["id"], type(exc).__name__)
            jobs.finish(job, error="生成总结失败，请稍后检查任务或重新提交。")
            return True
        jobs.finish(job, report=report)
        try:
            ranks.note_revision(job["slug"], report["version"], report.get("observedAt") or observed)
        except Exception as exc:
            # The durable report is committed. The independent scheduler also checks this repo.
            log.warning("Revision observation failed for job %s (%s)", job["id"], type(exc).__name__)
    except jobs.LeaseLost:
        log.warning("Stopped after losing lease for job %s", job["id"])
    finally:
        stop.set()
        keeper.join()
    return True


def _loop(stop, beat):
    while not stop.is_set():
        try:
            if run_once(beat):
                continue
        except Exception as exc:
            log.error("Worker iteration failed (%s)", type(exc).__name__)
        stop.wait(2)


def main():
    load_local_env()
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--data", type=Path, default=Path(os.getenv("REPOLENS_DATA", str(Path.home() / ".repolens"))))
    parser.add_argument("--once", action="store_true", help="Claim and process up to one job")
    parser.add_argument("--healthcheck", action="store_true", help="Check the local process heartbeat")
    args = parser.parse_args()
    path = heartbeat_path()
    if args.healthcheck:
        return 0 if path.is_file() and time.time() - path.stat().st_mtime < 60 else 1
    logging.basicConfig(level=logging.INFO)
    accounts.init(args.data)
    jobs.init()
    ranks.init(args.data)
    if args.once:
        run_once(path.touch)
        return 0
    slots, _ = jobs.concurrency()
    stop = threading.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: stop.set())
    with ThreadPoolExecutor(max_workers=slots) as pool:
        workers = [pool.submit(_loop, stop, path.touch) for _ in range(slots)]
        for worker in workers:
            worker.result()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
