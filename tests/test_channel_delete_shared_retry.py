"""Removing an AutoTube profile blocks shared queue starts and retries."""
import time

import pytest
from fastapi.testclient import TestClient

from autotube.service import AutoTubeService
from studio.api import create_app
from studio.store import Store


def automation(store):
    return AutoTubeService(store.directory, store.enqueue, store.jobs, store.job,
                           retry_job=store.retry_job)


@pytest.mark.parametrize('status', ['failed', 'interrupted', 'cancelled', 'partial'])
@pytest.mark.parametrize('legacy', [False, True], ids=['execution-context', 'legacy-binding'])
def test_deleted_profile_cannot_retry_from_shared_api(tmp_path, status, legacy):
    app = create_app(tmp_path)
    store = app.state.store
    service = automation(store)
    config = service.config()
    episode = service._insert_episode('main', 'manual:retry-test', 'custom', config, config.production)
    context = {} if legacy else {'channel_id': 'main', 'autotube_episode_id': episode['id']}
    job = store.enqueue({'mode': 'story', 'config': {}, 'execution_context': context})
    service._update(episode['id'], state='failed', job_id=job['id'])
    store.finish_job(job['id'], status, error='Saved failure')
    output = tmp_path / 'jobs' / job['id'] / 'preserved.mp4'
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b'preserved render checkpoint')
    before = store.job(job['id'])
    client = TestClient(app, headers={'X-Felinema': '1'})

    assert client.delete('/api/autotube/channels/main').status_code == 200
    response = client.post(f"/api/jobs/{job['id']}/retry")

    assert response.status_code == 409
    assert 'Профиль канала удалён' in response.json()['detail']
    assert store.job(job['id']) == before
    assert service.episode(episode['id'])['job_id'] == job['id']
    assert output.read_bytes() == b'preserved render checkpoint'


def test_live_channel_and_standalone_retries_stay_available(tmp_path):
    store = Store(tmp_path)
    service = automation(store)
    linked = store.enqueue({'mode': 'story', 'config': {}, 'execution_context': {
        'channel_id': 'main', 'autotube_episode_id': 'persisted-association'}})
    store.finish_job(linked['id'], 'failed')
    assert store.retry_job(linked['id'])['status'] == 'queued'
    assert store.claim_job()['id'] == linked['id']

    service.delete_channel('main')
    # Deletion leaves an already started render able to finish.
    store.finish_job(linked['id'], 'completed', result={'video': 'finished.mp4'})
    assert store.job(linked['id'])['status'] == 'completed'
    standalone = store.enqueue({'mode': 'story', 'config': {}})
    store.finish_job(standalone['id'], 'failed')
    assert store.retry_job(standalone['id'])['status'] == 'queued'


@pytest.mark.parametrize('deferred', [False, True], ids=['queued', 'provider-wait'])
@pytest.mark.parametrize('legacy', [False, True], ids=['execution-context', 'legacy-binding'])
def test_deleted_profile_never_claims_queued_or_deferred_render(tmp_path, monkeypatch, deferred, legacy):
    store = Store(tmp_path)
    service = automation(store)
    config = service.config()
    episode = service._insert_episode('main', 'manual:claim-test', 'custom', config, config.production,
                                     payload={'mode': 'story', 'config': {'title': 'Original cloud render'}})
    job = service._dispatch(episode)
    assert service.episode(episode['id'])['state'] == 'running'
    assert store.job(job['id'])['status'] == 'queued'
    due = time.time() + 60
    if deferred:
        assert store.claim_job()['id'] == job['id']
        store.defer_job(job['id'], due, 'Saved quota wait')
    if legacy:
        with store.connection(write=True) as db:
            db.execute("UPDATE jobs SET execution_context='{}' WHERE id=?", (job['id'],))
    output = tmp_path / 'jobs' / job['id'] / 'checkpoint.json'
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_bytes(b'preserved provider checkpoint')
    standalone = store.enqueue({'mode': 'general', 'config': {}})
    service.delete_channel('main')
    monkeypatch.setattr('studio.store.time.time', lambda: due + 1)

    # A fresh worker must skip the retired job without starving unrelated work.
    assert Store(tmp_path).claim_job()['id'] == standalone['id']
    stopped = store.job(job['id'])
    assert stopped['status'] == 'cancelled'
    assert 'Профиль канала удалён' in stopped['error']
    assert stopped['config'] == job['config']
    assert output.read_bytes() == b'preserved provider checkpoint'
    assert store.claim_job() is None
    service.reconcile()
    assert service.episode(episode['id'])['job_id'] == job['id']
    assert service.episode(episode['id'])['state'] == 'blocked'
