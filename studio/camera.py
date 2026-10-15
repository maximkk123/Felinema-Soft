"""Local image-space camera paths, evaluated on the complete output scene.

This module never invokes an image/video API and never represents camera motion
as object animation. Coordinates describe the centre of a normalized crop.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator


class CameraTransform(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, validate_assignment=True)
    enabled: bool = False
    apply_to_animation: bool = False
    preset: Literal["auto", "zoom_in", "zoom_out", "pan_left", "pan_right", "pan_up", "pan_down", "diagonal", "focus", "reveal", "static", "custom"] = "auto"
    zoom_start: float = Field(1, ge=1, le=2)
    zoom_end: float = Field(1.12, ge=1, le=2)
    center_start: tuple[float, float] = (.5, .5)
    center_end: tuple[float, float] = (.5, .5)
    easing: Literal["linear", "smooth", "ease_in", "ease_out"] = "smooth"
    hold_start: float = Field(0, ge=0, le=.45)
    hold_end: float = Field(0, ge=0, le=.45)
    intensity: float = Field(1, ge=0, le=1)
    # User/analyser supplied bounding boxes: left, top, right, bottom.
    protected_regions: list[tuple[float, float, float, float]] = Field(default_factory=list, max_length=30)

    @model_validator(mode="after")
    def coordinates(self):
        for point in (self.center_start, self.center_end):
            if any(not math.isfinite(v) or not 0 <= v <= 1 for v in point):
                raise ValueError("Camera centres must be finite normalized coordinates in [0, 1].")
        for left, top, right, bottom in self.protected_regions:
            if not all(math.isfinite(v) for v in (left, top, right, bottom)) or not (0 <= left < right <= 1 and 0 <= top < bottom <= 1):
                raise ValueError("Protected regions must be finite ordered normalized rectangles.")
        return self


def effective_camera(config, scene_id: str, scene_index: int = 0) -> CameraTransform:
    overrides = getattr(config, "scene_camera", {})
    value = overrides.get(scene_id, overrides.get(f"scene-{scene_index+1:03d}", getattr(config, "camera", CameraTransform())))
    return value if isinstance(value, CameraTransform) else CameraTransform.model_validate(value)


def camera_path(camera: CameraTransform, scene_index: int = 0) -> dict:
    """Resolve presets conservatively; auto without subject evidence keeps the frame."""
    start, end = camera.center_start, camera.center_end
    zs, ze = camera.zoom_start, camera.zoom_end
    preset = camera.preset
    reason = "explicit camera path"
    if preset == "auto":
        # Unknown semantics must not crop a face, chart or edge caption. No paid
        # vision request is required just to move a camera.
        if not camera.protected_regions:
            preset = "static"
            reason = "no protected-subject evidence; preserve the complete composition"
        else:
            preset = ("zoom_in", "zoom_out", "pan_right", "pan_left")[scene_index % 4]
            reason = "alternating conservative path constrained by protected regions"
    if preset == "static":
        zs = ze = 1.; start = end = (.5, .5)
    elif preset == "zoom_in":
        zs, ze = 1., 1.12; start = end = (.5, .5)
    elif preset == "zoom_out":
        zs, ze = 1.12, 1.; start = end = (.5, .5)
    elif preset.startswith("pan_"):
        zs = ze = 1.12
        start, end = {"pan_left": ((.56, .5), (.44, .5)), "pan_right": ((.44, .5), (.56, .5)),
                      "pan_up": ((.5, .56), (.5, .44)), "pan_down": ((.5, .44), (.5, .56))}[preset]
    elif preset == "diagonal":
        zs, ze = 1.12, 1.18; start, end = (.45, .45), (.55, .55)
    elif preset == "focus":
        zs, ze = 1., camera.zoom_end; start = (.5, .5)
    elif preset == "reveal":
        zs, ze = max(camera.zoom_start, camera.zoom_end), 1.; end = (.5, .5)
    zs, ze = 1 + (zs - 1) * camera.intensity, 1 + (ze - 1) * camera.intensity
    if camera.preset == "auto" and camera.protected_regions:
        for zoom, center in ((zs, start), (ze, end)):
            left = max(0., min(1 - 1 / zoom, center[0] - .5 / zoom))
            top = max(0., min(1 - 1 / zoom, center[1] - .5 / zoom))
            if any(l < left or t < top or r > left + 1 / zoom or b > top + 1 / zoom for l, t, r, b in camera.protected_regions):
                zs = ze = 1.; start = end = (.5, .5); preset = "static"
                reason = "proposed motion would crop a protected region; preserve composition"
                break
    return {"preset": preset, "zoom_start": zs, "zoom_end": ze, "center_start": start, "center_end": end,
            "reason": reason, "easing": camera.easing, "hold_start": camera.hold_start, "hold_end": camera.hold_end,
            "api_cost_usd": 0, "object_animation": False, "timeline": "whole_output_scene"}


def camera_filter(camera: CameraTransform, width: int, height: int, fps: int, frames: int, scene_index: int = 0) -> str:
    """FFmpeg zoompan filter. `on` advances across source I2V loop boundaries.

    One output frame per input frame permits streaming video and avoids holding
    an entire scene in memory. A 2x working canvas reduces crop-rounding jitter.
    Caller feeds an image with -loop 1 -framerate fps, or video with fps=fps.
    """
    if not (width > 0 and height > 0 and fps > 0 and frames > 0):
        raise ValueError("Camera output dimensions, fps and frames must be positive.")
    path = camera_path(camera, scene_index)
    progress = f"clip((on/{max(1, frames-1)}-{camera.hold_start:.9f})/{1-camera.hold_start-camera.hold_end:.9f},0,1)"
    eased = {"linear": progress, "smooth": f"({progress})*({progress})*(3-2*({progress}))",
             "ease_in": f"({progress})*({progress})", "ease_out": f"1-(1-({progress}))*(1-({progress}))"}[camera.easing]
    interpolate = lambda a, b: f"({a:.9f}+({b-a:.9f})*({eased}))"
    z = interpolate(path["zoom_start"], path["zoom_end"])
    x = interpolate(path["center_start"][0], path["center_end"][0])
    y = interpolate(path["center_start"][1], path["center_end"][1])
    return (f"fps={fps},scale={width*2}:{height*2}:flags=lanczos,setsar=1,"
            f"zoompan=z='{z}':x='max(0,min(iw-iw/zoom,iw*{x}-iw/zoom/2))':"
            f"y='max(0,min(ih-ih/zoom,ih*{y}-ih/zoom/2))':d=1:s={width}x{height}:fps={fps}")


def render_camera(source: Path, output: Path, *, camera: CameraTransform, width: int, height: int,
                  seconds: float, fps: int, ctx, video: bool = False, scene_index: int = 0):
    """Standalone local preview/export using the same path as the Story renderer."""
    from studio.runtime import ffmpeg
    frames = max(1, round(seconds * fps))
    inputs = ["-stream_loop", "-1"] if video else ["-loop", "1", "-framerate", str(fps)]
    output.parent.mkdir(parents=True, exist_ok=True)
    # Fit once before camera so portrait/landscape input proportions survive.
    fit = f"scale={width}:{height}:force_original_aspect_ratio=decrease,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,"
    ctx.run([ffmpeg(), "-nostdin", "-v", "error", "-y", "-filter_threads", "1", *inputs, "-i", str(source),
             "-vf", fit + camera_filter(camera, width, height, fps, frames, scene_index), "-frames:v", str(frames),
             "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "18", "-pix_fmt", "yuv420p", "-threads", "2", str(output)], timeout=1800)
    return camera_path(camera, scene_index)
