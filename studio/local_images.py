"""Explicit, offline Stable Diffusion image model connection and execution.

Import records local bytes, not a claim of provenance or a successful inference.
No code path downloads models, installs packages, or invokes a cloud fallback.
"""
from __future__ import annotations

from .processes import run as run_process

import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import struct
import subprocess
import tempfile
from typing import Literal

from fastapi import Body
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from .runtime import atomic_json, redact

ADAPTER_REVISION = "sd15-safetensors-offline-v1"
WORKER = Path(__file__).with_name("local_image_worker.py")


class LocalImageConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    python: str = Field("", max_length=2000)
    model_dir: str = Field("", max_length=2000)
    model_fingerprint: str = Field("", pattern=r"^(|[a-f0-9]{64})$")
    runtime_fingerprint: str = Field("", pattern=r"^(|[a-f0-9]{64})$")
    device: Literal["cpu", "cuda"] = "cpu"
    steps: int = Field(20, ge=1, le=100, strict=True)
    guidance_scale: float = Field(7.5, ge=0, le=30)
    negative_prompt: str = Field("", max_length=4000)
    cpu_threads: int = Field(4, ge=1, le=32, strict=True)
    timeout_seconds: int = Field(3600, ge=30, le=14400, strict=True)


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _file_hash(path, check=None):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        while data := stream.read(4 * 1024 * 1024):
            if check:
                check()
            digest.update(data)
    return digest.hexdigest()


def _safetensors(path):
    """Validate envelope/offsets without executing pickle or importing ML packages."""
    size = path.stat().st_size
    with path.open("rb") as stream:
        length = struct.unpack("<Q", stream.read(8))[0] if size >= 8 else 0
        if not 2 <= length <= min(16 * 1024 * 1024, size - 8):
            raise ValueError("Некорректный заголовок safetensors: " + path.name)
        header = json.loads(stream.read(length))
    if not isinstance(header, dict) or not any(key != "__metadata__" for key in header):
        raise ValueError("Пустые веса safetensors: " + path.name)
    ranges = []
    widths = {"F64": 8, "F32": 4, "F16": 2, "BF16": 2, "I64": 8, "I32": 4, "I16": 2, "I8": 1, "U8": 1, "BOOL": 1}
    for key, item in header.items():
        if key == "__metadata__":
            continue
        if not isinstance(item, dict) or item.get("dtype") not in widths:
            raise ValueError("Неподдерживаемый dtype safetensors: " + path.name)
        shape, offsets = item.get("shape"), item.get("data_offsets")
        if not isinstance(shape, list) or not all(type(n) is int and n >= 0 for n in shape) or not isinstance(offsets, list) or len(offsets) != 2 or not all(type(n) is int for n in offsets):
            raise ValueError("Некорректные tensor offsets/shape: " + path.name)
        expected = widths[item["dtype"]]
        for dimension in shape:
            expected *= dimension
        start, end = offsets
        if not 0 <= start <= end <= size - 8 - length or end - start != expected:
            raise ValueError("Размер tensor не соответствует файлу: " + path.name)
        ranges.append((start, end))
    previous = 0
    for start, end in sorted(ranges):
        if start != previous:
            raise ValueError("Разрыв или перекрытие tensor data: " + path.name)
        previous = end
    if previous != size - 8 - length:
        raise ValueError("Лишние данные после tensors: " + path.name)


