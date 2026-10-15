"""Physical OS-lock/process tests; no model downloads or paid requests."""
import concurrent.futures
import json
import multiprocessing
import os
from pathlib import Path
import signal
import sqlite3
import sys
import threading
import time

import httpx
import pytest

from studio.cloud import semantic_json
from studio.local_compute import local_compute_limit, local_compute_slot, run_local_compute
from studio.runtime import Cancelled, JobContext, Paused
from studio.store import Store


def context(directory, *, name="compute-test", cancel=lambda: False, pause=lambda: False):
    return JobContext(Path(directory), name, lambda _: None, cancel, lambda *_: None, pause_check=pause)


def wait_for(predicate, timeout=8):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return
        time.sleep(.02)
    pytest.fail("Timed out waiting for local-compute fixture")


def _held_process(directory, entered, release):
    with local_compute_slot(context(directory), stage="process-fixture"):
        entered.set()
        if not release.wait(15):
            raise RuntimeError("Fixture release was not signalled")


def _subprocess_parent(directory, script, pid_file, release_file):
    run_local_compute(context(directory), [sys.executable, script, pid_file, release_file], stage="inherited-child", timeout=30)


def test_limit_reads_existing_database_without_initialization(tmp_path):
    assert local_compute_limit(tmp_path) == 1
    assert not (tmp_path / "studio.sqlite3").exists()
    with sqlite3.connect(tmp_path / "studio.sqlite3"):
        pass
    assert local_compute_limit(tmp_path) == 1
    with sqlite3.connect(tmp_path / "studio.sqlite3") as db:
        assert db.execute("SELECT name FROM sqlite_master").fetchall() == []
    store = Store(tmp_path)
    store.set_setting("local_model_concurrency", 3)
    assert local_compute_limit(tmp_path) == 3
    for invalid in (True, 0, 9, "2"):
        store.set_setting("local_model_concurrency", invalid)
        with pytest.raises(ValueError, match="Лимит"):
            local_compute_limit(tmp_path)


def test_processes_share_limit_and_lowering_it_drains_active_slots(tmp_path):
    store = Store(tmp_path)
    store.set_setting("local_model_concurrency", 2)
    mp = multiprocessing.get_context("spawn")
    entered = [mp.Event() for _ in range(3)]
    release = [mp.Event() for _ in range(3)]
    processes = [mp.Process(target=_held_process, args=(str(tmp_path), entered[i], release[i])) for i in range(3)]
    try:
        for process in processes[:2]:
            process.start()
        assert entered[0].wait(8) and entered[1].wait(8)
        store.set_setting("local_model_concurrency", 1)
        processes[2].start()
        wait_for(lambda: list((tmp_path / "cache/local-compute").glob("*.wait")))
        assert not entered[2].wait(.2)
        release[0].set()
        processes[0].join(5)
        assert not entered[2].wait(.25), "A high-index active slot must still count after a lower limit"
        release[1].set()
        assert entered[2].wait(5)
    finally:
        for event in release:
            event.set()
        for process in processes:
            if process.pid:
                process.join(5)
                if process.is_alive():
                    process.kill()
                    process.join(2)
    assert all(process.exitcode == 0 for process in processes)


@pytest.mark.parametrize("exception", [Cancelled, Paused])
def test_waiting_cancel_or_pause_does_not_enter_inference_or_leak_ticket(tmp_path, exception):
    stopped = threading.Event()
    observed = threading.Event()
    def wait():
        ctx = context(tmp_path, cancel=stopped.is_set if exception is Cancelled else lambda: False,
                      pause=stopped.is_set if exception is Paused else lambda: False)
        with pytest.raises(exception):
            with local_compute_slot(ctx, stage="never-start"):
                observed.set()
    with local_compute_slot(context(tmp_path), stage="active"):
        with concurrent.futures.ThreadPoolExecutor() as pool:
            future = pool.submit(wait)
            wait_for(lambda: list((tmp_path / "cache/local-compute").glob("*.wait")))
            stopped.set()
            future.result(timeout=2)
            assert not observed.is_set()
            assert not list((tmp_path / "cache/local-compute").glob("*.wait"))
    with local_compute_slot(context(tmp_path), stage="after-cancel"):
        pass


def test_fifo_waiters_and_dead_waiter_recovery(tmp_path):
    order = []
    mp = multiprocessing.get_context("spawn")
    dead_entered, dead_release = mp.Event(), mp.Event()
    dead = mp.Process(target=_held_process, args=(str(tmp_path), dead_entered, dead_release))
    def waiter(name):
        with local_compute_slot(context(tmp_path, name=name), stage=name):
            order.append(name)
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        with local_compute_slot(context(tmp_path), stage="active"):
            dead.start()
            wait_for(lambda: len(list((tmp_path / "cache/local-compute").glob("*.wait"))) == 1)
            first = pool.submit(waiter, "first")
            wait_for(lambda: len(list((tmp_path / "cache/local-compute").glob("*.wait"))) == 2)
            second = pool.submit(waiter, "second")
            wait_for(lambda: len(list((tmp_path / "cache/local-compute").glob("*.wait"))) == 3)
            dead.kill()
            dead.join(3)
        first.result(timeout=4)
        second.result(timeout=4)
    assert order == ["first", "second"]
    assert not list((tmp_path / "cache/local-compute").glob("*.wait"))


