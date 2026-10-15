"""One cancellable inference queue shared by API, worker and local adapters.

Locks, not recorded PIDs or elapsed-time leases, determine resource ownership.
The queue applies within one Felinema data directory. It does not lock FFmpeg,
cache reads or remote providers. POSIX subprocesses inherit the slot descriptor,
so an orphaned inference still holds its slot until that process exits.
"""
from __future__ import annotations

from contextlib import contextmanager
import errno
import json
import os
from pathlib import Path
import sqlite3
import time
import uuid

MAX_SLOTS = 8
POLL_SECONDS = .1


class _Lock:
    def __init__(self, path):
        self.path = Path(path)
        self.handle = None

    def acquire(self):
        handle = self.path.open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                if self.path.stat().st_size == 0:
                    handle.write(b"0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            handle.close()
            if exc.errno in (errno.EACCES, errno.EAGAIN, errno.EDEADLK):
                return False
            raise
        self.handle = handle
        return True

    @property
    def fd(self):
        if self.handle is None:
            raise RuntimeError("Local compute slot is not held")
        return self.handle.fileno()

    def release(self):
        if self.handle is not None:
            # Do not explicitly LOCK_UN: inherited POSIX descriptions must keep
            # the lock after the caller dies or closes its own descriptor.
            self.handle.close()
            self.handle = None


def local_compute_limit(directory):
    """Read the existing UI setting without initializing/migrating a database."""
    path = Path(directory) / "studio.sqlite3"
    if not path.exists():
        return 1
    with sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True, timeout=1) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone():
            return 1
        row = db.execute("SELECT value FROM settings WHERE name='local_model_concurrency'").fetchone()
    value = json.loads(row[0]) if row else 1
    if type(value) is not int or not 1 <= value <= MAX_SLOTS:
        raise ValueError("Лимит локальных моделей должен быть целым числом от 1 до 8. Проверьте настройки планировщика.")
    return value


def _check(ctx):
    # Waiting for a resource is a safe boundary: no inference has started yet.
    check = getattr(ctx, "check_pause", None) or ctx.check_cancel
    check()


@contextmanager
def local_compute_slot(ctx, *, stage):
    """FIFO admission with dynamic limits and cancellation before inference.

    Lowering a limit drains existing work; it never interrupts accepted work or
    admits a new request while the number of live slots is at/above the limit.
    Stale waiter files are discarded only after their OS lock can be acquired.
    """
    directory = Path(ctx.data_dir) / "cache" / "local-compute"
    directory.mkdir(parents=True, exist_ok=True)
    _check(ctx)
    registration = _Lock(directory / "admission.lock")
    while not registration.acquire():
        _check(ctx)
        time.sleep(POLL_SECONDS)
    try:
        # Assign order under the admission lock, independently of wall-clock
        # corrections. When no one is waiting, numbering can safely restart.
        pending = [int(path.name.split("-", 1)[0]) for path in directory.glob("*.wait")]
        name = f"{max(pending, default=0) + 1:020d}-{uuid.uuid4().hex}.wait"
        ticket = _Lock(directory / name)
        if not ticket.acquire():
            raise RuntimeError("Не удалось создать очередь локальной модели.")
    finally:
        registration.release()
    lease = None
    waiting_logged = False
    try:
        while lease is None:
            _check(ctx)
            gate = _Lock(directory / "admission.lock")
            if gate.acquire():
                available = []
                try:
                    waiters = []
                    for path in sorted(directory.glob("*.wait")):
                        if path.name == name:
                            waiters.append(name)
                            continue
                        stale = _Lock(path)
                        if stale.acquire():
                            # Registration and stale deletion share this gate.
                            # Close before unlink for Windows compatibility.
                            stale.release()
                            path.unlink(missing_ok=True)
                        else:
                            waiters.append(path.name)
                    if waiters and waiters[0] == name:
                        limit = local_compute_limit(ctx.data_dir)
                        for index in range(MAX_SLOTS):
                            candidate = _Lock(directory / f"slot-{index}.lock")
                            if candidate.acquire():
                                available.append(candidate)
                        active = MAX_SLOTS - len(available)
                        if active < limit:
                            _check(ctx)
                            lease = available.pop(0)
                            ticket.release()
                            ticket.path.unlink(missing_ok=True)
                finally:
                    for candidate in available:
                        candidate.release()
                    gate.release()
            if lease is None:
                if not waiting_logged and hasattr(ctx, "log"):
                    ctx.log("resource_wait", "Ожидание общего слота локальной модели: " + str(stage))
                    waiting_logged = True
                time.sleep(POLL_SECONDS)
        ticket.release()
        _check(ctx)
        yield lease
    finally:
        if lease is not None:
            lease.release()
        ticket.release()
        ticket.path.unlink(missing_ok=True)


def run_local_compute(ctx, command, *, stage, timeout):
    """Run only the neural inference child under a shared resource slot."""
    with local_compute_slot(ctx, stage=stage) as lease:
        options = {"timeout": timeout}
        if os.name == "posix":
            options["inherited_fds"] = (lease.fd,)
        elif hasattr(ctx, "log"):
            ctx.log("local_compute", "Windows: общий лимит действует при работающем worker; удержание слота дочерним процессом после аварийного завершения родителя не подтверждено.")
        return ctx.run(command, **options)
