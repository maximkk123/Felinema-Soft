"""Real SIGKILL / orphaned worker; ASR text is an explicit runtime fixture.

This verifies durability and compute ownership, not trained-model recognition.
"""
import importlib.util
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import sys
import time

import pytest

from studio import local_asr
from studio.local_compute import _Lock
from studio.providers import ProviderError
from studio.runtime import atomic_json
from test_local_asr_compute_v7 import context, material


def wait_for(path, *, timeout=10):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if path.exists():
            return
        time.sleep(.02)
    raise AssertionError(f"Timed out waiting for {path}")


@pytest.mark.skipif(os.name != "posix", reason="SIGKILL and inherited POSIX slot ownership")
def test_parent_sigkill_adopts_completed_real_worker_without_runtime_weights_or_second_inference(tmp_path, monkeypatch):
    model, audio = material(tmp_path)
    data, started, release = tmp_path / "data", tmp_path / "started.json", tmp_path / "release"
    worker = tmp_path / "runtime_fixture.py"
    worker.write_text('''
import json, os, pathlib, sys, time, types
from studio.local_asr_worker import run
class Model:
    def __init__(self, path, **kw):
        assert kw['local_files_only'] is True
    def transcribe(self, path, **kw):
        pathlib.Path(sys.argv[2]).write_text(json.dumps({'pid': os.getpid()}))
        deadline = time.monotonic() + 20
        while not pathlib.Path(sys.argv[3]).exists():
            if time.monotonic() > deadline: raise RuntimeError('Fixture gate timed out')
            time.sleep(.02)
        return iter([types.SimpleNamespace(start=0., end=1., text='Durable ASR fixture.', words=[])]), None
sys.modules['faster_whisper'] = types.SimpleNamespace(WhisperModel=Model)
run(json.loads(pathlib.Path(sys.argv[1]).read_text()))
''')
    launcher = tmp_path / "launch_worker.py"
    launcher.write_text(f'''
import os, sys
os.execv(sys.executable, [sys.executable, {str(worker)!r}, sys.argv[1], {str(started)!r}, {str(release)!r}])
''')
    parent = tmp_path / "parent.py"
    parent.write_text(f'''
from pathlib import Path
from studio import local_asr
from studio.runtime import JobContext
local_asr.WORKER = Path({str(launcher)!r})
original = local_asr.importlib.util.find_spec
local_asr.importlib.util.find_spec = lambda name, *a, **kw: object() if name == 'faster_whisper' else original(name, *a, **kw)
ctx = JobContext(Path({str(data)!r}), 'crash-fixture', lambda _: None, lambda: False, lambda *a, **kw: None)
local_asr.transcribe_cached(Path({str(audio)!r}), Path({str(model)!r}), language='ru', ctx=ctx)
''')
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    process = subprocess.Popen([sys.executable, str(parent)], env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    child_pid = None
    try:
        wait_for(started)
        child_pid = json.loads(started.read_text())["pid"]
        process.kill()
        assert process.wait(timeout=5) == -signal.SIGKILL
        attempt = next((data / "cache" / "asr-v3").glob("asr-*"))
        assert not (attempt / "completed.json").exists()
        # The parent's death must not release the still-running child's slot.
        slot = _Lock(data / "cache" / "local-compute" / "slot-0.lock")
        assert not slot.acquire()
        monkeypatch.setattr(local_asr, "run_local_compute", lambda *a, **kw: pytest.fail("Recovery resubmitted inference"))
        with pytest.raises(ProviderError, match="Повторный инференс не запущен"):
            local_asr.transcribe_cached(audio, model, language="ru", ctx=context(data))
        release.touch()
        wait_for(attempt / "completed.json")
        # The orphan closes the pipes only after actual worker exit.
        _, error = process.communicate(timeout=5)
        assert not error, error.decode()
        deadline = time.monotonic() + 5
        while not slot.acquire():
            assert time.monotonic() < deadline
            time.sleep(.02)
        slot.release()
        shutil.rmtree(model)
        monkeypatch.setattr(local_asr.importlib.util, "find_spec", lambda *a, **kw: None)
        recovered = local_asr.transcribe_cached(audio, model, language="ru", ctx=context(data))
        assert recovered[0]["text"] == "Durable ASR fixture."
        receipts = list((data / "cache" / "asr-v3").glob("*.json"))
        assert len(receipts) == 1
        receipt = json.loads(receipts[0].read_text())
        assert receipt["recovered_from_completed_attempt"] == attempt.name
        assert receipt["external_api_cost_usd"] == 0
        # Further calls use the final durable cache independently of temp files.
        shutil.rmtree(attempt)
        assert local_asr.transcribe_cached(audio, model, language="ru", ctx=context(data)) == recovered
    finally:
        release.touch()
        if process.poll() is None:
            process.kill()
        process.wait(timeout=5)
        if child_pid:
            try:
                os.kill(child_pid, signal.SIGTERM)
            except ProcessLookupError:
                pass


@pytest.mark.parametrize("damage", ["request", "identity", "result", "cues", "input_verification", "missing_completion"])
def test_invalid_completed_attempt_never_restarts_inference(tmp_path, monkeypatch, damage):
    model, audio = material(tmp_path)
    ctx = context(tmp_path / "data")
    manifest = local_asr.model_manifest(model, ctx)
    identity = {"adapter": local_asr.REVISION, "audio_sha256": local_asr._file_hash(audio, ctx),
                "model_sha256": manifest["sha256"], "language": "ru", "device": "cpu", "compute_type": "int8",
                "cpu_threads": 2, "word_timestamps": True, "vad_filter": True, "condition_on_previous_text": False}
    directory = ctx.data_dir / "cache" / "asr-v3"
    attempt = directory / ("asr-" + local_asr._hash(identity) + "-fixture")
    attempt.mkdir(parents=True)
    result, completion = attempt / "result.json", attempt / "completed.json"
    request = {"identity": identity, "output": str(result), "completion": str(completion), "completion_protocol": 1}
    rows = local_asr._validated([{"start": 0, "end": 1, "text": "Fixture transcript.", "words": []}])
    atomic_json(attempt / "request.json", request)
    atomic_json(result, rows)
    proof = {"status": "completed", "identity": identity, "request_sha256": local_asr._hash(request),
             "result_sha256": local_asr._file_hash(result, ctx), "cues_sha256": local_asr._hash(rows),
             "inputs_verified_after_inference": True}
    if damage == "identity": proof["identity"] = {**identity, "language": "en"}
    if damage == "cues": proof["cues_sha256"] = "wrong"
    if damage == "input_verification": proof["inputs_verified_after_inference"] = False
    if damage != "missing_completion": atomic_json(completion, proof)
    if damage == "request": (attempt / "request.json").write_text("corrupt request")
    if damage == "result": result.write_text("[]")
    monkeypatch.setattr(local_asr, "run_local_compute", lambda *a, **kw: pytest.fail("Invalid recovery resubmitted inference"))
    with pytest.raises(ProviderError, match="Повторный инференс не запущен"):
        local_asr.transcribe_cached(audio, model, language="ru", ctx=ctx)
    assert not list(directory.glob("*.json"))
