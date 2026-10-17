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