def inspect_model(model_dir, *, check=None):
    if not str(model_dir).strip():
        raise ValueError("Подключите папку локальной модели Stable Diffusion 1.x.")
    directory = Path(model_dir).expanduser().absolute()
    if not directory.is_dir() or directory.is_symlink():
        raise ValueError("Папка локальной модели отсутствует или является символической ссылкой.")
    for path in [directory, *directory.parents]:
        if path.is_symlink():
            raise ValueError("Путь модели через символическую ссылку не поддерживается.")
    index_path = directory / "model_index.json"
    if not index_path.is_file() or index_path.is_symlink():
        raise ValueError("Нет model_index.json Diffusers snapshot.")
    index = json.loads(index_path.read_text(encoding="utf-8"))
    expected = {"unet": ["diffusers", "UNet2DConditionModel"], "vae": ["diffusers", "AutoencoderKL"],
                "text_encoder": ["transformers", "CLIPTextModel"], "tokenizer": ["transformers", "CLIPTokenizer"]}
    if index.get("_class_name") != "StableDiffusionPipeline" or any(index.get(key) != value for key, value in expected.items()):
        raise ValueError("Поддерживается только стандартный StableDiffusionPipeline с CLIP, UNet и AutoencoderKL; custom code запрещён.")
    scheduler = index.get("scheduler", [])
    if len(scheduler) != 2 or scheduler[0] != "diffusers" or scheduler[1] not in {"PNDMScheduler", "DDIMScheduler", "EulerDiscreteScheduler", "EulerAncestralDiscreteScheduler", "LMSDiscreteScheduler", "DPMSolverMultistepScheduler"}:
        raise ValueError("Неподдерживаемый scheduler модели.")
    allowed_components = {*expected, "scheduler", "safety_checker", "feature_extractor"}
    for key, value in index.items():
        if key.startswith("_") or key == "requires_safety_checker":
            continue
        if key == "image_encoder" and value in (None, [None, None]):
            continue
        if key not in allowed_components:
            raise ValueError("Неизвестный компонент pipeline: " + key)
    if index.get("safety_checker") not in (None, [None, None], ["stable_diffusion", "StableDiffusionSafetyChecker"]):
        raise ValueError("Неподдерживаемый safety checker.")
    if index.get("feature_extractor") not in (None, [None, None], ["transformers", "CLIPImageProcessor"], ["transformers", "CLIPFeatureExtractor"]):
        raise ValueError("Неподдерживаемый feature extractor.")
    required = ["model_index.json", "unet/config.json", "vae/config.json", "text_encoder/config.json", "scheduler/scheduler_config.json", "tokenizer/vocab.json", "tokenizer/merges.txt", "tokenizer/tokenizer_config.json"]
    if index.get("safety_checker") == ["stable_diffusion", "StableDiffusionSafetyChecker"]:
        required += ["safety_checker/config.json", "feature_extractor/preprocessor_config.json"]
    all_files = []
    for path in sorted(directory.rglob("*")):
        if check:
            check()
        if path.is_symlink():
            raise ValueError("Импортируйте обычные файлы, а не ссылки: " + path.relative_to(directory).as_posix())
        if not path.is_file():
            continue
        relative = path.relative_to(directory).as_posix()
        if path.suffix.lower() in {".py", ".pyc", ".bin", ".pt", ".pth", ".ckpt", ".pkl", ".pickle"}:
            raise ValueError("Snapshot содержит исполняемый код или pickle-веса: " + relative)
        if relative == "model_index.json" or relative.split("/")[0] in allowed_components:
            if path.suffix.lower() not in {".json", ".txt", ".safetensors"}:
                raise ValueError("Неожиданный файл компонента: " + relative)
            if path.suffix == ".safetensors":
                _safetensors(path)
            all_files.append({"path": relative, "bytes": path.stat().st_size, "sha256": _file_hash(path, check)})
    names = {item["path"] for item in all_files}
    missing = set(required) - names
    components = ["unet", "vae", "text_encoder"] + (["safety_checker"] if "safety_checker/config.json" in required else [])
    for component in components:
        canonical = "model.safetensors" if component in {"text_encoder", "safety_checker"} else "diffusion_pytorch_model.safetensors"
        if f"{component}/{canonical}" not in names and f"{component}/{canonical}.index.json" not in names:
            missing.add(f"{component}/{canonical} (или sharded index)")
        for row in [item for item in all_files if item["path"].startswith(component + "/") and item["path"].endswith(".index.json")]:
            mapping = json.loads((directory / row["path"]).read_text()).get("weight_map", {})
            if not mapping or any(not isinstance(name, str) or "/" in name or "\\" in name or not name.endswith(".safetensors") for name in mapping.values()):
                raise ValueError("Некорректный индекс safetensors shards.")
            missing.update(f"{component}/{name}" for name in mapping.values() if f"{component}/{name}" not in names)
    if missing:
        raise ValueError("Snapshot неполный: " + ", ".join(sorted(missing)))
    unet = json.loads((directory / "unet/config.json").read_text())
    if unet.get("in_channels") != 4 or unet.get("cross_attention_dim") != 768:
        raise ValueError("Поддерживается SD 1.x text-to-image UNet (4 входных канала, CLIP 768); SDXL/inpainting требуют другого адаптера.")
    manifest = {"adapter": ADAPTER_REVISION, "pipeline": "StableDiffusionPipeline", "files": all_files}
    return {**manifest, "model_fingerprint": _hash(manifest), "model_dir": str(directory), "weight_bytes": sum(item["bytes"] for item in all_files if item["path"].endswith(".safetensors"))}