def test_killed_holder_releases_slot_without_time_based_reclamation(tmp_path):
    mp = multiprocessing.get_context("spawn")
    entered, release = mp.Event(), mp.Event()
    process = mp.Process(target=_held_process, args=(str(tmp_path), entered, release))
    process.start()
    try:
        assert entered.wait(8)
        process.kill()
        process.join(3)
        with local_compute_slot(context(tmp_path), stage="recovered"):
            pass
    finally:
        if process.is_alive():
            process.kill()
            process.join(3)


@pytest.mark.skipif(os.name != "posix", reason="Inherited flock guarantee is POSIX only; Windows limitation is explicit")
def test_parent_sigkill_does_not_release_live_child_inference_slot(tmp_path):
    script = tmp_path / "physical_child.py"
    script.write_text("import os,sys,time\nfrom pathlib import Path\nPath(sys.argv[1]).write_text(str(os.getpid()))\nwhile not Path(sys.argv[2]).exists(): time.sleep(.02)\n")
    pid_file, release_file = tmp_path / "child.pid", tmp_path / "child.release"
    mp = multiprocessing.get_context("spawn")
    process = mp.Process(target=_subprocess_parent, args=(str(tmp_path), str(script), str(pid_file), str(release_file)))
    child_pid = None
    waiting = threading.Event()
    acquired = threading.Event()
    def next_inference():
        waiting.set()
        with local_compute_slot(context(tmp_path), stage="next"):
            acquired.set()
    process.start()
    try:
        wait_for(pid_file.is_file)
        child_pid = int(pid_file.read_text())
        with concurrent.futures.ThreadPoolExecutor() as pool:
            future = pool.submit(next_inference)
            assert waiting.wait(1)
            assert not acquired.wait(.2)
            process.kill()
            process.join(3)
            os.kill(child_pid, 0)
            assert not acquired.wait(.25), "Orphaned actual compute process must retain its slot"
            release_file.touch()
            future.result(timeout=5)
            assert acquired.is_set()
    finally:
        release_file.touch()
        if process.is_alive():
            process.kill()
            process.join(3)
        if child_pid:
            try:
                os.kill(child_pid, signal.SIGTERM)
            except ProcessLookupError:
                pass


def test_cache_reads_and_plain_render_process_do_not_wait_for_compute_slot(tmp_path):
    calls = []
    def response(request):
        calls.append(request)
        return httpx.Response(200, json={"choices": [{"message": {"content": '{"ok":true}'}, "finish_reason": "stop"}]})
    options = dict(model="local-contract-fixture", ctx=context(tmp_path), transport=httpx.MockTransport(response))
    assert semantic_json("Saved JSON", **options) == {"ok": True}
    with local_compute_slot(context(tmp_path), stage="another-model"):
        assert semantic_json("Saved JSON", **options) == {"ok": True}
        rendered = context(tmp_path).run([sys.executable, "-c", "print('ordinary CPU stage')"], timeout=3)
        assert b"ordinary CPU stage" in rendered.stdout
    assert len(calls) == 1


def test_local_llm_waits_for_shared_image_slot_before_post(tmp_path):
    calls = []
    cancelled = threading.Event()
    def response(request):
        calls.append(request)
        pytest.fail("Cancelled waiting LLM must not send any POST")
    def run():
        with pytest.raises(Cancelled):
            semantic_json("New JSON", model="fixture", ctx=context(tmp_path, cancel=cancelled.is_set), transport=httpx.MockTransport(response))
    with local_compute_slot(context(tmp_path), stage="local_image"):
        with concurrent.futures.ThreadPoolExecutor() as pool:
            future = pool.submit(run)
            wait_for(lambda: list((tmp_path / "cache/local-compute").glob("*.wait")))
            cancelled.set()
            future.result(timeout=3)
    assert calls == []


def test_ltx_uses_same_slot_and_pause_before_child_start(tmp_path, monkeypatch):
    from autotube import local_animation
    monkeypatch.setattr(local_animation, "local_status", lambda *args, **kwargs: {"ready": True, "device": "cpu"})
    paused = threading.Event()
    ctx = context(tmp_path, pause=paused.is_set)
    monkeypatch.setattr(ctx, "run", lambda *args, **kwargs: pytest.fail("Waiting LTX must not start a child"))
    def run():
        with pytest.raises(Paused):
            local_animation.generate_local_animation(tmp_path / "image.png", "fixture", tmp_path / "motion.mp4", python=sys.executable,
                model_dir="fixture", width=256, height=256, seconds=1, seed=1, ctx=ctx)
    with local_compute_slot(context(tmp_path), stage="local_llm"):
        with concurrent.futures.ThreadPoolExecutor() as pool:
            future = pool.submit(run)
            wait_for(lambda: list((tmp_path / "cache/local-compute").glob("*.wait")))
            paused.set()
            future.result(timeout=3)


def test_invalid_inherited_descriptors_are_rejected_before_subprocess(tmp_path):
    for value in ([3], (True,), (0,), (-1,)):
        with pytest.raises(ValueError, match="дескрипторы"):
            context(tmp_path).run([sys.executable, "-c", "pass"], inherited_fds=value)
