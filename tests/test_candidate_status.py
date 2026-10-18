import hashlib
import io
import json
import sys
from types import SimpleNamespace
import zipfile
import xml.etree.ElementTree as ET

import pytest

from scripts import candidate_status as status


def test_publication_log_parser_copies_only_failed_step_output():
    body = '\n'.join([
        '##[group]Run uv sync', 'DO_NOT_COPY_SECRET', '##[endgroup]',
        '##[group]Run python scripts/release_recovery_v093.py --stage publish-source --source-root checked-source',
        'env: GH_TOKEN: DO_NOT_COPY_SECRET', '##[endgroup]',
        'Traceback (most recent call last):',
        'CommandFailure: Release command failed: gh_release_create; categories=http_422',
        '##[group]Run next step', 'DO_NOT_COPY_SECRET'])
    result = status.publication_step_diagnostic(body)
    assert result['step_found'] and 'gh_release_create' in result['diagnostic']
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(result)


@pytest.mark.parametrize('invalid', [None, 'run', 'artifact', 'logs'])
def test_recovery_failure_reads_exact_artifact_metadata_and_publish_step(monkeypatch, invalid):
    calls = []
    commit = '5a00fd9d1361dcb34fdab02b4e011bdd80cf6df9'
    def api(endpoint):
        calls.append(endpoint)
        if '/attempts/' in endpoint:
            return {'id': 39100386037, 'run_attempt': 1, 'head_sha': commit,
                    'head_branch': 'other' if invalid == 'run' else status.RECOVERY_BRANCH,
                    'path': status.RECOVERY_WORKFLOW, 'event': 'push',
                    'head_repository': {'full_name': status.REPO}, 'status': 'completed', 'conclusion': 'failure'}
        if '/artifacts?' in endpoint:
            return {'total_count': 1, 'artifacts': [{'id': 123, 'name': 'release-recovery-v093-39100386037-1',
                    'expired': invalid == 'artifact', 'expires_at': '2100-01-01T00:00:00Z',
                    'size_in_bytes': 999, 'digest': 'sha256:' + 'c' * 64,
                    'workflow_run': {'id': 39100386037, 'head_sha': commit, 'head_branch': status.RECOVERY_BRANCH}}]}
        return {'id': 117595279259, 'run_id': 39100386037, 'head_sha': commit, 'name': 'recover',
                'status': 'completed', 'conclusion': 'failure', 'steps': [
                    {'name': 'Publish the checked source preview without replacing assets', 'conclusion': 'failure'}]}
    def run(command, **kwargs):
        calls.append(command)
        assert command == ['gh', 'api', f'repos/{status.REPO}/actions/jobs/117595279259/logs']
        assert kwargs['timeout'] == 30
        if invalid == 'logs':
            kwargs['stderr'].write(b'gh: Not Found (HTTP 404) DO_NOT_COPY_SECRET')
            return SimpleNamespace(returncode=1)
        kwargs['stdout'].write(b'##[group]Run python scripts/release_recovery_v093.py --stage publish-source\n'
                               b'env: GH_TOKEN: DO_NOT_COPY_SECRET\n##[endgroup]\n'
                               b'CommandFailure: Release command failed: gh_release_create; categories=http_422\n')
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(status, 'api', api)
    monkeypatch.setattr(status.subprocess, 'run', run)
    monkeypatch.setattr(status, 'published_release_snapshot', lambda **kw: {'available': True, 'draft': True})
    result = status.recovery_publication_failure()
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(result)
    if invalid in {'run', 'artifact'}:
        assert not result['available'] and len(calls) == {'run': 1, 'artifact': 3}[invalid]
    else:
        assert result['available'] and result['artifact']['sha256'] == 'c' * 64
        assert result['artifact']['expired'] is False and result['release']['draft']
        if invalid == 'logs': assert result['log']['categories'] == ['http_404', 'not_found']
        else: assert result['log']['step_found'] and 'gh_release_create' in result['log']['diagnostic']


@pytest.mark.parametrize('prerelease', [True, False])
def test_draft_lookup_is_explicit_and_never_reports_complete(monkeypatch, prerelease):
    calls = []
    def api(endpoint):
        calls.append(endpoint)
        if '/git/ref/tags/' in endpoint:
            return {'ref': 'refs/tags/v0.9.3', 'object': {'type': 'commit', 'sha': status.RELEASE_COMMIT}}
        if endpoint.endswith('releases?per_page=100'):
            return [{'id': 123, 'tag_name': 'v0.9.3', 'draft': True, 'prerelease': prerelease,
                     'html_url': f'https://github.com/{status.REPO}/releases/tag/untagged-draft'}]
        return []
    monkeypatch.setattr(status, 'api', api)
    result = status.published_release_snapshot(include_drafts=True)
    assert result['available'] and result['draft'] and not result['complete']
    assert result['prerelease'] is prerelease and not result['canonical_url']
    assert len(calls) == 3 and all('/releases/tags/' not in call for call in calls)


