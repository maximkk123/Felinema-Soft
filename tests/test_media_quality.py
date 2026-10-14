import subprocess

import pytest

from studio.media import verify_video
from studio.runtime import ffmpeg


def test_measured_black_silence_and_stream_alignment(tmp_path):
    path = tmp_path / "intentional-black.mp4"
    subprocess.run([ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=black:s=160x90:r=24:d=1.5", "-f", "lavfi", "-i", "anullsrc=r=48000:cl=stereo", "-t", "1.5", "-c:v", "libx264", "-threads", "1", "-c:a", "aac", str(path)], check=True)
    report = verify_video(path)
    assert report["decoded"] and report["signal_checks"]["audio_silent"]
    assert report["signal_checks"]["black_intervals"][0]["duration"] > 1.3
    assert abs(report["signal_checks"]["av_end_delta_seconds"]) < .05
    assert report["signal_checks"]["warnings"]


def test_real_desynchronized_streams_are_rejected(tmp_path):
    path = tmp_path / "drift.mp4"
    subprocess.run([ffmpeg(), "-v", "error", "-y", "-f", "lavfi", "-i", "color=blue:s=160x90:r=24:d=2", "-f", "lavfi", "-i", "sine=frequency=440:duration=1", "-c:v", "libx264", "-threads", "1", "-c:a", "aac", str(path)], check=True)
    with pytest.raises(ValueError, match="A/V timing"):
        verify_video(path)
