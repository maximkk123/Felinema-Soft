"""Offline identity, artifact and subprocess checks for artifact-only resume."""
import copy
import json
from pathlib import Path
import shutil
import xml.etree.ElementTree as ET
import zipfile

import pytest

from scripts import release_resume_v093 as resume
from scripts.release_diagnostics import CommandFailure


def metadata():
    run = {'id': resume.RUN, 'run_attempt': 1, 'head_sha': resume.TOOLS_COMMIT,
        'head_branch': resume.recovery.BRANCH, 'path': resume.recovery.WORKFLOW,
        'event': 'push', 'status': 'completed', 'conclusion': 'failure',
        'head_repository': {'full_name': resume.recovery.REPO}}
    job = {'id': resume.JOB_ID, 'run_id': resume.RUN, 'head_sha': resume.TOOLS_COMMIT,
        'status': 'completed', 'conclusion': 'failure', 'name': 'recover',
        'steps': [{'name': name, 'status': 'completed', 'conclusion': 'success'} for name in resume.REQUIRED_STEPS]}
    artifact = {'id': resume.ARTIFACT_ID, 'name': f'release-recovery-v093-{resume.RUN}-1',
        'expired': False, 'expires_at': '2099-01-01T00:00:00Z', 'size_in_bytes': 588956141,
        'digest': 'sha256:' + resume.ARTIFACT_SHA,
        'workflow_run': {'id': resume.RUN, 'head_sha': resume.TOOLS_COMMIT, 'head_branch': resume.recovery.BRANCH}}
    return run, {'jobs': [job], 'total_count': 1}, {'artifacts': [artifact], 'total_count': 1}


@pytest.mark.parametrize('change', ['run', 'attempt', 'job', 'frontend', 'pytest', 'artifact', 'digest', 'expired'])
def test_only_the_exact_failed_recovery_with_successful_verification_is_eligible(monkeypatch, change):
    data = metadata()
    monkeypatch.setattr(resume, 'api', lambda endpoint: data[2] if '/artifacts?' in endpoint else data[1] if '/jobs?' in endpoint else data[0])
    assert resume.artifact_origin()['artifact_id'] == resume.ARTIFACT_ID
    if change == 'run': data[0]['head_sha'] = 'a' * 40
    if change == 'attempt': data[0]['run_attempt'] = 2
    if change == 'job': data[1]['jobs'][0]['id'] += 1
    if change in ('frontend', 'pytest'):
        selected = 'Build the unchanged frontend' if change == 'frontend' else 'Run all 2039 source tests with stable media engines'
        next(row for row in data[1]['jobs'][0]['steps'] if row['name'] == selected)['conclusion'] = 'failure'
    if change == 'artifact': data[2]['artifacts'][0]['id'] += 1
    if change == 'digest': data[2]['artifacts'][0]['digest'] = 'sha256:' + 'a' * 64
    if change == 'expired': data[2]['artifacts'][0]['expired'] = True
    with pytest.raises(ValueError): resume.artifact_origin()


@pytest.mark.parametrize('change', [None, 'digest', 'duplicate', 'symlink'])
def test_archive_copies_only_selected_files_after_digest_and_member_checks(tmp_path, change):
    archive = tmp_path / 'origin.zip'
    with zipfile.ZipFile(archive, 'w') as bundle:
        for name in resume.selected_files():
            entry = zipfile.ZipInfo('release-recovery-v093/' + name)
            if change == 'symlink' and name == 'start.json': entry.external_attr = 0o120777 << 16
            bundle.writestr(entry, 'synthetic content')
        bundle.writestr('../../PRIVATE_UNRELATED', 'private')
        if change == 'duplicate': bundle.writestr('extra/start.json', 'ambiguous')
    origin = {'artifact_sha256': resume.recovery.sha(archive) if change != 'digest' else 'a' * 64}
    destination = tmp_path / 'selected'
    if change:
        with pytest.raises(ValueError): resume.extract(archive, origin, destination)
    else:
        resume.extract(archive, origin, destination)
        assert (destination / 'release-windows/Felinema-0.9.3-Windows-x64-Setup.exe').read_text() == 'synthetic content'
        assert sorted(path.relative_to(destination).as_posix() for path in destination.rglob('*') if path.is_file()) == sorted(resume.selected_files())
    assert not (tmp_path / 'PRIVATE_UNRELATED').exists()