@pytest.mark.parametrize('variant', ['complete', 'partial', 'missing_digest', 'wrong_tag', 'draft', 'foreign_asset', 'duplicate', 'wrong_url'])
def test_published_release_snapshot_requires_immutable_tag_and_exact_uploaded_assets(monkeypatch, variant):
    calls = []
    def api(endpoint):
        calls.append(endpoint)
        if '/git/ref/tags/' in endpoint:
            return {'ref': 'refs/tags/v0.9.3', 'object': {'type': 'tag', 'sha': 'a' * 40}}
        if '/git/tags/' in endpoint:
            return {'sha': 'a' * 40, 'tag': 'v0.9.3',
                    'object': {'type': 'commit', 'sha': 'b' * 40 if variant == 'wrong_tag' else status.RELEASE_COMMIT}}
        if '/releases/tags/' in endpoint:
            return {'id': 123, 'tag_name': 'v0.9.3', 'draft': variant == 'draft', 'prerelease': True,
                    'html_url': f'https://github.com/{status.REPO}/releases/tag/v0.9.3',
                    'body': 'DO_NOT_COPY_SECRET', 'published_at': '2026-10-18T05:00:00Z'}
        assert endpoint == f'repos/{status.REPO}/releases/123/assets?per_page=100'
        rows = [{'id': index + 1, 'name': name, 'size': 100 + index, 'state': 'uploaded',
                 'digest': 'sha256:' + 'c' * 64,
                 'url': f'https://api.github.com/repos/{status.REPO}/releases/assets/{index + 1}',
                 'browser_download_url': f'https://github.com/{status.REPO}/releases/download/v0.9.3/{name}',
                 'label': 'DO_NOT_COPY_SECRET'} for index, name in enumerate(status.RELEASE_ASSETS)]
        if variant == 'partial': rows = rows[:4]
        if variant == 'missing_digest': rows[0]['digest'] = None
        if variant == 'foreign_asset': rows[0]['name'] = 'DO_NOT_COPY_SECRET'
        if variant == 'duplicate': rows[1] = dict(rows[0])
        if variant == 'wrong_url': rows[0]['browser_download_url'] = 'https://other.invalid/DO_NOT_COPY_SECRET'
        return rows
    monkeypatch.setattr(status, 'api', api)
    result = status.published_release_snapshot()
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(result)
    assert result['complete'] is (variant == 'complete')
    if variant in {'complete', 'partial', 'missing_digest'}:
        assert result['available'] and not result['draft'] and result['prerelease']
        assert len(result['assets']) == (4 if variant == 'partial' else 10)
        if variant == 'missing_digest': assert any(row['sha256'] is None for row in result['assets'])
    else:
        assert not result['available']
        if variant == 'wrong_tag': assert len(calls) == 2
        if variant == 'draft': assert len(calls) == 3


@pytest.mark.parametrize('invalid', [None, 'run', 'job', 'logs'])
def test_source_engine_only_reads_exact_failed_job_and_emits_versions(monkeypatch, invalid):
    calls = []
    commit = 'e91430de9bfe122479a71285acde046156c83767'
    def api(endpoint):
        calls.append(endpoint)
        if '/attempts/' in endpoint:
            return {'id': 39098213030, 'run_attempt': 1, 'head_sha': commit,
                    'head_branch': 'v0.9.3', 'path': status.WORKFLOW, 'event': 'push',
                    'head_repository': {'full_name': status.REPO if invalid != 'run' else 'other/repo'},
                    'status': 'completed', 'conclusion': 'failure'}
        return {'id': 117588936057, 'run_id': 39098213030, 'head_sha': commit,
                'name': 'source' if invalid != 'job' else 'windows',
                'status': 'completed', 'conclusion': 'failure'}
    def run(command, **kwargs):
        calls.append(command)
        assert command == ['gh', 'api', f'repos/{status.REPO}/actions/jobs/117588936057/logs']
        assert kwargs['timeout'] == 30
        if invalid == 'logs':
            kwargs['stderr'].write(b'gh: Not Found (HTTP 404) DO_NOT_COPY_SECRET')
            return SimpleNamespace(returncode=1)
        kwargs['stdout'].write(b'Setting up ffmpeg (7:6.1.1-3ubuntu5) ...\n'
                               b'ffmpeg version 6.1.1-3ubuntu5 Copyright\n'
                               b'GH_TOKEN=DO_NOT_COPY_SECRET\n')
        return SimpleNamespace(returncode=0)
    monkeypatch.setattr(status, 'api', api)
    monkeypatch.setattr(status.subprocess, 'run', run)
    result = status.failed_source_engine()
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(result)
    if invalid is None:
        assert result['available'] and result['apt_versions'] == ['7:6.1.1-3ubuntu5']
        assert result['binary_versions'] == ['6.1.1-3ubuntu5']
    else:
        assert not result['available']
        assert len(calls) == {'run': 1, 'job': 2, 'logs': 3}[invalid]
        if invalid == 'logs': assert result['categories'] == ['http_404', 'not_found']


def run_fixture():
    return {'id': 123, 'run_attempt': 2, 'head_sha': 'a' * 40, 'head_branch': status.BRANCH,
        'path': status.WORKFLOW, 'event': 'push', 'head_repository': {'full_name': status.REPO},
        'status': 'in_progress', 'conclusion': None, 'created_at': '2026-10-18T00:27:27Z',
        'display_title': 'DO_NOT_COPY_SECRET', 'actor': {'login': 'DO_NOT_COPY_SECRET'}}


