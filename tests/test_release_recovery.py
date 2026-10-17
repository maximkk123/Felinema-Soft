"""Release diagnostics keep only finite metadata and pin the original CI identity."""
import json

import pytest

from scripts import release_diagnostics as diagnostics
from scripts import release_recovery as recovery


def test_failure_categories_never_return_raw_commands_secrets_or_unknown_messages():
    text = """GH_TOKEN=synthetic-secret private project text
subprocess.CalledProcessError: Command '['gh', 'release', 'upload', 'v0.9.2', '/home/private/file']' returned non-zero exit status 1.
HTTP 403 Resource not accessible by integration (https://private.example/path?key=secret)
unknown personal message
"""
    assert diagnostics.categories(text) == ['gh_release_upload_failed', 'http_403', 'integration_permission', 'subprocess_failed']
    failure = diagnostics.CommandFailure(('gh', 'release', 'upload', '--token=private'), text, 1)
    serialized = json.dumps(failure.diagnostic) + str(failure)
    for forbidden in ('synthetic-secret', 'private', 'unknown personal', 'home', 'GH_TOKEN', 'https'):
        assert forbidden not in serialized
    assert diagnostics.categories('an unknown error with secrets') == []


def fixture_api(monkeypatch, *, bad_identity=False, duplicate=False):
    calls = []
    def api(endpoint, *, binary=False):
        calls.append(endpoint)
        if endpoint.endswith('/attempts/1'):
            return {'id': int(recovery.SOURCE_RUN), 'head_sha': '0'*40 if bad_identity else recovery.COMMIT,
                    'path': '.github/workflows/desktop.yml', 'event': 'push', 'head_branch': recovery.TAG}
        if '/jobs?' in endpoint:
            source = {'id': 11, 'name': 'source', 'conclusion': 'success', 'steps': []}
            publish = {'id': 12, 'name': 'publish-source', 'conclusion': 'failure', 'steps': [
                {'number': 1, 'name': 'Run actions/checkout@v4', 'conclusion': 'success'},
                {'number': 2, 'name': 'Publish checked source preview without replacing assets', 'conclusion': 'failure'},
                {'number': 3, 'name': 'sensitive-user-defined-step', 'conclusion': 'unknown-sensitive'}]}
            return {'jobs': [source, publish] + ([source] if duplicate else [])}
        assert endpoint.endswith('/jobs/12/logs') and binary
        return b"Traceback: ValueError: Remote tag moved; refusing publication\nsecret text"
    monkeypatch.setattr(recovery, 'api', api)
    return calls


def test_diagnostic_reads_only_failed_publication_log_and_finite_steps(monkeypatch):
    calls = fixture_api(monkeypatch)
    result = recovery.diagnose()
    assert result['publication_categories'] == ['tag_changed']
    assert result['jobs'][1]['steps'] == [
        {'number': 1, 'stage': 'checkout', 'conclusion': 'success'},
        {'number': 2, 'stage': 'publish', 'conclusion': 'failure'},
        {'number': 3, 'stage': 'other', 'conclusion': 'unknown'}]
    assert len(calls) == 3 and calls[-1].endswith('/jobs/12/logs')
    assert 'sensitive' not in json.dumps(result) and 'secret' not in json.dumps(result)


@pytest.mark.parametrize('option', ['bad_identity', 'duplicate'])
def test_wrong_original_run_or_ambiguous_job_refuses_before_logs(monkeypatch, option):
    calls = fixture_api(monkeypatch, **{option: True})
    with pytest.raises(ValueError):
        recovery.diagnose()
    assert not any(call.endswith('/logs') for call in calls)


def test_diagnostic_failure_receipt_contains_no_captured_error_text(monkeypatch):
    monkeypatch.setenv('GITHUB_REPOSITORY', recovery.REPO)
    monkeypatch.setenv('GITHUB_RUN_ID', '1234')
    monkeypatch.setenv('GITHUB_RUN_ATTEMPT', '1')
    def fail():
        raise diagnostics.CommandFailure(('gh', 'api', 'private-path'), 'HTTP 403 secret-token', 1)
    monkeypatch.setattr(recovery, 'diagnose', fail)
    receipts = []
    monkeypatch.setattr(recovery, 'append_receipt', lambda root, path, payload: receipts.append((path, payload)))
    assert recovery.main() == 1
    path, result = receipts[0]
    assert path == 'v0.9.2/recovery-diagnostic-1234-1.json'
    assert result['diagnostic_error'] == {'operation': 'gh_api', 'categories': ['http_403'], 'returncode': 1}
    assert 'secret-token' not in json.dumps(result) and 'private-path' not in json.dumps(result)


