"""Real child processes and media bytes; transcripts are declared contract fixtures.

These tests prove scheduling/cache/cancellation, not Whisper recognition quality.
"""
from concurrent.futures import ThreadPoolExecutor
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import threading
import time
from types import SimpleNamespace
import wave

import pytest

from studio import local_asr
from studio.analysis import transcribe_asset
from studio.local_models import transcribe
from studio.runtime import Cancelled, JobContext, Paused


def context(directory, *, cancel=None, pause=None, asset=None):
    return JobContext(directory, "asr-fixture", lambda _: asset,
                      (cancel or threading.Event()).is_set, lambda *args, **kwargs: None,
                      pause_check=(pause or threading.Event()).is_set)


def material(tmp_path, name="speech"):
    model = tmp_path / "model"
    model.mkdir(exist_ok=True)
    (model / "model.bin").write_bytes(b"not neural weights: fixture")
    (model / "config.json").write_text("{}")
    (model / "tokenizer.json").write_text("{}")
    audio = tmp_path / (name + ".wav")
    with wave.open(str(audio), "wb") as out:
        out.setparams((1, 2, 16000, 0, "NONE", "not compressed"))
        out.writeframes(b"\0\0" * 16000)
    return model, audio


def worker_fixture(tmp_path, monkeypatch, *, delay=.1, invalid=False):
    script = tmp_path / "fixture_worker.py"
    events = tmp_path / "events.jsonl"
    script.write_text(f'''
import json, os, pathlib, sys, time, wave
r=json.loads(pathlib.Path(sys.argv[1]).read_text())
def event(action):
    with pathlib.Path({str(events)!r}).open('a') as f:
        f.write(json.dumps({{'action':action,'time':time.monotonic(),'pid':os.getpid()}})+'\\n');f.flush()
with wave.open(r['audio']) as f: assert f.getnframes()==16000
assert r['identity']['condition_on_previous_text'] is False
event('start')
time.sleep({delay})
pathlib.Path(r['output']).write_text(json.dumps([{{'start':0.,'end':{-1 if invalid else 1.},'text':'Contract fixture speech.','words':[]}}]))
event('end')
''')
    monkeypatch.setattr(local_asr, "WORKER", script)
    original = importlib.util.find_spec
    monkeypatch.setattr(local_asr.importlib.util, "find_spec", lambda name, *args, **kwargs: object() if name == "faster_whisper" else original(name, *args, **kwargs))
    return events


def wait_started(events):
    deadline = time.monotonic() + 5
    while time.monotonic() < deadline:
        if events.exists() and events.read_text().strip():
            return json.loads(events.read_text().splitlines()[0])["pid"]
        time.sleep(.02)
    raise AssertionError("Child did not start")


def test_both_production_asr_entrypoints_share_verified_cache_after_weights_removed(tmp_path, monkeypatch):
    model, audio = material(tmp_path)
    events = worker_fixture(tmp_path, monkeypatch)
    data = tmp_path / "data"
    asset = {"path": str(audio), "hash": "deliberately untrusted catalogue hash", "metadata": {"has_audio": True}}
    ctx = context(data, asset=asset)
    config = SimpleNamespace(provider="local", model_path=str(model), language="ru", audio_channel="mix")
    first = transcribe_asset(config, ctx, "audio")
    assert first[0].text == "Contract fixture speech."
    second = transcribe(audio, model, language="ru", ctx=ctx)
    assert second == [row.model_dump() for row in first]
    assert len(events.read_text().splitlines()) == 2
    shutil.rmtree(model)
    monkeypatch.setattr(local_asr.importlib.util, "find_spec", lambda _: None)
    monkeypatch.setattr(local_asr, "run_local_compute", lambda *args, **kwargs: pytest.fail("cached ASR started a child"))
    assert transcribe_asset(config, ctx, "audio") == first
    assert transcribe(audio, model, language="ru", ctx=ctx) == second
    # Changed bytes cannot reuse a stale catalogue hash, even at the same path.
    with audio.open("ab") as out: out.write(b"changed")
    with pytest.raises(Exception, match="модель не установлена"):
        transcribe_asset(config, ctx, "audio")