@pytest.mark.parametrize('mismatch', [None, 'commit', 'branch', 'workflow'])
def test_recovery_snapshot_binds_reviewed_commit_workflow_and_job(monkeypatch, mismatch):
    calls = []
    recovery = run_fixture() | {'head_branch': status.RECOVERY_BRANCH, 'path': status.RECOVERY_WORKFLOW}
    if mismatch == 'commit': recovery['head_sha'] = 'b' * 40
    if mismatch == 'branch': recovery['head_branch'] = 'other'
    if mismatch == 'workflow': recovery['path'] = status.WORKFLOW
    def api(endpoint):
        calls.append(endpoint)
        if '/workflows/' in endpoint: return {'workflow_runs': [recovery]}
        return {'total_count': 2, 'jobs': [
            {'id': 456 + index, 'run_id': 123, 'head_sha': 'a' * 40, 'name': name,
             'status': 'in_progress', 'steps': []} for index, name in enumerate(('recover', 'windows'))]}
    monkeypatch.setattr(status, 'api', api)
    monkeypatch.setattr(status, 'running_tests', lambda *a, **k: pytest.fail('No recovery log reads'))
    result = status.snapshot(True, True, branch=status.RECOVERY_BRANCH, workflow=status.RECOVERY_WORKFLOW,
                             job_names=status.RECOVERY_JOBS, expected_commit='a' * 40)
    assert calls[0] == (f'repos/{status.REPO}/actions/workflows/release-recovery-v093.yml/runs?'
                        f'branch={status.RECOVERY_BRANCH}&event=push&per_page=5&head_sha=' + 'a' * 40)
    if mismatch:
        assert result['runs'] == [] and len(calls) == 1
    else:
        assert [job['name'] for job in result['runs'][0]['jobs']] == ['recover']
        assert len(calls) == 2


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
    monkeypatch.setattr(sys, 'argv', ['candidate_status.py', '--read-running-tests', '--include-pytest-diagnostic', '--read-package-gui-failure'])
    calls = []
    monkeypatch.setattr(status, 'snapshot', lambda *args, **kwargs: calls.append((args, kwargs)) or {'schema': 1, 'runs': []})
    monkeypatch.setattr(status, 'cancel_obsolete', lambda: pytest.fail('Read-only refresh must not cancel runs'))
    monkeypatch.setattr(status, 'package_gui_failure', lambda: {'available': False, 'reason': 'fixture'})
    saved = []
    monkeypatch.setattr(status, 'append_receipt', lambda root, path, body: saved.append((path, body)))
    status.main()
    assert saved[0][0] == 'status/windows-0.9.3/999-1.json'
    assert saved[0][1]['diagnostic_url'].endswith('/runs/999/attempts/1')
    assert saved[0][1]['package_diagnostic'] == {'schema': 1, 'runs': []}
    assert saved[0][1]['package_gui_failure']['reason'] == 'fixture'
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


def gui_archive(entries):
    stream = io.BytesIO()
    with zipfile.ZipFile(stream, 'w') as archive:
        for name, content in entries:
            archive.writestr(name, content)
    return stream.getvalue()


def package_failure_metadata(body):
    run = run_fixture() | {'id': status.PACKAGE_FAILED_RUN, 'run_attempt': 1,
        'head_sha': status.PACKAGE_FAILED_SHA, 'head_branch': status.PACKAGE_BRANCH,
        'path': status.PACKAGE_WORKFLOW, 'status': 'completed', 'conclusion': 'failure'}
    artifact = {'id': 42, 'name': f'windows-package-diagnostic-{status.PACKAGE_FAILED_RUN}-1',
        'expired': False, 'expires_at': '2099-01-01T00:00:00Z', 'size_in_bytes': len(body),
        'digest': 'sha256:' + hashlib.sha256(body).hexdigest(), 'workflow_run': {
            'id': status.PACKAGE_FAILED_RUN, 'head_sha': status.PACKAGE_FAILED_SHA, 'head_branch': status.PACKAGE_BRANCH}}
    return run, artifact


def test_verified_package_gui_artifact_exports_only_redacted_known_log_tails(monkeypatch):
    monkeypatch.setenv('GH_TOKEN', 'synthetic-token-must-be-redacted')
    body = gui_archive([
        ('prefix/' + status.GUI_LOG_NAMES[0], 'early ' * 1000 + '\nImportError: missing GUI backend\ntoken=PRIVATE_VALUE synthetic-token-must-be-redacted'),
        (status.GUI_LOG_NAMES[1], 'RuntimeError: GUI startup failed'),
        ('other/private.log', 'UNRELATED_LOG_MUST_NOT_APPEAR')])
    run, artifact = package_failure_metadata(body)
    commands = []
    def api_run(command, **kwargs):
        commands.append(command)
        value = {'total_count': 1, 'artifacts': [artifact]} if '/artifacts?' in command[-1] else run
        return SimpleNamespace(returncode=0, stdout=json.dumps(value).encode())
    monkeypatch.setattr(status.subprocess, 'run', api_run)
    downloads = []
    monkeypatch.setattr(status, 'download_package_artifact', lambda ident: downloads.append(ident) or body)
    result = status.package_gui_failure()
    assert result['available'] and result['artifact_sha256'] == hashlib.sha256(body).hexdigest()
    assert downloads == [42] and [row['name'] for row in result['files']] == list(status.GUI_LOG_NAMES)
    assert all(row['status'] == 'read' and len(row['diagnostic']) <= 2000 for row in result['files'])
    assert 'ImportError: missing GUI backend' in result['files'][0]['diagnostic']
    assert all(secret not in json.dumps(result) for secret in ('PRIVATE_VALUE', 'synthetic-token-must-be-redacted', 'UNRELATED_LOG'))
    assert commands == [
        ['gh', 'api', f'repos/{status.REPO}/actions/runs/{status.PACKAGE_FAILED_RUN}/attempts/1'],
        ['gh', 'api', f'repos/{status.REPO}/actions/runs/{status.PACKAGE_FAILED_RUN}/artifacts?per_page=100']]


