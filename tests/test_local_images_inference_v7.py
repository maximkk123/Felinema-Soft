"""Opt-in actual Diffusers CPU inference with locally built random tiny tensors."""
import json
import os
from pathlib import Path
import shutil
import subprocess

from PIL import Image
import pytest

from studio.local_images import LocalImageConfig, connect_local_image, generate_local_image
from studio.runtime import JobContext, atomic_json

RUNTIME = os.environ.get("FELINEMA_LOCAL_IMAGE_PYTHON", "")
pytestmark = pytest.mark.skipif(not RUNTIME, reason="Optional isolated Diffusers runtime required; no automatic package/model download")


def test_actual_offline_diffusers_load_inference_and_keyless_cache(tmp_path, monkeypatch):
    model = tmp_path / "random-untrained-sd15"
    builder = Path(__file__).parent / "fixtures/build_tiny_sd15.py"
    subprocess.run([RUNTIME, "-I", str(builder), str(model)], check=True, capture_output=True, timeout=120)
    connected = connect_local_image(tmp_path, LocalImageConfig(python=RUNTIME, model_dir=str(model), steps=2, cpu_threads=2),
                                    source="locally constructed random test tensors", revision="fixture-seed31415-v1", license_note="test fixture only; not a trained checkpoint")
    assert connected["ready"] and not connected["inference_verified"]
    settings = LocalImageConfig.model_validate(connected["settings"])
    ctx = JobContext(tmp_path, "actual-random-cpu", lambda _: None, lambda: False, lambda *_: None)
    output = tmp_path / "random-untrained-cpu.png"
    result = generate_local_image(settings, "A gate.", output, ctx, width=256, height=256, seed=42, scene_id="gate")
    assert result["runtime"]["inference_verified"] and not result["cache_reused"]
    assert result["provider"] == "local_diffusers" and result["accounted_estimate_usd"] == 0
    with Image.open(output) as image:
        assert image.size == (256, 256)
        assert len(set(image.convert("RGB").getdata())) > 100
    replay = generate_local_image(settings.model_copy(update={"python": "/absent/runtime", "model_dir": "/absent/weights"}), "A gate.", tmp_path / "replayed.png", ctx, width=256, height=256, seed=42, scene_id="gate")
    assert replay["cache_reused"] and replay["sha256"] == result["sha256"]
    evidence = os.environ.get("FELINEMA_LOCAL_IMAGE_EVIDENCE")
    if evidence:
        destination = Path(evidence)
        destination.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(output, destination / output.name)
        atomic_json(destination / "random-untrained-inference.json", {"scope": "Actual CPU Diffusers loading and inference using random, untrained local test tensors; no trained-model quality claim", "source": "tests/fixtures/build_tiny_sd15.py", "model_fingerprint": settings.model_fingerprint, "runtime_fingerprint": settings.runtime_fingerprint, "result": {**result, "path": output.name}, "cache_after_weights_runtime_removal": replay["cache_reused"], "external_api_calls": 0, "model_downloads": 0})
