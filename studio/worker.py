"""Persistent, cooperative local render worker. One owner per data directory."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
import json
import logging
import os
from pathlib import Path
import signal
import threading
import time

from .paths import data_root
from .runtime import Cancelled, Paused, JobContext, atomic_json, redact
from .store import Store
from .providers import ProviderDeferred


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
        self.active_jobs: set[str] = set()
        self.active_lock = threading.Lock()
        self.gpu_slot = threading.Semaphore(1)

    def _shutdown_requested(self) -> bool:
        marker = self.directory / "desktop-shutdown.json"
        if marker.is_file():
            try:
                value = json.loads(marker.read_text(encoding="utf-8"))
                if value.get("worker_pid") == os.getpid():
                    self.stopping.set()
            except (OSError, ValueError):
                pass
        return self.stopping.is_set()

    def _heartbeat(self):
        while not self.stopping.wait(1):
            with self.active_lock:
                active = sorted(self.active_jobs)
            self.store.set_setting("worker", {"pid": os.getpid(), "at": time.time(), "active_job": active[0] if active else None, "active_jobs": active, "concurrency": self.concurrency(), "alive": True})
            self._shutdown_requested()

    def concurrency(self):
        return max(1, min(4, int(self.store.setting("render_concurrency", 1))))

    def execute_job(self, job: dict):
        ident = job["id"]
        with self.active_lock:
            self.active_jobs.add(ident)
            self.active_job = ident
        acquired_gpu = False
        drained_pause = False
        try:
            # Preparation can fail too (permissions, a conflicting file, full
            # disk). Keep it inside the job boundary so one broken directory
            # cannot escape its future and terminate the shared worker pool.
            directory = self.directory / "jobs" / ident
            directory.mkdir(parents=True, exist_ok=True)
            atomic_json(directory / "config.json", {"mode": job["mode"], "kind": job["kind"], "config": job["config"], "execution_context": job.get("execution_context", {})})
            context = JobContext(self.directory, ident, self.store.asset,
                                 lambda: self._shutdown_requested() or self.store.is_cancelled(ident),
                                 lambda value, stage, message: self.store.update_progress(ident, value, stage, message),
                                 execution_context=job.get("execution_context"),
                                 pause_check=lambda: self.store.is_pause_requested(ident))
            uses_gpu = job["config"].get("animation_provider") == "local"
            if uses_gpu:
                context.log("resource_wait", "Ожидание свободного слота локальной нейросети")
                while not self.gpu_slot.acquire(timeout=0.2):
                    context.check_pause()
                acquired_gpu = True
            context.check_pause()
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
            from .rights_closure import OutputBindings
            OutputBindings(self.directory).bind_current(context, result)
            atomic_json(directory / "result.json", result)
            self.store.finish_job(ident, status, result=result)
        except Paused:
            drained_pause = True
        except Cancelled as exc:
            self.store.finish_job(ident, "interrupted" if self.stopping.is_set() else "cancelled", error=str(exc))
        except ProviderDeferred as exc:
            if self.store.is_pause_requested(ident) and not self.store.is_cancelled(ident):
                drained_pause = True
            else:
                self.store.defer_job(ident, exc.retry_at, str(exc))
        except Exception as exc:
            message = redact(str(exc))
            logging.error("Job %s failed: %s", ident, message)
            self.store.finish_job(ident, "failed", error=message)
        finally:
            if acquired_gpu:
                self.gpu_slot.release()
            with self.active_lock:
                self.active_jobs.discard(ident)
                self.active_job = next(iter(self.active_jobs), None)
            if drained_pause:
                # Make the paused config editable only after this worker has
                # relinquished all resources and will perform no more writes.
                self.store.acknowledge_pause(ident)

    def run(self, *, once: bool = False):
        with WorkerLock(self.directory / "worker.lock"):
            self.store.recover_interrupted()
            self.store.set_setting("worker", {"pid": os.getpid(), "at": time.time(), "active_job": None, "alive": True})
            heartbeat = threading.Thread(target=self._heartbeat, daemon=True)
            heartbeat.start()
            try:
                if once:
                    job = self.store.claim_job()
                    if job:
                        self.execute_job(job)
                else:
                    with ThreadPoolExecutor(max_workers=4, thread_name_prefix="felinema-render") as pool:
                        pending = {}
                        while not self._shutdown_requested():
                            # Reading results surfaces unexpected worker failures.
                            for future in list(pending):
                                if future.done():
                                    future.result()
                                    del pending[future]
                            while len(pending) < self.concurrency() and not self._shutdown_requested():
                                job = self.store.claim_job(allow_local_animation=not any(pending.values()))
                                if job is None:
                                    break
                                pending[pool.submit(self.execute_job, job)] = job["config"].get("animation_provider") == "local"
                            self.stopping.wait(0.2)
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
