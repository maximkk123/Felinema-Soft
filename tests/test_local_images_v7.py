"""Offline contract fixtures; tiny tensor files are not trained image weights."""
import hashlib
import json
import os
from pathlib import Path
import struct
import sys
import threading
import time
import venv

from fastapi.testclient import TestClient
from PIL import Image
import pytest
import psutil

from studio.api import create_app
from studio import local_images as images
from studio.runtime import Cancelled, JobContext, atomic_json


def weights(path):
    header = json.dumps({"fixture": {"dtype": "U8", "shape": [1], "data_offsets": [0, 1]}}).encode()
    path.write_bytes(struct.pack("<Q", len(header)) + header + b"\0")


@pytest.fixture
def snapshot(tmp_path):
    root = tmp_path / "snapshot"
    index = {"_class_name": "StableDiffusionPipeline", "unet": ["diffusers", "UNet2DConditionModel"],
             "vae": ["diffusers", "AutoencoderKL"], "text_encoder": ["transformers", "CLIPTextModel"],
             "tokenizer": ["transformers", "CLIPTokenizer"], "scheduler": ["diffusers", "PNDMScheduler"],
             "safety_checker": [None, None], "feature_extractor": [None, None]}
    atomic_json(root / "model_index.json", index)
    for name in ("unet", "vae", "text_encoder"):
        atomic_json(root / name / "config.json", {"in_channels": 4, "cross_attention_dim": 768} if name == "unet" else {})
        weights(root / name / ("model.safetensors" if name == "text_encoder" else "diffusion_pytorch_model.safetensors"))
    atomic_json(root / "tokenizer/vocab.json", {})
    atomic_json(root / "tokenizer/tokenizer_config.json", {})
    (root / "tokenizer/merges.txt").write_text("#fixture")
    atomic_json(root / "scheduler/scheduler_config.json", {})
    return root


@pytest.fixture
def connected(snapshot, tmp_path, monkeypatch):
    monkeypatch.setattr(images, "_runtime", lambda settings: {"ready": True, "errors": [], "runtime_fingerprint": "b" * 64, "fixture": True})
    report = images.connect_local_image(tmp_path, {"python": sys.executable, "model_dir": str(snapshot)},
                                       source="local contract fixture", revision="fixture-v1", license_note="test data, no trained weights")
    return images.LocalImageConfig.model_validate(report["settings"])


def context(tmp_path, cancelled=lambda: False):
    return JobContext(tmp_path, "local-image-test", lambda _: None, cancelled, lambda *_: None)


def fixture_worker(tmp_path, monkeypatch, *, bad=False, wait=False):
    script = tmp_path / "fixture_worker.py"
    script.write_text("""import json,os,sys,time
from pathlib import Path
from PIL import Image
r=json.loads(Path(sys.argv[2]).read_text())
Path(r['output']).with_suffix('.pid').write_text(str(os.getpid()))
""" + ("time.sleep(60)\n" if wait else "") + ("Path(r['output']).write_bytes(b'not an image')\n" if bad else "Image.new('RGB',(r['width'],r['height']),(r['seed']%255,50,100)).save(r['output'],'PNG')\n") + "Path(r['report']).write_text(json.dumps({'fixture':True,'neural_inference_verified':False}))\n")
    monkeypatch.setattr(images, "WORKER", script)


def test_explicit_import_hashes_files_and_records_unverified_provenance(snapshot, tmp_path, monkeypatch):
    monkeypatch.setattr(images, "_runtime", lambda settings: {"ready": False, "errors": ["torch missing"]})
    app = create_app(tmp_path / "app")
    with TestClient(app, headers={"X-Felinema": "1"}) as client:
        request = {"settings": {"python": sys.executable, "model_dir": str(snapshot)}, "source": "user supplied", "revision": "revision", "license_note": "own fixture"}
        response = client.post("/api/local-images/import", json=request)
        assert response.status_code == 200, response.text
        report = response.json()
        assert not report["ready"] and not report["inference_verified"]
        assert len(report["settings"]["model_fingerprint"]) == 64
        receipt = tmp_path / "app/models/local-images" / (report["settings"]["model_fingerprint"] + ".json")
        saved = json.loads(receipt.read_text())
        assert saved["provenance_status"] == "user_supplied_not_independently_verified"
        assert all(hashlib.sha256((snapshot / row["path"]).read_bytes()).hexdigest() == row["sha256"] for row in saved["files"])
        assert client.post("/api/local-images/import", json={**request, "license_note": ""}).status_code == 422
        assert not list(snapshot.glob("*manifest*")), "Explicit connection must not rewrite source model files"