def proofs(directory, monkeypatch):
    source = directory / 'release-source'; source.mkdir()
    windows = directory / 'release-windows'; windows.mkdir()
    suite = ET.Element('testsuite')
    names = sorted(resume.recovery.PIXEL_CASES)
    for index in range(2039):
        classname, name = names[index] if index < 3 else ('tests.test_fixture', f'test_{index}')
        row = ET.SubElement(suite, 'testcase', classname=classname, name=name)
        if index in (2037, 2038): ET.SubElement(row, 'skipped')
    report = source / 'Felinema-0.9.3-source-tests.xml'
    ET.ElementTree(suite).write(report)
    monkeypatch.setattr(resume, 'SOURCE_REPORT_SHA', resume.recovery.sha(report))
    tests = resume.recovery.source_tests(report)
    engines = {'archive_url': resume.recovery.ENGINE_URL, 'archive_sha256': resume.recovery.ENGINE_SHA,
               'binaries': {name: {'sha256': digest, 'version': 'synthetic exact engine'} for name, digest in resume.recovery.BINARIES.items()}}
    recovery = {**resume.original_identity(), 'source_platform': 'linux', 'source_engine': engines, 'source_tests': tests}
    origin = {'repository': resume.recovery.REPO, 'commit': resume.recovery.COMMIT,
        'run_id': resume.recovery.WINDOWS_RUN, 'run_attempt': 1, 'job_id': resume.recovery.WINDOWS_JOB,
        'branch': 'codex/windows-release-0.9.3', 'workflow': '.github/workflows/desktop.yml'}
    manifests = {'source': {'recovery': recovery}, 'windows': {'recovery': recovery, 'candidate_reuse': origin,
        'commit': resume.recovery.COMMIT, 'tag': resume.recovery.TAG, 'kind': 'windows',
        'tests': {'tests': 2039, 'skipped': 4, 'failures': 0},
        'assets': [{'name': 'Felinema-0.9.3-windows-tests.xml', 'sha256': resume.recovery.WINDOWS_REPORT_SHA}]}}
    hashes = {}
    for kind, value in manifests.items():
        path = directory / f'release-{kind}/Felinema-0.9.3-{kind}-manifest.json'
        path.write_text(json.dumps(value))
        hashes[kind] = resume.recovery.sha(path)
    monkeypatch.setattr(resume, 'MANIFEST_SHA', hashes)
    results = {'start': {'checked_source_clean': True}, 'engines': engines,
        'source-checks': {'headless_smoke': 'success', 'tests': tests},
        'prepare-source': {'manifest_sha256': hashes['source']},
        'reuse-windows': {'manifest_sha256': hashes['windows'], 'candidate_reuse': origin}}
    for stage, result in results.items():
        (directory / (stage + '.json')).write_text(json.dumps({'kind': 'immutable-release-recovery',
            'stage': stage, 'status': 'success', 'recovery': resume.original_identity(), 'result': result}))


