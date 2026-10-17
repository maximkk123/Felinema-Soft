"""Internal offline-only ASR child. Executed with a shared inherited compute slot."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import socket
import sys


def offline():
    allowed = {"PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "HOME", "USERPROFILE", "LD_LIBRARY_PATH"}
    clean = {key: value for key, value in os.environ.items() if key in allowed}
    clean.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1", TOKENIZERS_PARALLELISM="false")
    os.environ.clear()
    os.environ.update(clean)
    def denied(*args, **kwargs):
        raise RuntimeError("Local ASR has no network access; install complete local weights explicitly.")
    socket.create_connection = denied
    socket.socket.connect = denied
    socket.socket.connect_ex = denied


def verify_inputs(request):
    from studio.local_models import validate_model_path
    root = validate_model_path(Path(request["manifest"]["path"]))
    if sorted(str(path.relative_to(root)) for path in root.rglob("*") if path.is_file()) != sorted(item["path"] for item in request["manifest"]["files"]):
        raise ValueError("ASR model component list changed before inference")
    for item in request["manifest"]["files"]:
        relative = Path(item["path"])
        if relative.is_absolute() or ".." in relative.parts:
            raise ValueError("Unsafe ASR model component path")
        path = root / relative
        with path.open("rb") as stream:
            digest = hashlib.file_digest(stream, "sha256").hexdigest()
        if path.stat().st_size != item["bytes"] or digest != item["sha256"]:
            raise ValueError("ASR model changed before inference: " + item["path"])
    with Path(request["audio"]).open("rb") as stream:
        if hashlib.file_digest(stream, "sha256").hexdigest() != request["identity"]["audio_sha256"]:
            raise ValueError("ASR audio changed before inference")
    return root


def run(request):
    offline()
    sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
    from studio.local_models import transcribe
    from studio.local_asr import _hash, _validated
    from studio.runtime import atomic_json
    root = verify_inputs(request)
    rows = transcribe(Path(request["audio"]), root, language=request["identity"]["language"])
    verify_inputs(request)
    rows = _validated(rows)
    atomic_json(Path(request["output"]), rows)
    if request.get("completion_protocol") == 1:
        with Path(request["output"]).open("rb") as stream:
            result_hash = hashlib.file_digest(stream, "sha256").hexdigest()
        atomic_json(Path(request["completion"]), {"status": "completed", "identity": request["identity"],
                    "request_sha256": _hash(request), "result_sha256": result_hash, "cues_sha256": _hash(rows),
                    "inputs_verified_after_inference": True})


if __name__ == "__main__":
    run(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8")))
