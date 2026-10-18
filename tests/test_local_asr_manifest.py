"""Model receipt synchronization applies across transcripts and processes."""
from concurrent.futures import ThreadPoolExecutor
import json
from pathlib import Path
import shutil
import subprocess
import sys
import threading
import time

from filelock import FileLock
import pytest

from studio import local_asr
from studio.runtime import Cancelled
from test_local_asr_compute_v7 import context, material


def receipt_for(model, ctx):
    return ctx.data_dir / 'cache/asr-models' / (local_asr._hash(str(model.absolute())) + '.json')


def test_parallel_transcripts_cannot_overlap_model_manifest_replacement(tmp_path, monkeypatch):
    model, _ = material(tmp_path)
    ctx = context(tmp_path / 'data')
    start, replacement = threading.Barrier(3), threading.Lock()
    original = local_asr.atomic_json
    calls = []
    def exclusive_write(path, value):
        # Reproduce Windows' exclusive replacement boundary without relying on
        # the host OS to expose a rare filesystem sharing violation.
        assert replacement.acquire(blocking=False), 'Concurrent model receipt replacement'
        try:
            time.sleep(.1)
            original(path, value)
            calls.append(path)
        finally: replacement.release()
    monkeypatch.setattr(local_asr, 'atomic_json', exclusive_write)
    def manifest():
        start.wait(timeout=5)
        return local_asr.model_manifest(model, ctx)
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(manifest) for _ in range(3)]
        results = [job.result(timeout=5) for job in jobs]
    assert len(calls) == 3 and results[0] == results[1] == results[2]
    assert json.loads(receipt_for(model, ctx).read_text()) == results[0]


@pytest.mark.parametrize('removed', [False, True])
def test_model_manifest_reader_and_writer_obey_lock_held_by_another_process(tmp_path, removed):
    model, _ = material(tmp_path)
    ctx = context(tmp_path / 'data')
    expected = local_asr.model_manifest(model, ctx)
    if removed: shutil.rmtree(model)
    ready, output = tmp_path / 'ready', tmp_path / 'result.json'
    root = Path(local_asr.__file__).resolve().parents[1]
    body = ('import json,sys; from pathlib import Path; from studio.local_asr import model_manifest; '
            'from studio.runtime import JobContext; '
            'ctx=JobContext(Path(sys.argv[2]),"fixture",lambda _:None,lambda:False,lambda *a:None); '
            'Path(sys.argv[3]).touch(); value=model_manifest(Path(sys.argv[1]),ctx); '
            'Path(sys.argv[4]).write_text(json.dumps(value))')
    process = None
    try:
        with FileLock(str(receipt_for(model, ctx).with_suffix('.lock'))):
            process = subprocess.Popen([sys.executable, '-c', body, str(model), str(ctx.data_dir), str(ready), str(output)],
                                       cwd=root, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
            deadline = time.monotonic() + 5
            while not ready.exists() and time.monotonic() < deadline: time.sleep(.02)
            assert ready.exists(), 'Manifest child did not start'
            with pytest.raises(subprocess.TimeoutExpired): process.communicate(timeout=.3)
            assert not output.exists()
        stdout, stderr = process.communicate(timeout=5)
        assert process.returncode == 0, stderr.decode(errors='replace')
        assert json.loads(output.read_text()) == expected
    finally:
        if process is not None and process.poll() is None:
            from studio.runtime import _stop_windows_process
            # This subprocess has no POSIX session, so do not signal our group.
            _stop_windows_process(process)


def test_waiting_for_model_receipt_is_cancellable_and_keeps_previous_proof(tmp_path):
    model, _ = material(tmp_path)
    cancel = threading.Event()
    ctx = context(tmp_path / 'data', cancel=cancel)
    expected = local_asr.model_manifest(model, ctx)
    receipt = receipt_for(model, ctx)
    before = receipt.read_bytes()
    with ThreadPoolExecutor(max_workers=1) as pool:
        with FileLock(str(receipt.with_suffix('.lock'))):
            pending = pool.submit(local_asr.model_manifest, model, ctx)
            with pytest.raises(TimeoutError): pending.result(timeout=.2)
            cancel.set()
            with pytest.raises(Cancelled): pending.result(timeout=2)
        cancel.clear()
        assert local_asr.model_manifest(model, ctx) == expected
    assert receipt.read_bytes() == before
