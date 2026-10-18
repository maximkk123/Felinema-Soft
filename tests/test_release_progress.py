"""Bounded workflow progress survives missing JUnit without leaking arbitrary data."""
from datetime import datetime, timedelta, timezone
import json
from pathlib import Path
import shutil

import pytest

from scripts import release_progress as progress

IDENTITY = {'ref_name': 'v0.9.2', 'commit': 'a'*40, 'run_id': '123', 'run_attempt': '1'}
NOW = datetime(2026, 10, 17, 12, 0, 0, tzinfo=timezone.utc)


def test_checkpoint_measures_actual_stage_interval_and_does_not_invent_completion(tmp_path):
    first = progress.record(tmp_path, 'before-dependencies', 'windows', IDENTITY,
                            {'checkout': 'success', 'python': 'success'}, NOW)
    later = progress.record(tmp_path, 'before-tests', 'windows', IDENTITY,
                            {'dependencies': 'success', 'voice': 'success'}, NOW+timedelta(seconds=145))
    assert json.loads(first.read_text())['elapsed_seconds'] == 0
    current = json.loads(later.read_text())
    assert current['elapsed_seconds'] == 145
    assert current['steps']['pytest'] == 'not_reached'
    assert current['steps']['package'] == 'not_reached'
    assert current['steps']['voice'] == 'success'
    # A real upload before pytest survives even if no final report can be made.
    downloaded = tmp_path/'artifact'; downloaded.mkdir()
    shutil.copyfile(later, downloaded/later.name)
    result = progress.summarize(downloaded, kind='windows', tag=IDENTITY['ref_name'], commit=IDENTITY['commit'], run='123')
    assert len(result['checkpoints']) == 1 and result['rejected'] == 0
    assert result['checkpoints'][0]['phase'] == 'before-tests'


def test_missing_initial_checkpoint_leaves_elapsed_unknown(tmp_path):
    path = progress.record(tmp_path, 'after-checks', 'windows', IDENTITY, {'pytest': 'cancelled'}, NOW)
    data = json.loads(path.read_text())
    assert data['steps']['pytest'] == 'cancelled'
    assert data['elapsed_seconds'] is None and data['started_utc'] is None


def test_checkpoint_identity_change_and_overwrite_are_rejected(tmp_path):
    path = progress.record(tmp_path, 'before-dependencies', 'windows', IDENTITY, {}, NOW)
    before = path.read_bytes()
    with pytest.raises(ValueError, match='already exists'):
        progress.record(tmp_path, 'before-dependencies', 'windows', IDENTITY, {}, NOW+timedelta(seconds=1))
    assert path.read_bytes() == before
    with pytest.raises(ValueError, match='identity changed'):
        progress.record(tmp_path, 'before-tests', 'windows', {**IDENTITY, 'commit': 'b'*40}, {}, NOW)


@pytest.mark.parametrize('mutation', [
    {'environment': {'GITHUB_TOKEN': 'DO_NOT_COPY_SECRET'}},
    {'commit': 'b'*40}, {'elapsed_seconds': float('nan')},
    {'created_utc': 'DO_NOT_COPY_SECRET'}, {'schema': 2},
    {'steps': {'pytest': 'DO_NOT_COPY_SECRET'}},
])
def test_unrelated_or_free_form_progress_cannot_enter_public_receipt(tmp_path, mutation):
    path = progress.record(tmp_path, 'before-dependencies', 'windows', IDENTITY, {}, NOW)
    data = json.loads(path.read_text()); data.update(mutation); path.write_text(json.dumps(data))
    result = progress.summarize(tmp_path, kind='windows', tag=IDENTITY['ref_name'], commit=IDENTITY['commit'], run='123')
    assert result == {'checkpoints': [], 'rejected': 1}
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(result)


def test_early_and_final_artifacts_deduplicate_exact_checkpoint_and_retain_attempts(tmp_path):
    first = progress.record(tmp_path/'one', 'before-dependencies', 'windows', IDENTITY, {}, NOW)
    duplicate = tmp_path/'copy'; duplicate.mkdir(); shutil.copyfile(first, duplicate/first.name)
    progress.record(tmp_path/'two', 'before-dependencies', 'windows', {**IDENTITY, 'run_attempt': '2'}, {}, NOW+timedelta(seconds=200))
    result = progress.summarize(tmp_path, kind='windows', tag=IDENTITY['ref_name'], commit=IDENTITY['commit'], run='123')
    assert [row['run_attempt'] for row in result['checkpoints']] == ['1', '2']
    assert result['rejected'] == 0