def test_unknown_model_path_cannot_adopt_another_models_offline_receipt(tmp_path, monkeypatch):
    model, audio = material(tmp_path)
    ctx = context(tmp_path / "data")
    manifest = local_asr.model_manifest(model, ctx)
    missing = tmp_path / "never-connected-model"
    # Simulate a misplaced receipt: its path binding must remain authoritative.
    forged_name = local_asr._hash(str(missing)) + ".json"
    (ctx.data_dir / "cache" / "asr-models" / forged_name).write_text(json.dumps(manifest))
    monkeypatch.setattr(local_asr, "run_local_compute", lambda *args, **kwargs: pytest.fail("unknown model started inference"))
    with pytest.raises(Exception, match="модель не установлена"):
        transcribe(audio, missing, language="ru", ctx=ctx)


def test_shared_slots_serialize_distinct_asr_and_deduplicate_same_audio(tmp_path, monkeypatch):
    model, audio = material(tmp_path)
    other = tmp_path / "different.wav"
    shutil.copyfile(audio, other)
    with other.open("ab") as out: out.write(b"different identity")
    events = worker_fixture(tmp_path, monkeypatch, delay=.25)
    with ThreadPoolExecutor(max_workers=3) as pool:
        jobs = [pool.submit(transcribe, source, model, language="ru", ctx=context(tmp_path / "data")) for source in (audio, audio, other)]
        assert all(job.result(timeout=10)[0]["text"] for job in jobs)
    rows = [json.loads(row) for row in events.read_text().splitlines()]
    assert [row["action"] for row in rows] == ["start", "end", "start", "end"]
    assert len({row["pid"] for row in rows}) == 2


def test_cancel_running_asr_terminates_actual_child_without_cache(tmp_path, monkeypatch):
    model, audio = material(tmp_path)
    events = worker_fixture(tmp_path, monkeypatch, delay=60)
    cancel = threading.Event()
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(transcribe, audio, model, language="ru", ctx=context(tmp_path / "data", cancel=cancel))
        pid = wait_started(events)
        started = time.monotonic(); cancel.set()
        with pytest.raises(Cancelled): pending.result(timeout=5)
    assert time.monotonic() - started < 4
    if os.name == "posix":
        with pytest.raises(ProcessLookupError): os.kill(pid, 0)
    assert not list((tmp_path / "data" / "cache" / "asr-v3").glob("*.json"))


@pytest.mark.parametrize("action,expected", [("cancel", Cancelled), ("pause", Paused)])
def test_asr_wait_is_cancellable_and_pausable_before_model_started(tmp_path, monkeypatch, action, expected):
    from studio.local_compute import local_compute_slot
    model, audio = material(tmp_path)
    events = worker_fixture(tmp_path, monkeypatch)
    cancel, pause = threading.Event(), threading.Event()
    data = tmp_path / "data"
    with local_compute_slot(context(data), stage="competing_model"):
        with ThreadPoolExecutor(max_workers=1) as pool:
            pending = pool.submit(transcribe, audio, model, language="ru", ctx=context(data, cancel=cancel, pause=pause))
            deadline = time.monotonic() + 5
            while not list((data / "cache" / "local-compute").glob("*.wait")) and time.monotonic() < deadline: time.sleep(.02)
            (cancel if action == "cancel" else pause).set()
            with pytest.raises(expected): pending.result(timeout=3)
    assert not events.exists()
    assert not list((data / "cache" / "local-compute").glob("*.wait"))