@pytest.mark.parametrize('changes', [
    {'id': 999}, {'run_attempt': 2}, {'head_sha': 'b' * 40}, {'head_branch': 'main'},
    {'path': status.WORKFLOW}, {'event': 'pull_request'},
    {'head_repository': {'full_name': 'other/repository'}}, {'status': 'in_progress'},
])
def test_package_gui_artifact_rejects_foreign_run_before_download(monkeypatch, changes):
    run, _ = package_failure_metadata(b'fixture')
    calls = []
    monkeypatch.setattr(status, 'api', lambda endpoint: calls.append(endpoint) or (run | changes))
    monkeypatch.setattr(status, 'download_package_artifact', lambda *args: pytest.fail('Unverified run download'))
    assert status.package_gui_failure()['reason'] == 'run_identity_mismatch'
    assert len(calls) == 1


@pytest.mark.parametrize('changes', [
    {'name': 'other'}, {'expired': True}, {'expires_at': '2020-01-01T00:00:00Z'},
    {'digest': 'invalid'},
    {'workflow_run': {'id': 999}}, {'workflow_run': {'id': status.PACKAGE_FAILED_RUN, 'head_sha': 'b' * 40}},
])
def test_package_gui_artifact_rejects_invalid_artifact_metadata(monkeypatch, changes):
    run, artifact = package_failure_metadata(b'fixture')
    monkeypatch.setattr(status, 'api', lambda endpoint: {'total_count': 1, 'artifacts': [artifact | changes]}
                        if '/artifacts?' in endpoint else run)
    monkeypatch.setattr(status, 'download_package_artifact', lambda *args: pytest.fail('Unverified artifact download'))
    assert status.package_gui_failure()['reason'] == 'artifact_identity_mismatch'


def test_package_gui_artifact_digest_is_checked_before_inspecting_files(monkeypatch):
    run, artifact = package_failure_metadata(b'expected')
    monkeypatch.setattr(status, 'api', lambda endpoint: {'total_count': 1, 'artifacts': [artifact]}
                        if '/artifacts?' in endpoint else run)
    monkeypatch.setattr(status, 'download_package_artifact', lambda ident: b'tampered')
    monkeypatch.setattr(status, 'gui_log_tails', lambda *args: pytest.fail('Unverified bytes must not be inspected'))
    assert status.package_gui_failure()['reason'] == 'artifact_digest_or_size_mismatch'


def test_oversize_artifact_reports_only_verified_metadata_without_download(monkeypatch):
    run, artifact = package_failure_metadata(b'fixture')
    artifact['size_in_bytes'] = status.PACKAGE_ARTIFACT_LIMIT + 1
    monkeypatch.setattr(status, 'api', lambda endpoint: {'total_count': 1, 'artifacts': [artifact]}
                        if '/artifacts?' in endpoint else run)
    monkeypatch.setattr(status, 'download_package_artifact', lambda *args: pytest.fail('Oversize download'))
    result = status.package_gui_failure()
    assert not result['available'] and result['reason'] == 'artifact_size_exceeds_limit'
    assert result['artifact_size_bytes'] == artifact['size_in_bytes'] and result['artifact_id'] == 42


def test_story_reader_binds_new_run_and_only_exports_fixed_story_logs(monkeypatch):
    body = gui_archive([(status.STORY_LOG_NAMES[0], 'Job failed: missing model; token=PRIVATE_VALUE'),
                        ('felinema-story/config.json', 'PRIVATE_CONFIG'),
                        (status.GUI_LOG_NAMES[0], 'UNRELATED_GUI')])
    run, artifact = package_failure_metadata(body)
    run.update(id=status.STORY_FAILED_RUN, head_sha=status.STORY_FAILED_SHA)
    artifact.update(name=f'windows-package-diagnostic-{status.STORY_FAILED_RUN}-1', workflow_run={
        'id': status.STORY_FAILED_RUN, 'head_sha': status.STORY_FAILED_SHA, 'head_branch': status.PACKAGE_BRANCH})
    calls = []
    def api(endpoint):
        calls.append(endpoint)
        return {'total_count': 1, 'artifacts': [artifact]} if '/artifacts?' in endpoint else run
    monkeypatch.setattr(status, 'api', api)
    monkeypatch.setattr(status, 'download_package_artifact', lambda ident: body)
    result = status.package_log_failure(status.STORY_FAILED_RUN, status.STORY_FAILED_SHA, status.STORY_LOG_NAMES)
    assert result['available'] and [row['name'] for row in result['files']] == list(status.STORY_LOG_NAMES)
    assert result['files'][0]['diagnostic'].startswith('Job failed: missing model')
    assert all(row['status'] == 'missing' for row in result['files'][1:])
    assert all(secret not in json.dumps(result) for secret in ('PRIVATE_VALUE', 'PRIVATE_CONFIG', 'UNRELATED_GUI'))
    assert calls == [f'repos/{status.REPO}/actions/runs/{status.STORY_FAILED_RUN}/attempts/1',
                     f'repos/{status.REPO}/actions/runs/{status.STORY_FAILED_RUN}/artifacts?per_page=100']


