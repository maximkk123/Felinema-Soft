"""Actual local source hashes and HTTP human-declaration contracts, no AI calls."""
import copy
import json
import shutil
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from autotube.models import StoryConfig
from autotube.story import _prepared_script_identity, demo_config
from studio.api import create_app
from studio.story_visual_review import (source_binding, visual_review_report,
    bind_existing_sources, rendered_review_report)


@pytest.fixture
def source(tmp_path):
    from studio.story_audio import digest
    folder = tmp_path / "cache" / "story" / "image" / "fixture"
    folder.mkdir(parents=True)
    image = folder / "image.png"; Image.new("RGB", (160, 90), "red").save(image)
    config = demo_config().model_dump(mode="json")
    blocks = [{"block_id": "first", "text": "Красный куб стоит на столе.", "visual_prompt": "A red cube on a table", "image_seed": 42, "motion_seed": 42},
              {"block_id": "second", "text": "Вторая сцена остаётся прежней.", "visual_prompt": "A room", "image_seed": 43, "motion_seed": 1042}]
    config.update(story_blocks=blocks, generation_count=2, script_text="\n\n".join(block["text"] for block in blocks), animation_provider="camera")
    scene = {"block_id": "first", "image": {"path": str(image), "sha256": digest(image)}, "clips": []}
    binding = source_binding(tmp_path, "source-job", config, 0, blocks[0], scene)
    config["story_blocks"][0]["visual_review"] = binding
    return config, scene, image


def edit(config, text="Синий шар летит над океаном.", **patch):
    value = copy.deepcopy(config); value["story_blocks"][0].update(text=text, **patch)
    value["script_text"] = "\n\n".join(block["text"] for block in value["story_blocks"])
    return value


def test_changed_text_pinned_prompt_requires_review_before_any_media_spend(source, tmp_path):
    config, scene, _ = source
    value = edit(config)
    report = visual_review_report(value, tmp_path)
    assert report["errors"] and report["blocks"][0]["status"] == "requires_review"
    assert report["blocks"][1]["status"] == "unreviewed"
    assert report["blocks"][0]["media_sha256"] == [scene["image"]["sha256"]]
    assert report["semantic_ai_verified"] is False
    assert not (tmp_path / "provider-ledger.sqlite3").exists()


def test_local_delivery_whitespace_timing_changes_do_not_require_review(source, tmp_path):
    config, _, _ = source
    value = edit(config, text="  Красный   куб стоит\nна столе.  ", target_duration_seconds=4)
    value.update(output_resolution="1080p", subtitles=False, fps=30)
    value["language_profile"]["voice_locale"] = "ru-RU"  # same language, new pronunciation locale
    report = visual_review_report(value, tmp_path)
    assert not report["errors"] and report["blocks"][0]["status"] == "source_unchanged"


def test_real_http_manual_confirmation_is_bound_and_does_not_grant_payment(source, tmp_path):
    config, _, _ = source; value = edit(config)
    with TestClient(create_app(tmp_path), headers={"X-Felinema": "1"}) as client:
        preview = client.post("/api/story/visual-review", json={"config": value, "block_id": "first"})
        assert preview.status_code == 200, preview.text
        assert preview.json()["binding"] is None
        assert str(tmp_path) not in preview.text and "approval_payload" not in preview.text
        approved = client.post("/api/story/visual-review", json={"config": value, "block_id": "first", "confirm": True})
        assert approved.status_code == 200, approved.text
        value["story_blocks"][0]["visual_review"] = approved.json()["binding"]
    report = visual_review_report(value, tmp_path)
    assert not report["errors"] and report["blocks"][0]["status"] == "user_confirmed"
    assert value["paid_generation_approved"] is False
    assert visual_review_report(edit(value, text="Теперь здесь белый корабль."), tmp_path)["errors"]
    assert not (tmp_path / "provider-ledger.sqlite3").exists()


def test_tampered_or_missing_source_cannot_authorize_reuse(source, tmp_path):
    config, _, image = source; value = edit(config)
    image.write_bytes(b"changed bytes")
    assert visual_review_report(value, tmp_path)["blocks"][0]["status"] == "source_unavailable"
    other = tmp_path / "fresh-workspace"; other.mkdir()
    assert visual_review_report(value, other)["errors"]
    assert visual_review_report(value, None)["errors"]


