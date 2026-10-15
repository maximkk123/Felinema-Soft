"""An older paused draft must not become the source context of old media."""
import copy
import hashlib
import json

from PIL import Image
import pytest

from autotube.story import demo_config
from studio.store import Store
from studio.story_editor import scene_cards
from studio.story_visual_review import visual_review_report


@pytest.mark.parametrize("early_failed_resume", [False, True])
@pytest.mark.parametrize("history_state", ["available", "missing", "corrupted"])
def test_legacy_saved_commentary_draft_does_not_recapture_as_executed_source(tmp_path, early_failed_resume, history_state):
    store = Store(tmp_path)
    image = tmp_path / "cache" / "story" / "image" / "legacy" / "image.png"
    image.parent.mkdir(parents=True)
    Image.new("RGB", (160, 90), "red").save(image)
    config = demo_config().model_dump(mode="json")
    config.update(generation_count=1, animation_provider="camera", script_text="Красный куб стоит.",
                  story_blocks=[{"block_id":"first", "text":"Красный куб стоит.", "visual_prompt":"A red cube"}])
    job = store.enqueue({"mode":"story", "kind":"automatic", "config":config})
    root = tmp_path / "jobs" / job["id"]
    root.mkdir(parents=True)
    (root / "config.json").write_text(json.dumps({"mode":"story", "kind":"automatic", "config":config}))
    (root / "blocks.json").write_text(json.dumps({"status":"in_progress", "scenes":[{
        "id":"first", "block_id":"first", "narration":"Красный куб стоит.", "source_narration":"Красный куб стоит.",
        "visual_prompt":"A red cube", "motion_prompt":"", "image":{"path":str(image),
        "sha256":hashlib.sha256(image.read_bytes()).hexdigest()}, "clips":[]}]}))
    # This durable Store history represents a draft saved by the previous
    # editor version, before visual-review proofs existed.
    store.pause_job(job["id"])
    draft = copy.deepcopy(config)
    draft["audio"]["commentary"] = [{"id":"opinion", "after_block_id":"first", "text":"На самом деле здесь синий шар."}]
    store.save_job_draft(job["id"], draft, 0)
    if history_state != "available":
        from studio.job_revisions import history
        previous = next(item for item in history(store, job["id"])["entries"] if item["revision"] == 0)
        archive = root / previous["snapshot"]["file"]
        if history_state == "missing": archive.unlink()
        else: archive.write_bytes(b"corrupted immutable archive")
    if early_failed_resume:
        # Worker writes this before any engine validation. A failed early resume
        # can leave the previous blocks.json next to a newer config.json.
        (root / "config.json").write_text(json.dumps({"mode":"story", "kind":"automatic", "config":draft}))
    cards = scene_cards(tmp_path, store, job["id"])
    draft["story_blocks"][0]["visual_review"] = cards["authored_blocks"][0]["visual_review"]
    report = visual_review_report(draft, tmp_path)
    assert report["blocks"][0]["status"] == ("requires_review" if history_state == "available" else "source_unavailable")
    assert report["errors"]


def test_scene_bound_config_snapshot_is_hash_checked_and_ignores_current_draft(tmp_path):
    from studio.story_editor import _source_config
    config = demo_config().model_dump(mode="json")
    encoded = json.dumps(config).encode()
    digest = hashlib.sha256(encoded).hexdigest()
    path = tmp_path / ("story-config-" + digest + ".json")
    path.write_bytes(encoded)
    document = {"config_snapshot": {"file": path.name, "sha256": digest}}
    current = {"mode": "story", "revision": 4, "config": {**config, "script_text": "A newer unsaved source."}}
    assert _source_config(None, current, tmp_path, document) == config
    path.write_text("{}")
    with pytest.raises(ValueError, match="повреждён"):
        _source_config(None, current, tmp_path, document)
    document["config_snapshot"]["file"] = "../other-job/config.json"
    with pytest.raises(ValueError, match="путь"):
        _source_config(None, current, tmp_path, document)
