"""Boundary, transaction and actual free AutoTube export integration checks."""
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
import json
from pathlib import Path
import sqlite3
import sys
import threading
import time

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from studio.api import create_app
from studio.paths import contained_file
from studio.runtime import JobContext, Cancelled
from studio.store import Store, Conflict
from studio.worker import Worker, WorkerLock


@pytest.fixture
def client(tmp_path):
    with TestClient(create_app(tmp_path), headers={"X-Felinema": "1"}) as value:
        yield value


def test_local_boundary_validation_and_missing_files(client):
    assert client.post('/api/projects', headers={'X-Felinema': '0'}, json={}).status_code == 403
    assert client.post('/api/projects', headers={'Origin': 'https://foreign.example'}, json={}).status_code == 403
    assert client.get('/api/health', headers={'Host': 'foreign.example'}).status_code == 400
    response = client.post('/api/config/validate', json={'mode': 'general', 'config': {'output': {'resolution': '8K'}}})
    assert response.status_code == 422
    assert 'input' not in response.json()['detail'][0]
    assert client.get('/api/no-such-route').status_code == 404
    assert client.get('/not-existing.js').status_code == 404
    assert client.get('/api/jobs/nonexistent/files/output.mp4').status_code == 404


def test_partial_import_unicode_and_range(client):
    buffer = BytesIO()
    Image.new('RGB', (180, 120), '#789079').save(buffer, format='PNG')
    response = client.post('/api/assets', files=[('files', ('Кот у маяка.png', buffer.getvalue(), 'image/png')),
                                               ('files', ('сломанный.mp4', b'broken', 'video/mp4'))])
    assert response.status_code == 200, response.text
    data = response.json()
    assert len(data['assets']) == len(data['errors']) == 1
    asset = data['assets'][0]
    assert asset['name'] == 'Кот у маяка.png' and 'path' not in asset
    result = client.get(asset['url'], headers={'Range': 'bytes=0-15'})
    assert result.status_code == 206 and result.content == buffer.getvalue()[:16]
    assert len(list((client.app.state.data_dir / 'assets').iterdir())) == 1


def test_project_trash_blocks_late_save_and_active_job(client):
    config = client.get('/api/story/demo').json()
    payload = {'name': 'Маяк', 'mode': 'story', 'config': config}
    project = client.post('/api/projects', json=payload).json()
    ident = project['id']
    assert client.request('DELETE', f'/api/projects/{ident}', json={'confirm_name': 'wrong'}).status_code == 409
    queued = client.post('/api/jobs', json={'mode': 'story', 'config': config, 'project_id': ident}).json()
    assert client.request('DELETE', f'/api/projects/{ident}', json={'confirm_name': 'Маяк'}).status_code == 409
    client.post(f"/api/jobs/{queued['id']}/cancel")
    assert client.request('DELETE', f'/api/projects/{ident}', json={'confirm_name': 'Маяк'}).status_code == 200
    assert client.put(f'/api/projects/{ident}', json=payload).status_code == 409
    assert client.post(f"/api/jobs/{queued['id']}/retry").status_code == 409
    assert len(client.get('/api/projects?trash=true').json()) == 1
    assert client.post(f'/api/projects/{ident}/restore').status_code == 200
    assert client.put(f'/api/projects/{ident}', json=payload).status_code == 200


def test_queue_snapshot_external_id_and_recovery(tmp_path):
    store = Store(tmp_path)
    payload = {'mode': 'story', 'kind': 'automatic', 'config': {'title': 'Original'}, 'external_id': 'episode-1'}
    first = store.enqueue(payload)
    assert store.enqueue(payload)['id'] == first['id']
    payload['config']['title'] = 'Changed'
    assert store.job(first['id'])['config']['title'] == 'Original'
    with pytest.raises(Conflict):
        store.enqueue(payload)
    store.claim_job()
    store.recover_interrupted()
    assert store.job(first['id'])['status'] == 'interrupted'
    assert store.retry_job(first['id'])['id'] == first['id']
    assert len(store.jobs()) == 1