@pytest.mark.parametrize('endpoint,phase', [
    ('repos/owner/repo/actions/runs/123/attempts/1', 'source_run_identity'),
    ('repos/owner/repo/actions/runs/123/attempts/1/jobs?per_page=100&page=1', 'source_jobs'),
    ('repos/owner/repo/actions/jobs/123/logs', 'publication_log')])
def test_plain_proxy_error_on_stdout_has_finite_phase_without_raw_text(monkeypatch, endpoint, phase):
    from types import SimpleNamespace
    def failed_command(args, *, stdout, stderr):
        stdout.write(b'Forbidden private response body')
        stderr.write(b'error connecting to private proxy with secret-key')
        return SimpleNamespace(returncode=1)
    monkeypatch.setattr(recovery.subprocess, 'run', failed_command)
    with pytest.raises(diagnostics.CommandFailure) as error:
        recovery.api(endpoint)
    assert error.value.diagnostic == {'operation': 'gh_api', 'returncode': 1,
        'phase': phase, 'categories': ['forbidden', 'network_connect'],
        'stdout_bytes': 31, 'stderr_bytes': 49}
    assert 'private' not in json.dumps(error.value.diagnostic)


@pytest.mark.parametrize('value', [
    {'mode': 'retry', 'approved_manifest_sha256': None},
    {'mode': 'retry', 'approved_manifest_sha256': 'unsafe'},
    {'mode': 'inspect', 'approved_manifest_sha256': 'a'*64},
    {'mode': 'retry', 'approved_manifest_sha256': 'a'*64, 'skip_checks': True},
    {'mode': 'unknown', 'approved_manifest_sha256': None}])
def test_recovery_request_rejects_incomplete_or_extra_authority(tmp_path, value):
    from scripts import release_retry as retry
    path = tmp_path / 'request.json'
    path.write_text(json.dumps(value), encoding='utf-8')
    with pytest.raises(ValueError):
        retry.request(path)


def test_recovery_target_is_the_original_passed_receipt():
    assert recovery.TAG == 'v0.9.2'
    assert recovery.COMMIT == 'dbd4ae1340d77613c17225e2f4ffa805ed0facb1'
    assert recovery.SOURCE_RUN == '39077197940' and recovery.SOURCE_ATTEMPT == '1'
    assert recovery.REPORT_SHA == '08cf350b6df5c039d674e302ae3cb1a748a5b86b1788770e0440e715455c094a'


def test_unavailable_publication_log_preserves_authenticated_steps_and_allows_independent_inspection(monkeypatch):
    fixture_api(monkeypatch)
    recorded_api = recovery.api
    def missing_log(endpoint, *, binary=False):
        if binary:
            failure = diagnostics.CommandFailure(('gh', 'api'), 'unknown private transport failure', 1)
            failure.diagnostic['phase'] = 'publication_log'
            raise failure
        return recorded_api(endpoint, binary=binary)
    monkeypatch.setattr(recovery, 'api', missing_log)
    monkeypatch.setenv('GITHUB_REPOSITORY', recovery.REPO)
    monkeypatch.setenv('GITHUB_RUN_ID', '1234')
    monkeypatch.setenv('GITHUB_RUN_ATTEMPT', '1')
    receipts = []
    monkeypatch.setattr(recovery, 'append_receipt', lambda root, path, payload: receipts.append(payload))
    assert recovery.main() == 0
    result = receipts[0]
    assert result['status'] == 'partial'
    assert result['diagnostic']['jobs'][1]['steps'][1] == {'number': 2, 'stage': 'publish', 'conclusion': 'failure'}
    assert result['diagnostic']['publication_log_state'] == 'unavailable'
    assert result['diagnostic']['publication_log_error']['phase'] == 'publication_log'
    assert 'private' not in json.dumps(result)


