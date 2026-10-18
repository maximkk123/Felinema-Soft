"""Bounded CPU composition evidence. No network, identity recognition or AI claims."""
from __future__ import annotations

from .processes import run as run_process

from functools import lru_cache
import csv
import hashlib
import io
import json
import os
from pathlib import Path
import shutil
import subprocess

from filelock import FileLock
import numpy as np
from PIL import Image, ImageOps

VERSION = "cpu-composition-v1"
MAX_PIXELS = 40_000_000


def digest(path):
    value = hashlib.sha256()
    with Path(path).open("rb") as file:
        for chunk in iter(lambda: file.read(1024 * 1024), b""):
            value.update(chunk)
    return value.hexdigest()


def _identity(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


@lru_cache(maxsize=1)
def capabilities():
    face = {"available": False, "method": "opencv_haar", "semantic_identity": False}
    try:
        import cv2
        path = Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml"
        if path.is_file():
            face.update(available=True, version=cv2.__version__, weights_sha256=digest(path))
    except ImportError:
        pass
    ocr = {"available": False, "method": "tesseract_tsv", "languages": []}
    executable = shutil.which("tesseract")
    if executable:
        try:
            result = run_process([executable, "--list-langs"], capture_output=True, text=True, timeout=3, check=True)
            lines = result.stdout.splitlines()
            languages = sorted(line.strip() for line in lines[1:] if line.strip().replace("_", "").isalnum())
            folder = lines[0].split('"')[1] if lines and '"' in lines[0] else ""
            trained = {language: digest(Path(folder) / (language + ".traineddata")) for language in languages
                       if (Path(folder) / (language + ".traineddata")).is_file()}
            ocr.update(available="eng" in languages, languages=languages, engine_sha256=digest(executable), traineddata=trained)
        except (OSError, ValueError, subprocess.SubprocessError):
            pass
    return {"version": VERSION, "face": face, "ocr": ocr,
            "geometry": {"available": True, "method": "uniform_border_foreground", "semantic_object_classes": False},
            "api_requests": 0, "requires_gpu": False}


def _box(x, y, width, height, image_width, image_height, padding=.015):
    return [max(0., x / image_width - padding), max(0., y / image_height - padding),
            min(1., (x + width) / image_width + padding), min(1., (y + height) / image_height + padding)]


def _measure(source, available, ctx=None):
    if ctx:
        ctx.check_cancel()
    with Image.open(source) as original:
        if original.width * original.height > MAX_PIXELS:
            raise ValueError("Изображение превышает безопасный предел анализа камеры (40 Мп).")
        orientation = int(original.getexif().get(274, 1))
        image = ImageOps.exif_transpose(original).convert("RGB")
    width, height = image.size
    image.thumbnail((960, 960))
    pixels = np.asarray(image)
    h, w = pixels.shape[:2]
    regions, diagnostics = [], []
    coverage = {"face": "unavailable", "text": "unavailable", "object_semantics": "unavailable"}
    if available["face"]["available"]:
        import cv2
        detector = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
        gray = cv2.cvtColor(pixels, cv2.COLOR_RGB2GRAY)
        boxes, _, margins = detector.detectMultiScale3(gray, scaleFactor=1.1, minNeighbors=5,
                                                       minSize=(28, 28), outputRejectLevels=True)
        coverage["face"] = "frontal_haar_only_not_all_faces"
        for (x, y, bw, bh), margin in zip(boxes, margins):
            # Raw cascade margins are not calibrated probabilities. Low margins
            # do not justify an automated crop, but their regions stay protected.
            regions.append({"kind": "face_candidate", "bbox": _box(x, y, bw, bh, w, h, .04),
                            "confidence": "supported" if float(margin) >= 3 else "uncertain",
                            "score_kind": "haar_margin_not_probability", "score": round(float(margin), 4)})
    if available["ocr"]["available"]:
        encoded = io.BytesIO(); image.save(encoded, format="PNG")
        try:
            result = run_process([shutil.which("tesseract"), "stdin", "stdout", "--psm", "11", "-l", "eng", "tsv"],
                                    input=encoded.getvalue(), capture_output=True, timeout=4, check=True,
                                    env={**os.environ, "OMP_THREAD_LIMIT": "1"})
            groups = {}
            for row in csv.DictReader(io.StringIO(result.stdout.decode("utf-8", "replace")), delimiter="\t"):
                if not row.get("text", "").strip() or float(row.get("conf", -1)) < 55:
                    continue
                x, y, bw, bh = (int(row[key]) for key in ("left", "top", "width", "height"))
                key = tuple(row[key] for key in ("block_num", "par_num", "line_num"))
                groups.setdefault(key, []).append((x, y, x + bw, y + bh))
            for boxes in groups.values():
                x, y = min(b[0] for b in boxes), min(b[1] for b in boxes)
                right, bottom = max(b[2] for b in boxes), max(b[3] for b in boxes)
                regions.append({"kind": "text_candidate", "bbox": _box(x, y, right-x, bottom-y, w, h),
                                "confidence": "supported_geometry", "score_kind": "ocr_word_threshold_55_not_semantic", "word_count": len(boxes)})
            coverage["text"] = "english_ocr_only_other_scripts_unverified"
        except (OSError, ValueError, KeyError, subprocess.SubprocessError):
            coverage["text"] = "failed_or_timed_out"
            diagnostics.append("OCR не завершён: неизвестные надписи не считаются отсутствующими.")
    # Language-independent geometric evidence for charts/text/objects against a
    # nearly uniform border. This is intentionally not general scene semantics.
    border = np.concatenate((pixels[:2].reshape(-1, 3), pixels[-2:].reshape(-1, 3),
                             pixels[:, :2].reshape(-1, 3), pixels[:, -2:].reshape(-1, 3))).astype(float)
    background = np.median(border, axis=0)
    uniform = float(np.percentile(np.max(np.abs(border-background), axis=1), 90)) <= 18
    if uniform:
        foreground = np.max(np.abs(pixels.astype(float)-background), axis=2) > 35
        ys, xs = np.nonzero(foreground)
        if len(xs) > max(20, w*h*.001):
            bbox = _box(int(xs.min()), int(ys.min()), int(xs.max()-xs.min()+1), int(ys.max()-ys.min()+1), w, h, .025)
            regions.append({"kind": "foreground_geometry", "bbox": bbox, "confidence": "supported_geometry",
                            "score_kind": "uniform_border_contrast_not_object_class", "foreground_fraction": round(float(foreground.mean()), 5)})
        coverage["geometry"] = "uniform_border_foreground_envelope" if len(xs) else "empty_uniform_frame"
    else:
        coverage["geometry"] = "unknown_complex_background"
    if ctx:
        ctx.check_cancel()
    if len(regions) > 80:
        boxes = [region["bbox"] for region in regions]
        envelope = [min(b[0] for b in boxes), min(b[1] for b in boxes), max(b[2] for b in boxes), max(b[3] for b in boxes)]
        regions = regions[:79] + [{"kind": "aggregate_protection", "bbox": envelope, "confidence": "supported_geometry",
                                   "score_kind": "envelope_of_all_detected_regions"}]
        diagnostics.append("Много областей: все защищены общей рамкой; отдельный список сокращён до 80 записей.")
    return {"width": width, "height": height, "exif_orientation": orientation, "regions": regions, "coverage": coverage,
            "diagnostics": diagnostics, "semantic_quality_verified": False,
            "limitations": ["Haar can miss stylized/profile/occluded faces; no identity recognition.",
                            "English OCR does not cover all scripts or prove text meaning.",
                            "Foreground geometry is not object, chart or scene-semantic recognition."]}


def analyze_composition(source: Path, data_dir: Path, ctx=None):
    from .paths import contained_file
    from .runtime import atomic_json
    source = Path(source)
    available = capabilities()
    identity = {"source_sha256": digest(source), "capabilities": available, "max_edge": 960}
    key = _identity(identity)
    folder = Path(data_dir) / "cache" / "camera-composition"
    folder.mkdir(parents=True, exist_ok=True)
    target = contained_file(folder, key + ".json", required=False)
    with FileLock(str(contained_file(folder, key + ".lock", required=False)), timeout=15):
        if target.is_file():
            try:
                record = json.loads(target.read_text(encoding="utf-8"))
                if record["identity"] == identity and record["checksum"] == _identity(record["analysis"]):
                    return {**record["analysis"], "cache_hit": True, "cache_key": key}
            except (OSError, ValueError, KeyError, TypeError):
                pass
        result = {**_measure(source, available, ctx), "version": VERSION, "source_sha256": identity["source_sha256"],
                  "capabilities": available, "api_requests": 0}
        if digest(source) != identity["source_sha256"]:
            raise ValueError("Исходное изображение изменилось во время анализа камеры; повторите с сохранённым файлом.")
        atomic_json(target, {"identity": identity, "analysis": result, "checksum": _identity(result)})
        return {**result, "cache_hit": False, "cache_key": key}
