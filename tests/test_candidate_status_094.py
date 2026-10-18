import json
from types import SimpleNamespace

import pytest

from scripts import candidate_status_094 as observer


def metadata():
    run = {'id': observer.RUN, 'run_attempt': observer.ATTEMPT, 'head_sha': observer.COMMIT,
           'head_branch': observer.BRANCH, 'path': '.github/workflows/desktop.yml', 'event': 'push',
           'head_repository': {'full_name': observer.REPO}, 'status': 'in_progress', 'conclusion': None}
    job = {'id': 123, 'run_id': observer.RUN, 'run_attempt': observer.ATTEMPT, 'head_sha': observer.COMMIT,
           'name': 'windows', 'status': 'in_progress', 'runner_id': 567,
           'started_at': '2026-10-18T10:00:00Z', 'steps': [
               {'number': 1, 'name': 'Python checks', 'status': 'in_progress', 'conclusion': None,
                'started_at': '2026-10-18T10:05:00Z'},
               {'number': 2, 'name': 'SECRET must never be copied', 'status': 'queued'}]}
    artifact = {'id': 789, 'name': f'windows-evidence-{observer.RUN}-1-progress-before-tests',
                'size_in_bytes': 1000, 'expired': False,
                'workflow_run': {'id': observer.RUN, 'head_sha': observer.COMMIT, 'head_branch': observer.BRANCH}}
    return [run, {'total_count': 1, 'jobs': [job]}, {'total_count': 1, 'artifacts': [artifact]}]


def test_exact_snapshot_uses_only_three_metadata_gets_and_omits_arbitrary_text(monkeypatch):
    data, calls = metadata(), []
    def api(endpoint):
        calls.append(endpoint)
        return data[len(calls) - 1]
    monkeypatch.setattr(observer, 'api', api)
    result = observer.snapshot()
    assert calls == list(observer.ENDPOINTS)
    assert result['metadata_complete'] and result['available']
    job = result['jobs'][0]
    assert job['runner_assigned'] and job['status'] == 'in_progress'
    assert job['steps'][0]['stage'] == 'pytest' and job['steps'][0]['status'] == 'in_progress'
    assert job['steps'][0]['started_at'] == '2026-10-18T10:05:00Z'
    assert job['steps'][1]['stage'] == 'other'
    assert 'SECRET' not in json.dumps(result)
    assert result['artifacts'][0]['name'].endswith('-progress-before-tests')


@pytest.mark.parametrize('field,value', [('head_sha', '0' * 40), ('run_attempt', 2), ('event', 'pull_request'),
                                        ('head_branch', 'main'), ('path', '.github/workflows/other.yml')])
def test_mismatched_target_stops_before_jobs_artifacts(monkeypatch, field, value):
    run = metadata()[0]
    run[field] = value
    calls = []
    monkeypatch.setattr(observer, 'api', lambda endpoint: calls.append(endpoint) or run)
    result = observer.snapshot()
    assert calls == [observer.ENDPOINTS[0]]
    assert not result['available'] and 'error' in result


def test_transport_is_explicit_bounded_get_and_reports_only_categories(monkeypatch):
    calls = []
    def command(args, **kwargs):
        calls.append(args)
        assert kwargs['timeout'] == 30
        kwargs['stderr'].write(b'HTTP 403 Forbidden SECRET_TOKEN')
        return SimpleNamespace(returncode=1)
    monkeypatch.setattr(observer.subprocess, 'run', command)
    result = observer.snapshot()
    assert calls == [['gh', 'api', '--method', 'GET', observer.ENDPOINTS[0]]]
    assert result['error']['categories'] == ['forbidden', 'http_403']
    assert 'SECRET_TOKEN' not in json.dumps(result)
    with pytest.raises(ValueError):
        observer.api(f'repos/{observer.REPO}/actions/runs/{observer.RUN}/cancel')
    assert len(calls) == 1


def test_artifact_origin_must_match_and_unknown_names_are_not_exported(monkeypatch):
    data = metadata()
    data[2]['artifacts'][0]['workflow_run']['head_sha'] = '0' * 40
    monkeypatch.setattr(observer, 'api', lambda endpoint: data[observer.ENDPOINTS.index(endpoint)])
    result = observer.snapshot()
    assert 'error' in result and not result.get('metadata_complete')
    data[2]['artifacts'][0]['name'] = 'private-arbitrary-name'
    result = observer.snapshot()
    assert result['metadata_complete'] and result['artifacts'] == []
    assert 'private-arbitrary-name' not in json.dumps(result)


def test_receipt_path_is_fixed_and_validated_observer_identity_cannot_escape(monkeypatch, capsys):
    environment = {'GITHUB_REPOSITORY': observer.REPO, 'GITHUB_REF_NAME': observer.OBSERVER,
                   'GITHUB_EVENT_NAME': 'push', 'GITHUB_RUN_ID': '123', 'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_SHA': 'a' * 40}
    for key, value in environment.items(): monkeypatch.setenv(key, value)
    saved = []
    monkeypatch.setattr(observer, 'snapshot', lambda: {'available': False})
    monkeypatch.setattr(observer, 'append_receipt', lambda root, relative, result: saved.append((relative, result)))
    observer.main()
    assert saved[0][0] == 'diagnostics/v0.9.4/status/123-1.json'
    assert json.loads(capsys.readouterr().out)['observer_commit'] == 'a' * 40
    monkeypatch.setenv('GITHUB_RUN_ID', '../main')
    with pytest.raises(ValueError, match='observer identity'): observer.main()
    assert len(saved) == 1
