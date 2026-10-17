"""An explicit user edit freezes a new valid profile, preserving rules and history."""
from copy import deepcopy
import json

from fastapi.testclient import TestClient
import pytest

from autotube.models import StoryConfig
from autotube.story import demo_config
from studio.api import create_app
from studio.creative_policies import assert_effective_snapshot
from studio.worker import Worker


def queued(client):
    config = demo_config().model_dump(mode='json')
    blocks = [{'block_id': 'home', 'text': 'Кот уснул у окна.'}, {'block_id': 'sea', 'text': 'Море тихо шумит.'}]
    config.update(story_blocks=blocks, script_text='\n\n'.join(row['text'] for row in blocks), generation_count=2,
                  thumbnail=False, output_resolution='480p', orientation='square', clip_seconds=3,
                  image_size_mode='custom', image_width=320, image_height=320)
    config['creative_selection'] = {'policies': {'visual_style': {'mode': 'pinned', 'value': config['visual_style']}}}
    response = client.post('/api/story/run', json=config)
    assert response.status_code == 200, response.text
    job = response.json()
    assert_effective_snapshot(StoryConfig.model_validate(job['config']))
    assert client.post(f"/api/story/jobs/{job['id']}/pause").json()['status'] == 'paused'
    return job


@pytest.mark.integration
def test_api_created_paused_job_refreezes_edit_and_worker_completes_same_id(tmp_path):
    app = create_app(tmp_path)
    with TestClient(app, headers={'X-Felinema': '1'}) as client:
        original = queued(client)
        edited = deepcopy(original['config'])
        edited['story_blocks'][1]['text'] = 'Море шумит у далёкого маяка.'
        edited['script_text'] = '\n\n'.join(row['text'] for row in edited['story_blocks'])
        saved = client.put(f"/api/story/jobs/{original['id']}/draft", json={'config': edited, 'expected_revision': 0})
        assert saved.status_code == 200, saved.text
        updated = saved.json()
        story = StoryConfig.model_validate(updated['config'])
        assert_effective_snapshot(story)
        assert story.creative_selection.snapshot.effective_sha256 != original['config']['creative_selection']['snapshot']['effective_sha256']
        assert story.creative_selection.policies['visual_style'].value == original['config']['visual_style']
        assert story.creative_selection.snapshot.values['script_text'] == edited['script_text']
        history = client.get(f"/api/story/jobs/{original['id']}/history").json()['entries']
        assert history[1]['config'] == original['config']
        assert_effective_snapshot(StoryConfig.model_validate(history[1]['config']))
        resumed = client.post(f"/api/story/jobs/{original['id']}/resume", json={'expected_revision': 1})
        assert resumed.status_code == 200, resumed.text
        worker = Worker(tmp_path)
        worker.execute_job(app.state.store.claim_job())
        result = app.state.store.job(original['id'])
        assert result['status'] == 'completed', result['error']
        assert result['revision'] == 1 and len(app.state.store.jobs()) == 1
        proof = json.loads((tmp_path / 'jobs' / original['id'] / 'verification.json').read_text())
        assert proof['decoded'] and proof['caption_words_match']
        scenes = client.get(f"/api/story/jobs/{original['id']}/scenes").json()['scenes']
        assert [scene['narration'] for scene in scenes] == [row['text'] for row in edited['story_blocks']]


def test_edit_cannot_violate_preserved_pin_or_create_invalid_history(tmp_path):
    app = create_app(tmp_path)
    with TestClient(app, headers={'X-Felinema': '1'}) as client:
        original = queued(client)
        edited = deepcopy(original['config']); edited['visual_style'] = 'A conflicting visual style'
        response = client.put(f"/api/story/jobs/{original['id']}/draft", json={'config': edited, 'expected_revision': 0})
        assert response.status_code == 422, response.text
        assert 'visual_style' in response.text and 'закрепление/диапазон' in response.text
        current = app.state.store.job(original['id'])
        assert current['revision'] == 0 and current['config'] == original['config']
        assert len(client.get(f"/api/story/jobs/{original['id']}/history").json()['entries']) == 1


def test_explicit_policy_edit_is_validated_and_frozen_without_changing_old_policy(tmp_path):
    app = create_app(tmp_path)
    with TestClient(app, headers={'X-Felinema': '1'}) as client:
        original = queued(client)
        edited = deepcopy(original['config'])
        edited['creative_selection']['policies']['visual_style'] = {'mode': 'pinned', 'value': 'User selected blue ink'}
        edited['visual_style'] = 'User selected blue ink'
        response = client.put(f"/api/story/jobs/{original['id']}/draft", json={'config': edited, 'expected_revision': 0})
        assert response.status_code == 200, response.text
        saved = StoryConfig.model_validate(response.json()['config'])
        assert_effective_snapshot(saved)
        assert saved.creative_selection.policies['visual_style'].value == 'User selected blue ink'
        old = client.get(f"/api/story/jobs/{original['id']}/history").json()['entries'][1]['config']
        assert old == original['config']


def test_previously_saved_stale_revision_requires_explicit_refreeze_and_keeps_history(tmp_path):
    app = create_app(tmp_path)
    with TestClient(app, headers={'X-Felinema': '1'}) as client:
        original = queued(client)
        stale = deepcopy(original['config']); stale['speech_speed'] += 1
        # Reproduce the record produced by the earlier draft endpoint.
        app.state.store.save_job_draft(original['id'], stale, 0)
        with pytest.raises(ValueError, match='Замороженный творческий профиль'):
            assert_effective_snapshot(StoryConfig.model_validate(app.state.store.job(original['id'])['config']))
        response = client.put(f"/api/story/jobs/{original['id']}/draft", json={'config': stale, 'expected_revision': 1})
        assert response.status_code == 200, response.text
        assert response.json()['revision'] == 2
        assert_effective_snapshot(StoryConfig.model_validate(response.json()['config']))
        history = client.get(f"/api/story/jobs/{original['id']}/history").json()['entries']
        assert [entry['revision'] for entry in history] == [2, 1, 0]
        assert history[1]['config'] == stale and history[2]['config'] == original['config']