def test_enqueue_delete_race_never_runs_trashed_project(tmp_path):
    store = Store(tmp_path)
    project = store.save_project('Race', 'general', {})
    gate = threading.Barrier(2)
    def enqueue():
        gate.wait()
        try:
            return store.enqueue({'mode': 'general', 'config': {}, 'project_id': project['id']})
        except Conflict:
            return None
    def trash():
        gate.wait()
        try:
            store.trash_project(project['id'], 'Race')
            return True
        except Conflict:
            return False
    with ThreadPoolExecutor(2) as pool:
        a, b = pool.submit(enqueue), pool.submit(trash)
        job, deleted = a.result(), b.result()
    assert bool(job) != deleted
    assert not (store.jobs() and store.projects(trash=True))


def test_containment_worker_ownership_and_cancellation(tmp_path):
    data = Store(tmp_path).directory
    outside = tmp_path.parent / (tmp_path.name + '-secret')
    outside.write_text('private', encoding='utf-8')
    (data / 'assets/link').symlink_to(outside)
    for name in ('../outside', 'link', 'C:\\file', '/absolute'):
        with pytest.raises((ValueError, FileNotFoundError)):
            contained_file(data / 'assets', name)
    (data / 'jobs/root-link').symlink_to(outside.parent, target_is_directory=True)
    with pytest.raises(ValueError):
        contained_file(data / 'jobs/root-link', outside.name)
    with WorkerLock(data / 'worker.lock'):
        with pytest.raises(RuntimeError):
            with WorkerLock(data / 'worker.lock'):
                pass
    start = time.monotonic()
    context = JobContext(data, 'cancel', lambda _: None, lambda: time.monotonic() - start > .3, lambda *args: None)
    with pytest.raises(Cancelled):
        context.run([sys.executable, '-c', 'import time;time.sleep(30)'])
    assert time.monotonic() - start < 5


@pytest.mark.integration
def test_actual_autotube_story_video_through_api(client, monkeypatch):
    # Any attempted cloud request is a test failure; all assets and speech local.
    from studio.cloud import ProviderClient
    monkeypatch.setattr(ProviderClient, '__init__', lambda *args, **kw: pytest.fail('Free demo invoked a cloud provider'))
    config = client.get('/api/story/demo').json()
    config['script_text'] = 'Кот увидел маяк. Море стало спокойным.'
    config['generation_count'] = 2
    config['output_resolution'] = '480p'
    config['orientation'] = 'landscape'
    response = client.post('/api/autotube/demo', json={'kind': 'short', 'config': config})
    assert response.status_code == 200, response.text
    queued = response.json()
    job_id = queued['id']
    Worker(client.app.state.data_dir).run(once=True)
    job = client.get(f'/api/jobs/{job_id}').json()
    assert job['status'] == 'completed', job.get('error')
    result = job['result']
    output = client.get(result['output_url'], headers={'Range': 'bytes=0-1023'})
    assert output.status_code == 206 and len(output.content) == 1024
    status = client.get('/api/autotube/status').json()
    demo = next(value for value in status['demo_videos'] if value['job_id'] == job_id)
    assert client.get(demo['video_url'], headers={'Range': 'bytes=0-31'}).status_code == 206
    folder = client.app.state.data_dir / 'jobs' / job_id
    assert (folder / 'output.mp4').stat().st_size > 1024
    assert (folder / 'captions.srt').is_file()
    assert client.get('/api/provider-budgets').json()['total_accounted_usd'] == 0


def test_provider_errors_are_actionable_and_prices_explicit(client):
    result = client.put('/api/providers/unknown/key', json={'key': 'not-a-real-key'})
    assert result.status_code == 400
    result = client.put('/api/provider-tariffs/fal-ai/nano-banana-pro', json={})
    assert result.status_code == 400
    catalog = client.get('/api/provider-capabilities')
    assert catalog.status_code == 200
    assert any(item['id'] == 'fal-ai/nano-banana-pro' for item in catalog.json())
