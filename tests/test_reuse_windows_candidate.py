"""Exact-run reuse with real Git, ZIP bytes, checksums and release manifests."""
from copy import deepcopy
import hashlib
import json
import shutil
import sys
import zipfile

import pytest

from scripts import reuse_windows_candidate as reuse
from scripts import release_assets, release_receipt
from studio.version import __version__
from test_release_publication import checked, git, TAG

REPO = 'owner/repository'


@pytest.fixture
def candidate(checked, tmp_path, monkeypatch):
    root, _, source_manifest = checked
    commit = git(root, 'rev-parse', 'HEAD')
    branch = 'codex/windows-release-' + __version__
    run = {'id': 123, 'run_attempt': 2, 'head_sha': commit, 'head_branch': branch,
           'path': reuse.WORKFLOW, 'event': 'push', 'status': 'completed', 'conclusion': 'success',
           'head_repository': {'full_name': REPO}}
    job = {'id': 456, 'name': 'windows', 'head_sha': commit, 'run_id': 123, 'run_attempt': 2,
           'status': 'completed', 'conclusion': 'success',
           'steps': [{'name': name, 'status': 'completed', 'conclusion': 'success'} for name in reuse.REQUIRED_STEPS]}
    binaries = {f'Felinema-{__version__}-win32-AMD64.zip': b'portable application bytes',
                f'Felinema-{__version__}-Windows-x64-Setup.exe': b'MZ installer fixture'}
    progress = {'schema': 1, 'kind': 'windows', 'ref_name': branch, 'commit': commit,
                'run_id': '123', 'run_attempt': '2', 'updated_utc': '2026-10-18T10:00:00+00:00',
                'state': 'finished', 'current': 'tests/test_release_fixture.py::test_smoke',
                'last_report': 'teardown', 'completed': 1, 'collected': 1, 'failures': [], 'exit_code': 0}
    members = dict(binaries)
    story = {'decoded': True, 'cost_usd': 0, 'external_dependencies': [],
             'health': {'ok': True, 'worker': {'alive': True}},
             'runtime_regression': {'schema': 1, 'unicode_paths': True, 'clean_system_path': True,
                 'demo_language': 'ru', 'demo_voice': 'ru',
                 'russian_preview': {'language': 'ru', 'voice': 'ru', 'frames': 1000, 'sha256': 'a' * 64,
                                     'style_catalogues_checked': True},
                 'console_observation': {'supported': True, 'samples': 100, 'new_visible_consoles': 0}}}
    story_bytes = json.dumps(story).encode()
    members.update({name + '.sha256': (hashlib.sha256(body).hexdigest() + '  ' + name + '\n').encode() for name, body in binaries.items()})
    members.update({'windows-tests.xml': b'<testsuite><testcase name="verified"/></testsuite>',
                    'windows-test-progress.json': json.dumps(progress).encode(),
                    'desktop-smoke.json': b'{"root":true,"text":"Felinema"}',
                    'packaged-story-verification.json': story_bytes,
                    'installed-story-verification.json': story_bytes,
                    'installer-smoke.json': json.dumps({'schema': 1, 'version': __version__,
                        'installer_sha256': hashlib.sha256(list(binaries.values())[1]).hexdigest(),
                        'setup_exit_code': 0, 'headless_exit_code': 0,
                        'installed_story_sha256': hashlib.sha256(story_bytes).hexdigest()}).encode()})
    archive = tmp_path / 'candidate.zip'
    artifact = {'id': 789, 'name': 'windows-evidence-123-2', 'expired': False,
                'expires_at': '2050-01-01T00:00:00Z', 'workflow_run': {'id': 123, 'head_sha': commit, 'head_branch': branch}}
    def write_archive(extra=()):
        with zipfile.ZipFile(archive, 'w', zipfile.ZIP_DEFLATED) as output:
            for name, body in members.items():
                output.writestr('runner-evidence/' + name, body)
            for name, body in extra:
                output.writestr(name, body)
        artifact.update(digest='sha256:' + release_assets.sha(archive), size_in_bytes=archive.stat().st_size)
    write_archive()
    state = {'root': root, 'source_manifest': source_manifest, 'commit': commit, 'run': run, 'job': job, 'artifact': artifact,
             'members': members, 'archive': archive, 'rewrite': write_archive, 'listed': None, 'calls': []}
    def api(endpoint):
        state['calls'].append(endpoint)
        if '/workflows/desktop.yml/runs?' in endpoint:
            return {'workflow_runs': state['listed'] if state['listed'] is not None else [deepcopy(run)]}
        if endpoint.endswith('/attempts/2'):
            return deepcopy(run)
        if '/attempts/2/jobs?' in endpoint:
            return {'total_count': 1, 'jobs': [deepcopy(job)]}
        if '/runs/123/artifacts?' in endpoint:
            return {'total_count': 1, 'artifacts': [deepcopy(artifact)]}
        raise AssertionError('Unexpected API endpoint: ' + endpoint)
    monkeypatch.setattr(reuse, 'api', api)
    monkeypatch.setattr(reuse, 'download', lambda repo, ident, target: shutil.copyfile(archive, target))
    return state