@pytest.mark.parametrize('prefix', ['../', '/absolute/'])
def test_gui_log_reader_rejects_unsafe_matching_paths(prefix):
    with pytest.raises(ValueError, match='invalid_log_entry'):
        status.gui_log_tails(gui_archive([(prefix + status.GUI_LOG_NAMES[0], 'private')]))


def test_gui_log_reader_rejects_duplicates_and_oversize_files(monkeypatch):
    with pytest.raises(ValueError, match='duplicate_log'):
        status.gui_log_tails(gui_archive([(status.GUI_LOG_NAMES[0], 'one'), ('prefix/' + status.GUI_LOG_NAMES[0], 'two')]))
    monkeypatch.setattr(status, 'GUI_LOG_LIMIT', 8)
    with pytest.raises(ValueError, match='invalid_log_entry'):
        status.gui_log_tails(gui_archive([(status.GUI_LOG_NAMES[0], 'too large')]))
    assert status.gui_log_tails(gui_archive([('unrelated.log', 'private')])) == [
        {'name': name, 'status': 'missing'} for name in status.GUI_LOG_NAMES]


def test_package_artifact_download_stops_at_byte_budget(monkeypatch):
    class Process:
        stdout = io.BytesIO(b'0123456789')
        killed = False
        def __enter__(self): return self
        def __exit__(self, *args): pass
        def kill(self): self.killed = True
        def poll(self): return 1 if self.killed else None
        def wait(self, **kwargs): return 1 if self.killed else 0
    process = Process()
    calls = []
    monkeypatch.setattr(status, 'PACKAGE_ARTIFACT_LIMIT', 8)
    monkeypatch.setattr(status.subprocess, 'Popen', lambda command, **kwargs: calls.append(command) or process)
    with pytest.raises(ValueError, match='artifact_too_large'):
        status.download_package_artifact(42)
    assert process.killed and process.stdout.tell() == 9
    assert calls == [['gh', 'api', f'repos/{status.REPO}/actions/artifacts/42/zip']]


def test_exact_package_gui_annotations_are_read_only_redacted_and_reject_foreign_job(monkeypatch):
    run, _ = package_failure_metadata(b'fixture')
    gui_name = next(name for name, stage in status.STAGES.items() if stage == 'gui_smoke')
    job = {'id': 117562132034, 'run_id': status.PACKAGE_FAILED_RUN, 'head_sha': status.PACKAGE_FAILED_SHA,
           'name': 'windows', 'status': 'completed', 'conclusion': 'failure',
           'check_run_url': f'https://api.github.com/repos/{status.REPO}/check-runs/12345',
           'steps': [{'name': gui_name, 'conclusion': 'failure'}]}
    calls = []
    def read(command, **kwargs):
        calls.append(command)
        value = ([{'annotation_level': 'notice', 'message': 'UNRELATED'},
                  {'annotation_level': 'failure', 'message': 'prefix ' * 1000 + 'GUI startup failed; token=PRIVATE_VALUE'}]
                 if '/annotations?' in command[-1] else job if '/actions/jobs/' in command[-1] else run)
        return SimpleNamespace(returncode=0, stdout=json.dumps(value).encode())
    monkeypatch.setattr(status.subprocess, 'run', read)
    result = status.package_gui_annotations()
    assert result['available'] and result['check_run_id'] == 12345
    assert len(result['messages']) == 1 and len(result['messages'][0]) <= 2000
    assert 'GUI startup failed' in result['messages'][0]
    assert 'PRIVATE_VALUE' not in json.dumps(result) and 'UNRELATED' not in json.dumps(result)
    assert all(command[:2] == ['gh', 'api'] and len(command) == 3 for command in calls)
    assert calls[-1][-1] == f'repos/{status.REPO}/check-runs/12345/annotations?per_page=100'
    job['head_sha'] = 'b' * 40
    calls.clear()
    assert status.package_gui_annotations()['reason'] == 'job_identity_mismatch'
    assert len(calls) == 2


def full_diagnostic_xml():
    root = ET.Element('testsuites')
    suite = ET.SubElement(root, 'testsuite', tests='2030', failures='179', skipped='4')
    for index in range(2030):
        case = ET.SubElement(suite, 'testcase', classname='tests.test_fixture',
                             name=f'test_case_{index % 23}[PRIVATE_PARAMETER]')
        if index < 179:
            ET.SubElement(case, 'failure', message=f'RuntimeError: category {index % 3}; token=PRIVATE_VALUE').text = 'UNRELATED_TRACEBACK'
        elif index < 183:
            ET.SubElement(case, 'skipped')
    return ET.tostring(root)