def local_image_identity(settings):
    settings = LocalImageConfig.model_validate(settings)
    if not settings.model_fingerprint:
        raise ValueError("Сначала подключите модель и сохраните SHA-256 её manifest.")
    return {"provider": "local_diffusers", "adapter": ADAPTER_REVISION, "model_fingerprint": settings.model_fingerprint,
            "runtime_fingerprint": settings.runtime_fingerprint, "device": settings.device, "steps": settings.steps,
            "guidance_scale": settings.guidance_scale, "negative_prompt": settings.negative_prompt,
            "scheduler": "DDIMScheduler", "dtype": "float32", "cpu_threads": settings.cpu_threads}


def _runtime(settings):
    if not settings.python or not Path(settings.python).is_file():
        return {"ready": False, "errors": ["Выберите существующий Python с torch, diffusers, transformers и safetensors."]}
    try:
        result = run_process([settings.python, "-I", str(WORKER), "--probe", settings.device], capture_output=True, timeout=45, check=False)
        report = json.loads(result.stdout.decode().splitlines()[-1])
        if result.returncode and not report.get("errors"):
            report.update(ready=False, errors=["Изолированная среда недоступна."])
        return report
    except (OSError, ValueError, IndexError, subprocess.TimeoutExpired):
        return {"ready": False, "errors": ["Не удалось проверить изолированный Python для локальных изображений."]}


def local_image_preflight(settings, *, width, height, references=None, require_runtime=True):
    settings = LocalImageConfig.model_validate(settings)
    errors, identity = [], None
    if references:
        errors.append("Локальный SD 1.x адаптер не поддерживает референсы; удалите их явно или выберите поддерживаемый генератор.")
    if not all(type(value) is int and 256 <= value <= 768 and value % 8 == 0 for value in (width, height)):
        errors.append("Локальные изображения: каждая сторона 256–768 пикселей и кратна 8; размер не изменяется автоматически.")
    try:
        identity = local_image_identity(settings)
    except ValueError as exc:
        errors.append(str(exc))
    runtime = None
    if require_runtime and not errors:
        try:
            actual = inspect_model(settings.model_dir)
            if actual["model_fingerprint"] != settings.model_fingerprint:
                errors.append("Файлы модели изменились после подключения. Проверьте источник и подключите модель заново.")
        except (OSError, ValueError, struct.error) as exc:
            errors.append(str(exc))
        if not errors:
            runtime = _runtime(settings)
            errors.extend(runtime.get("errors", []))
            if runtime.get("ready") and runtime.get("runtime_fingerprint") != settings.runtime_fingerprint:
                errors.append("Среда модели изменилась или не подключена: повторите подключение Python и модели.")
    return {"ready": not errors, "errors": errors, "warnings": ["Внешние API не используются. Время, RAM и художественное качество требуют отдельной проверки реального инференса."],
            "identity": identity, "runtime": runtime, "inference_verified": False, "runtime_checked": require_runtime, "downloads_automatic": False, "api_cost_usd": 0}


