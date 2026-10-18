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
    monkeypatch.setattr(sys, 'argv', ['candidate_status.py', '--read-running-tests', '--include-pytest-diagnostic'])
    calls = []
    monkeypatch.setattr(status, 'snapshot', lambda *args, **kwargs: calls.append((args, kwargs)) or {'schema': 1, 'runs': []})
    monkeypatch.setattr(status, 'cancel_obsolete', lambda: pytest.fail('Read-only refresh must not cancel runs'))
    saved = []
    monkeypatch.setattr(status, 'append_receipt', lambda root, path, body: saved.append((path, body)))
    status.main()
    assert saved[0][0] == 'status/windows-0.9.3/999-1.json'
    assert saved[0][1]['diagnostic_url'].endswith('/runs/999/attempts/1')
    assert saved[0][1]['package_diagnostic'] == {'schema': 1, 'runs': []}
    assert calls == [((True,), {'include_pytest_diagnostic': True}),
                     ((), {'branch': status.PACKAGE_BRANCH, 'workflow': status.PACKAGE_WORKFLOW,
                           'job_names': status.PACKAGE_JOBS})]


def test_package_snapshot_uses_exact_endpoint_and_only_native_jobs_without_logs_or_post(monkeypatch):
    native_run = run_fixture() | {'head_branch': status.PACKAGE_BRANCH, 'path': status.PACKAGE_WORKFLOW}
    jobs = [{'id': 456 + i, 'run_id': 123, 'head_sha': 'a' * 40, 'name': name,
             'status': 'in_progress', 'steps': [{'number': 1, 'name': 'Build Windows installer', 'status': 'in_progress'}]}
            for i, name in enumerate(('started', 'windows', 'receipt', 'receipt-windows-candidate'))]
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        value = {'workflow_runs': [native_run]} if '/workflows/' in command[-1] else {'total_count': len(jobs), 'jobs': jobs}
        return SimpleNamespace(returncode=0, stdout=json.dumps(value).encode())
    monkeypatch.setattr(status.subprocess, 'run', run)
    monkeypatch.setattr(status, 'running_tests', lambda *args, **kwargs: pytest.fail('No package diagnostic log reads'))
    monkeypatch.setattr(status, 'cancel_obsolete', lambda: pytest.fail('No package diagnostic cancellation'))
    result = status.snapshot(True, True, branch=status.PACKAGE_BRANCH,
                             workflow=status.PACKAGE_WORKFLOW, job_names=status.PACKAGE_JOBS)
    assert result['branch'] == status.PACKAGE_BRANCH
    assert [job['name'] for job in result['runs'][0]['jobs']] == ['started', 'windows', 'receipt']
    assert result['runs'][0]['jobs'][1]['steps'][0]['status'] == 'in_progress'
    assert calls == [
        ['gh', 'api', f'repos/{status.REPO}/actions/workflows/windows-package-diagnostic.yml/runs?branch={status.PACKAGE_BRANCH}&event=push&per_page=5'],
        ['gh', 'api', f'repos/{status.REPO}/actions/runs/123/attempts/2/jobs?per_page=100']]


@pytest.mark.parametrize('changes', [
    {'head_branch': status.BRANCH}, {'path': status.WORKFLOW}, {'event': 'pull_request'},
    {'head_repository': {'full_name': 'other/repository'}},
])
def test_package_snapshot_rejects_foreign_identity_before_reading_jobs(monkeypatch, changes):
    native_run = run_fixture() | {'head_branch': status.PACKAGE_BRANCH, 'path': status.PACKAGE_WORKFLOW} | changes
    calls = []
    def api(endpoint):
        calls.append(endpoint)
        assert '/workflows/windows-package-diagnostic.yml/runs?' in endpoint
        return {'workflow_runs': [native_run]}
    monkeypatch.setattr(status, 'api', api)
    result = status.snapshot(branch=status.PACKAGE_BRANCH, workflow=status.PACKAGE_WORKFLOW, job_names=status.PACKAGE_JOBS)
    assert result['runs'] == [] and len(calls) == 1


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
    error = b'gh: Not Found (HTTP 404) DO_NOT_COPY_SECRET'
    def run(command, **kwargs):
        calls.append(command)
        kwargs['stderr'].write(error)
        return SimpleNamespace(returncode=1)
    monkeypatch.setattr(status.subprocess, 'run', run)
    result = status.running_tests(456)
    assert result == {'available': False, 'transport': {'returncode': 1, 'stdout_bytes': 0,
        'stderr_bytes': len(error), 'categories': ['http_404', 'not_found']}}
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(result)
    assert calls == [['gh', 'api', f'repos/{status.REPO}/actions/jobs/456/logs']]