def test_proof_hash_block_boundary_and_approval_receipt_are_required(source, tmp_path):
    config, _, _ = source; value = edit(config)
    report = visual_review_report(value, tmp_path)
    value["story_blocks"][0]["visual_review"]["approved_for"] = report["blocks"][0]["approval_sha256"]
    assert visual_review_report(value, tmp_path)["errors"]  # no durable human declaration
    wrong = copy.deepcopy(value); wrong["story_blocks"][0]["block_id"] = "foreign"
    assert "другому блоку" in visual_review_report(wrong, tmp_path)["errors"][0]
    source_id = value["story_blocks"][0]["visual_review"]["source_id"]
    path = tmp_path / "cache/story/visual-review-sources" / f"{source_id}.json"
    record = json.loads(path.read_text()); record["payload"]["text_sha256"] = "0" * 64; path.write_text(json.dumps(record))
    assert "повреждено" in visual_review_report(value, tmp_path)["errors"][0]


def test_new_visual_recipe_invalidates_reuse_without_auto_claim(source, tmp_path):
    config, _, _ = source
    new_image = edit(config, visual_prompt="A blue ball over the ocean")
    report = visual_review_report(new_image, tmp_path)
    assert not report["errors"] and report["blocks"][0]["status"] == "new_material_planned"
    revised = edit(config, image_revision=1)
    assert not visual_review_report(revised, tmp_path)["errors"]
    only_motion = edit(config, motion_revision=1)
    assert visual_review_report(only_motion, tmp_path)["errors"]


def test_imported_media_ignores_prompt_change_and_keeps_required_review(source, tmp_path):
    from studio.store import Store
    from studio.story_audio import digest
    config, scene, source_image = source
    store = Store(tmp_path)
    for ident in ("user-image", "another-explicit-image"):
        path = tmp_path / "assets" / (ident + ".png")
        if ident == "user-image": shutil.copyfile(source_image, path)
        else: Image.new("RGB", (160, 90), "blue").save(path)
        store.add_asset({"id": ident, "name": ident + ".png", "path": str(path), "hash": digest(path), "category": "image", "metadata": {}})
    config["story_blocks"][0]["image_asset_id"] = "user-image"
    # Different source job models another source, while the first baseline stays immutable.
    config["story_blocks"][0]["visual_review"] = source_binding(tmp_path, "imported-job", config, 0, config["story_blocks"][0], scene)
    value = edit(config, visual_prompt="New prompt cannot change an imported image", image_revision=9)
    assert visual_review_report(value, tmp_path)["errors"]
    value["story_blocks"][0]["image_asset_id"] = "another-explicit-image"
    assert visual_review_report(value, tmp_path)["blocks"][0]["status"] == "new_material_planned"


def test_commentary_and_supplied_spoken_translation_are_part_of_review(source, tmp_path):
    config, _, _ = source
    value = copy.deepcopy(config)
    value["audio"]["commentary"] = [{"id": "opinion", "after_block_id": "first", "text": "На самом деле куб синий."}]
    assert visual_review_report(value, tmp_path)["errors"]
    value = copy.deepcopy(config)
    value["translations"]["narration"]["segments"] = [{"source_id": "first", "source_text": config["story_blocks"][0]["text"], "text": "A blue ball."}]
    assert visual_review_report(value, tmp_path)["errors"]
    value["translations"]["narration"]["segments"][0]["source_id"] = "second"
    assert not visual_review_report(value, tmp_path)["errors"]


def test_review_metadata_does_not_invalidate_prepared_or_generation_identity(source):
    config, _, _ = source
    reviewed = StoryConfig.model_validate(config)
    plain = copy.deepcopy(config); plain["story_blocks"][0].pop("visual_review")
    assert _prepared_script_identity(reviewed) == _prepared_script_identity(StoryConfig.model_validate(plain))


def test_same_job_draft_cannot_remove_known_source_and_rendered_hashes_do_not_inherit_approval(source, tmp_path):
    config, scene, _ = source; value = edit(config)
    value["story_blocks"][0].pop("visual_review")
    rebound = bind_existing_sources(value, {"authored_blocks": config["story_blocks"]})
    assert visual_review_report(rebound, tmp_path)["errors"]
    report = visual_review_report(rebound, tmp_path)
    report["blocks"][0]["status"] = "user_confirmed"
    assert rendered_review_report(report, [scene])["blocks"][0]["status"] == "user_confirmed"
    different = copy.deepcopy(scene); different["image"]["sha256"] = "f" * 64
    assert rendered_review_report(report, [different])["blocks"][0]["status"] == "new_material_unreviewed"


def test_source_symlink_is_rejected_without_creating_external_proof(source, tmp_path):
    config, scene, image = source
    image.unlink(); image.symlink_to(tmp_path / "outside")
    with pytest.raises(ValueError, match="ссылки"):
        source_binding(tmp_path, "new-job", config, 0, config["story_blocks"][0], scene)
