"""Persistent, cooperative local render worker. One owner per data directory."""
from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import signal
import threading
import time

from .paths import data_root
from .runtime import Cancelled, JobContext, atomic_json, redact
from .store import Store


class WorkerLock:
    def __init__(self, path: Path):
        self.path = path
        self.handle = None

    def __enter__(self):
        self.handle = self.path.open("a+b")
        self.handle.seek(0)
        if os.name == "nt":
            import msvcrt
            if self.path.stat().st_size == 0:
                self.handle.write(b"0")
                self.handle.flush()
                self.handle.seek(0)
            try:
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            except OSError as exc:
                self.handle.close()
                raise RuntimeError("Worker этого хранилища уже запущен.") from exc
        else:
            import fcntl
            try:
                fcntl.flock(self.handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                self.handle.close()
                raise RuntimeError("Worker этого хранилища уже запущен.") from exc
        return self

    def __exit__(self, *args):
        if self.handle:
            self.handle.close()


class Worker:
    def __init__(self, directory: str | Path):
        self.store = Store(directory)
        self.directory = self.store.directory
        self.stopping = threading.Event()
        self.active_job = None

    def _shutdown_requested(self) -> bool:
        marker = self.directory / "desktop-shutdown.json"
        if marker.is_file():
            try:
                value = json.loads(marker.read_text())
                if value.get("worker_pid") == os.getpid():
                    self.stopping.set()
            except (OSError, ValueError):
                pass
        return self.stopping.is_set()

    def _heartbeat(self):
        while not self.stopping.wait(1):
            self.store.set_setting("worker", {"pid": os.getpid(), "at": time.time(), "active_job": self.active_job, "alive": True})
            self._shutdown_requested()

    def execute_job(self, job: dict):
        ident = job["id"]
        self.active_job = ident
        directory = self.directory / "jobs" / ident
        directory.mkdir(parents=True, exist_ok=True)
        atomic_json(directory / "config.json", {"mode": job["mode"], "kind": job["kind"], "config": job["config"]})
        context = JobContext(self.directory, ident, self.store.asset,
                             lambda: self._shutdown_requested() or self.store.is_cancelled(ident),
                             lambda value, stage, message: self.store.update_progress(ident, value, stage, message))
        try:
            if job["mode"] == "story":
                from autotube.models import StoryConfig
                from autotube.story import run_story
                result = run_story(StoryConfig.model_validate(job["config"]), directory, context)
            else:
                from .models import ProjectConfig
                from .render import execute
                result = execute(ProjectConfig.model_validate(job["config"]), job["kind"], directory, context, plan=job.get("plan"))
            # The engine commits and verifies output before returning. Do not turn a
            # committed success into cancellation because of a late cancel click.
            status = "partial" if result.get("partial") else "completed"
            atomic_json(directory / "result.json", result)
            self.store.finish_job(ident, status, result=result)
        except Cancelled as exc:
            self.store.finish_job(ident, "interrupted" if self.stopping.is_set() else "cancelled", error=str(exc))
        except Exception as exc:
            message = redact(str(exc))
            logging.error("Job %s failed: %s", ident, message)
            self.store.finish_job(ident, "failed", error=message)
        finally:
            self.active_job = None

    def run(self, *, once: bool = False):
        with WorkerLock(self.directory / "worker.lock"):
            self.store.recover_interrupted()
            self.store.set_setting("worker", {"pid": os.getpid(), "at": time.time(), "active_job": None, "alive": True})
            heartbeat = threading.Thread(target=self._heartbeat, daemon=True)
            heartbeat.start()
            try:
                while not self._shutdown_requested():
                    job = self.store.claim_job()
                    if job:
                        self.execute_job(job)
                    elif once:
                        break
                    else:
                        self.stopping.wait(0.2)
                    if once:
                        break
            finally:
                self.stopping.set()
                heartbeat.join(timeout=2)
                self.store.set_setting("worker", {"pid": os.getpid(), "at": time.time(), "active_job": None, "alive": False})


def main(argv=None):
    parser = argparse.ArgumentParser(description="Felinema persistent render worker")
    parser.add_argument("--data-dir")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    directory = data_root(args.data_dir)
    logging.basicConfig(filename=directory / "logs/worker.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
    worker = Worker(directory)
    for sig in (signal.SIGTERM, signal.SIGINT):
        signal.signal(sig, lambda *_: worker.stopping.set())
    worker.run(once=args.once)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