def test_cli_reads_only_explicit_ci_identity_and_finite_outcomes(tmp_path, monkeypatch):
    import subprocess
    from types import SimpleNamespace
    from scripts import release_receipt
    for name, value in {'GITHUB_REF_NAME': IDENTITY['ref_name'], 'GITHUB_RUN_ID': '123', 'GITHUB_RUN_ATTEMPT': '1',
                        'FELINEMA_OUTCOME_PYTEST': 'failure', 'PRIVATE_ENV': 'DO_NOT_COPY_SECRET',
                        'FELINEMA_OUTCOME_UNREVIEWED': 'DO_NOT_COPY_SECRET'}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(subprocess, 'run', lambda *_, **__: SimpleNamespace(stdout=IDENTITY['commit']))
    monkeypatch.setattr('sys.argv', ['release_progress.py', '--kind', 'windows', '--phase', 'after-checks', '--directory', str(tmp_path)])
    progress.main()
    raw = next(tmp_path.glob('*.json')).read_text()
    assert 'DO_NOT_COPY_SECRET' not in raw and '"pytest": "failure"' in raw
    # The production receipt entry point binds the same finite summary to its own checkout/run.
    monkeypatch.setenv('GITHUB_REPOSITORY', 'owner/repository')
    monkeypatch.setattr(release_receipt, 'git', lambda *_, **__: SimpleNamespace(stdout=IDENTITY['commit']))
    saved = []
    monkeypatch.setattr(release_receipt, 'append_receipt', lambda _root, _relative, payload: saved.append(payload))
    monkeypatch.setattr('sys.argv', ['release_receipt.py', '--kind', 'windows', '--check-result', 'cancelled', '--publish-result', 'skipped', '--evidence', str(tmp_path)])
    release_receipt.main()
    assert saved[0]['checks'] == 'cancelled' and saved[0]['tests']['reports'] == []
    assert saved[0]['progress']['checkpoints'][0]['steps']['pytest'] == 'failure'
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(saved)


def run_progress_fixture(tmp_path, body):
    """Exercise the real plugin in a separate process, including abrupt exit."""
    import os
    import subprocess
    import sys
    root = Path(__file__).resolve().parents[1]
    fixture = tmp_path / 'tests' / 'test_ci_fixture.py'
    fixture.parent.mkdir()
    fixture.write_text(body, encoding='utf-8')
    snapshot = tmp_path / 'windows-test-progress.json'
    report = tmp_path / 'fixture-tests.xml'
    environment = os.environ.copy()
    environment.update(FELINEMA_TEST_PROGRESS=str(snapshot), GITHUB_REF_NAME=IDENTITY['ref_name'],
                       GITHUB_RUN_ID='123', GITHUB_RUN_ATTEMPT='1')
    result = subprocess.run([sys.executable, '-m', 'pytest', '-q', '-p', 'scripts.release_progress',
                             '-p', 'no:cacheprovider', '--rootdir', str(tmp_path), '--junitxml', str(report), str(fixture)],
                            cwd=root, env=environment, capture_output=True, text=True, timeout=30)
    return result, snapshot, report


def test_abrupt_pytest_exit_retains_actual_running_test_without_junit_or_parameters(tmp_path):
    result, snapshot, report = run_progress_fixture(tmp_path, '''import os
import pytest
@pytest.mark.parametrize("value", ["DO_NOT_COPY_SECRET"])
def test_abrupt_exit(value):
    os._exit(7)
''')
    assert result.returncode == 7, result.stdout + result.stderr
    data = progress.validate_test_progress(json.loads(snapshot.read_text()))
    assert data['current'] == 'tests/test_ci_fixture.py::test_abrupt_exit'
    assert data['state'] == 'running' and data['exit_code'] is None
    assert data['collected'] == 1 and data['completed'] == 0
    assert not report.exists()
    summary = progress.summarize_tests(tmp_path, kind='windows', ref=IDENTITY['ref_name'], commit=data['commit'], run='123')
    assert summary['snapshots'] == [data] and summary['rejected'] == 0
    assert 'DO_NOT_COPY_SECRET' not in snapshot.read_text()


def test_real_pytest_failure_keeps_failure_identity_and_nonzero_session_exit(tmp_path):
    result, snapshot, report = run_progress_fixture(tmp_path, '''def test_pass():
    assert True
def test_fail():
    assert False
''')
    assert result.returncode == 1, result.stdout + result.stderr
    data = progress.validate_test_progress(json.loads(snapshot.read_text()))
    assert data['state'] == 'finished' and data['exit_code'] == 1
    assert data['completed'] == data['collected'] == 2
    assert data['failures'] == ['tests/test_ci_fixture.py::test_fail']
    assert report.is_file()


