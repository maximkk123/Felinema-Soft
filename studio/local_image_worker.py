"""Standalone worker: deliberately importable with Python -I and no app packages."""
from __future__ import annotations
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import socket
import sys
import time


def _offline():
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "TMPDIR", "HOME", "USERPROFILE", "LD_LIBRARY_PATH", "CUDA_VISIBLE_DEVICES"}
    clean = {key: value for key, value in os.environ.items() if key in allowed}
    clean.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1", TOKENIZERS_PARALLELISM="false")
    os.environ.clear()
    os.environ.update(clean)
    def denied(*args, **kwargs):
        raise RuntimeError("Local image worker has no network access; connect a complete local model.")
    socket.create_connection = denied
    socket.socket.connect = denied
    socket.socket.connect_ex = denied


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def probe(device):
    import torch
    from diffusers import StableDiffusionPipeline
    from transformers import CLIPTextModel, CLIPTokenizer
    import safetensors
    versions = {name: importlib.metadata.version(name) for name in ("torch", "diffusers", "transformers", "safetensors", "numpy", "Pillow")}
    versions["python"] = sys.version.split()[0]
    versions["platform"] = sys.platform
    errors = []
    if device == "cuda" and not torch.cuda.is_available():
        errors.append("CUDA недоступна. Выберите CPU явно; автоматического переключения нет.")
    return {"ready": not errors, "errors": errors, "versions": versions, "runtime_fingerprint": _hash(versions), "device": device,
            "cuda_available": torch.cuda.is_available(), "inference_verified": False, "downloads_automatic": False}


def generate(request):
    started = time.monotonic()
    settings = request["settings"]
    status = probe(settings["device"])
    if not status["ready"] or status["runtime_fingerprint"] != settings["runtime_fingerprint"]:
        raise ValueError("Runtime changed since explicit connection: " + "; ".join(status["errors"]))
    directory = Path(settings["model_dir"])
    manifest = request["manifest"]
    identity = {key: manifest[key] for key in ("adapter", "pipeline", "files")}
    if _hash(identity) != settings["model_fingerprint"]:
        raise ValueError("Model manifest does not match the frozen fingerprint")
    for item in manifest["files"]:
        relative = Path(item["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Unsafe model component path")
        path = directory / relative
        if any(parent.is_symlink() for parent in [path, *path.parents]) or path.stat().st_size != item["bytes"]:
            raise ValueError("Model component changed: " + item["path"])
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while chunk := stream.read(4 * 1024 * 1024):
                digest.update(chunk)
        if digest.hexdigest() != item["sha256"]:
            raise ValueError("Model component hash mismatch: " + item["path"])
    import torch
    from diffusers import AutoencoderKL, DDIMScheduler, StableDiffusionPipeline, UNet2DConditionModel
    from transformers import CLIPImageProcessor, CLIPTextModel, CLIPTokenizer
    from diffusers.pipelines.stable_diffusion.safety_checker import StableDiffusionSafetyChecker
    torch.set_num_threads(settings["cpu_threads"])
    kwargs = {"local_files_only": True, "use_safetensors": True, "torch_dtype": torch.float32}
    tokenizer = CLIPTokenizer.from_pretrained(str(directory / "tokenizer"), local_files_only=True)
    limit = min(77, tokenizer.model_max_length)
    for value in (request["prompt"], settings["negative_prompt"]):
        if len(tokenizer(value, truncation=False)["input_ids"]) > limit:
            raise ValueError(f"SD 1.x CLIP prompt exceeds {limit} tokens; shorten it explicitly. No silent truncation.")
    index = json.loads((directory / "model_index.json").read_text())
    safety = index.get("safety_checker") == ["stable_diffusion", "StableDiffusionSafetyChecker"]
    pipeline = StableDiffusionPipeline(
        vae=AutoencoderKL.from_pretrained(str(directory / "vae"), **kwargs),
        text_encoder=CLIPTextModel.from_pretrained(str(directory / "text_encoder"), **kwargs),
        tokenizer=tokenizer,
        unet=UNet2DConditionModel.from_pretrained(str(directory / "unet"), **kwargs),
        scheduler=DDIMScheduler.from_config(json.loads((directory / "scheduler/scheduler_config.json").read_text())),
        safety_checker=StableDiffusionSafetyChecker.from_pretrained(str(directory / "safety_checker"), **kwargs) if safety else None,
        feature_extractor=CLIPImageProcessor.from_pretrained(str(directory / "feature_extractor"), local_files_only=True) if safety else None,
        requires_safety_checker=bool(index.get("requires_safety_checker", safety)),
    )
    pipeline.to(settings["device"])
    pipeline.enable_attention_slicing()
    pipeline.set_progress_bar_config(disable=True)
    def progress(pipe, step, timestep, values):
        print(json.dumps({"step": step + 1, "total": settings["steps"]}), flush=True)
        return values
    with torch.inference_mode():
        result = pipeline(prompt=request["prompt"], negative_prompt=settings["negative_prompt"],
                          width=request["width"], height=request["height"], num_inference_steps=settings["steps"],
                          guidance_scale=settings["guidance_scale"], generator=torch.Generator("cpu").manual_seed(request["seed"]),
                          callback_on_step_end=progress)
    if any(result.nsfw_content_detected or []):
        raise ValueError("Model safety checker rejected the generated image; no replacement or paid fallback was used.")
    result.images[0].save(request["output"], format="PNG")
    Path(request["report"]).write_text(json.dumps({**status, "inference_verified": True, "elapsed_seconds": round(time.monotonic() - started, 3),
                                                   "steps": settings["steps"], "scheduler": "DDIMScheduler", "safety_checker_present": safety}), encoding="utf-8")


if __name__ == "__main__":
    _offline()
    try:
        if len(sys.argv) == 3 and sys.argv[1] == "--probe":
            print(json.dumps(probe(sys.argv[2])))
        elif len(sys.argv) == 3 and sys.argv[1] == "--generate":
            generate(json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")))
        else:
            raise ValueError("Unsupported local image worker operation")
    except Exception as exc:
        detail = f"{type(exc).__name__}: {str(exc)[:1000]}"
        print(json.dumps({"ready": False, "errors": [detail], "downloads_automatic": False}))
        print(detail, file=sys.stderr)
        sys.exit(1)