@pytest.mark.parametrize("kind", ["pickle", "code", "symlink", "foreign_pipeline", "sdxl", "broken_tensor", "missing_shard", "missing_weights"])
def test_unsafe_or_incomplete_snapshot_rejected_before_runtime(snapshot, tmp_path, monkeypatch, kind):
    if kind == "pickle": (snapshot / "unet/pytorch_model.bin").write_bytes(b"pickle")
    elif kind == "code": (snapshot / "custom.py").write_text("raise AssertionError('must not execute')")
    elif kind == "symlink": (snapshot / "unet/link.json").symlink_to(snapshot / "unet/config.json")
    elif kind == "foreign_pipeline":
        index = json.loads((snapshot / "model_index.json").read_text()); index["_class_name"] = "CustomPipeline"; atomic_json(snapshot / "model_index.json", index)
    elif kind == "sdxl": atomic_json(snapshot / "unet/config.json", {"in_channels": 4, "cross_attention_dim": 2048})
    elif kind == "broken_tensor": (snapshot / "unet/diffusion_pytorch_model.safetensors").write_bytes(b"invalid")
    elif kind == "missing_shard": atomic_json(snapshot / "unet/diffusion_pytorch_model.safetensors.index.json", {"weight_map": {"x": "absent.safetensors"}})
    else: (snapshot / "unet/diffusion_pytorch_model.safetensors").unlink()
    monkeypatch.setattr(images, "_runtime", lambda _: pytest.fail("Rejected models must not execute runtime"))
    with pytest.raises((ValueError, struct.error)):
        images.connect_local_image(tmp_path, {"python": sys.executable, "model_dir": str(snapshot)}, source="fixture", revision="1", license_note="fixture")


def test_references_and_dimensions_rejected_before_any_runtime(connected, monkeypatch):
    monkeypatch.setattr(images, "_runtime", lambda _: pytest.fail("Structural failures must not execute runtime"))
    for width, height, references in [(512, 512, ["reference.png"]), (1280, 720, []), (511, 512, [])]:
        report = images.local_image_preflight(connected, width=width, height=height, references=references)
        assert not report["ready"] and report["errors"]


def test_changed_bytes_and_changed_runtime_require_reconnection(connected, snapshot, monkeypatch):
    original = (snapshot / "tokenizer/merges.txt").read_bytes()
    (snapshot / "tokenizer/merges.txt").write_bytes(original + b"changed")
    report = images.local_image_preflight(connected, width=512, height=512)
    assert not report["ready"] and "изменились" in " ".join(report["errors"])
    (snapshot / "tokenizer/merges.txt").write_bytes(original)
    monkeypatch.setattr(images, "_runtime", lambda _: {"ready": True, "errors": [], "runtime_fingerprint": "c" * 64})
    report = images.local_image_preflight(connected, width=512, height=512)
    assert not report["ready"] and "Среда" in " ".join(report["errors"])