def connect_local_image(directory, settings, *, source, revision, license_note):
    settings = LocalImageConfig.model_validate(settings)
    manifest = inspect_model(settings.model_dir)
    runtime = _runtime(settings)
    updated = settings.model_copy(update={"model_dir": manifest["model_dir"], "model_fingerprint": manifest["model_fingerprint"], "runtime_fingerprint": runtime.get("runtime_fingerprint", "")})
    receipt = {**manifest, "source": source, "revision": revision, "license_note": license_note,
               "provenance_status": "user_supplied_not_independently_verified", "runtime": runtime, "inference_verified": False}
    atomic_json(Path(directory) / "models" / "local-images" / (manifest["model_fingerprint"] + ".json"), receipt)
    return {"settings": updated.model_dump(), "manifest": receipt, "ready": bool(runtime.get("ready")), "inference_verified": False,
            "errors": runtime.get("errors", []), "downloads_automatic": False}


def _image_valid(path, width, height):
    with Image.open(path) as image:
        if image.format != "PNG" or image.size != (width, height):
            raise ValueError("Локальный генератор вернул неверные формат или размеры изображения.")
        image.verify()
    with Image.open(path) as image:
        image.load()


def local_image_request_identity(settings, prompt, *, width, height, seed, references=None):
    """Exact cache identity, usable before inference or after runtime removal."""
    structural = local_image_preflight(settings, width=width, height=height, references=references, require_runtime=False)
    if structural["errors"]:
        raise ValueError(" ".join(structural["errors"]))
    if not isinstance(prompt, str) or not prompt.strip() or len(prompt) > 32000:
        raise ValueError("Промпт локального изображения должен содержать 1–32000 символов.")
    if type(seed) is not int or not 0 <= seed < 2**32:
        raise ValueError("Seed должен быть целым числом 0…4294967295.")
    return {**structural["identity"], "prompt": prompt, "width": width, "height": height, "seed": seed}


def local_image_cache_key(identity):
    return _hash(identity)


def recover_local_image(identity, output, ctx, *, scene_id, expected_sha256=None):
    """Copy only an exact, decoded, hash-verified committed cache receipt.

    No runtime/model probe, generator, network call or resource slot is entered.
    A changed destination is preserved and rejected instead of overwritten.
    """
    from .paths import contained_file
    if not isinstance(identity, dict):
        raise ValueError("Нет сохранённой идентичности локального изображения.")
    fields = ("model_fingerprint", "runtime_fingerprint", "device", "steps", "guidance_scale", "negative_prompt", "cpu_threads")
    try:
        settings = LocalImageConfig.model_validate({name: identity[name] for name in fields})
        rebuilt = local_image_request_identity(settings, identity["prompt"], width=identity["width"], height=identity["height"], seed=identity["seed"])
    except KeyError:
        raise ValueError("Сохранённая идентичность локального изображения неполна.") from None
    if identity != rebuilt:
        raise ValueError("Идентичность локального изображения не соответствует адаптеру; автоматическая генерация запрещена.")
    cache = Path(ctx.data_dir) / "cache" / "local-images"
    key = local_image_cache_key(identity)
    cached = contained_file(cache, key + ".png")
    receipt = contained_file(cache, key + ".json")
    metadata = json.loads(receipt.read_text(encoding="utf-8"))
    if not isinstance(metadata, dict) or metadata.get("identity") != identity or metadata.get("provider") != "local_diffusers" or metadata.get("sha256") != _file_hash(cached, ctx.check_cancel):
        raise ValueError("Кэш локального изображения не совпадает с сохранённой идентичностью или SHA-256.")
    if expected_sha256 and metadata["sha256"] != expected_sha256:
        raise ValueError("Хеш кэша локального изображения отличается от уже сохранённого хеша партии.")
    _image_valid(cached, identity["width"], identity["height"])
    output = Path(output)
    if output.is_file():
        if _file_hash(output, ctx.check_cancel) != metadata["sha256"]:
            raise ValueError("Готовый вариант изменён после генерации; восстановление не перезаписывает пользовательские изменения.")
        _image_valid(output, identity["width"], identity["height"])
    else:
        output.parent.mkdir(parents=True, exist_ok=True)
        temporary = output.with_name(output.name + ".part")
        shutil.copyfile(cached, temporary)
        ctx.check_cancel()
        if _file_hash(temporary, ctx.check_cancel) != metadata["sha256"]:
            raise ValueError("Кэш локального изображения изменился во время копирования.")
        _image_valid(temporary, identity["width"], identity["height"])
        os.replace(temporary, output)
    return {**metadata, "path": str(output), "scene_id": scene_id, "cache_reused": True, "recovered_from": "verified_local_image_receipt"}