def test_full_diagnostic_reads_all_failure_identities_and_deduplicates_redacted_summaries(monkeypatch):
    content = full_diagnostic_xml()
    monkeypatch.setattr(status, 'DIAGNOSTIC_XML_SHA', hashlib.sha256(content).hexdigest())
    body = gui_archive([('evidence/selected-tests.xml', content), ('private.json', 'PRIVATE_CONFIG')])
    run, artifact = package_failure_metadata(body)
    run.update(id=status.DIAGNOSTIC_RUN, head_sha=status.DIAGNOSTIC_SHA,
               head_branch='codex/windows-diagnostic-0.9.3', path='.github/workflows/windows-diagnostic.yml')
    artifact.update(name=f'windows-diagnostic-{status.DIAGNOSTIC_RUN}-1', workflow_run={
        'id': status.DIAGNOSTIC_RUN, 'head_sha': status.DIAGNOSTIC_SHA, 'head_branch': run['head_branch']})
    commands = []
    def api_run(command, **kwargs):
        commands.append(command)
        value = {'total_count': 1, 'artifacts': [artifact]} if '/artifacts?' in command[-1] else run
        return SimpleNamespace(returncode=0, stdout=json.dumps(value).encode())
    monkeypatch.setattr(status.subprocess, 'run', api_run)
    monkeypatch.setattr(status, 'download_package_artifact', lambda ident: body)
    result = status.full_diagnostic_failures()
    assert result['available'] and result['complete_failure_summary']
    assert result['report'] == {'name': 'selected-tests.xml', 'sha256': status.DIAGNOSTIC_XML_SHA,
        'size_bytes': len(content), 'tests': 2030, 'failures': 179, 'skipped': 4}
    assert len(result['failed_tests']) == 23 and sum(row['count'] for row in result['failed_tests']) == 179
    assert len(result['error_summaries']) == 3 and sum(row['count'] for row in result['error_summaries']) == 179
    assert all(secret not in json.dumps(result) for secret in ('PRIVATE_PARAMETER', 'PRIVATE_VALUE', 'PRIVATE_CONFIG', 'UNRELATED_TRACEBACK'))
    assert commands == [
        ['gh', 'api', f'repos/{status.REPO}/actions/runs/{status.DIAGNOSTIC_RUN}/attempts/1'],
        ['gh', 'api', f'repos/{status.REPO}/actions/runs/{status.DIAGNOSTIC_RUN}/artifacts?per_page=100']]
    run['path'] = status.WORKFLOW
    commands.clear()
    assert status.full_diagnostic_failures()['reason'] == 'run_identity_mismatch'
    assert len(commands) == 1


@pytest.mark.parametrize('path', ['../selected-tests.xml', '/selected-tests.xml', r'bad\selected-tests.xml'])
def test_full_diagnostic_rejects_unsafe_paths(path):
    with pytest.raises(ValueError):
        status.diagnostic_xml_failures(gui_archive([(path, b'<testsuites/>')]))


def test_full_diagnostic_rejects_wrong_digest_duplicates_and_oversize_xml(monkeypatch):
    with pytest.raises(ValueError, match='invalid_xml_bytes'):
        status.diagnostic_xml_failures(gui_archive([('selected-tests.xml', b'<testsuites/>')]))
    with pytest.raises(ValueError, match='invalid_xml_entry_count'):
        status.diagnostic_xml_failures(gui_archive([('selected-tests.xml', 'one'), ('prefix/selected-tests.xml', 'two')]))
    monkeypatch.setattr(status, 'DIAGNOSTIC_XML_LIMIT', 4)
    with pytest.raises(ValueError, match='invalid_xml_entry'):
        status.diagnostic_xml_failures(gui_archive([('selected-tests.xml', b'<testsuites/>')]))


@pytest.mark.parametrize('mutation,reason', [
    (lambda root: root.find('.//testcase').set('classname', 'private.DO_NOT_COPY'), 'invalid_test_classname'),
    (lambda root: root.find('.//testcase').set('name', '../invalid'), 'test'),
    (lambda root: root.find('testsuite').remove(root.find('.//testcase')), 'diagnostic_counts_mismatch'),
])
def test_full_diagnostic_rejects_invalid_identities_and_incomplete_counts(monkeypatch, mutation, reason):
    root = ET.fromstring(full_diagnostic_xml())
    mutation(root)
    content = ET.tostring(root)
    monkeypatch.setattr(status, 'DIAGNOSTIC_XML_SHA', hashlib.sha256(content).hexdigest())
    with pytest.raises(ValueError, match=reason):
        status.diagnostic_xml_failures(gui_archive([('selected-tests.xml', content)]))


def test_full_diagnostic_normalizes_class_methods_without_exporting_parameters(monkeypatch):
    root = ET.fromstring(full_diagnostic_xml())
    root.find('.//testcase').set('classname', 'tests.nested.test_fixture.TestClass')
    content = ET.tostring(root)
    monkeypatch.setattr(status, 'DIAGNOSTIC_XML_SHA', hashlib.sha256(content).hexdigest())
    result = status.diagnostic_xml_failures(gui_archive([('selected-tests.xml', content)]))
    assert result['failed_tests'][0]['test'] == 'tests/nested/test_fixture.py::TestClass::test_case_0'


def test_full_diagnostic_keeps_setup_and_teardown_errors_but_counts_failed_cases_once(monkeypatch):
    root = ET.fromstring(full_diagnostic_xml())
    ET.SubElement(root.find('.//testcase'), 'error', message='RuntimeError: teardown also failed')
    content = ET.tostring(root)
    monkeypatch.setattr(status, 'DIAGNOSTIC_XML_SHA', hashlib.sha256(content).hexdigest())
    result = status.diagnostic_xml_failures(gui_archive([('selected-tests.xml', content)]))
    assert result['report']['failures'] == 179 and result['error_nodes'] == 180
    assert sum(row['count'] for row in result['failed_tests']) == 179
    assert sum(row['count'] for row in result['error_summaries']) == 180
    assert 'RuntimeError: teardown also failed' in [row['diagnostic'] for row in result['error_summaries']]