def test_log_transport_classifies_both_streams_without_exporting_body(monkeypatch):
    def run(command, **kwargs):
        assert kwargs['stdout'] != status.subprocess.PIPE and kwargs['stderr'] != status.subprocess.PIPE
        kwargs['stdout'].write(b'{"message":"Resource not accessible by integration","private":"DO_NOT_COPY_SECRET"}')
        kwargs['stderr'].write(b'gh: Forbidden (HTTP 403) DO_NOT_COPY_SECRET')
        return SimpleNamespace(returncode=1)
    monkeypatch.setattr(status.subprocess, 'run', run)
    result = status.running_tests(456)
    assert result['transport']['categories'] == ['forbidden', 'http_403', 'integration_permission']
    assert not result['available'] and 'DO_NOT_COPY_SECRET' not in json.dumps(result)


def test_oversize_log_transport_caps_counts_and_diagnostic_read(monkeypatch):
    limit = 16 * 1024 * 1024
    def run(command, **kwargs):
        kwargs['stdout'].write(b'HTTP 404 Not Found DO_NOT_COPY_SECRET')
        kwargs['stdout'].seek(limit + 100)
        kwargs['stdout'].write(b'HTTP 403 Forbidden')
        kwargs['stderr'].seek(limit + 100)
        kwargs['stderr'].write(b'DO_NOT_COPY_SECRET')
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(status.subprocess, 'run', run)
    result = status.running_tests(456)
    assert result == {'available': False, 'transport': {'returncode': 0, 'stdout_bytes': limit,
        'stderr_bytes': limit, 'categories': ['forbidden', 'http_403']}}
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(result)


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
    ({'event': 'pull_request'}, 'failed'), ({'status': 'unknown'}, 'failed'),
])
def test_cancel_only_exact_obsolete_run_after_verified_get(monkeypatch, changes, expected):
    calls = []
    value = run_fixture() | {'id': status.OBSOLETE_RUN, 'head_sha': status.OBSOLETE_SHA, 'run_attempt': 1} | changes
    def api(endpoint):
        calls.append(('get', endpoint))
        if '/git/ref/heads/' in endpoint:
            return {'ref': 'refs/heads/' + status.BRANCH, 'object': {'type': 'commit', 'sha': 'c' * 40}}
        return value
    def run(command, **kwargs):
        calls.append(('post', command))
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(status, 'api', api)
    monkeypatch.setattr(status.subprocess, 'run', run)
    assert status.cancel_obsolete()['outcome'] == expected
    assert calls[0] == ('get', f'repos/{status.REPO}/actions/runs/{status.OBSOLETE_RUN}')
    assert len(calls) == (3 if expected == 'accepted' else 1)
    if expected == 'accepted':
        assert calls[1] == ('get', f'repos/{status.REPO}/git/ref/heads/{status.BRANCH}')
        assert calls[2][1] == ['gh', 'api', '--method', 'POST', f'repos/{status.REPO}/actions/runs/{status.OBSOLETE_RUN}/cancel']


@pytest.mark.parametrize('branch,expected', [
    ({'ref': 'refs/heads/' + status.BRANCH, 'object': {'type': 'commit', 'sha': status.OBSOLETE_SHA}}, 'branch_not_advanced'),
    ({'ref': 'refs/heads/main', 'object': {'type': 'commit', 'sha': 'c' * 40}}, 'failed'),
    ({'ref': 'refs/heads/' + status.BRANCH, 'object': {'type': 'tag', 'sha': 'c' * 40}}, 'failed'),
    ({'ref': 'refs/heads/' + status.BRANCH, 'object': {'type': 'commit', 'sha': 'invalid'}}, 'failed'),
    ({}, 'failed'),
])
def test_cancel_requires_verified_candidate_branch_to_have_advanced(monkeypatch, branch, expected):
    calls = []
    def api(endpoint):
        calls.append(endpoint)
        if '/git/ref/heads/' in endpoint: return branch
        return completed_obsolete_run() | {'status': 'in_progress'}
    monkeypatch.setattr(status, 'api', api)
    monkeypatch.setattr(status.subprocess, 'run', lambda *args, **kwargs: pytest.fail('No POST without verified advancement'))
    assert status.cancel_obsolete()['outcome'] == expected
    assert len(calls) == 2


