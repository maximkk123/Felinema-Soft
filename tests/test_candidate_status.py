import json
from types import SimpleNamespace

from scripts import candidate_status as status


def run_fixture():
    return {'id': 123, 'run_attempt': 2, 'head_sha': 'a' * 40, 'head_branch': status.BRANCH,
        'path': status.WORKFLOW, 'event': 'push', 'head_repository': {'full_name': status.REPO},
        'status': 'in_progress', 'conclusion': None, 'created_at': '2026-10-18T00:27:27Z',
        'display_title': 'DO_NOT_COPY_SECRET', 'actor': {'login': 'DO_NOT_COPY_SECRET'}}


def test_snapshot_distinguishes_queue_and_active_step_without_raw_names_or_private_fields(monkeypatch):
    calls = []
    def api(endpoint):
        calls.append(endpoint)
        if '/workflows/' in endpoint: return {'workflow_runs': [run_fixture()]}
        return {'total_count': 2, 'jobs': [
            {'id': 456, 'run_id': 123, 'head_sha': 'a' * 40, 'name': 'windows', 'status': 'in_progress',
             'runner_id': 987, 'runner_name': 'DO_NOT_COPY_SECRET', 'started_at': '2026-10-18T00:28:00Z',
             'steps': [{'number': 10, 'name': 'Python checks', 'status': 'in_progress', 'conclusion': None},
                       {'number': 11, 'name': 'DO_NOT_COPY_SECRET', 'status': 'pending', 'conclusion': None}]},
            {'id': 457, 'run_id': 123, 'head_sha': 'a' * 40, 'name': 'receipt-windows-candidate',
             'status': 'queued', 'runner_id': 0, 'steps': []}]}
    monkeypatch.setattr(status, 'api', api)
    result = status.snapshot()
    jobs = result['runs'][0]['jobs']
    assert jobs[0]['runner_assigned'] and jobs[0]['steps'][0]['stage'] == 'pytest'
    assert jobs[0]['steps'][0]['status'] == 'in_progress'
    assert not jobs[1]['runner_assigned'] and jobs[1]['status'] == 'queued'
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(result)
    assert len(calls) == 2 and '/attempts/2/jobs?' in calls[1]
    assert all('/logs' not in endpoint for endpoint in calls)


def test_foreign_workflow_is_not_queried_and_job_failure_preserves_observed_run(monkeypatch):
    original = run_fixture()
    foreign = original | {'head_branch': 'unrelated'}
    def api(endpoint):
        if '/workflows/' in endpoint: return {'workflow_runs': [foreign, original]}
        raise ValueError('DO_NOT_COPY_SECRET')
    monkeypatch.setattr(status, 'api', api)
    result = status.snapshot()
    assert len(result['runs']) == 1 and result['runs'][0]['commit'] == 'a' * 40
    assert result['runs'][0]['jobs_error'] == 'metadata_unavailable'
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(result)


def test_transport_only_invokes_read_api_and_never_exports_error_body(monkeypatch):
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=1, stdout=b'', stderr=b'DO_NOT_COPY_SECRET')
    monkeypatch.setattr(status.subprocess, 'run', run)
    result = status.snapshot()
    assert result['runs'] == [] and result['runs_error'] == 'metadata_unavailable'
    assert len(calls) == 1 and calls[0][:2] == ['gh', 'api']
    assert not any(argument in {'--method', '-X', '--field', '-f'} for argument in calls[0])
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(result)


def test_only_new_status_receipt_is_written(monkeypatch):
    for key, value in {'GITHUB_REPOSITORY': status.REPO, 'GITHUB_REF_NAME': 'codex/release-status-0.9.3',
                       'GITHUB_RUN_ID': '999', 'GITHUB_RUN_ATTEMPT': '1'}.items(): monkeypatch.setenv(key, value)
    monkeypatch.setattr(status, 'snapshot', lambda: {'schema': 1, 'runs': []})
    saved = []
    monkeypatch.setattr(status, 'append_receipt', lambda root, path, body: saved.append((path, body)))
    status.main()
    assert saved[0][0] == 'status/windows-0.9.3/999-1.json'
    assert saved[0][1]['diagnostic_url'].endswith('/runs/999/attempts/1')
