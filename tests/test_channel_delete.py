"""Local profile removal keeps files/history and never deletes a YouTube channel."""
from datetime import datetime, timezone
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from autotube.router import create_router
from test_channel_profiles import service_at


def test_delete_last_profile_persists_empty_and_rejects_stale_config(tmp_path):
    service, _ = service_at(tmp_path)
    old = service.config().model_dump()
    result = service.delete_channel('main')
    assert result['history_preserved'] and result['future_publications'] == 'disabled'
    assert service.config().channels == []
    assert service.config().scheduler.active_channel_ids == []
    restored, _ = service_at(tmp_path)
    assert restored.config().channels == []
    with pytest.raises(ValueError, match='retired'):
        restored.save_config(old)
    restored.save_channel({'id': 'new-profile', 'name': 'Новый профиль'})
    assert [channel.id for channel in restored.config().channels] == ['new-profile']


def test_stale_prevalidation_snapshot_cannot_restore_deleted_profile(tmp_path, monkeypatch):
    service, _ = service_at(tmp_path)
    old = service.config()
    service.delete_channel('main')
    # Emulate a save that read its prior config immediately before deletion.
    monkeypatch.setattr(service, 'config', lambda: old)
    with pytest.raises(ValueError, match='retired'):
        service.save_config(old.model_dump())
    assert service.setting('config')['channels'] == []


def test_delete_preserves_active_jobs_files_expenses_and_history_but_stops_pending_work(tmp_path, monkeypatch):
    service, jobs = service_at(tmp_path)
    config = service.config()
    config.mode = 'live'
    config.channels[0].publishing.enabled = True
    config.scheduler.active_channel_ids = ['main']
    service.save_config(config.model_dump())
    episodes = {}
    for state in ('queued', 'waiting_quota', 'running', 'ready', 'scheduled'):
        episode = service._insert_episode('main', 'manual:' + state, 'custom', config, config.production)
        service._update(episode['id'], state=state, job_id='rendering' if state == 'running' else None)
        episodes[state] = episode['id']
    jobs['rendering'] = {'id': 'rendering', 'status': 'running'}
    output = tmp_path / 'jobs' / 'preserved' / 'output.mp4'
    output.parent.mkdir(parents=True)
    output.write_bytes(b'preserved-ready-output')
    service.reserve(.5, 'preserved-spend', 'main')

    def forbidden(*args, **kwargs):
        raise AssertionError('Deletion cannot call a publisher, metadata provider, or enqueue new work')

    monkeypatch.setattr(service, 'publisher_for', forbidden)
    monkeypatch.setattr(service, '_payload', forbidden)
    monkeypatch.setattr(service, '_ensure_thumbnail', forbidden)
    monkeypatch.setattr(service, 'channel_eligible', lambda *args: {'eligible': True})
    service.delete_channel('main')
    assert service.config().scheduler.active_channel_ids == []
    assert service.episode(episodes['queued'])['state'] == 'superseded'
    assert service.episode(episodes['waiting_quota'])['state'] == 'superseded'
    assert service.episode(episodes['running'])['state'] == 'running'
    assert jobs['rendering']['status'] == 'running'
    assert service.episode(episodes['ready'])['state'] == 'ready'
    assert service.episode(episodes['scheduled'])['state'] == 'scheduled'
    assert output.read_bytes() == b'preserved-ready-output'
    assert service.budget_summary()['reserved_usd'] == .5
    with pytest.raises(ValueError, match='удалён'):
        service._dispatch(service.episode(episodes['queued']))
    service._update(episodes['queued'], state='blocked')
    with pytest.raises(ValueError, match='удалён'):
        service.retry(episodes['queued'])
    service._finish_metadata()  # Retired ready episodes do not incur new editorial calls.
    assert service.episode(episodes['ready'])['state'] == 'ready'
    ready = service.episode(episodes['ready'])
    snapshot = json.loads(ready['config'])
    snapshot['publish_policy'] = 'scheduled'
    ready['config'] = json.dumps(snapshot)
    # Even a scheduler's pre-deletion snapshot cannot start a new upload.
    service._publish(ready, config, datetime.now(timezone.utc))
    assert service.episode(episodes['scheduled'])['state'] == 'scheduled'


def test_delete_api_supports_last_profile_and_empty_start_returns_actionable_422(tmp_path):
    router = create_router(tmp_path, lambda payload: {'id': 'unused'}, lambda: [], lambda ident: None)
    app = FastAPI()
    app.include_router(router)
    with TestClient(app) as client:
        response = client.delete('/api/autotube/channels/main')
        assert response.status_code == 200, response.text
        assert response.json()['accepted_youtube_schedules'] == 'unchanged_in_youtube_studio'
        assert client.get('/api/autotube/channels').json()['channels'] == []
        for route in ('start', 'estimate'):
            response = client.post('/api/autotube/story/' + route, json={})
            assert response.status_code == 422, response.text
            assert 'Создайте локальный профиль' in response.json()['detail']
        response = client.post('/api/autotube/channels', json={'id': 'replacement', 'name': 'Новый'})
        assert response.status_code == 200, response.text
        assert [channel['id'] for channel in client.get('/api/autotube/channels').json()['channels']] == ['replacement']