def test_explicit_cancel_happens_after_log_snapshot(monkeypatch):
    for key, value in {'GITHUB_REPOSITORY': status.REPO, 'GITHUB_REF_NAME': 'codex/release-status-0.9.3',
                       'GITHUB_RUN_ID': '999', 'GITHUB_RUN_ATTEMPT': '1'}.items(): monkeypatch.setenv(key, value)
    calls = []
    monkeypatch.setattr(sys, 'argv', ['candidate_status.py', '--read-running-tests', '--cancel-obsolete'])
    monkeypatch.setattr(status, 'snapshot', lambda flag=False, **kwargs: calls.append(('snapshot', flag)) or {'runs': []})
    monkeypatch.setattr(status, 'cancel_obsolete', lambda: calls.append(('cancel',)) or {'outcome': 'accepted'})
    monkeypatch.setattr(status, 'append_receipt', lambda *args: calls.append(('receipt',)))
    status.main()
    assert calls == [('snapshot', True), ('snapshot', False), ('cancel',), ('receipt',)]


def test_log_summary_retains_first_twenty_known_failures_separately_from_last_five():
    known = [f'tests/test_fixture.py::test_case_{i}' for i in range(30)]
    lines = [f'{ident}[DO_NOT_COPY_SECRET] FAILED [ 50%]' for ident in known[:24]]
    lines += [f'{known[0]}[OTHER_PRIVATE_PARAMETER] ERROR [ 60%]']
    lines += [f'{ident} PASSED [ 90%]' for ident in known[24:]]
    lines += ['tests/test_private.py::test_DO_NOT_COPY_SECRET FAILED [ 99%]']
    result = status.parse_test_log('\n'.join(lines), set(known))
    assert result['failed_tests'] == known[:20]
    assert result['last_tests'] == [{'test': ident, 'outcome': 'passed'} for ident in known[-5:]]
    assert result['counts']['failed'] == 24 and result['counts']['error'] == 1
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(result) and 'OTHER_PRIVATE_PARAMETER' not in json.dumps(result)


def test_optional_logs_include_completed_windows_jobs_but_not_queued_or_other_jobs(monkeypatch):
    jobs = [{'id': 450 + i, 'run_id': 123, 'head_sha': 'a' * 40, 'name': name, 'status': state}
            for i, (name, state) in enumerate([('windows', 'completed'), ('windows', 'in_progress'),
                                               ('windows', 'queued'), ('receipt-windows-candidate', 'completed')])]
    monkeypatch.setattr(status, 'api', lambda endpoint: {'workflow_runs': [run_fixture()]} if '/workflows/' in endpoint
                        else {'total_count': len(jobs), 'jobs': jobs})
    calls = []
    monkeypatch.setattr(status, 'running_tests', lambda ident, **kwargs: calls.append(ident) or {'available': False})
    result = status.snapshot(read_running_tests=True)
    assert calls == [450, 451]
    assert ['test_log' in job for job in result['runs'][0]['jobs']] == [True, True, False, False]


def test_optional_pytest_diagnostic_excludes_other_steps_and_headers_and_redacts_tokens(monkeypatch):
    monkeypatch.setenv('GITHUB_TOKEN', 'synthetic-ci-token-to-redact')
    monkeypatch.setenv('OPENAI_API_KEY', 'synthetic-key-to-redact')
    lines = ['##[group]Run setup', '##[endgroup]', 'SETUP_BODY_MUST_NOT_APPEAR',
             '##[group]Run uv run --no-sync pytest -vv',
             'uv run --no-sync pytest COMMAND_MUST_NOT_APPEAR', 'shell: HEADER_MUST_NOT_APPEAR',
             'env:', '  PRIVATE: ENV_MUST_NOT_APPEAR', '##[endgroup]', 'synthetic detail ' * 300,
             'ValueError: startup unavailable; api_key=SECRET_VALUE Bearer BEARER_VALUE',
             'synthetic-ci-token-to-redact synthetic-key-to-redact https://user:password@proxy.example.invalid',
             '##[group]Run cleanup', '##[endgroup]', 'CLEANUP_MUST_NOT_APPEAR']
    body = '\n'.join('2026-10-18T01:00:00.1234567Z \x1b[32m' + line + '\x1b[0m' for line in lines)
    assert 'pytest_diagnostic' not in status.parse_test_log(body, set())
    result = status.parse_test_log(body, set(), include_pytest_diagnostic=True)
    diagnostic = result['pytest_diagnostic']
    assert len(diagnostic) <= 2000 and 'ValueError: startup unavailable' in diagnostic
    for forbidden in ('MUST_NOT_APPEAR', 'SECRET_VALUE', 'BEARER_VALUE', 'synthetic-ci-token-to-redact',
                      'synthetic-key-to-redact', 'user:password', '\x1b'):
        assert forbidden not in diagnostic
    assert '[REDACTED]' in diagnostic


@pytest.mark.parametrize('body', ['##[group]Run other\n##[endgroup]\nPRIVATE',
    '##[group]Run uv run --no-sync pytest -vv\nenv: PRIVATE\n',
    '##[group]Run uv run --no-sync pytest_extra\n##[endgroup]\nPRIVATE'])