def test_reuse_prepares_exact_existing_bytes_and_preserves_original_run_in_receipt(candidate, tmp_path, monkeypatch):
    output, evidence = tmp_path / 'release', tmp_path / 'evidence'
    assert reuse.reuse(candidate['root'], TAG, output, evidence, repo=REPO)
    path = output / f'Felinema-{__version__}-windows-manifest.json'
    manifest = release_assets.verify_manifest(path, TAG, root=candidate['root'])
    origin = manifest['candidate_reuse']
    assert origin['commit'] == candidate['commit'] and origin['artifact_id'] == 789
    assert origin['run_id'] == 123 and origin['run_attempt'] == 2
    for name, body in candidate['members'].items():
        if name.endswith(('.zip', '.exe')):
            assert (output / name).read_bytes() == body
    # Publication receipts describe the original run, while retaining this tag run.
    shutil.copytree(evidence, output / 'candidate-evidence')
    for name, value in {'GITHUB_REPOSITORY': REPO, 'GITHUB_REF_NAME': TAG,
                        'GITHUB_RUN_ID': '999', 'GITHUB_RUN_ATTEMPT': '1'}.items():
        monkeypatch.setenv(name, value)
    monkeypatch.setattr(release_receipt, 'git', lambda *a, **k: type('Result', (), {'stdout': candidate['commit']})())
    saved = []
    monkeypatch.setattr(release_receipt, 'append_receipt', lambda root, name, data: saved.append(data))
    monkeypatch.setattr(sys, 'argv', ['release_receipt.py', '--kind', 'windows', '--check-result', 'success',
                                    '--publish-result', 'success', '--evidence', str(output)])
    release_receipt.main()
    assert saved[0]['candidate_reuse'] == origin
    assert saved[0]['run_url'].endswith('/runs/999/attempts/1')
    assert saved[0]['reused_test_execution']['snapshots'][0]['run_attempt'] == '2'
    assert saved[0]['test_execution']['snapshots'] == []
    native = [proof for proof in saved[0]['native_proofs'] if proof['name'].endswith('story-verification.json')]
    assert len(native) == 2 and all(all(proof['native_regressions_checked'].values()) for proof in native)


def test_attempt_endpoint_accepts_job_without_optional_attempt_field(candidate):
    del candidate['job']['run_attempt']
    assert reuse.select(REPO, __version__, candidate['commit'])['run_attempt'] == 2
    assert any('/attempts/2/jobs?' in endpoint for endpoint in candidate['calls'])


