"""Validate imported media and decode finished output before showing success."""
from __future__ import annotations

import json
from pathlib import Path
import re
import subprocess

from PIL import Image

from .runtime import ffmpeg, ffprobe


IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".webp", ".gif"}
VIDEO_EXTENSIONS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}
AUDIO_EXTENSIONS = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".ogg"}
SUPPORTED_EXTENSIONS = IMAGE_EXTENSIONS | VIDEO_EXTENSIONS | AUDIO_EXTENSIONS | {".srt", ".ass", ".ttf", ".otf", ".cube"}


def probe(path: Path) -> dict:
    path = Path(path)
    if not path.is_file() or path.stat().st_size == 0:
        raise ValueError("Файл пустой или недоступен.")
    suffix = path.suffix.lower()
    if suffix in IMAGE_EXTENSIONS:
        with Image.open(path) as image:
            image.verify()
        with Image.open(path) as image:
            return {"type": "image", "width": image.width, "height": image.height,
                    "duration": 0, "has_audio": False, "format": image.format}
    if suffix in {".ttf", ".otf"}:
        if path.stat().st_size > 30 * 1024 * 1024:
            raise ValueError("Шрифт превышает 30 МиБ.")
        from fontTools.ttLib import TTFont
        with TTFont(path) as font:
            family = font["name"].getDebugName(1)
            if not family:
                raise ValueError("Не удалось прочитать имя семейства шрифта.")
            return {"type": "font", "family": family, "duration": 0, "has_audio": False}
    if suffix == ".cube":
        if path.stat().st_size > 64 * 1024 * 1024:
            raise ValueError("LUT превышает 64 МиБ.")
        import math
        size = None
        count = 0
        for line in path.read_text(encoding="utf-8-sig").splitlines():
            line = line.split("#", 1)[0].strip()
            if not line or line.startswith(("TITLE", "DOMAIN_")):
                continue
            if line.startswith("LUT_3D_SIZE"):
                size = int(line.split()[1])
                if not 2 <= size <= 65:
                    raise ValueError("LUT_3D_SIZE должен быть от 2 до 65.")
            else:
                values = [float(item) for item in line.split()]
                if len(values) != 3 or not all(math.isfinite(value) for value in values):
                    raise ValueError("LUT содержит некорректные значения RGB.")
                count += 1
        if size is None or count != size ** 3:
            raise ValueError("LUT должен содержать ровно n³ RGB-строк.")
        return {"type": "lut", "size": size, "duration": 0, "has_audio": False}
    if suffix in {".srt", ".ass"}:
        if path.stat().st_size > 16 * 1024 * 1024:
            raise ValueError("Файл субтитров слишком большой.")
        content = path.read_text(encoding="utf-8-sig")
        if suffix == ".srt" and not re.search(r"\d{2}:\d{2}:\d{2}[,.]\d{3}\s*-->", content):
            raise ValueError("Не найдены корректные интервалы SRT.")
        if suffix == ".ass" and "[Events]" not in content:
            raise ValueError("Не найден раздел [Events] ASS.")
        return {"type": "subtitle", "duration": 0, "has_audio": False}
    if suffix not in VIDEO_EXTENSIONS | AUDIO_EXTENSIONS:
        raise ValueError(f"Неподдерживаемый формат: {suffix}")
    try:
        result = subprocess.run([ffprobe(), "-v", "error", "-show_streams", "-show_format", "-of", "json", str(path)],
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
    except subprocess.TimeoutExpired as exc:
        raise ValueError("ffprobe не завершил проверку за 30 секунд.") from exc
    if result.returncode:
        raise ValueError("Повреждённый или недописанный файл: " + result.stderr[-500:])
    data = json.loads(result.stdout)
    streams = data.get("streams", [])
    video = next((s for s in streams if s.get("codec_type") == "video" and not s.get("disposition", {}).get("attached_pic")), None)
    audio = next((s for s in streams if s.get("codec_type") == "audio"), None)
    if not video and not audio:
        raise ValueError("Не найден доступный видео- или аудиопоток.")
    duration = float(data.get("format", {}).get("duration") or (video or audio).get("duration") or 0)
    if duration <= 0:
        raise ValueError("Не удалось определить положительную длительность материала.")
    metadata = {"type": "video" if video else "audio", "duration": duration,
                "width": int((video or {}).get("width", 0)), "height": int((video or {}).get("height", 0)),
                "has_audio": bool(audio), "video_codec": (video or {}).get("codec_name"),
                "audio_codec": (audio or {}).get("codec_name"), "fps": (video or {}).get("avg_frame_rate"),
                "color_transfer": (video or {}).get("color_transfer"),
                "color_primaries": (video or {}).get("color_primaries"),
                "color_space": (video or {}).get("color_space"),
                "sample_rate": int((audio or {}).get("sample_rate", 0)), "bytes": path.stat().st_size}
    return metadata


def verify_video(path: Path, ctx=None) -> dict:
    info = probe(path)
    if info["type"] != "video" or not info["width"] or not info["height"]:
        raise ValueError("Результат не содержит видеопоток.")
    command = [ffmpeg(), "-nostdin", "-v", "error", "-xerror", "-i", str(path), "-map", "0:v:0", "-map", "0:a?", "-f", "null", "-"]
    if ctx:
        ctx.run(command)
    else:
        check = subprocess.run(command, capture_output=True, timeout=max(60, info["duration"] * 4))
        if check.returncode:
            raise ValueError("Не удалось декодировать готовое видео: " + check.stderr.decode(errors="replace")[-500:])
    return {**info, "decoded": True, "verified": True}
