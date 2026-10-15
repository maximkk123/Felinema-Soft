"""Real voice/camera/FFmpeg with isolated fixture image worker, not trained AI."""
import json
from pathlib import Path

from autotube.models import StoryConfig
from autotube.story import run_story
from studio import local_images as images
from studio.media import probe
from studio.runtime import JobContext
from test_local_images_v7 import connected, snapshot, fixture_worker


def test_local_images_story_real_media_and_cache_only_missing_runtime(connected, tmp_path, monkeypatch):
    fixture_worker(tmp_path, monkeypatch)
    blocks = [{"block_id": "gate", "text": "A gate opens by the harbor.", "visual_prompt": "A gate."},
              {"block_id": "light", "text": "A bright light shines above the water.", "visual_prompt": "A light."}]
    config = StoryConfig(mode="faceless", language="en", voice="en", script_text="\n\n".join(row["text"] for row in blocks),
                         story_blocks=blocks, generation_count=2, image_provider="local", local_image=connected,
                         image_size_mode="custom", image_width=256, image_height=256, animation_provider="camera",
                         output_resolution="480p", clip_seconds=3, target_duration_seconds=10,
                         thumbnail_style={"source": "generate", "generation_prompt": "A harbor gate.", "title": "Harbor"})
    context = JobContext(tmp_path, "local-story-fixture", lambda _: None, lambda: False, lambda *_: None)
    first = tmp_path / "first"
    result = run_story(config, first, context)
    media = probe(first / "output.mp4")
    assert media["has_audio"] and (media["width"], media["height"]) == (854, 480)
    timeline = json.loads((first / "blocks.json").read_text())
    assert [row["block_id"] for row in timeline["scenes"]] == ["gate", "light"]
    assert all(row["image"]["actual_provider"]["provider"] == "local_diffusers" for row in timeline["scenes"])
    assert all(row["image"]["actual_provider"]["runtime"]["fixture"] for row in timeline["scenes"])
    assert (first / "thumbnail-source.png").is_file()
    assert result["paid_api_calls"] == 0
    def forbidden(*args, **kwargs): raise AssertionError("Cached Story must not inspect runtime or generate images")
    monkeypatch.setattr(images, "generate_local_image", forbidden)
    monkeypatch.setattr(images, "_runtime", forbidden)
    monkeypatch.setattr(images, "inspect_model", forbidden)
    cached = config.model_copy(update={"generation_policy": "cache_only", "output_resolution": "720p", "subtitle_font_size": 54,
                                       "local_image": connected.model_copy(update={"python": "/missing/python", "model_dir": "/missing/weights"})})
    rebuilt = run_story(cached, tmp_path / "rebuilt", context)
    assert rebuilt["cache_hits"] == {"audio": 2, "images": 2, "motion": 0}
    assert rebuilt["paid_api_calls"] == 0
    media = probe(tmp_path / "rebuilt/output.mp4")
    assert media["has_audio"] and (media["width"], media["height"]) == (1280, 720)
