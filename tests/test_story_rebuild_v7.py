"""Source-job rebuilds retain their parent scope and never enter AutoTube editorial work."""
from copy import deepcopy
import json
from uuid import uuid4

from fastapi.testclient import TestClient
import pytest

from autotube.models import StoryConfig
from studio.api import create_app
from studio.models import ProjectConfig
from studio.story_editor import scene_cards, story_config
from studio.worker import Worker


def configuration(mode):
    story = StoryConfig(script_text="Кот уснул.\n\nМоре шумит.", generation_count=2,
        story_blocks=[{"block_id":"cat","text":"Кот уснул."}, {"block_id":"sea","text":"Море шумит."}],
        mode=mode, output_resolution="480p", clip_seconds=3, thumbnail=False,
        image_size_mode="custom", image_width=512, image_height=288,
        channel_id="original-channel", episode_id="original-episode").model_dump(mode="json")
    if mode == "story":
        return story
    return ProjectConfig(mode="faceless", faceless={"source_mode":"generated", "story_config":story}).model_dump(mode="json")


def forbidden(*args, **kwargs):
    pytest.fail("A source-job cache-only rebuild invoked editorial work or generated new material")


@pytest.mark.parametrize("mode", ["story", "faceless"])
def test_source_rebuild_preserves_parent_scope_and_idempotency(tmp_path, monkeypatch, mode):
    from autotube import story
    from autotube.service import AutoTubeService
    from autotube.workflows import Workflow
    app = create_app(tmp_path); store = app.state.store
    source_config = configuration(mode)
    project = store.save_project("Original", mode, source_config)
    context = {"channel_id":"original-channel", "autotube_episode_id":"original-episode",
        "network_snapshot":{"profile_id":"frozen-network"}, "channel_daily_limit_usd":2,
        "publish_policy":"scheduled"}
    source = store.enqueue({"mode":mode,"config":source_config,"project_id":project["id"],"execution_context":context})
    store.finish_job(source["id"], "completed", result={})
    draft = deepcopy(story_config(source)); draft.update(channel_id="wrong-channel", episode_id="wrong-episode", paid_generation_approved=True)
    monkeypatch.setattr(Workflow, "review", forbidden)
    monkeypatch.setattr(Workflow, "generated_script", forbidden)
    monkeypatch.setattr(AutoTubeService, "_insert_episode", forbidden)
    monkeypatch.setattr(AutoTubeService, "_payload", forbidden)
    monkeypatch.setattr(story, "preflight_story", lambda *args, **kwargs:{"ok":True,"errors":[],"warnings":[]})
    request = {"config":draft,"request_id":str(uuid4())}
    with TestClient(app, headers={"X-Felinema":"1"}) as client:
        response = client.post(f"/api/story/jobs/{source['id']}/rebuild", json=request)
        assert response.status_code == 200, response.text
        rebuilt = response.json()
        assert rebuilt["mode"] == mode and rebuilt["project_id"] == project["id"]
        assert story_config(rebuilt)["generation_policy"] == "cache_only"
        assert story_config(rebuilt)["paid_generation_approved"] is False
        assert story_config(rebuilt)["channel_id"] == "original-channel"
        assert story_config(rebuilt)["episode_id"] == "original-episode"
        assert rebuilt["execution_context"] == {**context,"publish_policy":"never","story_rebuild_source_job_id":source["id"]}
        assert client.post(f"/api/story/jobs/{source['id']}/rebuild", json=request).json()["id"] == rebuilt["id"]
        request["config"]["output_resolution"] = "720p"
        assert client.post(f"/api/story/jobs/{source['id']}/rebuild", json=request).status_code == 409
        assert len(store.jobs()) == 2
        assert store.job(source["id"])["config"] == source_config


def test_rebuild_rejects_active_nonstory_and_spoofed_context(tmp_path):
    app = create_app(tmp_path); store = app.state.store
    payload = {"config":configuration("story"),"request_id":str(uuid4())}
    source = store.enqueue({"mode":"story","config":payload["config"]})
    with TestClient(app, headers={"X-Felinema":"1"}) as client:
        assert client.post(f"/api/story/jobs/{source['id']}/rebuild", json=payload).status_code == 409
        store.finish_job(source["id"], "completed")
        assert client.post(f"/api/story/jobs/{source['id']}/rebuild", json={**payload,"execution_context":{"publish_policy":"scheduled"}}).status_code == 422
        own = store.enqueue({"mode":"faceless","config":ProjectConfig(mode="faceless").model_dump(mode="json")})
        store.finish_job(own["id"], "completed")
        assert client.get(f"/api/story/jobs/{own['id']}/scenes").status_code == 400
        assert client.post(f"/api/story/jobs/{own['id']}/rebuild", json=payload).status_code == 400
        assert len(store.jobs()) == 2


@pytest.mark.integration
@pytest.mark.parametrize("mode", ["story", "faceless"])
def test_actual_nested_rebuild_reuses_every_saved_asset_without_generators(tmp_path, monkeypatch, mode):
    from autotube import story, illustrations, local_animation
    from autotube.service import AutoTubeService
    from autotube.workflows import Workflow
    app = create_app(tmp_path); store = app.state.store
    source = store.enqueue({"mode":mode,"config":configuration(mode),
        "execution_context":{"channel_id":"original-channel","autotube_episode_id":"original-episode","publish_policy":"never"}})
    worker = Worker(tmp_path)
    worker.execute_job(store.claim_job())
    source = store.job(source["id"])
    assert source["status"] == "completed", source["error"]
    before = scene_cards(tmp_path, store, source["id"])
    draft = {**story_config(source),"story_blocks":before["authored_blocks"],"output_resolution":"720p"}
    for target, name in ((story,"_local_speech"),(illustrations,"render_illustration"),(local_animation,"procedural_animation"),
                         (Workflow,"review"),(Workflow,"generated_script"),(AutoTubeService,"_insert_episode"),(AutoTubeService,"_payload")):
        monkeypatch.setattr(target, name, forbidden)
    with TestClient(app, headers={"X-Felinema":"1"}) as client:
        response = client.post(f"/api/story/jobs/{source['id']}/rebuild", json={"config":draft,"request_id":str(uuid4())})
        assert response.status_code == 200, response.text
        queued = response.json(); worker.execute_job(store.claim_job())
        rebuilt = store.job(queued["id"])
        assert rebuilt["status"] == "completed", rebuilt["error"]
        assert rebuilt["result"]["cache_hits"] == {"audio":2,"images":2,"motion":2}
        assert rebuilt["result"]["paid_api_calls"] == 0
        after = client.get(f"/api/story/jobs/{rebuilt['id']}/scenes").json()
        for old, new in zip(before["scenes"], after["scenes"]):
            assert old["voice"]["sha256"] == new["voice"]["sha256"]
            assert old["image"]["sha256"] == new["image"]["sha256"]
            assert old["clips"][0]["sha256"] == new["clips"][0]["sha256"]
            assert client.get(new["image"]["url"]).status_code == 200
        verification = json.loads((tmp_path/"jobs"/rebuilt["id"]/"verification.json").read_text())
        assert verification["decoded"] and verification["caption_words_match"]
        assert client.get(f"/api/story/jobs/{rebuilt['id']}/captions").status_code == 200
