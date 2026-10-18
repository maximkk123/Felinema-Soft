"""Offline gates for publication recovery of the unchanged v0.9.3 commit."""
import copy
import json
from pathlib import Path
import xml.etree.ElementTree as ET

import pytest

from scripts import release_recovery_v093 as recovery


def report(path, *, count=recovery.TEST_COUNT, change=None):
    suite = ET.Element('testsuite')
    pixels = sorted(recovery.PIXEL_CASES)
    for number in range(count):
        classname, name = pixels[number] if number < len(pixels) else ('tests.test_fixture', f'test_{number}')
        ET.SubElement(suite, 'testcase', classname=classname, name=name)
    if change == 'duplicate':
        suite[-1].set('classname', suite[0].get('classname'))
        suite[-1].set('name', suite[0].get('name'))
    if change in ('failure', 'error'): ET.SubElement(suite[0], change).text = 'synthetic failure'
    if change == 'skips':
        for row in list(suite)[:3]: ET.SubElement(row, 'skipped')
    ET.ElementTree(suite).write(path, encoding='utf-8')
    return path


@pytest.mark.parametrize('change', ['short', 'duplicate', 'failure', 'error', 'skips'])
def test_all_source_cases_must_finish_without_failures_or_extra_skips(tmp_path, change):
    path = report(tmp_path / 'source-tests.xml')
    assert recovery.source_tests(path)['tests'] == recovery.TEST_COUNT
    report(path, count=recovery.TEST_COUNT - (change == 'short'), change=change)
    with pytest.raises(ValueError):
        recovery.source_tests(path)


@pytest.mark.parametrize('index', range(3))
def test_each_original_pixel_failure_must_run_not_skip(tmp_path, index):
    path = report(tmp_path / 'source-tests.xml')
    suite = ET.parse(path)
    ET.SubElement(list(suite.getroot())[index], 'skipped')
    suite.write(path)
    with pytest.raises(ValueError, match='pixel checks must execute'):
        recovery.source_tests(path)


def test_full_count_cannot_hide_missing_original_pixel_case(tmp_path):
    path = report(tmp_path / 'source-tests.xml')
    suite = ET.parse(path)
    suite.getroot()[0].set('name', 'test_replacement')
    suite.write(path)
    with pytest.raises(ValueError, match='pixel checks must execute'):
        recovery.source_tests(path)


def windows_manifest():
    return {'commit': recovery.COMMIT, 'tag': recovery.TAG, 'kind': 'windows',
        'tests': {'tests': 2039, 'skipped': 4, 'failures': 0},
        'assets': [{'name': 'Felinema-0.9.3-windows-tests.xml', 'sha256': recovery.WINDOWS_REPORT_SHA}],
        'candidate_reuse': {'repository': recovery.REPO, 'commit': recovery.COMMIT,
            'run_id': recovery.WINDOWS_RUN, 'run_attempt': 1, 'job_id': recovery.WINDOWS_JOB,
            'branch': 'codex/windows-release-0.9.3', 'workflow': '.github/workflows/desktop.yml'}}


@pytest.mark.parametrize('field,value', [('run_id', 1), ('run_attempt', 2), ('job_id', 1), ('commit', 'a' * 40)])
def test_windows_origin_is_pinned_to_original_verified_candidate(field, value):
    manifest = windows_manifest()
    recovery.pinned_windows(manifest)
    manifest['candidate_reuse'][field] = value
    with pytest.raises(ValueError):
        recovery.pinned_windows(manifest)


def test_original_windows_report_digest_is_required():
    manifest = windows_manifest()
    manifest['assets'][0]['sha256'] = 'a' * 64
    with pytest.raises(ValueError):
        recovery.pinned_windows(manifest)


def test_reuse_cli_exit_zero_with_available_false_never_allows_publication(tmp_path, monkeypatch):
    monkeypatch.setattr(recovery, 'checked_source', lambda root: None)
    monkeypatch.setattr(recovery, 'previous', lambda *args: {})
    def unavailable(root, script, *args, env=None):
        Path(env['GITHUB_OUTPUT']).write_text('available=false\n')
    monkeypatch.setattr(recovery, 'source_command', unavailable)
    with pytest.raises(ValueError, match='could not be verified'):
        recovery.execute('reuse-windows', tmp_path, tmp_path, None, None)


def test_source_helpers_execute_from_immutable_source_tree(tmp_path, monkeypatch):
    observed = []
    monkeypatch.setattr(recovery.subprocess, 'run', lambda command, **kwargs: observed.append((command, kwargs)))
    recovery.source_command(tmp_path, 'scripts/release_assets.py', 'prepare', '--tag', recovery.TAG)
    command, kwargs = observed[0]
    assert command[:2] == [str(tmp_path / '.venv/bin/python'), str(tmp_path / 'scripts/release_assets.py')]
    assert kwargs['cwd'] == tmp_path and kwargs['check'] is True