def test_decoded_image_cache_survives_model_and_python_removal(connected, snapshot, tmp_path, monkeypatch):
    fixture_worker(tmp_path, monkeypatch)
    output = tmp_path / "first.png"
    report = images.generate_local_image(connected, "A gate.", output, context(tmp_path), width=256, height=256, seed=42, scene_id="scene-001")
    assert report["runtime"]["fixture"] and not report["cache_reused"]
    with Image.open(output) as image: assert image.size == (256, 256)
    changed = connected.model_copy(update={"python": "/missing/python", "model_dir": "/missing/model"})
    monkeypatch.setattr(images, "_runtime", lambda _: pytest.fail("Cache replay must not touch runtime"))
    monkeypatch.setattr(images, "inspect_model", lambda *args, **kwargs: pytest.fail("Cache replay must not inspect weights"))
    from studio.local_compute import local_compute_slot
    with local_compute_slot(context(tmp_path), stage="other-model"):
        repeated = images.generate_local_image(changed, "A gate.", tmp_path / "second.png", context(tmp_path), width=256, height=256, seed=42, scene_id="scene-002")
    assert repeated["cache_reused"] and (tmp_path / "second.png").read_bytes() == output.read_bytes()
    assert not (tmp_path / "operations.sqlite3").exists()


def test_corrupt_generated_image_preserves_existing_output(connected, tmp_path, monkeypatch):
    fixture_worker(tmp_path, monkeypatch, bad=True)
    output = tmp_path / "output.png"
    Image.new("RGB", (256, 256), "blue").save(output)
    original = output.read_bytes()
    with pytest.raises(OSError):
        images.generate_local_image(connected, "Gate.", output, context(tmp_path), width=256, height=256, seed=1, scene_id="scene")
    assert output.read_bytes() == original
    assert not list((tmp_path / "cache/local-images").glob("*.json"))


def test_image_waits_for_other_local_model_and_cancels_before_child(connected, tmp_path, monkeypatch):
    import concurrent.futures
    from studio.local_compute import local_compute_slot
    cancelled = threading.Event()
    ctx = context(tmp_path, cancelled.is_set)
    monkeypatch.setattr(ctx, "run", lambda *args, **kwargs: pytest.fail("Waiting image must not start another model"))
    def generate():
        with pytest.raises(Cancelled):
            images.generate_local_image(connected, "A gate.", tmp_path / "blocked.png", ctx, width=256, height=256, seed=5, scene_id="scene-001")
    with local_compute_slot(context(tmp_path), stage="local_ltx"):
        with concurrent.futures.ThreadPoolExecutor() as pool:
            future = pool.submit(generate)
            deadline = time.monotonic() + 4
            while not list((tmp_path / "cache/local-compute").glob("*.wait")) and time.monotonic() < deadline:
                time.sleep(.02)
            cancelled.set()
            future.result(timeout=3)
    assert not (tmp_path / "blocked.png").exists()
    assert not list((tmp_path / "cache/local-images").glob("*.json"))


def test_cancellation_terminates_real_child_without_publishing_image(connected, tmp_path, monkeypatch):
    fixture_worker(tmp_path, monkeypatch, wait=True)
    cancelled = threading.Event()
    def stop_when_running():
        deadline = time.monotonic() + 10
        while time.monotonic() < deadline:
            files = list((tmp_path / "cache/local-images").glob("local-image-*/image.pid"))
            if files:
                pid.append(int(files[0].read_text())); cancelled.set(); return
            time.sleep(.05)
    pid = []
    thread = threading.Thread(target=stop_when_running)
    thread.start()
    try:
        with pytest.raises(Cancelled):
            images.generate_local_image(connected, "Gate.", tmp_path / "output.png", context(tmp_path, cancelled.is_set), width=256, height=256, seed=1, scene_id="scene")
    finally: thread.join(timeout=12)
    assert pid and not (tmp_path / "output.png").exists()
    assert not psutil.pid_exists(pid[0]), 'Cancelled image worker is still running'


def test_actual_worker_missing_dependencies_never_downloads(tmp_path):
    venv.EnvBuilder(with_pip=False).create(tmp_path / "empty-runtime")
    python = tmp_path / "empty-runtime" / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    report = images._runtime(images.LocalImageConfig(python=str(python)))
    assert not report["ready"] and "ModuleNotFoundError" in " ".join(report["errors"])
    assert not report.get("downloads_automatic", False)