@pytest.mark.parametrize('target,changes', [
    ('run', {'head_sha': 'b' * 40}), ('run', {'head_branch': 'main'}),
    ('run', {'path': '.github/workflows/unrelated.yml'}), ('run', {'event': 'pull_request'}),
    ('run', {'status': 'in_progress'}), ('run', {'conclusion': 'failure'}),
    ('run', {'head_repository': {'full_name': 'other/repository'}}),
    ('job', {'conclusion': 'failure'}), ('job', {'run_attempt': 1}), ('job', {'run_id': 999}), ('job', {'head_sha': 'b' * 40}),
    ('artifact', {'expired': True}), ('artifact', {'expires_at': '2020-01-01T00:00:00Z'}),
    ('artifact', {'name': 'windows-evidence-123-1'}), ('artifact', {'digest': None}),
    ('artifact', {'workflow_run': {'id': 999, 'head_sha': 'b' * 40, 'head_branch': 'main'}}),
])
def test_unrelated_incomplete_or_expired_candidate_is_never_reused(candidate, tmp_path, target, changes):
    candidate[target].update(changes)
    try:
        value = reuse.reuse(candidate['root'], TAG, tmp_path / 'release', tmp_path / 'evidence', repo=REPO)
    except (TypeError, ValueError):
        value = False
    assert value is False
    assert not list((candidate['root'] / 'dist').glob('*.exe'))


def test_job_success_cannot_hide_skipped_required_native_step(candidate):
    candidate['job']['steps'][-1]['conclusion'] = 'skipped'
    assert reuse.select(REPO, __version__, candidate['commit']) is None


@pytest.mark.parametrize('damage', ['archive_digest', 'binary', 'failed_xml', 'empty_xml', 'skipped_xml', 'test_attempt',
                                    'unfinished_tests', 'test_count', 'gui', 'story', 'installer', 'installer_version', 'duplicate'])
def test_damaged_bytes_and_unrelated_or_failed_proofs_fail_before_artifact_staging(candidate, tmp_path, damage):
    members = candidate['members']
    if damage == 'binary':
        members[f'Felinema-{__version__}-Windows-x64-Setup.exe'] = b'changed bytes'
    elif damage == 'failed_xml':
        members['windows-tests.xml'] = b'<testsuite><testcase><failure/></testcase></testsuite>'
    elif damage == 'empty_xml':
        members['windows-tests.xml'] = b'<testsuite/>'
    elif damage == 'skipped_xml':
        members['windows-tests.xml'] = b'<testsuite><testcase><skipped/></testcase></testsuite>'
    elif damage in ('test_attempt', 'unfinished_tests', 'test_count'):
        data = json.loads(members['windows-test-progress.json'])
        data.update({'run_attempt': '1'} if damage == 'test_attempt' else
                    {'completed': 2, 'collected': 2} if damage == 'test_count' else {'state': 'running', 'exit_code': None})
        members['windows-test-progress.json'] = json.dumps(data).encode()
    elif damage == 'gui':
        members['desktop-smoke.json'] = b'{"root":true,"text":""}'
    elif damage == 'story':
        members['packaged-story-verification.json'] = b'{"decoded":false}'
    elif damage in ('installer', 'installer_version'):
        data = json.loads(members['installer-smoke.json'])
        data.update({'installer_sha256': '0' * 64} if damage == 'installer' else {'version': '0.0.0'})
        members['installer-smoke.json'] = json.dumps(data).encode()
    candidate['rewrite']([('duplicate/desktop-smoke.json', members['desktop-smoke.json'])] if damage == 'duplicate' else [])
    if damage == 'archive_digest':
        candidate['artifact']['digest'] = 'sha256:' + '0' * 64
    with pytest.raises(ValueError):
        reuse.reuse(candidate['root'], TAG, tmp_path / 'release', tmp_path / 'evidence', repo=REPO)
    assert not list((candidate['root'] / 'dist').glob('*.exe'))