def test_failure_and_checkout_failure_still_produce_finite_truthful_receipts(tmp_path, monkeypatch):
    identity = {'run_id': 123, 'run_attempt': 1, 'checked_commit': recovery.COMMIT, 'tooling_commit': 'b' * 40}
    monkeypatch.setattr(recovery, 'identity', lambda: identity)
    monkeypatch.setattr(recovery, 'checked_source', lambda root: (_ for _ in ()).throw(ValueError('PRIVATE_BODY')))
    rows = []
    monkeypatch.setattr(recovery, 'append_receipt', lambda root, path, value: rows.append((path, copy.deepcopy(value))))
    args = ['--source-root', str(tmp_path / 'missing'), '--evidence', str(tmp_path)]
    assert recovery.main(['--stage', 'start', *args]) == 1
    assert recovery.main(['--stage', 'final', *args]) == 1
    assert all(row[1]['status'] == 'failure' for row in rows)
    assert rows[1][1]['result']['stages']['source_checkout'] == 'not_reached'
    assert rows[0][1]['recovery']['tooling_commit'] != rows[0][1]['recovery']['checked_commit']
    assert 'PRIVATE_BODY' not in json.dumps(rows)


def test_engine_archive_and_binaries_must_all_match_before_using_versions(tmp_path, monkeypatch):
    archive = tmp_path / 'archive'; archive.write_bytes(b'known archive')
    for name in recovery.BINARIES: (tmp_path / name).write_bytes(name.encode())
    monkeypatch.setattr(recovery, 'ENGINE_SHA', recovery.sha(archive))
    monkeypatch.setattr(recovery, 'BINARIES', {name: recovery.sha(tmp_path / name) for name in recovery.BINARIES})
    monkeypatch.setattr(recovery.subprocess, 'check_output', lambda command, **kwargs:
        (Path(command[0]).name + ' version n8.1.3-18-g46d899d7a0-20261017 Copyright fixture\n').encode())
    assert set(recovery.engines(archive, tmp_path)['binaries']) == {'ffmpeg', 'ffprobe'}
    (tmp_path / 'ffprobe').write_bytes(b'changed')
    with pytest.raises(ValueError): recovery.engines(archive, tmp_path)
    archive.write_bytes(b'changed archive')
    with pytest.raises(ValueError): recovery.engines(archive, tmp_path)


def test_publication_requires_unchanged_manifest_and_preserves_verified_asset_identity(tmp_path, monkeypatch):
    monkeypatch.setattr(recovery, 'checked_source', lambda root: None)
    folder = tmp_path / 'release-source'; folder.mkdir()
    path = folder / 'Felinema-0.9.3-source-manifest.json'
    manifest = {'assets': [{'name': 'Felinema-0.9.3-source.zip', 'bytes': 10, 'sha256': 'a' * 64}],
        'tests': {'tests': 2039, 'skipped': 2, 'failures': 0},
        'recovery': {'checked_commit': recovery.COMMIT, 'tooling_commit': 'b' * 40}}
    path.write_text(json.dumps(manifest))
    digest = recovery.sha(path)
    monkeypatch.setattr(recovery, 'previous', lambda evidence, stage: {'manifest_sha256': digest})
    calls = []
    monkeypatch.setattr(recovery, 'source_command', lambda *args: calls.append(args))
    result = recovery.execute('publish-source', tmp_path, tmp_path, None, None)
    assert result['assets'] == manifest['assets'] and result['recovery'] == manifest['recovery']
    path.write_text('{}')
    with pytest.raises(ValueError, match='manifest changed'):
        recovery.execute('publish-source', tmp_path, tmp_path, None, None)
    assert len(calls) == 1


def test_source_failure_diagnostics_are_bounded_redacted_and_ignore_nested_fixtures(tmp_path, monkeypatch):
    monkeypatch.setenv('GH_TOKEN', 'synthetic-private-github-token')
    report(tmp_path / 'source-tests.xml', count=1, change='failure')
    suite = ET.parse(tmp_path / 'source-tests.xml')
    suite.find('.//failure').text = 'token=private-token\nsynthetic-private-github-token\n' + 'x' * 3000
    suite.write(tmp_path / 'source-tests.xml')
    nested = tmp_path / 'fixture'; nested.mkdir()
    report(nested / 'nested-tests.xml', count=1, change='failure')
    result = recovery.source_failure_summary(tmp_path)
    assert len(result['reports']) == 1 and len(result['failures']) == 1
    assert len(result['failures'][0]['diagnostic']) <= 2000
    assert 'private-token' not in json.dumps(result)
    assert 'synthetic-private-github-token' not in json.dumps(result)
