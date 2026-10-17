"""Packaged worker dispatch and standalone source-resource checks."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from desktop import app
from studio import local_asr, local_images
from studio.runtime import atomic_json
from test_local_asr_compute_v7 import context, material


def test_frozen_asr_command_selects_internal_engine_and_preserves_request(tmp_path, monkeypatch):
    request, data = tmp_path / "request with spaces.json", tmp_path / "data with spaces"
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(tmp_path / "Felinema.exe"))
    command = local_asr.worker_command(request, data)
    assert command == [sys.executable, "--engine", "local_asr_worker", "--data-dir", str(data), str(request)]
    recorded = []
    monkeypatch.setattr(app, "configure_environment", lambda _: None)
    monkeypatch.setattr(app, "configure_logging", lambda *args: None)
    monkeypatch.setattr(app.runpy, "run_module", lambda name, run_name: recorded.append((name, run_name, list(sys.argv))))
    monkeypatch.setattr(sys, "argv", ["Felinema.exe"])
    assert app.main(command[1:]) == 0
    assert recorded == [("studio.local_asr_worker", "__main__", ["studio.local_asr_worker", str(request)])]


def test_desktop_asr_dispatch_runs_actual_worker_and_commits_result(tmp_path):
    model, audio = material(tmp_path)
    data = tmp_path / "desktop data"
    ctx = context(data)
    manifest = local_asr.model_manifest(model, ctx)
    result, completion = tmp_path / "result.json", tmp_path / "completed.json"
    request = {"manifest": manifest, "audio": str(audio),
               "identity": {"language": "ru", "audio_sha256": local_asr._file_hash(audio, ctx)},
               "output": str(result), "completion": str(completion), "completion_protocol": 1}
    request_path = tmp_path / "request with spaces.json"
    atomic_json(request_path, request)
    script = tmp_path / "desktop_asr_contract.py"
    script.write_text('''
import sys, types
from desktop.app import main
class Model:
    def __init__(self, path, **kw):
        assert kw['local_files_only'] is True
    def transcribe(self, path, **kw):
        return iter([types.SimpleNamespace(start=0., end=1., text='Desktop ASR fixture.', words=[])]), None
sys.modules['faster_whisper'] = types.SimpleNamespace(WhisperModel=Model)
assert main(['--engine', 'local_asr_worker', '--data-dir', sys.argv[1], sys.argv[2]]) == 0
''')
    env = os.environ.copy()
    env["PYTHONPATH"] = str(Path(__file__).resolve().parents[1])
    subprocess.run([sys.executable, str(script), str(data), str(request_path)], env=env, check=True, timeout=10)
    rows = json.loads(result.read_text())
    proof = json.loads(completion.read_text())
    assert rows[0]["text"] == "Desktop ASR fixture."
    assert proof["request_sha256"] == local_asr._hash(request)
    assert proof["result_sha256"] == local_asr._file_hash(result, ctx)
    assert proof["inputs_verified_after_inference"] is True


def test_external_image_worker_source_executes_isolated_from_checkout(tmp_path):
    # Mirror the resource destination used by PyInstaller. The worker must be
    # executable by an external -I Python with no studio package on sys.path.
    bundled = tmp_path / "_internal" / "studio"
    bundled.mkdir(parents=True)
    worker = bundled / local_images.WORKER.name
    shutil.copyfile(local_images.WORKER, worker)
    result = subprocess.run([sys.executable, "-I", str(worker)], cwd=tmp_path,
                            capture_output=True, text=True, timeout=10)
    assert result.returncode == 1
    report = json.loads(result.stdout)
    assert report["downloads_automatic"] is False
    assert report["errors"] == ["ValueError: Unsupported local image worker operation"]
    assert "ModuleNotFoundError" not in result.stderr