def test_invalid_or_changed_transcripts_cannot_be_reused_offline(tmp_path, monkeypatch):
    model, audio = material(tmp_path)
    worker_fixture(tmp_path, monkeypatch, invalid=True)
    data = tmp_path / "data"
    with pytest.raises(ValueError): transcribe(audio, model, language="ru", ctx=context(data))
    assert not list((data / "cache" / "asr-v3").glob("*.json"))
    worker_fixture(tmp_path, monkeypatch)
    transcribe(audio, model, language="ru", ctx=context(data))
    receipt = next((data / "cache" / "asr-v3").glob("*.json"))
    value = json.loads(receipt.read_text()); value["cues"][0]["text"] = "Tampered transcript"
    receipt.write_text(json.dumps(value))
    shutil.rmtree(model)
    with pytest.raises(Exception, match="модель не установлена"):
        transcribe(audio, model, language="ru", ctx=context(data))


def test_model_bytes_change_invalidates_transcript_without_timestamp_assumption(tmp_path, monkeypatch):
    model, audio = material(tmp_path)
    events = worker_fixture(tmp_path, monkeypatch)
    ctx = context(tmp_path / "data")
    transcribe(audio, model, language="ru", ctx=ctx)
    old = (model / "model.bin").stat()
    (model / "model.bin").write_bytes(b"new neural fixture identity")
    os.utime(model / "model.bin", ns=(old.st_atime_ns, old.st_mtime_ns))
    transcribe(audio, model, language="ru", ctx=ctx)
    assert len(events.read_text().splitlines()) == 4


def test_model_changed_during_inference_is_not_committed_under_previous_hash(tmp_path, monkeypatch):
    model, audio = material(tmp_path)
    events = worker_fixture(tmp_path, monkeypatch, delay=.3)
    data = tmp_path / "data"
    with ThreadPoolExecutor(max_workers=1) as pool:
        pending = pool.submit(transcribe, audio, model, language="ru", ctx=context(data))
        wait_started(events)
        (model / "model.bin").write_bytes(b"weights updated while the child was loading")
        with pytest.raises(ValueError, match="модел.*измен"):
            pending.result(timeout=5)
    assert not list((data / "cache" / "asr-v3").glob("*.json"))


@pytest.mark.parametrize("changed", ["audio", "model"])
def test_changed_input_during_cache_lock_wait_never_returns_stale_transcript(tmp_path, monkeypatch, changed):
    from filelock import FileLock
    model, audio = material(tmp_path)
    events = worker_fixture(tmp_path, monkeypatch)
    data = tmp_path / "data"
    transcribe(audio, model, language="ru", ctx=context(data))
    receipt = next((data / "cache" / "asr-v3").glob("*.json"))
    waiting = threading.Event()
    original = FileLock.acquire
    def acquire(lock, *args, **kwargs):
        if (threading.current_thread() is not threading.main_thread()
                and lock.lock_file == str(receipt.with_suffix(".lock"))): waiting.set()
        return original(lock, *args, **kwargs)
    monkeypatch.setattr(FileLock, "acquire", acquire)
    with ThreadPoolExecutor(max_workers=1) as pool:
        with FileLock(str(receipt.with_suffix(".lock"))):
            pending = pool.submit(transcribe, audio, model, language="ru", ctx=context(data))
            assert waiting.wait(5)
            target = audio if changed == "audio" else model / "model.bin"
            with target.open("ab") as out: out.write(b"changed while waiting")
        with pytest.raises(ValueError, match="измен"):
            pending.result(timeout=5)
    assert len(events.read_text().splitlines()) == 2


def test_center_channel_cache_tracks_real_source_bytes_and_rejects_damaged_extraction(tmp_path):
    from studio.analysis import _asr_input_audio
    from studio.runtime import ffmpeg
    ctx = context(tmp_path / "data")
    source = tmp_path / "surround.wav"
    def surround(level):
        ctx.run([ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i",
                 f"aevalsrc=0|0|{level}|0|0|0:s=16000:d=0.2:c=5.1", "-c:a", "pcm_s16le", str(source)])
    asset = {"path": str(source), "hash": "unchanged-catalogue-hash", "metadata": {"duration": .2}}
    config = SimpleNamespace(audio_channel="center")
    surround(.1)
    first = _asr_input_audio(config, ctx, asset)
    original = first.read_bytes()
    surround(.7)
    second = _asr_input_audio(config, ctx, asset)
    assert first != second and second.read_bytes() != original
    expected = second.read_bytes()
    second.write_bytes(b"broken extracted audio")
    assert _asr_input_audio(config, ctx, asset).read_bytes() == expected