@pytest.mark.parametrize('message,expected', [('invalid_failure_count', 'invalid_failure_count'),
                                            ('PRIVATE_EXCEPTION_DATA', 'unavailable_or_invalid')])
def test_artifact_parser_exports_only_allowlisted_static_rejection_reason(monkeypatch, message, expected):
    body = b'verified fixture'
    run, artifact = package_failure_metadata(body)
    monkeypatch.setattr(status, 'api', lambda endpoint: {'total_count': 1, 'artifacts': [artifact]}
                        if '/artifacts?' in endpoint else run)
    monkeypatch.setattr(status, 'download_package_artifact', lambda ident: body)
    def reader(body):
        raise ValueError(message)
    result = status.package_log_failure(status.PACKAGE_FAILED_RUN, status.PACKAGE_FAILED_SHA, (), reader=reader)
    assert not result['available'] and result['detail'] == expected
    assert 'PRIVATE_EXCEPTION_DATA' not in json.dumps(result)


def test_targeted_diagnostic_traces_only_include_three_source_identities_with_redacted_bounds(monkeypatch):
    root = ET.fromstring(full_diagnostic_xml())
    for case, identity in zip(root.findall('.//testcase'), sorted(status.DIAGNOSTIC_TRACE_TESTS)):
        module, name = identity.split('::')
        case.set('classname', module.removesuffix('.py').replace('/', '.'))
        case.set('name', name + '[PRIVATE_PARAMETER]')
        case.find('failure').text = 'stack frame\n' * 1000 + 'RuntimeError: known cause; token=PRIVATE_VALUE'
    content = ET.tostring(root)
    monkeypatch.setattr(status, 'DIAGNOSTIC_XML_SHA', hashlib.sha256(content).hexdigest())
    result = status.diagnostic_xml_failures(gui_archive([('selected-tests.xml', content)]), include_traces=True)
    assert {row['test'] for row in result['failure_traces']} == status.DIAGNOSTIC_TRACE_TESTS
    assert all(len(row['diagnostic']) <= 6000 and 'RuntimeError: known cause' in row['diagnostic']
               for row in result['failure_traces'])
    assert all(secret not in json.dumps(result['failure_traces']) for secret in
               ('PRIVATE_PARAMETER', 'PRIVATE_VALUE', 'UNRELATED_TRACEBACK'))


def test_exact_candidate_test_failure_reads_only_log_and_supervisor_with_redacted_eight_kilobyte_tail(monkeypatch):
    body = gui_archive([('windows-tests.log', 'stack frame\n' * 1000 + 'Timeout >180s; token=PRIVATE_VALUE'),
                        ('windows-test-supervisor.json', '{"state":"failed","child_exit_code":1}'),
                        ('windows-tests.xml', 'UNRELATED_REPORT')])
    run, artifact = package_failure_metadata(body)
    run.update(id=status.CANDIDATE_FAILED_RUN, head_sha=status.CANDIDATE_FAILED_SHA,
               head_branch=status.BRANCH, path=status.WORKFLOW)
    artifact.update(name=f'windows-tests-{status.CANDIDATE_FAILED_RUN}-1', workflow_run={
        'id': status.CANDIDATE_FAILED_RUN, 'head_sha': status.CANDIDATE_FAILED_SHA, 'head_branch': status.BRANCH})
    calls = []
    monkeypatch.setattr(status, 'api', lambda endpoint: calls.append(endpoint) or (
        {'total_count': 1, 'artifacts': [artifact]} if '/artifacts?' in endpoint else run))
    monkeypatch.setattr(status, 'download_package_artifact', lambda ident: body)
    result = status.candidate_test_failure()
    assert result['available'] and [row['name'] for row in result['files']] == ['windows-tests.log', 'windows-test-supervisor.json']
    assert 6000 < len(result['files'][0]['diagnostic']) <= 8000
    assert 'Timeout >180s' in result['files'][0]['diagnostic']
    assert all(secret not in json.dumps(result) for secret in ('PRIVATE_VALUE', 'UNRELATED_REPORT'))
    assert calls == [f'repos/{status.REPO}/actions/runs/{status.CANDIDATE_FAILED_RUN}/attempts/1',
                     f'repos/{status.REPO}/actions/runs/{status.CANDIDATE_FAILED_RUN}/artifacts?per_page=100']