def test_no_candidate_falls_back_without_downloading(candidate, tmp_path, monkeypatch):
    candidate['listed'] = []
    monkeypatch.setattr(reuse, 'download', lambda *args: pytest.fail('No candidate was selected'))
    assert not reuse.reuse(candidate['root'], TAG, tmp_path / 'release', tmp_path / 'evidence', repo=REPO)


@pytest.mark.parametrize('name', ['packaged-story-verification.json', 'installed-story-verification.json'])
@pytest.mark.parametrize('damage', ['unicode_paths', 'clean_path', 'voice', 'style_catalogues', 'silent_preview', 'unobserved_console', 'visible_console'])
def test_reuse_requires_both_portable_and_installed_russian_unicode_regressions(candidate, tmp_path, name, damage):
    data = json.loads(candidate['members'][name])
    regression = data['runtime_regression']
    if damage == 'unicode_paths': regression['unicode_paths'] = False
    elif damage == 'clean_path': regression['clean_system_path'] = False
    elif damage == 'voice': regression['demo_voice'] = 'en'
    elif damage == 'style_catalogues': regression['russian_preview']['style_catalogues_checked'] = False
    elif damage == 'silent_preview': regression['russian_preview']['frames'] = 0
    elif damage == 'unobserved_console': regression['console_observation']['samples'] = 0
    elif damage == 'visible_console': regression['console_observation']['new_visible_consoles'] = 1
    candidate['members'][name] = json.dumps(data).encode()
    candidate['rewrite']()
    with pytest.raises(ValueError, match='Story was not verified'):
        reuse.reuse(candidate['root'], TAG, tmp_path / 'release', tmp_path / 'evidence', repo=REPO)
    assert not list((candidate['root'] / 'dist').glob('*.exe'))


def test_reuse_binds_installed_story_proof_to_the_installer_check(candidate, tmp_path):
    data = json.loads(candidate['members']['installed-story-verification.json'])
    data['job_id'] = 'another-valid-render'
    candidate['members']['installed-story-verification.json'] = json.dumps(data).encode()
    candidate['rewrite']()
    with pytest.raises(ValueError, match='installer proof differs'):
        reuse.reuse(candidate['root'], TAG, tmp_path / 'release', tmp_path / 'evidence', repo=REPO)


def test_api_failure_outputs_false_for_normal_windows_fallback(tmp_path, monkeypatch):
    monkeypatch.setenv('GITHUB_REPOSITORY', REPO)
    result = tmp_path / 'outputs'
    monkeypatch.setenv('GITHUB_OUTPUT', str(result))
    monkeypatch.setattr(reuse, 'reuse', lambda *args, **kwargs: (_ for _ in ()).throw(ValueError('API unavailable')))
    monkeypatch.setattr(sys, 'argv', ['reuse_windows_candidate.py', '--tag', TAG, '--output', str(tmp_path / 'out'), '--evidence', str(tmp_path / 'evidence')])
    reuse.main()
    assert result.read_text() == 'available=false\n'


def test_reused_manifest_rejects_changed_origin_commit(candidate, tmp_path):
    output = tmp_path / 'release'
    assert reuse.reuse(candidate['root'], TAG, output, tmp_path / 'evidence', repo=REPO)
    path = output / f'Felinema-{__version__}-windows-manifest.json'
    manifest = json.loads(path.read_text())
    manifest['candidate_reuse']['commit'] = '0' * 40
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='identity'):
        release_assets.verify_manifest(path, TAG, root=candidate['root'])


def test_source_manifest_cannot_claim_reused_windows_provenance(candidate):
    path = candidate['source_manifest']
    manifest = json.loads(path.read_text())
    manifest['candidate_reuse'] = reuse.select(REPO, __version__, candidate['commit'])
    path.write_text(json.dumps(manifest))
    with pytest.raises(ValueError, match='provenance'):
        release_assets.verify_manifest(path, TAG, root=candidate['root'])
