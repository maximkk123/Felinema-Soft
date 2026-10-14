from pathlib import Path
import json
import math
import socket
import wave

import pytest
from pydantic import ValidationError

from autotube.models import StoryConfig
from autotube.story import (demo_config, split_script, estimate_story, preflight_story,
                            validate_cues, run_story, _cached)
from autotube.local_animation import local_status
from studio.runtime import JobContext, Cancelled


def context(directory, cancel=lambda: False):
    return JobContext(directory, "test-story", lambda _: None, cancel, lambda *_: None)


def test_script_preserves_all_words_names_numbers_and_punctuation():
    original = 'Анна сказала: «У нас 42 кота!»\nКот № 7 — Феликс — уснул.\tВсе вернулись домой.'
    scenes = split_script(original, 4)
    assert len(scenes) == 4
    assert " ".join(scenes).split() == original.split()
    assert all(scenes)


@pytest.mark.parametrize("count", [1, 2, 5, 24, 200])
def test_requested_scene_count_is_preserved(count):
    text = "Первый кот идёт домой. Второй кот любит море. " * 120
    assert len(split_script(text, count)) == count
    assert " ".join(split_script(text, count)).split() == text.split()


def test_cannot_make_more_scenes_than_words():
    with pytest.raises(ValueError, match="сцен"):
        split_script("Один кот.", 4)


@pytest.mark.parametrize("change", [{"generation_count": True}, {"generation_count": 2.2},
    {"adapt_script": "false"}, {"clip_seconds": float("nan")}, {"max_video_budget_usd": float("inf")},
    {"image_width": 1023}, {"output_resolution": "8K"}, {"generation_count": 201}, {"voice": "en"}, {"clip_seconds": "5"}])
def test_invalid_settings_fail(change):
    with pytest.raises(ValidationError):
        StoryConfig(**change)


def test_legacy_generation_and_output_migrated_independently():
    config = StoryConfig.model_validate({"resolution": "720p"})
    assert config.output_resolution == config.animation_resolution == "720p"
    assert config.animation_mode == "continuous"
    assert config.clip_seconds == 10
    assert StoryConfig.model_validate({"resolution": "480p", "animation_mode": "loop"}).clip_seconds == 5


@pytest.mark.parametrize("orientation,size", [("landscape", (3840,2160)), ("portrait", (2160,3840)), ("square", (2160,2160))])
def test_real_4k_dimensions_and_square_label(orientation, size):
    assert StoryConfig(output_resolution="2160p", orientation=orientation).output_size() == size


def test_export_quality_does_not_change_source_image_or_bill():
    config = demo_config().model_copy(update={"image_provider":"fal", "animation_provider":"fal"})
    high = config.model_copy(update={"output_resolution":"2160p"})
    assert high.image_size() == config.image_size()
    assert high.native_size() == config.native_size()
    assert estimate_story(config)["total"] == estimate_story(high)["total"]


def test_free_estimate_has_no_hidden_ai_stages():
    value = estimate_story(demo_config())
    assert value["total"] == value["reserve"] == value["subtotal"] == 0
    assert value["requires_keys"] == []
    assert value["within_budget"]
    assert value["generated_animation_seconds"] == 12
    assert len(value["stages"]) >= 9


def test_historical_paid_price_is_not_claimed_verified():
    config = StoryConfig(input_mode="idea", idea="История о маяке", animation_provider="fal", image_provider="fal", tts_provider="fal", voice="Dmitry (ru)")
    value = estimate_story(config)
    assert value["scene_count"] == 24
    assert value["estimated_duration_seconds"] == 1800
    assert value["generated_animation_seconds"] == 120
    assert 1.5 < value["total"] < 2
    assert not value["prices_verified"]
    assert not value["within_budget"]
    assert value["historical_within_budget"]
    assert {"script", "storyboard", "metadata"} <= set(value["unknown_components"])
    # Public media rates may be freshly verified; text-router billing is still
    # unknown, so the complete production remains blocked in a strict budget.