@pytest.mark.parametrize('mutation', [
    {'commit': 'b'*40}, {'environment': {'PRIVATE': 'DO_NOT_COPY_SECRET'}},
    {'current': 'tests/test_fixture.py::test_value[DO_NOT_COPY_SECRET]'},
    {'failures': ['../private.txt::DO_NOT_COPY_SECRET']}, {'exit_code': 0},
    {'completed': True}, {'state': 'passed'},
])
def test_test_progress_rejects_unknown_identity_arbitrary_data_and_false_completion(tmp_path, mutation):
    current = progress.PytestProgress(tmp_path / 'windows-test-progress.json', IDENTITY)
    data = json.loads(current.path.read_text())
    data.update(mutation)
    current.path.write_text(json.dumps(data))
    summary = progress.summarize_tests(tmp_path, kind='windows', ref=IDENTITY['ref_name'], commit=IDENTITY['commit'], run='123')
    assert summary == {'snapshots': [], 'rejected': 1}
    assert 'DO_NOT_COPY_SECRET' not in json.dumps(summary)


def test_candidate_receipt_is_bound_to_commit_and_cannot_claim_publication(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from scripts import release_receipt
    for name, value in {'GITHUB_REPOSITORY': 'owner/repository', 'GITHUB_REF_NAME': 'codex/windows-release-0.9.3',
                        'GITHUB_RUN_ID': '123', 'GITHUB_RUN_ATTEMPT': '1'}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(release_receipt, 'git', lambda *_, **__: SimpleNamespace(stdout=IDENTITY['commit']))
    saved = []
    monkeypatch.setattr(release_receipt, 'append_receipt', lambda _root, relative, payload: saved.append((relative, payload)))
    args = ['release_receipt.py', '--candidate', '--kind', 'windows', '--check-result', 'failure',
            '--publish-result', 'not_requested', '--evidence', str(tmp_path)]
    monkeypatch.setattr('sys.argv', args)
    release_receipt.main()
    relative, data = saved[0]
    assert relative == f'candidates/{IDENTITY["commit"]}/windows-123-1.json'
    assert data['ref_name'] == 'codex/windows-release-0.9.3' and data['candidate'] is True
    assert data['checks'] == 'failure' and data['publication'] == 'not_requested'
    assert 'tag' not in data and 'release_url' not in data
    monkeypatch.setattr('sys.argv', [value if value != 'not_requested' else 'success' for value in args])
    with pytest.raises(ValueError, match='cannot claim'):
        release_receipt.main()
    assert len(saved) == 1


def test_candidate_launch_receipt_is_distinct_and_never_reads_test_evidence(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from scripts import release_receipt
    for name, value in {'GITHUB_REPOSITORY': 'owner/repository', 'GITHUB_REF_NAME': 'codex/windows-release-0.9.3',
                        'GITHUB_RUN_ID': '123', 'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_EVENT_NAME': 'push'}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(release_receipt, 'git', lambda *_, **__: SimpleNamespace(stdout=IDENTITY['commit']))
    monkeypatch.setattr(release_receipt, 'summary', lambda *_, **__: pytest.fail('Launch cannot inspect test evidence'))
    saved = []
    monkeypatch.setattr(release_receipt, 'append_receipt', lambda _root, relative, payload: saved.append((relative, payload)))
    args = ['release_receipt.py', '--candidate', '--started', '--kind', 'windows', '--check-result', 'in_progress',
            '--publish-result', 'not_requested', '--evidence', str(tmp_path)]
    monkeypatch.setattr('sys.argv', args)
    release_receipt.main()
    relative, data = saved[0]
    assert relative == f'candidates/{IDENTITY["commit"]}/started-123-1.json'
    assert data['kind'] == 'workflow' and data['phase'] == 'started' and data['checks'] == 'in_progress'
    assert data['event'] == 'push' and data['run_id'] == '123' and data['run_attempt'] == '1'
    assert data['run_url'] == 'https://github.com/owner/repository/actions/runs/123/attempts/1'
    assert 'tests' not in data and 'publication' not in data and 'native_proofs' not in data
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'DO_NOT_COPY_SECRET')
    with pytest.raises(ValueError, match='workflow event'):
        release_receipt.main()
    monkeypatch.setenv('GITHUB_EVENT_NAME', 'push')
    monkeypatch.setattr('sys.argv', [value if value != 'in_progress' else 'success' for value in args])
    with pytest.raises(ValueError, match='in-progress'):
        release_receipt.main()
    assert len(saved) == 1
