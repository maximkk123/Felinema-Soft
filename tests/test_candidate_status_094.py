import json
from types import SimpleNamespace

import pytest

from scripts import candidate_status_094 as observer

RUN, ATTEMPT = 39109000000, 1
ENDPOINTS = (observer.DISCOVERY, *observer.endpoints(RUN, ATTEMPT))


def metadata():
    run = {'id': RUN, 'run_attempt': ATTEMPT, 'head_sha': observer.COMMIT,
           'head_branch': observer.BRANCH, 'path': '.github/workflows/desktop.yml', 'event': 'push',
           'head_repository': {'full_name': observer.REPO}, 'status': 'in_progress', 'conclusion': None}
    job = {'id': 123, 'run_id': RUN, 'run_attempt': ATTEMPT, 'head_sha': observer.COMMIT,
           'name': 'windows', 'status': 'in_progress', 'runner_id': 567,
           'started_at': '2026-10-18T10:00:00Z', 'steps': [
               {'number': 1, 'name': 'Python checks', 'status': 'in_progress', 'conclusion': None,
                'started_at': '2026-10-18T10:05:00Z'},
               {'number': 2, 'name': 'SECRET must never be copied', 'status': 'queued'}]}
    artifact = {'id': 789, 'name': f'windows-evidence-{RUN}-1-reused',
                'size_in_bytes': 1000, 'expired': False,
                'workflow_run': {'id': RUN, 'head_sha': observer.COMMIT, 'head_branch': observer.BRANCH}}
    return [{'total_count': 1, 'workflow_runs': [dict(run)]}, run,
            {'total_count': 1, 'jobs': [job]}, {'total_count': 1, 'artifacts': [artifact]}]


def test_exact_snapshot_uses_discovery_and_three_metadata_gets_and_omits_arbitrary_text(monkeypatch):
    data, calls = metadata(), []
    def api(endpoint, *, allowed=(observer.DISCOVERY,)):
        assert endpoint in allowed
        calls.append(endpoint)
        return data[len(calls) - 1]
    monkeypatch.setattr(observer, 'api', api)
    result = observer.snapshot()
    assert calls == list(ENDPOINTS)
    assert result['metadata_complete'] and result['available']
    job = result['jobs'][0]
    assert job['runner_assigned'] and job['status'] == 'in_progress'
    assert job['steps'][0]['stage'] == 'pytest' and job['steps'][0]['status'] == 'in_progress'
    assert job['steps'][0]['started_at'] == '2026-10-18T10:05:00Z'
    assert job['steps'][1]['stage'] == 'other'
    assert 'SECRET' not in json.dumps(result)
    assert result['artifacts'][0]['name'].endswith('-reused')


@pytest.mark.parametrize('field,value', [('head_sha', '0' * 40), ('run_attempt', 2), ('event', 'pull_request'),
                                        ('head_branch', 'main'), ('path', '.github/workflows/other.yml')])
def test_mismatched_target_stops_before_jobs_artifacts(monkeypatch, field, value):
    data = metadata()
    data[1][field] = value
    calls = []
    monkeypatch.setattr(observer, 'api', lambda endpoint, **_: calls.append(endpoint) or data[ENDPOINTS.index(endpoint)])
    result = observer.snapshot()
    assert calls == list(ENDPOINTS[:2])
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
    assert calls == [['gh', 'api', '--method', 'GET', observer.DISCOVERY]]
    assert result['error']['categories'] == ['forbidden', 'http_403']
    assert 'SECRET_TOKEN' not in json.dumps(result)
    with pytest.raises(ValueError):
        observer.api(f'repos/{observer.REPO}/actions/runs/{RUN}/cancel')
    assert len(calls) == 1


def test_artifact_origin_must_match_and_unknown_names_are_not_exported(monkeypatch):
    data = metadata()
    data[3]['artifacts'][0]['workflow_run']['head_sha'] = '0' * 40
    monkeypatch.setattr(observer, 'api', lambda endpoint, **_: data[ENDPOINTS.index(endpoint)])
    result = observer.snapshot()
    assert 'error' in result and not result.get('metadata_complete')
    data[3]['artifacts'][0]['name'] = 'private-arbitrary-name'
    result = observer.snapshot()
    assert result['metadata_complete'] and result['artifacts'] == []
    assert 'private-arbitrary-name' not in json.dumps(result)


@pytest.mark.parametrize('scenario', ['missing', 'duplicate', 'candidate_only'])
def test_discovery_never_falls_back_to_another_branch_or_arbitrary_run(monkeypatch, scenario):
    row = metadata()[1]
    rows = [] if scenario == 'missing' else [dict(row), dict(row)] if scenario == 'duplicate' else [dict(row, head_branch='codex/windows-release-0.9.4')]
    calls = []
    monkeypatch.setattr(observer, 'api', lambda endpoint: calls.append(endpoint) or {'total_count': len(rows), 'workflow_runs': rows})
    result = observer.snapshot()
    assert calls == [observer.DISCOVERY]
    assert not result['available'] and result['error']['categories'] == ['tag_run_unavailable_or_ambiguous']


def test_discovery_ignores_same_commit_candidate_and_selects_exact_tag(monkeypatch):
    data = metadata()
    data[0]['workflow_runs'].append(dict(data[1], id=39107466938, head_branch='codex/windows-release-0.9.4'))
    data[0]['total_count'] = 2
    monkeypatch.setattr(observer, 'api', lambda endpoint, **_: data[ENDPOINTS.index(endpoint)])
    result = observer.snapshot()
    assert result['metadata_complete'] and result['run_id'] == RUN and result['branch'] == 'v0.9.4'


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