def test_explicit_tariff_review_updates_estimate_without_network(tmp_path):
    from datetime import datetime, timezone
    from studio.cloud import set_model_tariff
    from studio.providers import get_model
    config = StoryConfig(input_mode="idea", idea="История о маяке", animation_provider="fal", image_provider="fal", tts_provider="fal", voice="Dmitry (ru)")
    assert not estimate_story(config, data_dir=tmp_path)["prices_verified"]
    for name in (config.image_model, config.animation_model, config.text_model, "fal-ai/inworld-tts"):
        model = get_model(name)
        set_model_tariff(tmp_path, name, usd=model["price"]["usd"], unit=model["price"]["unit"],
                         source="https://fal.ai/models/"+name, checked_at=datetime.now(timezone.utc).date().isoformat(), reviewed=True)
    estimate = estimate_story(config, data_dir=tmp_path)
    assert estimate["prices_verified"] and estimate["within_budget"]
    assert estimate["requires_keys"] == ["fal"]
    assert not estimate["unknown_components"]
    set_model_tariff(tmp_path, config.image_model, usd=.20, unit="megapixel_rounded_up",
                     source="https://fal.ai/models/"+config.image_model, checked_at=datetime.now(timezone.utc).date().isoformat(), reviewed=True)
    changed = estimate_story(config, data_dir=tmp_path)
    assert changed["prices_verified"] and not changed["within_budget"]
    assert changed["image_count"] == 24


def test_continuous_and_higher_image_megapixels_recalculate_price():
    config = StoryConfig(input_mode="idea", idea="История", image_provider="fal", animation_provider="fal")
    loop = estimate_story(config)
    continuous = estimate_story(config.model_copy(update={"animation_mode":"continuous"}))
    huge = estimate_story(config.model_copy(update={"image_size_mode":"custom", "image_width":3840,"image_height":2160}))
    assert continuous["total"] > loop["total"] * 4
    assert continuous["generated_animation_seconds"] == 1800 + 23 * 5
    assert huge["total"] > loop["total"]
    assert huge["image_count"] == 24


def test_continuous_rounds_each_actual_scene_independently():
    config = StoryConfig(script_text="Кот идёт. Кот спит.", generation_count=2, animation_mode="continuous", clip_seconds=5)
    result = estimate_story(config, actual_seconds=12, actual_scenes=2, actual_scene_durations=[6,6])
    assert result["generated_animation_seconds"] == 20


def test_premium_does_not_silently_reduce_scene_count():
    config = StoryConfig(input_mode="idea", idea="История", image_provider="fal", image_model="fal-ai/nano-banana-pro", animation_provider="fal")
    estimate = estimate_story(config)
    assert estimate["image_count"] == 24
    assert estimate["total"] > config.max_video_budget_usd


def test_cues_must_preserve_words_and_cover_valid_time():
    validate_cues([{"start":0,"end":1,"text":"Анна 42."}], "Анна 42.", 1)
    with pytest.raises(ValueError, match="совпадать"):
        validate_cues([{"start":0,"end":1,"text":"Анна 41."}], "Анна 42.", 1)
    with pytest.raises(ValueError, match="таймкоды"):
        validate_cues([{"start":0,"end":2,"text":"Анна"},{"start":1,"end":3,"text":"42."}], "Анна 42.", 3)
    with pytest.raises(ValueError, match="конечными"):
        validate_cues([{"start":0,"end":float("nan"),"text":"Анна"}], "Анна", 3)


def test_no_silent_cloud_fallback_or_download_for_missing_ltx():
    status = local_status()
    assert not status["ready"] and not status["downloads_automatic"]


def test_thirty_minute_plan_keeps_24_scenes_and_separate_generation_time():
    config = StoryConfig(input_mode="idea", idea="Завершённая история о маяке", generation_count=24, target_duration_seconds=1800)
    estimate = estimate_story(config)
    assert estimate["image_count"] == 24
    assert estimate["generated_animation_seconds"] == 120
    assert estimate["estimated_duration_seconds"] == 1800
    assert config.target_duration_seconds / config.generation_count == 75


def test_demo_preflight_rejects_ai_idea_rewriting():
    config = demo_config().model_copy(update={"input_mode":"idea", "idea":"Новая история"})
    assert not preflight_story(config)["ok"]


def test_cancel_does_not_publish_ready_mp4(tmp_path):
    with pytest.raises(Cancelled):
        run_story(demo_config(), tmp_path/"job", context(tmp_path, lambda: True))
    assert not (tmp_path/"job"/"output.mp4").exists()