@pytest.mark.parametrize('annotated', [False, True])
def test_release_tag_snapshot_binds_exact_tag_commit_and_only_reads_finite_release_jobs(monkeypatch, annotated):
    tag, commit = 'v0.9.3', 'a' * 40
    run = run_fixture() | {'head_branch': tag}
    jobs = [{'id': 456 + index, 'run_id': 123, 'head_sha': commit, 'name': name,
             'status': 'in_progress', 'steps': [{'number': 1, 'name': 'Python and real local media checks',
                                                'status': 'in_progress'}]}
            for index, name in enumerate(('source', 'reuse-windows', 'publish-windows', 'receipt-source', 'unrelated'))]
    calls = []
    def read(command, **kwargs):
        calls.append(command)
        endpoint = command[-1]
        if '/git/ref/' in endpoint:
            value = {'ref': 'refs/tags/' + tag, 'object': {'type': 'tag' if annotated else 'commit',
                                                          'sha': 'b' * 40 if annotated else commit}}
        elif '/git/tags/' in endpoint:
            value = {'sha': 'b' * 40, 'tag': tag, 'object': {'type': 'commit', 'sha': commit}}
        elif '/workflows/' in endpoint:
            value = {'workflow_runs': [run | {'head_branch': status.BRANCH}, run | {'head_sha': 'c' * 40}, run]}
        else:
            value = {'total_count': len(jobs), 'jobs': jobs}
        return SimpleNamespace(returncode=0, stdout=json.dumps(value).encode())
    monkeypatch.setattr(status.subprocess, 'run', read)
    monkeypatch.setattr(status, 'running_tests', lambda *args, **kwargs: pytest.fail('Release snapshot never reads logs'))
    result = status.release_tag_snapshot(tag)
    assert result['available'] and result['commit'] == commit and result['tag'] == tag
    assert len(result['runs']) == 1
    assert [row['name'] for row in result['runs'][0]['jobs']] == ['source', 'reuse-windows', 'publish-windows', 'receipt-source']
    assert result['runs'][0]['jobs'][0]['steps'][0]['stage'] == 'pytest'
    assert len(calls) == 3 + annotated and all(len(command) == 3 and command[:2] == ['gh', 'api'] for command in calls)
    assert calls[0][-1] == f'repos/{status.REPO}/git/ref/tags/v0.9.3'
    assert calls[-2][-1].endswith('branch=v0.9.3&event=push&per_page=5&head_sha=' + commit)


@pytest.mark.parametrize('reference', [
    {'ref': 'refs/heads/v0.9.3', 'object': {'type': 'commit', 'sha': 'a' * 40}},
    {'ref': 'refs/tags/v0.9.2', 'object': {'type': 'commit', 'sha': 'a' * 40}},
    {'ref': 'refs/tags/v0.9.3', 'object': {'type': 'tree', 'sha': 'a' * 40}},
    {'ref': 'refs/tags/v0.9.3', 'object': {'type': 'commit', 'sha': 'invalid'}},
])
def test_release_tag_snapshot_rejects_invalid_ref_before_listing_workflow_runs(monkeypatch, reference):
    calls = []
    monkeypatch.setattr(status, 'api', lambda endpoint: calls.append(endpoint) or reference)
    result = status.release_tag_snapshot('v0.9.3')
    assert not result['available'] and result['reason'] == 'tag_unavailable_or_invalid'
    assert len(calls) == 1


def test_release_tag_snapshot_rejects_different_annotation_and_unsupported_tag(monkeypatch):
    calls = []
    def api(endpoint):
        calls.append(endpoint)
        return ({'ref': 'refs/tags/v0.9.3', 'object': {'type': 'tag', 'sha': 'b' * 40}}
                if '/git/ref/' in endpoint else {'sha': 'b' * 40, 'tag': 'v0.9.2',
                                                'object': {'type': 'commit', 'sha': 'a' * 40}})
    monkeypatch.setattr(status, 'api', api)
    assert not status.release_tag_snapshot('v0.9.3')['available'] and len(calls) == 2
    calls.clear()
    assert status.release_tag_snapshot('v0.9.2')['reason'] == 'unsupported_release_tag' and not calls


def test_candidate_xml_reports_all_actual_failures_and_bounds_twenty_full_traces():
    root = ET.Element('testsuites')
    suite = ET.SubElement(root, 'testsuite')
    for index in range(25):
        case = ET.SubElement(suite, 'testcase', classname='tests.test_fixture', name=f'test_case_{index}[PRIVATE_PARAMETER]')
        ET.SubElement(case, 'failure', message='RuntimeError: shared cause; token=PRIVATE_VALUE').text = (
            'stack frame\n' * 1000 + 'RuntimeError: final cause; token=PRIVATE_VALUE')
    content = ET.tostring(root)
    result = status.diagnostic_xml_failures(gui_archive([('windows-tests.xml', content)]), True, candidate=True)
    assert result['report']['tests'] == result['report']['failures'] == 25
    assert result['report']['sha256'] == hashlib.sha256(content).hexdigest()
    assert result['expected_tests'] == 2038 and not result['expected_test_count_matches']
    assert result['complete_failure_summary'] and len(result['failed_tests']) == 25
    assert len(result['error_summaries']) == 1 and result['error_summaries'][0]['count'] == 25
    assert len(result['failure_traces']) == 20 and result['failure_traces_truncated']
    assert all(len(row['diagnostic']) <= 6000 for row in result['failure_traces'])
    assert 'PRIVATE_PARAMETER' not in json.dumps(result) and 'PRIVATE_VALUE' not in json.dumps(result)


def test_candidate_xml_missing_or_invalid_never_claims_complete_failure_summary():
    result = status.diagnostic_xml_failures(gui_archive([('windows-tests.log', 'timeout')]), True, candidate=True)
    assert result == {'report': {'name': 'windows-tests.xml', 'status': 'missing'}, 'complete_failure_summary': False}
    with pytest.raises(ValueError, match='invalid_xml_bytes'):
        status.diagnostic_xml_failures(gui_archive([('windows-tests.xml', '<!DOCTYPE testsuites><testsuites/>')]), candidate=True)
