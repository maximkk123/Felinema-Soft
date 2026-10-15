"""Local camera tests use real FFmpeg outputs; no AI animation claim."""
from pathlib import Path
import subprocess

from PIL import Image, ImageDraw
import numpy as np
import pytest

from studio.camera import CameraTransform, camera_path, camera_filter, render_camera
from studio.runtime import ffmpeg
from studio.media import probe


class Context:
    def run(self, args, **kwargs):
        subprocess.run(args, check=True, capture_output=True, timeout=kwargs.get("timeout", 60))


def frame(path, second, width=320, height=180):
    data = subprocess.check_output([ffmpeg(), "-v", "error", "-ss", str(second), "-i", str(path), "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-threads", "1", "-"])
    return np.frombuffer(data, dtype=np.uint8).reshape(height, width, 3)


def fixture_image(path):
    image = Image.new("RGB", (320, 180), "#192d37")
    draw = ImageDraw.Draw(image)
    for x in range(0, 320, 20):
        draw.line((x, 0, x, 179), fill="#596b75")
    for y in range(0, 180, 20):
        draw.line((0, y, 319, y), fill="#596b75")
    draw.rectangle((130, 60, 190, 120), fill="#f02b35")
    image.save(path)


def red_width(value):
    red = (value[:, :, 0] > 160) & (value[:, :, 1] < 90)
    columns = np.where(red.any(axis=0))[0]
    return int(columns[-1] - columns[0] + 1)


@pytest.mark.parametrize("preset,sign", [("zoom_in", 1), ("zoom_out", -1)])
def test_camera_direction_measured_in_real_video(tmp_path, preset, sign):
    source, output = tmp_path / "source.png", tmp_path / "motion.mp4"
    fixture_image(source)
    render_camera(source, output, camera=CameraTransform(preset=preset), width=320, height=180, seconds=2, fps=24, ctx=Context())
    start, finish = frame(output, 0), frame(output, 47 / 24)
    assert sign * (red_width(finish) - red_width(start)) >= 5
    assert np.abs(start.astype(float) - finish.astype(float)).mean() > 5
    metadata = probe(output)
    assert metadata["width"] == 320 and metadata["height"] == 180 and abs(metadata["duration"] - 2) < .05
    assert finish.mean() > 15


def test_auto_respects_subject_evidence_and_invalid_numeric_input():
    assert camera_path(CameraTransform())['preset'] == 'static'
    safe = CameraTransform(protected_regions=[(.3, .3, .7, .7)])
    assert camera_path(safe, 0)['preset'] != camera_path(safe, 1)['preset']
    edge_text = CameraTransform(protected_regions=[(.01, .01, .99, .99)])
    assert camera_path(edge_text)['preset'] == 'static'
    with pytest.raises(ValueError):
        CameraTransform(center_end=(float('nan'), .5))
    with pytest.raises(ValueError):
        CameraTransform(protected_regions=[(.8, 0, .1, 1)])


def test_all_presets_differ_and_camera_has_one_scene_timeline():
    presets = ['zoom_in','zoom_out','pan_left','pan_right','pan_up','pan_down','diagonal']
    filters = [camera_filter(CameraTransform(preset=p), 320, 180, 30, 900) for p in presets]
    assert len(set(filters)) == len(presets)
    assert all('on/899' in item and ':d=1:' in item for item in filters)
    assert 'sin(' not in filters[0]


def test_pan_and_custom_frames_change_actual_output(tmp_path):
    source = tmp_path / 'source.png'; fixture_image(source)
    results = []
    for name, camera in [('pan',CameraTransform(preset='pan_right')),('manual',CameraTransform(preset='custom',zoom_start=1.3,zoom_end=1.3,center_start=(.5,.3),center_end=(.5,.7)))]:
        output = tmp_path / (name+'.mp4')
        render_camera(source, output, camera=camera, width=320,height=180,seconds=1,fps=24,ctx=Context())
        results.append(frame(output,23/24))
    assert np.abs(results[0].astype(float)-results[1].astype(float)).mean() > 10