def test_pytest_diagnostic_requires_exact_group_and_finished_command_header(body):
    assert status.parse_test_log(body, set(), include_pytest_diagnostic=True)['pytest_diagnostic'] == ''


def completed_obsolete_run():
    return run_fixture() | {'id': status.OBSOLETE_RUN, 'head_sha': status.OBSOLETE_SHA,
                             'run_attempt': 1, 'status': 'completed'}


def test_completed_exact_candidate_404_uses_cli_job_logs_and_normalizes_only_pytest(monkeypatch):
    ident = 'tests/test_release_progress.py::test_real_pytest_failure_keeps_failure_identity_and_nonzero_session_exit'
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        if command[1] == 'api':
            kwargs['stderr'].write(b'gh: Not Found (HTTP 404) DO_NOT_COPY_SECRET')
            return SimpleNamespace(returncode=1)
        lines = ['windows\tPython checks\t##[group]Run uv run --no-sync pytest -vv',
                 'windows\tPython checks\tenv: PRIVATE_HEADER_MUST_NOT_APPEAR',
                 'windows\tPython checks\t##[endgroup]',
                 f'windows\tPython checks\t2026-10-18T01:00:00.000Z {ident}[private_param] FAILED [ 1%]',
                 'windows\tPython checks\tValueError: startup unavailable; token=DO_NOT_COPY_SECRET',
                 'windows\tCleanup\tCLEANUP_MUST_NOT_APPEAR',
                 'other\tPython checks\tOTHER_JOB_MUST_NOT_APPEAR']
        kwargs['stdout'].write('\n'.join(lines).encode())
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(status.subprocess, 'run', run)
    result = status.running_tests(status.OBSOLETE_WINDOWS_JOB, True, completed_obsolete_run())
    assert calls == [['gh', 'api', f'repos/{status.REPO}/actions/jobs/{status.OBSOLETE_WINDOWS_JOB}/logs'],
                     ['gh', 'run', 'view', str(status.OBSOLETE_RUN), '--repo', status.REPO,
                      '--attempt', '1', '--job', str(status.OBSOLETE_WINDOWS_JOB), '--log']]
    assert result['source'] == 'gh_run_view' and result['available']
    assert result['failed_tests'] == [ident]
    assert result['primary_transport']['categories'] == ['http_404', 'not_found']
    assert 'ValueError: startup unavailable' in result['pytest_diagnostic']
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(result) and 'MUST_NOT_APPEAR' not in json.dumps(result)


@pytest.mark.parametrize('changes', [
    {'id': 999}, {'run_attempt': 2}, {'head_sha': 'b' * 40}, {'status': 'in_progress'},
    {'head_branch': 'main'}, {'path': 'other.yml'}, {'event': 'pull_request'},
    {'head_repository': {'full_name': 'other/repository'}},
])
def test_cli_fallback_rejects_other_run_identities_or_active_run(monkeypatch, changes):
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        kwargs['stderr'].write(b'gh: Not Found (HTTP 404)')
        return SimpleNamespace(returncode=1)
    monkeypatch.setattr(status.subprocess, 'run', run)
    result = status.running_tests(status.OBSOLETE_WINDOWS_JOB, fallback_run=completed_obsolete_run() | changes)
    assert len(calls) == 1 and calls[0][1] == 'api' and 'fallback' not in result


@pytest.mark.parametrize('job_id,error', [(999, b'Not Found (HTTP 404)'),
    (status.OBSOLETE_WINDOWS_JOB, b'Forbidden (HTTP 403)')])
def test_cli_fallback_requires_exact_job_and_primary_404(monkeypatch, job_id, error):
    calls = []
    def run(command, **kwargs):
        calls.append(command)
        kwargs['stderr'].write(error)
        return SimpleNamespace(returncode=1)
    monkeypatch.setattr(status.subprocess, 'run', run)
    result = status.running_tests(job_id, fallback_run=completed_obsolete_run())
    assert len(calls) == 1 and 'fallback' not in result


def test_cli_fallback_failure_exports_only_finite_transport_diagnostics(monkeypatch):
    def run(command, **kwargs):
        kwargs['stderr'].write(b'Not Found (HTTP 404) DO_NOT_COPY_SECRET')
        return SimpleNamespace(returncode=1)
    monkeypatch.setattr(status.subprocess, 'run', run)
    result = status.running_tests(status.OBSOLETE_WINDOWS_JOB, fallback_run=completed_obsolete_run())
    assert not result['available'] and not result['fallback']['available']
    assert result['fallback']['transport']['categories'] == ['http_404', 'not_found']
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(result)
