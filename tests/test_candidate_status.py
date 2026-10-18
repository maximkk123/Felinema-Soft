import json
import sys
from types import SimpleNamespace

import pytest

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
    monkeypatch.setattr(sys, 'argv', ['candidate_status.py'])
    monkeypatch.setattr(status, 'snapshot', lambda *args: {'schema': 1, 'runs': []})
    saved = []
    monkeypatch.setattr(status, 'append_receipt', lambda root, path, body: saved.append((path, body)))
    status.main()
    assert saved[0][0] == 'status/windows-0.9.3/999-1.json'
    assert saved[0][1]['diagnostic_url'].endswith('/runs/999/attempts/1')


def test_log_summary_strips_parameters_and_only_keeps_known_test_sources():
    known = {f'tests/test_fixture.py::test_case_{i}' for i in range(8)}
    lines = [f'2026-10-18T01:00:00.1234567Z tests/test_fixture.py::test_case_{i}[DO_NOT_COPY_SECRET] PASSED [ 10% ]' for i in range(6)]
    # Actual pytest progress has no trailing space inside its percentage brackets.
    lines = [line.replace('10% ]', '10%]') for line in lines]
    lines += ['tests/test_fixture.py::test_case_6[DO_NOT_COPY_SECRET] FAILED [ 20%]',
              'tests/test_fixture.py::test_case_7[DO_NOT_COPY_SECRET]',
              'tests/test_private.py::DO_NOT_COPY_SECRET PASSED [ 99%]',
              'AssertionError: DO_NOT_COPY_SECRET', 'GH_TOKEN=DO_NOT_COPY_SECRET',
              '++++++++++++++++++++++++++++ Timeout ++++++++++++++++++++++++++++']
    result = status.parse_test_log('\n'.join(lines), known)
    assert result['counts']['passed'] == 6 and result['counts']['failed'] == 1
    assert result['counts']['running'] == 1 and len(result['last_tests']) == 5
    assert result['last_tests'][-1] == {'test': 'tests/test_fixture.py::test_case_7', 'outcome': 'running'}
    assert result['pytest_timeout_marker'] is True
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(result)


def test_running_log_404_only_records_unavailable(monkeypatch):
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        return SimpleNamespace(returncode=1, stderr=b'HTTP404 DO_NOT_COPY_SECRET')
    monkeypatch.setattr(status.subprocess, 'run', run)
    assert status.running_tests(456) == {'available': False}
    assert calls == [['gh', 'api', f'repos/{status.REPO}/actions/jobs/456/logs']]


def test_running_log_reads_bounded_output_but_exports_no_log_body(monkeypatch):
    ident = 'tests/test_release_progress.py::test_real_pytest_failure_keeps_failure_identity_and_nonzero_session_exit'
    assert ident in status.source_tests()
    def run(command, **kwargs):
        kwargs['stdout'].write((ident + '[DO_NOT_COPY_SECRET] PASSED [ 1%]\nDO_NOT_COPY_SECRET\n').encode())
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(status.subprocess, 'run', run)
    result = status.running_tests(456)
    assert result['last_tests'] == [{'test': ident, 'outcome': 'passed'}]
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(result)


@pytest.mark.parametrize('changes,expected', [
    ({}, 'accepted'), ({'status': 'completed'}, 'already_completed'),
    ({'head_sha': 'b' * 40}, 'failed'), ({'run_attempt': 2}, 'failed'),
    ({'id': 999}, 'failed'), ({'head_branch': 'main'}, 'failed'),
    ({'path': 'other.yml'}, 'failed'), ({'head_repository': {'full_name': 'other/repository'}}, 'failed'),
])
def test_cancel_only_exact_obsolete_run_after_verified_get(monkeypatch, changes, expected):
    calls = []
    value = run_fixture() | {'id': status.OBSOLETE_RUN, 'head_sha': status.OBSOLETE_SHA, 'run_attempt': 1} | changes
    def api(endpoint):
        calls.append(('get', endpoint))
        return value
    def run(command, **kwargs):
        calls.append(('post', command))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(status, 'api', api)
    monkeypatch.setattr(status.subprocess, 'run', run)
    assert status.cancel_obsolete()['outcome'] == expected
    assert calls[0] == ('get', f'repos/{status.REPO}/actions/runs/{status.OBSOLETE_RUN}')
    assert len(calls) == (2 if expected == 'accepted' else 1)
    if expected == 'accepted':
        assert calls[1][1] == ['gh', 'api', '--method', 'POST', f'repos/{status.REPO}/actions/runs/{status.OBSOLETE_RUN}/cancel']


def test_explicit_cancel_happens_after_log_snapshot(monkeypatch):
    for key, value in {'GITHUB_REPOSITORY': status.REPO, 'GITHUB_REF_NAME': 'codex/release-status-0.9.3',
                       'GITHUB_RUN_ID': '999', 'GITHUB_RUN_ATTEMPT': '1'}.items(): monkeypatch.setenv(key, value)
    calls = []
    monkeypatch.setattr(sys, 'argv', ['candidate_status.py', '--read-running-tests', '--cancel-obsolete'])
    monkeypatch.setattr(status, 'snapshot', lambda flag: calls.append(('snapshot', flag)) or {'runs': []})
    monkeypatch.setattr(status, 'cancel_obsolete', lambda: calls.append(('cancel',)) or {'outcome': 'accepted'})
    monkeypatch.setattr(status, 'append_receipt', lambda *args: calls.append(('receipt',)))
    status.main()
    assert calls == [('snapshot', True), ('cancel',), ('receipt',)]