@pytest.mark.parametrize('change', ['origin', 'source-stage', 'manifest-bytes', 'junit-bytes'])
def test_prepared_proof_and_manifest_bytes_are_not_rebound_to_resume_identity(tmp_path, monkeypatch, change):
    proofs(tmp_path, monkeypatch)
    before = (tmp_path / 'release-source/Felinema-0.9.3-source-manifest.json').read_bytes()
    assert resume.inspect_proofs(tmp_path)['source']['recovery']['tooling_commit'] == resume.TOOLS_COMMIT
    assert (tmp_path / 'release-source/Felinema-0.9.3-source-manifest.json').read_bytes() == before
    if change in ('origin', 'source-stage'):
        path = tmp_path / 'source-checks.json'; value = json.loads(path.read_text())
        if change == 'origin': value['recovery']['run_id'] += 1
        else: value['status'] = 'failure'
        path.write_text(json.dumps(value))
    elif change == 'manifest-bytes':
        (tmp_path / 'release-source/Felinema-0.9.3-source-manifest.json').write_bytes(before + b' ')
    else:
        path = tmp_path / 'release-source/Felinema-0.9.3-source-tests.xml'
        path.write_bytes(path.read_bytes() + b' ')
    with pytest.raises(ValueError): resume.inspect_proofs(tmp_path)


def test_real_publisher_child_preserves_finite_error_without_exporting_stderr(tmp_path):
    scripts = tmp_path / 'scripts'; scripts.mkdir()
    shutil.copyfile(Path(resume.__file__).with_name('release_diagnostics.py'), scripts / 'release_diagnostics.py')
    (scripts / 'release_assets.py').write_text(
        "from scripts.release_diagnostics import CommandFailure\n"
        "def verify_manifest(*args, **kwargs): return {}\n"
        "def publish(*args, **kwargs):\n"
        "    raise CommandFailure(('gh','release','create'), 'HTTP 403 Resource not accessible by integration PRIVATE_SECRET', 1)\n")
    with pytest.raises(CommandFailure) as caught:
        resume.publisher(tmp_path, tmp_path / 'manifest.json', 'publish', tmp_path / 'result.json')
    assert caught.value.diagnostic == {'operation': 'gh_release_create', 'categories': ['http_403', 'integration_permission'], 'returncode': 1}
    assert 'PRIVATE_SECRET' not in (tmp_path / 'result.json').read_text()
    resume.publisher(tmp_path, tmp_path / 'manifest.json', 'verify', tmp_path / 'verified.json')


def test_windows_publication_requires_successful_source_publication_in_this_resume(tmp_path, monkeypatch):
    monkeypatch.setattr(resume.recovery, 'checked_source', lambda root: None)
    monkeypatch.setattr(resume.recovery, 'identity', lambda: {'run_id': 124})
    (tmp_path / 'inspect.json').write_text(json.dumps({'status': 'success', 'resume': {'run_id': 124}}))
    (tmp_path / 'publish-source.json').write_text(json.dumps({'status': 'failure', 'resume': {'run_id': 124}}))
    with pytest.raises(ValueError, match='Source publication'):
        resume.execute('publish-windows', tmp_path, tmp_path)


def test_failed_publisher_diagnostic_reaches_append_only_resume_receipt(tmp_path, monkeypatch):
    current = {'run_id': 124, 'run_attempt': 1, 'tooling_commit': 'b' * 40}
    monkeypatch.setattr(resume.recovery, 'identity', lambda: current)
    failure = CommandFailure(('gh', 'api'), 'HTTP 403 PRIVATE_SECRET', 1)
    monkeypatch.setattr(resume, 'execute', lambda *args: (_ for _ in ()).throw(failure))
    rows = []
    monkeypatch.setattr(resume, 'append_receipt', lambda root, path, value: rows.append((path, copy.deepcopy(value))))
    assert resume.main(['--stage', 'publish-source', '--source-root', str(tmp_path), '--evidence', str(tmp_path)]) == 1
    assert rows[0][0] == 'v0.9.3/resume/124-1/publish-source.json'
    assert rows[0][1]['origin']['tooling_commit'] == resume.TOOLS_COMMIT
    assert rows[0][1]['resume']['tooling_commit'] != resume.TOOLS_COMMIT
    assert rows[0][1]['diagnostic']['categories'] == ['http_403']
    assert 'PRIVATE_SECRET' not in json.dumps(rows)