@pytest.mark.integration
def test_real_free_voice_render_caption_cache_and_export_change(tmp_path, monkeypatch):
    def network_forbidden(*args, **kwargs):
        raise AssertionError("Free Story attempted a network request")
    monkeypatch.setattr(socket, "create_connection", network_forbidden)
    from studio.providers import ProviderClient
    monkeypatch.setattr(ProviderClient, "__init__", network_forbidden)
    config = StoryConfig(script_text="Кот Феликс дома.", generation_count=1, output_resolution="480p", clip_seconds=3)
    first = run_story(config, tmp_path/"first", context(tmp_path))
    assert first["paid_api_calls"] == 0
    assert first["cache_hits"] == {"audio":0,"images":0,"motion":0}
    checked = json.loads((tmp_path/"first"/"verification.json").read_text(encoding='utf-8'))
    assert checked["decoded"] and checked["has_audio"]
    assert (checked["width"],checked["height"]) == (854,480)
    script = json.loads((tmp_path/"first"/"script.json").read_text(encoding='utf-8'))
    assert script["original_script"] == config.script_text
    assert script["narration_script"] == config.script_text
    import array
    with wave.open(str(tmp_path/"first"/"narration.wav"), "rb") as voice:
        samples = array.array("h", voice.readframes(voice.getnframes()))
    assert max(abs(value) for value in samples) > 1000  # actual voiced samples, not silence
    changed = config.model_copy(update={"output_resolution":"720p","subtitle_color":"#FFCCAA"})
    second = run_story(changed, tmp_path/"second", context(tmp_path))
    assert second["cache_hits"] == {"audio":1,"images":1,"motion":1}
    assert second["plan"]["output"]["width"] == 1280
    assert second["plan"]["native_animation_resolution"] == "480p"
    assert (tmp_path/"second"/"captions.srt").is_file()
    # A corrupted completed cache entry cannot be silently reused.
    image_manifest = next((tmp_path/"cache"/"story"/"image").rglob("manifest.json"))
    image = image_manifest.parent/"image.png"
    image.write_bytes(b"corrupt")
    assert _cached(image.parent, ["image.png"]) is None


@pytest.mark.integration
def test_retry_after_cancel_reuses_completed_voice(tmp_path):
    cancelled = False
    def progress(value, stage, message):
        nonlocal cancelled
        if stage == "voice":
            cancelled = True
    ctx = JobContext(tmp_path, "cancel", lambda _:None, lambda:cancelled, progress)
    config = StoryConfig(script_text="Кот Феликс уснул.", generation_count=1, output_resolution="480p", clip_seconds=3)
    with pytest.raises(Cancelled):
        run_story(config, tmp_path/"cancel", ctx)
    assert not (tmp_path/"cancel"/"output.mp4").exists()
    resumed = run_story(config, tmp_path/"resume", context(tmp_path))
    assert resumed["cache_hits"]["audio"] == 1


@pytest.mark.integration
def test_exact_duration_blocks_short_script_before_images(tmp_path):
    config = StoryConfig(script_text="Кот уснул.", generation_count=1, duration_mode="exact", target_duration_seconds=1800)
    with pytest.raises(ValueError, match="Темп|темпа"):
        run_story(config, tmp_path/"job", context(tmp_path))
    assert not (tmp_path/"cache"/"story"/"image").exists()
    assert list((tmp_path/"cache"/"story"/"voice").rglob("voice.wav"))


@pytest.mark.integration
def test_exact_narration_and_continuous_shots(tmp_path):
    config = StoryConfig(script_text="Кот Феликс любил смотреть на море. Каждое утро он встречал друзей около маяка.",
                         generation_count=1, clip_seconds=3, animation_mode="continuous", output_resolution="480p")
    natural = run_story(config, tmp_path/"natural", context(tmp_path))
    provenance = json.loads((tmp_path/"natural"/"provenance.json").read_text(encoding='utf-8'))["scenes"]
    assert len(provenance) >= 2
    assert len({entry["motion_key"] for entry in provenance}) == len(provenance)
    assert len({entry["seed"] for entry in provenance}) == len(provenance)
    target = round(natural["duration"] * 1.05 * 24) / 24
    exact = config.model_copy(update={"duration_mode":"exact", "target_duration_seconds":target})
    result = run_story(exact, tmp_path/"exact", context(tmp_path))
    assert abs(result["duration"] - target) < 1/24
    assert abs(result["plan"]["scenes"][-1]["end"] - target) < 1/48000
    captions = json.loads((tmp_path/"exact"/"subtitle_cues.json").read_text(encoding='utf-8'))["cues"]
    assert abs(captions[-1]["end"] - target) < 1/48000
    with wave.open(str(tmp_path/"exact"/"narration.wav"), "rb") as audio:
        assert abs(audio.getnframes()/audio.getframerate() - target) < 1/48000
    from autotube.story import _cycle
    from studio.media import probe
    source = next((tmp_path/"cache"/"story"/"motion").rglob("motion.mp4"))
    _cycle(source, tmp_path/"loop-cycle.mp4", context(tmp_path))
    assert 2.5 < probe(tmp_path/"loop-cycle.mp4")["duration"] < 3
