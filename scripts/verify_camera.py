"""Reproducible local camera evidence; reuses repository-owned demo material.

Run: .venv/bin/python scripts/verify_camera.py
No models, API requests, downloads, publication or new I2V generation.
"""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import resource
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from PIL import Image, ImageDraw
from studio.camera import CameraTransform, render_camera
from studio.media import probe
from studio.runtime import ffmpeg


class Context:
    def run(self, args, **kwargs):
        subprocess.run(args, capture_output=True, check=True, timeout=kwargs.get("timeout", 1800))


def main():
    output = ROOT / "docs/demo/v7/camera"
    output.mkdir(parents=True, exist_ok=True)
    source = ROOT / "docs/demo/0.8/story-ltx/input-01.png"
    clip = ROOT / "docs/demo/0.8/story-ltx/clip-01-motion.mp4"
    context = Context()
    records = []
    for label, material, settings, video, seconds in [
        ("zoom-in", source, CameraTransform(preset="zoom_in"), False, 5),
        ("zoom-out", source, CameraTransform(preset="zoom_out"), False, 5),
        ("pan-right", source, CameraTransform(preset="pan_right"), False, 5),
        ("camera-over-existing-ltx", clip, CameraTransform(preset="zoom_in", enabled=True, apply_to_animation=True), True, 11),
    ]:
        target = output / (label + ".mp4")
        start = time.monotonic()
        path = render_camera(material, target, camera=settings, width=1280, height=720, seconds=seconds, fps=24, ctx=context, video=video)
        records.append({"file": str(target.relative_to(ROOT)), "source": str(material.relative_to(ROOT)), "source_sha256": hashlib.sha256(material.read_bytes()).hexdigest(),
                        "measured": probe(target), "seconds_to_render": round(time.monotonic() - start, 3), "camera": path, "new_i2v_requests": 0, "api_cost_usd": 0})
    # Both kinds of base media in one local artifact, preserving exact provenance.
    listing = output / "mixed.ffconcat"
    listing.write_text("ffconcat version 1.0\nfile 'camera-over-existing-ltx.mp4'\nfile 'zoom-out.mp4'\n")
    subprocess.run([ffmpeg(), "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing), "-c", "copy", str(output / "mixed.mp4")], check=True)
    matrix = []
    for width, height, fps in [(1920,1080,24),(1080,1920,30),(1080,1080,60),(3840,2160,24),(2160,3840,30),(2160,2160,60)]:
        target = output / f"format-{width}x{height}-{fps}fps.mp4"
        start = time.monotonic()
        render_camera(source, target, camera=CameraTransform(preset="zoom_out"), width=width, height=height, seconds=8/fps, fps=fps, ctx=context)
        measured = probe(target)
        assert (measured["width"], measured["height"]) == (width, height)
        assert abs(measured["duration"] - 8/fps) < .06
        matrix.append({"file": str(target.relative_to(ROOT)), "width": width, "height": height, "fps": fps, "frames":8,
                       "measured": measured, "seconds_to_render": round(time.monotonic()-start,3)})
    sheet = Image.new("RGB", (960, 640), "#10141d")
    for row, label in enumerate(["zoom-in", "zoom-out", "pan-right", "camera-over-existing-ltx"]):
        for col, second in enumerate([0, 2.5, 4.9]):
            file = output / f"{label}-{col}.jpg"
            subprocess.run([ffmpeg(), "-v", "error", "-y", "-ss", str(second), "-i", str(output/(label+".mp4")), "-frames:v", "1", "-vf", "scale=320:140", "-threads", "1", str(file)], check=True)
            sheet.paste(Image.open(file), (col*320,row*160+20))
            ImageDraw.Draw(sheet).text((col*320+5,row*160+4),f"{label} {second}s",fill="white")
    sheet.save(output/"contact-sheet.jpg")
    result = {"verification_kind":"real_local_ffmpeg_render_reusing_historical_source_assets", "new_paid_calls":0, "new_i2v_calls":0,
              "artifacts":records,"format_matrix":matrix,"peak_child_rss_kib":resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
              "limitations":["Images and original LTX base clip were generated in historical work, reused here with source hashes.","Format matrix uses eight-frame probes and does not establish long-form 4K throughput.","No new live cloud provider generation; no Windows validation.","Zoom-out source has no extra invented image area; source/output aspect mismatch is explicitly letterboxed."]}
    (output/"verification.json").write_text(json.dumps(result,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps({"artifacts":len(records),"format_probes":len(matrix),"peak_child_rss_kib":result["peak_child_rss_kib"],"evidence":str(output/"verification.json")}))


if __name__ == "__main__":
    main()