def test_autotube_source_director_receives_cached_asr_without_installed_weights(tmp_path, monkeypatch):
    from autotube.config import LLMConfig, Transcription
    from autotube.service import AutoTubeService
    from autotube.workflows import Workflow
    from studio.store import Store
    model, audio = material(tmp_path)
    events = worker_fixture(tmp_path, monkeypatch)
    store = Store(tmp_path / "data")
    installed = store.directory / "models" / "asr" / "tiny"
    installed.parent.mkdir(parents=True)
    shutil.copytree(model, installed)
    transcribe(audio, installed, language="ru", ctx=context(store.directory))
    shutil.rmtree(installed)
    monkeypatch.setattr(local_asr.importlib.util, "find_spec", lambda _: None)
    store.add_asset({"id": "speech", "name": "Source routing fixture", "path": str(audio), "hash": "source-fixture",
                     "category": "video", "metadata": {"duration": 10, "width": 320, "height": 180, "has_audio": True, "type": "video"}})
    service = AutoTubeService(store.directory, store.enqueue, store.jobs, store.job, list_assets=store.assets)
    config = service.config()
    config.mode = "live"
    config.llm = LLMConfig(provider="local_model", base_url="http://127.0.0.1:11434/v1", model="director-fixture")
    production = config.production.model_copy(update={"mode": "sources", "format": "general", "source_asset_ids": ["speech"],
                "target_duration_seconds": 10, "transcription": Transcription(enabled=True, model="tiny", language="ru")})
    episode = service._insert_episode("main", "source-local-asr", "long", config, production)
    workflow = Workflow(service, episode, config, production)
    def director(role, prompt):
        assert role == "director" and "Contract fixture speech." in prompt
        return {"title": "Cached source", "description": "Fixture evidence", "clips": [{"asset_id": "speech", "start": 0, "end": 10}], "style": {}}
    monkeypatch.setattr(workflow.roles, "run", director)
    plan = workflow.source_plan({"mode": "general", "clips": [{"asset_id": "speech", "start": 0, "end": 10}]})
    assert plan["clips"][0]["asset_id"] == "speech"
    assert len(events.read_text().splitlines()) == 2


def test_actual_asr_worker_blocks_network_and_forces_offline_runtime(tmp_path):
    model, audio = material(tmp_path)
    ctx = context(tmp_path / "data")
    manifest = local_asr.model_manifest(model, ctx)
    output = tmp_path / "result.json"
    request = {"manifest": manifest, "audio": str(audio), "identity": {"language": "ru", "audio_sha256": local_asr._file_hash(audio, ctx)}, "output": str(output)}
    script = tmp_path / "test_runtime.py"
    script.write_text('''
import sys, socket, types, json, os
from studio.local_asr_worker import run
class Model:
    def __init__(self,path,**kw):
        assert kw == dict(device='cpu',compute_type='int8',local_files_only=True,cpu_threads=2,num_workers=1)
        assert 'FAL_KEY' not in os.environ and os.environ['HF_HUB_OFFLINE']=='1'
        try: socket.create_connection(('127.0.0.1',9))
        except RuntimeError: pass
        else: raise AssertionError('Network was allowed')
    def transcribe(self,path,**kw):
        assert kw['condition_on_previous_text'] is False and kw['word_timestamps'] is True
        return iter([types.SimpleNamespace(start=0,end=1,text='Offline fixture.',words=[])]),None
sys.modules['faster_whisper']=types.SimpleNamespace(WhisperModel=Model)
run(json.loads(sys.argv[1]))
''')
    env = os.environ.copy(); env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1]); env["FAL_KEY"] = "not-a-secret-fixture"
    import subprocess
    subprocess.run([sys.executable, str(script), json.dumps(request)], env=env, check=True, timeout=10)
    assert json.loads(output.read_text())[0]["text"] == "Offline fixture."