def test_preinspection_failure_receipt_has_only_finite_current_stage_outcomes(monkeypatch):
    monkeypatch.setenv('GITHUB_REPOSITORY', recovery.REPO)
    monkeypatch.setenv('GITHUB_RUN_ID', '1234')
    monkeypatch.setenv('GITHUB_RUN_ATTEMPT', '2')
    for name in recovery.RECOVERY_STAGES:
        monkeypatch.delenv('FELINEMA_RECOVERY_' + name.upper(), raising=False)
    monkeypatch.setenv('FELINEMA_RECOVERY_TOOLS_CHECKOUT', 'success')
    monkeypatch.setenv('FELINEMA_RECOVERY_PYTHON', 'success')
    monkeypatch.setenv('FELINEMA_RECOVERY_SOURCE_CHECKOUT', 'success')
    monkeypatch.setenv('FELINEMA_RECOVERY_DOWNLOAD_ARTIFACT', 'failure')
    monkeypatch.setenv('FELINEMA_RECOVERY_INSPECT', 'skipped')
    monkeypatch.setenv('FELINEMA_RECOVERY_EXTRA_SECRET', 'private secret token')
    receipts = []
    monkeypatch.setattr(recovery, 'append_receipt', lambda root, path, value: receipts.append((path, value)))
    monkeypatch.setattr(recovery, 'api', lambda *a, **k: pytest.fail('Stage receipt needs no API/logs'))
    assert recovery.save_current_stages() == 0
    path, value = receipts[0]
    assert path == 'v0.9.2/recovery-progress-1234-2.json'
    assert value['stages'] == {'tools_checkout': 'success', 'python': 'success', 'source_checkout': 'success',
                               'download_artifact': 'failure', 'inspect': 'skipped'}
    assert 'private' not in json.dumps(value) and 'EXTRA_SECRET' not in json.dumps(value)
    monkeypatch.setenv('FELINEMA_RECOVERY_DOWNLOAD_ARTIFACT', 'untrusted error with secret')
    monkeypatch.delenv('FELINEMA_RECOVERY_INSPECT')
    recovery.save_current_stages()
    value = receipts[-1][1]
    assert value['stages']['download_artifact'] == 'unknown' and value['stages']['inspect'] == 'not_reached'
    assert 'secret' not in json.dumps(value)


def test_tracked_retry_selects_only_the_actual_successfully_inspected_artifact():
    from scripts import release_retry as retry
    selected = retry.request(recovery.ROOT / '.github/release-recovery-v092.json')
    if selected['mode'] == 'inspect':
        assert selected['approved_manifest_sha256'] is None
        return
    proof = json.loads((recovery.ROOT / 'docs/demo/v7/release-recovery/actual-artifact-39078877519.json').read_text(encoding='utf-8'))
    assert proof['status'] == 'success' and proof['mode'] == 'inspect' and proof['publication'] == 'not_requested'
    assert (proof['tag'], proof['commit'], proof['source_run'], proof['source_attempt']) == (
        recovery.TAG, recovery.COMMIT, recovery.SOURCE_RUN, recovery.SOURCE_ATTEMPT)
    assert proof['report_sha256'] == recovery.REPORT_SHA
    assert selected['approved_manifest_sha256'] == proof['manifest_sha256']


def test_windows_metadata_preserves_actual_cancelled_stage_without_inventing_cause(monkeypatch):
    fixture_api(monkeypatch)
    real = recovery.api
    def with_windows(endpoint, *, binary=False):
        value = real(endpoint, binary=binary)
        if '/jobs?' in endpoint:
            value['jobs'].extend([
                {'id': 99, 'name': 'windows', 'status': 'completed', 'conclusion': 'cancelled',
                 'started_at': '2026-10-17T12:00:00Z', 'completed_at': '2026-10-17T12:45:00Z',
                 'steps': [{'number': 7, 'name': 'Python checks', 'conclusion': 'cancelled'},
                           {'number': 8, 'name': 'secret unknown name', 'conclusion': 'skipped'}]},
                {'id': 100, 'name': 'publish-windows', 'status': 'completed', 'conclusion': 'skipped',
                 'started_at': 'private invalid timestamp', 'steps': []}])
        return value
    monkeypatch.setattr(recovery, 'api', with_windows)
    result = recovery.diagnose()['windows_jobs']
    assert result[0]['conclusion'] == 'cancelled'
    assert result[0]['steps'][0] == {'number': 7, 'stage': 'pytest', 'conclusion': 'cancelled'}
    assert result[0]['started_at'] == '2026-10-17T12:00:00Z'
    assert result[1]['started_at'] is None and result[1]['conclusion'] == 'skipped'
    assert not any(part in json.dumps(result) for part in ('secret', 'private', 'timeout'))
