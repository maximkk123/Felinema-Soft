"""Verified offline ASR cache and cancellable, shared-slot inference child.

The persisted model manifest is usable when the model directory was removed;
it authorizes only an exact transcript cache hit, never missing-weight inference.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import sys
import tempfile
import time

from filelock import FileLock, Timeout

from .local_compute import run_local_compute
from .models import Cue
from .providers import ProviderError
from .runtime import atomic_json

WORKER = Path(__file__).with_name("local_asr_worker.py")
REVISION = "faster-whisper-offline-cpu-int8-v1"


def worker_command(request, data_dir):
    # A frozen executable is the application, not a Python interpreter. Use its
    # explicit engine dispatcher so bundled modules and native ASR libs load.
    if getattr(sys, "frozen", False):
        return [sys.executable, "--engine", "local_asr_worker", "--data-dir", str(data_dir), str(request)]
    return [sys.executable, str(WORKER), str(request)]


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()).hexdigest()


def _file_hash(path, ctx):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(4 * 1024 * 1024):
            ctx.check_cancel()
            digest.update(chunk)
    return digest.hexdigest()


def model_manifest(path, ctx):
    from .local_models import _safe_dir, validate_model_path
    path = _safe_dir(Path(path).expanduser())
    receipt = Path(ctx.data_dir) / "cache" / "asr-models" / (_hash(str(path)) + ".json")
    receipt.parent.mkdir(parents=True, exist_ok=True)
    # Different transcripts share this model receipt before their own locks.
    # Serialize readers as well as replacements: Windows readers can deny delete.
    lock = FileLock(str(receipt.with_suffix(".lock")))
    while True:
        ctx.check_cancel()
        try:
            lock.acquire(timeout=0)
            break
        except Timeout:
            time.sleep(.1)
    try:
        if not path.exists():
            try:
                previous = json.loads(receipt.read_text(encoding="utf-8"))
                if previous["path"] == str(path) and _hash(previous["files"]) == previous["sha256"]:
                    return previous
            except (OSError, ValueError, KeyError, TypeError):
                pass
            validate_model_path(path)
        validate_model_path(path)
        files = [{"path": str(item.relative_to(path)), "sha256": _file_hash(item, ctx), "bytes": item.stat().st_size}
                 for item in sorted(path.rglob("*")) if item.is_file()]
        manifest = {"path": str(path), "files": files, "sha256": _hash(files)}
        atomic_json(receipt, manifest)
        return manifest
    finally:
        lock.release()


def _validated(rows):
    if not isinstance(rows, list):
        raise ValueError("ASR result must be an array of timestamped cues")
    result = [Cue.model_validate(row).model_dump() for row in rows]
    if any(right["start"] < left["start"] for left, right in zip(result, result[1:])):
        raise ValueError("ASR timestamps are not ordered")
    return result


def _assert_inputs_unchanged(audio, model_path, identity, ctx):
    # Admission and inference can be long. Never associate the answer with an
    # identity measured before the wait if a user's files changed meanwhile.
    if _file_hash(audio, ctx) != identity["audio_sha256"]:
        raise ValueError("Исходное аудио изменилось во время распознавания или ожидания; результат не использован")
    if model_manifest(model_path, ctx)["sha256"] != identity["model_sha256"]:
        raise ValueError("Файлы модели ASR изменились во время распознавания или ожидания; результат не использован")


def _recover_completed_attempt(directory, identity, ctx):
    """Only a child's committed proof permits adoption after a parent crash.

    Absence of a completion proof is not evidence that inference stopped. Do
    not resubmit: an orphan can still hold its inherited compute-slot lease.
    """
    pending = []
    prefix = "asr-" + _hash(identity) + "-"
    for attempt in sorted(directory.glob("asr-*")):
        ctx.check_cancel()
        named_for_input = attempt.name.startswith(prefix)
        if named_for_input:
            pending.append(attempt)
        if not attempt.is_dir() or attempt.is_symlink():
            continue
        request_path = attempt / "request.json"
        try:
            if request_path.is_symlink():
                continue
            request = json.loads(request_path.read_text(encoding="utf-8"))
            if request.get("identity") != identity:
                continue
        except (OSError, ValueError, AttributeError):
            continue
        if not named_for_input:
            pending.append(attempt)
        result, completed = attempt / "result.json", attempt / "completed.json"
        try:
            if request.get("completion_protocol") != 1 or request.get("output") != str(result) or request.get("completion") != str(completed):
                continue
            if result.is_symlink() or completed.is_symlink():
                continue
            proof = json.loads(completed.read_text(encoding="utf-8"))
            if proof.get("status") != "completed" or proof.get("request_sha256") != _hash(request) or proof.get("identity") != identity:
                continue
            rows = _validated(json.loads(result.read_text(encoding="utf-8")))
            if proof.get("result_sha256") != _file_hash(result, ctx) or proof.get("cues_sha256") != _hash(rows):
                continue
            if proof.get("inputs_verified_after_inference") is not True:
                continue
            return rows, attempt.name
        except (OSError, ValueError, TypeError, KeyError, AttributeError):
            continue
    if pending:
        raise ProviderError("Предыдущая локальная ASR-операция ещё не имеет проверенного завершения. "
                            "Повторный инференс не запущен: дочерний процесс мог продолжить работу после аварии. "
                            "Дождитесь его завершения и повторите чтение; незавершённые материалы сохранены: " + str(pending[0]))
    return None


def transcribe_cached(audio, model_path, *, language, ctx):
    """Both production ASR entry points use this path; no downloads/fallback."""
    ctx.check_cancel()
    audio = Path(audio)
    manifest = model_manifest(model_path, ctx)
    identity = {"adapter": REVISION, "audio_sha256": _file_hash(audio, ctx), "model_sha256": manifest["sha256"],
                "language": None if language in ("", "auto", None) else language,
                "device": "cpu", "compute_type": "int8", "cpu_threads": 2,
                "word_timestamps": True, "vad_filter": True, "condition_on_previous_text": False}
    directory = Path(ctx.data_dir) / "cache" / "asr-v3"
    directory.mkdir(parents=True, exist_ok=True)
    key = _hash(identity)
    receipt = directory / (key + ".json")
    lock = FileLock(str(directory / (key + ".lock")))
    while True:
        (getattr(ctx, "check_pause", None) or ctx.check_cancel)()
        try:
            lock.acquire(timeout=0)
            break
        except Timeout:
            time.sleep(.1)
    try:
        _assert_inputs_unchanged(audio, model_path, identity, ctx)
        if receipt.is_file():
            try:
                cached = json.loads(receipt.read_text(encoding="utf-8"))
                rows = _validated(cached["cues"])
                if cached["identity"] == identity and cached["cues_sha256"] == _hash(rows):
                    ctx.log("asr", "Повторно использована проверенная локальная расшифровка без запуска модели")
                    return rows
            except (OSError, ValueError, KeyError, TypeError):
                pass
        recovered = _recover_completed_attempt(directory, identity, ctx)
        if recovered is not None:
            rows, attempt = recovered
            _assert_inputs_unchanged(audio, model_path, identity, ctx)
            atomic_json(receipt, {"identity": identity, "cues": rows, "cues_sha256": _hash(rows),
                                  "provider": "local_faster_whisper", "external_api_cost_usd": 0,
                                  "recovered_from_completed_attempt": attempt})
            ctx.log("asr", "Восстановлена проверенная расшифровка после аварии родителя; модель повторно не запущена")
            return rows
        from .local_models import validate_model_path
        validate_model_path(Path(manifest["path"]))
        if importlib.util.find_spec("faster_whisper") is None:
            raise ProviderError("Локальное ASR требует faster-whisper. Установите ASR runtime либо импортируйте SRT/ASS; облачной замены нет.")
        ctx.progress(0, "asr", "Распознавание речи локальной моделью")
        with tempfile.TemporaryDirectory(prefix="asr-" + key + "-", dir=directory) as temporary:
            request, result = Path(temporary) / "request.json", Path(temporary) / "result.json"
            atomic_json(request, {"audio": str(audio.absolute()), "manifest": manifest, "identity": identity, "output": str(result),
                                  "completion": str(Path(temporary) / "completed.json"), "completion_protocol": 1})
            run_local_compute(ctx, worker_command(request, ctx.data_dir), stage="local_asr", timeout=21600)
            ctx.check_cancel()
            rows = _validated(json.loads(result.read_text(encoding="utf-8")))
            _assert_inputs_unchanged(audio, model_path, identity, ctx)
            atomic_json(receipt, {"identity": identity, "cues": rows, "cues_sha256": _hash(rows),
                                  "provider": "local_faster_whisper", "external_api_cost_usd": 0})
            return rows
    finally:
        lock.release()