def generate_local_image(settings, prompt, output, ctx, *, width, height, seed, scene_id, references=None):
    settings = LocalImageConfig.model_validate(settings)
    identity = local_image_request_identity(settings, prompt, width=width, height=height, seed=seed, references=references)
    key = local_image_cache_key(identity)
    cache = Path(ctx.data_dir) / "cache" / "local-images"
    cache.mkdir(parents=True, exist_ok=True)
    from autotube.story import _artifact_lock
    output = Path(output)
    output.parent.mkdir(parents=True, exist_ok=True)
    with _artifact_lock(cache / (key + ".lock"), ctx):
        cached, receipt = cache / (key + ".png"), cache / (key + ".json")
        if cached.is_file() and receipt.is_file():
            metadata = json.loads(receipt.read_text())
            if metadata.get("sha256") == _file_hash(cached, ctx.check_cancel) and metadata.get("identity") == identity:
                _image_valid(cached, width, height)
                temporary = output.with_name(output.name + ".part")
                shutil.copyfile(cached, temporary)
                ctx.check_cancel()
                os.replace(temporary, output)
                return {**metadata, "path": str(output), "scene_id": scene_id, "cache_reused": True}
            raise ValueError("Кэш локального изображения повреждён; автоматическая повторная генерация не выполнялась.")
        status = local_image_preflight(settings, width=width, height=height, references=references)
        if status["errors"]:
            raise ValueError(" ".join(status["errors"]))
        manifest = inspect_model(settings.model_dir, check=ctx.check_cancel)
        with tempfile.TemporaryDirectory(prefix="local-image-", dir=cache) as folder:
            work = Path(folder)
            request, temporary = work / "request.json", work / "image.png"
            atomic_json(request, {"settings": settings.model_dump(), "manifest": manifest, "identity": identity, "prompt": prompt,
                                  "width": width, "height": height, "seed": seed, "output": str(temporary), "report": str(work / "result.json")})
            ctx.log("local_image", f"Локальный SD 1.x: {width}×{height}, {settings.steps} шагов, {settings.device}")
            from .local_compute import run_local_compute
            run_local_compute(ctx, [settings.python, "-I", str(WORKER), "--generate", str(request)],
                              stage="local_image", timeout=settings.timeout_seconds)
            ctx.check_cancel()
            _image_valid(temporary, width, height)
            actual = json.loads((work / "result.json").read_text())
            metadata = {"provider": "local_diffusers", "model": "StableDiffusionPipeline/SD1.x", "path": str(output),
                        "sha256": _file_hash(temporary), "identity": identity, "seed": seed, "scene_id": scene_id,
                        "native_width": width, "native_height": height, "ai_generated": True, "runtime": actual,
                        "accounted_estimate_usd": 0, "billing_confirmed_usd": 0, "cache_reused": False}
            os.replace(temporary, cached)
            atomic_json(receipt, metadata)
            target = output.with_name(output.name + ".part")
            shutil.copyfile(cached, target)
            os.replace(target, output)
            return metadata


class ConnectRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    settings: LocalImageConfig
    source: str = Field(min_length=1, max_length=2000)
    revision: str = Field(min_length=1, max_length=200)
    license_note: str = Field(min_length=1, max_length=2000)


class ProbeRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    settings: LocalImageConfig
    width: int = 512
    height: int = 512


def register_local_images(app, directory):
    @app.post("/api/local-images/import")
    def connect(payload: ConnectRequest):
        return connect_local_image(directory, payload.settings, source=payload.source, revision=payload.revision, license_note=payload.license_note)

    @app.post("/api/local-images/probe")
    def probe(payload: ProbeRequest):
        return local_image_preflight(payload.settings, width=payload.width, height=payload.height)
