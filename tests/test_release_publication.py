"""Real local Git/artifact boundaries; GitHub publication uses a recording fixture."""
from concurrent.futures import ThreadPoolExecutor
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import threading

import pytest

from scripts import release_assets as release
from scripts import release_receipt as receipts
from studio.version import __version__

TAG = 'v' + __version__


def git(root, *args):
    return subprocess.run(['git', *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture
def checked(tmp_path, monkeypatch):
    root = tmp_path / 'repository'; root.mkdir()
    git(root, 'init'); git(root, 'config', 'user.name', 'Release tests'); git(root, 'config', 'user.email', 'tests@example.invalid')
    (root / 'source.txt').write_text('immutable source')
    git(root, 'add', 'source.txt'); git(root, 'commit', '-m', 'Tested source'); git(root, 'tag', TAG)
    (root / 'dist').mkdir()
    (root / 'dist' / f'Felinema-{__version__}-source.zip').write_bytes(b'archive fixture')
    report = tmp_path / 'tests.xml'
    report.write_text('<testsuite><testcase name="real-local-fixture"/><testcase name="optional-model"><skipped/></testcase></testsuite>')
    monkeypatch.setattr(release, 'check_version', lambda *_, **__: __version__)
    manifest = release.prepare('source', TAG, report, tmp_path / 'artifacts', root)
    return root, report, manifest


def test_verified_manifest_binds_actual_bytes_tests_and_tag(checked):
    root, _, manifest = checked
    value = release.verify_manifest(manifest, TAG)
    assert value['commit'] == git(root, 'rev-parse', 'HEAD')
    assert value['tests'] == {'tests': 2, 'skipped': 1, 'failures': 0}
    assert len(value['assets']) == 3


def test_changed_artifact_is_rejected_before_publication(checked):
    _, _, manifest = checked
    archive = manifest.parent / f'Felinema-{__version__}-source.zip'
    archive.write_bytes(b'same size poison')
    with pytest.raises(ValueError, match='asset changed'):
        release.verify_manifest(manifest, TAG)


@pytest.mark.parametrize('body', ['<testsuite/>', '<testsuite><testcase><failure>broken</failure></testcase></testsuite>',
                                 '<testsuite><testcase><skipped/></testcase></testsuite>'])
def test_failed_empty_and_fully_skipped_checks_cannot_prepare_release(checked, body):
    root, report, manifest = checked
    report.write_text(body)
    with pytest.raises(ValueError, match='report'):
        release.prepare('source', TAG, report, manifest.parent, root)


def test_changed_checkout_and_moved_local_tag_cannot_prepare_release(checked):
    root, report, manifest = checked
    (root / 'source.txt').write_text('changed after checks')
    with pytest.raises(ValueError, match='Tracked files changed'):
        release.prepare('source', TAG, report, manifest.parent, root)
    git(root, 'commit', '-am', 'Later code')
    with pytest.raises(ValueError, match='immutable release tag'):
        release.prepare('source', TAG, report, manifest.parent, root)


def publisher(monkeypatch, checked, *, published=None, remote_commit=None, missing=False, paginated=False, corrupt_upload=False):
    root, _, path = checked
    manifest = release.verify_manifest(path, TAG)
    monkeypatch.setattr(release, 'ROOT', root)
    commands = []
    response = {'id': 7, 'tag_name': TAG, 'draft': True, 'prerelease': True}
    state = {'created': not missing, 'assets': [dict(row) for row in published or []]}
    for row in state['assets']:
        row.setdefault('size', (path.parent / row['name']).stat().st_size)
        row.setdefault('state', 'uploaded')
    def api(endpoint):
        if endpoint.endswith('/git/ref/tags/' + TAG):
            return {'object': {'type': 'commit', 'sha': remote_commit or manifest['commit']}}
        if '/releases/7/assets?' in endpoint: return state['assets']
        if endpoint.startswith('repos/owner/repository/releases?'):
            if paginated and endpoint.endswith('page=1'):
                return [{'id': 100 + i, 'tag_name': f'other-{i}', 'draft': False} for i in range(100)]
            return [response] if state['created'] else []
        raise AssertionError('Unexpected endpoint; published-only tag lookup cannot read drafts: ' + endpoint)
    monkeypatch.setattr(release, 'api', api)
    real_run = subprocess.run
    def run(*args, **kwargs):
        if args[0] == 'git': return real_run(args, check=True, capture_output=True, **kwargs).stdout
        commands.append(args)
        if args[:3] == ('gh', 'release', 'create'): state['created'] = True
        if args[:3] == ('gh', 'release', 'upload'):
            asset = Path(args[4])
            state['assets'].append({'id': 1000 + len(state['assets']), 'name': asset.name, 'state': 'uploaded',
                'size': asset.stat().st_size, 'digest': 'sha256:' + ('0' * 64 if corrupt_upload else release.sha(asset))})
        if args[:3] == ('gh', 'release', 'edit'):
            response['draft'] = False
        return b''
    monkeypatch.setattr(release, 'run', run)
    return path, commands


def test_successful_source_uploads_then_publishes_draft(checked, monkeypatch):
    path, commands = publisher(monkeypatch, checked)
    release.publish(path, TAG, 'owner/repository')
    assert sum(command[:3] == ('gh', 'release', 'upload') for command in commands) == 4
    assert commands[-1][:4] == ('gh', 'release', 'edit', TAG)
    assert '--draft=false' in commands[-1]
    assert all('--clobber' not in command for command in commands)


def test_first_creation_rediscovers_draft_without_published_tag_endpoint(checked, monkeypatch):
    path, commands = publisher(monkeypatch, checked, missing=True)
    release.publish(path, TAG, 'owner/repository')
    assert commands[0][:4] == ('gh', 'release', 'create', TAG)
    assert '--draft' in commands[0]
    assert commands[-1][:3] == ('gh', 'release', 'edit')


def test_interrupted_paginated_draft_resumes_without_replacing_existing_asset(checked, monkeypatch):
    _, _, manifest = checked
    name = f'Felinema-{__version__}-source.zip'
    saved = {'name': name, 'digest': 'sha256:' + release.sha(manifest.parent / name)}
    path, commands = publisher(monkeypatch, checked, published=[saved], paginated=True)
    release.publish(path, TAG, 'owner/repository')
    assert all(command[:3] != ('gh', 'release', 'create') for command in commands)
    uploads = [command for command in commands if command[:3] == ('gh', 'release', 'upload')]
    assert len(uploads) == 3 and all(Path(command[4]).name != name for command in uploads)


def test_incorrect_post_upload_readback_never_publishes_draft(checked, monkeypatch):
    path, commands = publisher(monkeypatch, checked, corrupt_upload=True)
    with pytest.raises(ValueError, match='immutable'):
        release.publish(path, TAG, 'owner/repository')
    assert all(command[:3] != ('gh', 'release', 'edit') for command in commands)


def test_duplicate_tagged_drafts_require_manual_resolution(monkeypatch):
    monkeypatch.setattr(release, 'api', lambda _: [{'id': 1, 'tag_name': TAG}, {'id': 2, 'tag_name': TAG}])
    with pytest.raises(ValueError, match='More than one release'):
        release.find_release('owner/repository', TAG)


def test_published_asset_with_different_bytes_is_never_overwritten(checked, monkeypatch):
    name = f'Felinema-{__version__}-source.zip'
    path, commands = publisher(monkeypatch, checked, published=[{'name': name, 'digest': 'sha256:' + '0' * 64}])
    with pytest.raises(ValueError, match='immutable'):
        release.publish(path, TAG, 'owner/repository')
    assert commands == []


def test_moved_remote_tag_blocks_all_release_mutation(checked, monkeypatch):
    path, commands = publisher(monkeypatch, checked, remote_commit='0' * 40)
    with pytest.raises(ValueError, match='Remote tag moved'):
        release.publish(path, TAG, 'owner/repository')
    assert commands == []


def test_manifest_cannot_add_arbitrary_files(checked):
    _, _, path = checked
    value = json.loads(path.read_text()); value['assets'].append({'name': '../private-key', 'sha256': '0' * 64, 'bytes': 0})
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match='exact required artifacts'):
        release.verify_manifest(path, TAG)


def test_publication_requires_actual_visibility_after_successful_cli(checked, monkeypatch):
    path, commands = publisher(monkeypatch, checked)
    recording = release.run
    def no_visibility_change(*args, **kwargs):
        if args[:3] == ('gh', 'release', 'edit'):
            return b''
        return recording(*args, **kwargs)
    monkeypatch.setattr(release, 'run', no_visibility_change)
    with pytest.raises(ValueError, match='visibility was not confirmed'):
        release.publish(path, TAG, 'owner/repository')


def test_deleted_and_recreated_release_cannot_claim_verified_original_assets(checked, monkeypatch):
    path, _ = publisher(monkeypatch, checked)
    real_find = release.find_release
    calls = []
    def replaced_release(repo, tag):
        result = dict(real_find(repo, tag))
        calls.append(result)
        if len(calls) > 1: result['id'] = 999
        return result
    monkeypatch.setattr(release, 'find_release', replaced_release)
    with pytest.raises(ValueError, match='identity changed'):
        release.publish(path, TAG, 'owner/repository')


def test_publication_rejects_changed_tracked_source_before_any_api(checked, monkeypatch):
    root, _, _ = checked
    path, commands = publisher(monkeypatch, checked)
    (root / 'source.txt').write_text('modified source')
    monkeypatch.setattr(release, 'api', lambda _: pytest.fail('No API before clean original checkout'))
    with pytest.raises(ValueError, match='Tracked files changed'):
        release.publish(path, TAG, 'owner/repository')
    assert commands == []


def test_real_failed_subprocess_exports_only_finite_categories():
    import sys
    from scripts.release_diagnostics import CommandFailure
    with pytest.raises(CommandFailure) as error:
        release.run(sys.executable, '-c', "import sys;sys.stderr.write('HTTP 403 secret-token');sys.exit(1)")
    assert error.value.diagnostic == {'operation': 'subprocess', 'categories': ['http_403'], 'returncode': 1}
    assert 'secret-token' not in str(error.value)


@pytest.fixture
def recovery_artifact(checked, monkeypatch):
    from scripts import release_retry as retry
    root, report, path = checked
    if TAG != retry.TAG: git(root, 'tag', retry.TAG)
    (root / 'dist' / 'Felinema-0.9.2-source.zip').write_bytes(b'original checked archive fixture')
    monkeypatch.setattr(release, 'check_version', lambda *_, **__: '0.9.2')
    report.write_text('<testsuite>' + '<testcase/>'*1276 + '<testcase><skipped/></testcase>'*2 + '</testsuite>', encoding='utf-8')
    path = release.prepare('source', retry.TAG, report, path.parent, root)
    monkeypatch.setattr(retry, 'COMMIT', git(root, 'rev-parse', 'HEAD'))
    monkeypatch.setattr(retry, 'REPORT_SHA', release.sha(report))
    # Fixed report filename in this scoped v0.9.2 workflow matches the production
    # pin. Future version changes do not silently repoint this recovery fixture.
    monkeypatch.setattr(retry, 'source_jobs', lambda: [{'name': 'source', 'conclusion': 'success', 'status': 'completed'}])
    monkeypatch.setattr(release, 'assert_remote_tag', lambda repo, tag, commit: None)
    return root, path, retry


def test_recovery_inspection_binds_original_report_manifest_and_never_publishes(recovery_artifact, monkeypatch):
    root, path, retry = recovery_artifact
    monkeypatch.setattr(release, 'publish', lambda *a, **k: pytest.fail('Inspection cannot mutate a release'))
    result = retry.recover(root, path, {'mode': 'inspect', 'approved_manifest_sha256': None})
    assert result['publication'] == 'not_requested'
    assert result['manifest_sha256'] == release.sha(path)
    assert result['report_sha256'] == retry.REPORT_SHA


def test_exact_approved_artifact_passes_explicit_original_root_to_publisher(recovery_artifact, monkeypatch):
    root, path, retry = recovery_artifact
    observed = []
    monkeypatch.setattr(release, 'publish', lambda *args, **kwargs: observed.append((args, kwargs)))
    result = retry.recover(root, path, {'mode': 'retry', 'approved_manifest_sha256': release.sha(path)})
    assert result['publication'] == 'success'
    assert observed == [((path, retry.TAG, retry.REPO), {'root': root})]


@pytest.mark.parametrize('tamper', ['approval', 'job_failure', 'job_running', 'report', 'checkout'])
def test_recovery_refuses_unapproved_or_changed_evidence_before_publication(recovery_artifact, monkeypatch, tamper):
    root, path, retry = recovery_artifact
    digest = release.sha(path)
    if tamper == 'approval': digest = '0'*64
    if tamper == 'job_failure': monkeypatch.setattr(retry, 'source_jobs', lambda: [{'name': 'source', 'conclusion': 'failure', 'status': 'completed'}])
    if tamper == 'job_running': monkeypatch.setattr(retry, 'source_jobs', lambda: [{'name': 'source', 'conclusion': 'success', 'status': 'in_progress'}])
    if tamper == 'report': monkeypatch.setattr(retry, 'REPORT_SHA', '0'*64)
    if tamper == 'checkout': (root / 'source.txt').write_text('changed source')
    monkeypatch.setattr(release, 'publish', lambda *a, **k: pytest.fail('Invalid evidence must not publish'))
    with pytest.raises(ValueError):
        retry.recover(root, path, {'mode': 'retry', 'approved_manifest_sha256': digest})


def test_receipt_summarizes_failure_without_copying_exception_body(tmp_path):
    report = tmp_path / 'source-tests.xml'
    report.write_text('<testsuite><testcase name="broken" classname="test_fixture"><failure>api_key=SECRET_VALUE private user text</failure></testcase></testsuite>')
    result = receipts.summary(tmp_path)
    assert result['reports'][0]['failures'] == 1
    assert result['failures'] == [{'test': 'broken', 'class': 'test_fixture', 'artifact_path': 'source-tests.xml'}]
    assert 'SECRET_VALUE' not in json.dumps(result)


def test_explicit_ci_diagnostics_are_redacted_bounded_and_exclude_captured_logs(tmp_path,monkeypatch):
    import xml.etree.ElementTree as ET
    monkeypatch.setenv('OPENAI_API_KEY','synthetic-key-to-redact')
    monkeypatch.setenv('GITHUB_TOKEN','synthetic-ci-token-to-redact')
    root=ET.Element('testsuite')
    for i in range(25):
        case=ET.SubElement(root,'testcase',name='fixture-'+str(i),classname='tests.synthetic')
        failure=ET.SubElement(case,'failure',message='voice catalogue failed')
        failure.text=('long fixture detail '*200+'\nValueError: catalogue unavailable; '
            'api_key=SECRET_VALUE Bearer BEARER_VALUE synthetic-key-to-redact '
            'synthetic-ci-token-to-redact https://user:password@proxy.example.invalid')
        ET.SubElement(case,'system-out').text='CAPTURED_ENV_MUST_NOT_APPEAR'
        ET.SubElement(case,'system-err').text='CAPTURED_LOG_MUST_NOT_APPEAR'
    ET.ElementTree(root).write(tmp_path/'source-tests.xml',encoding='unicode')
    result=receipts.summary(tmp_path,include_test_diagnostics=True)
    assert result['reports'][0]['failures']==25 and len(result['failures'])==20
    assert all(len(row['diagnostic'])<=2000 and 'ValueError: catalogue unavailable' in row['diagnostic'] for row in result['failures'])
    text=json.dumps(result)
    for forbidden in ('SECRET_VALUE','BEARER_VALUE','synthetic-key-to-redact','synthetic-ci-token-to-redact','user:password','CAPTURED_ENV_MUST_NOT_APPEAR','CAPTURED_LOG_MUST_NOT_APPEAR','\\u001b'):
        assert forbidden not in text
    assert '[REDACTED]' in text
    # ANSI cannot occur in valid XML 1.0, but callers may supply an in-memory element.
    failure = ET.Element('failure')
    failure.text = '\x1b[31mValueError: fixture failure\x1b[0m'
    assert receipts.failure_diagnostic(failure) == 'ValueError: fixture failure'


def test_receipts_distinguish_failed_and_successful_attempt_reports(tmp_path):
    failed = tmp_path / 'source-evidence-123-1/source-tests.xml'; failed.parent.mkdir()
    failed.write_text('<testsuite><testcase name="fixed-later"><failure>old failure</failure></testcase></testsuite>')
    passed = tmp_path / 'source-evidence-123-2/source-tests.xml'; passed.parent.mkdir()
    passed.write_text('<testsuite><testcase name="fixed-later"/></testsuite>')
    result = receipts.summary(tmp_path)
    assert [(row['artifact_path'], row['failures']) for row in result['reports']] == [
        ('source-evidence-123-1/source-tests.xml', 1), ('source-evidence-123-2/source-tests.xml', 0)]
    assert result['failures'][0]['artifact_path'] == 'source-evidence-123-1/source-tests.xml'


def test_failure_receipt_redaction_works_without_installed_dependencies():
    result = subprocess.run(
        [sys.executable, '-S', '-c',
         "import xml.etree.ElementTree as ET; "
         "from scripts.release_receipt import failure_diagnostic; "
         "failure = ET.Element('failure'); "
         "failure.text = 'RuntimeError: fixture token=synthetic-secret'; "
         "print(failure_diagnostic(failure))"],
        cwd=Path(receipts.__file__).resolve().parents[1],
        capture_output=True, text=True, timeout=30, check=True,
    )
    assert result.stdout.strip() == 'RuntimeError: fixture token=[REDACTED]'


def test_concurrent_receipts_preserve_both_jobs_and_reject_rewrites(tmp_path, monkeypatch):
    remote = tmp_path / 'remote.git'; remote.mkdir(); git(remote, 'init', '--bare')
    root = tmp_path / 'caller'; root.mkdir(); git(root, 'init'); git(root, 'remote', 'add', 'origin', str(remote))
    barrier = threading.Barrier(2)
    first_push = threading.local()
    real_git = receipts.git
    def competing_git(*args, **kwargs):
        if args[0] == 'push' and not getattr(first_push, 'started', False):
            first_push.started = True
            barrier.wait(timeout=20)
        return real_git(*args, **kwargs)
    monkeypatch.setattr(receipts, 'git', competing_git)
    with ThreadPoolExecutor(max_workers=2) as executor:
        futures = [executor.submit(receipts.append_receipt, root, f'{TAG}/{kind}-1-1.json', {'kind': kind, 'commit': 'a' * 40}) for kind in ('source', 'windows')]
        for future in futures: future.result(timeout=30)
    monkeypatch.setattr(receipts, 'git', real_git)
    tree = git(remote, 'ls-tree', '-r', '--name-only', 'refs/heads/' + receipts.BRANCH)
    assert set(tree.splitlines()) == {f'{TAG}/source-1-1.json', f'{TAG}/windows-1-1.json'}
    receipts.append_receipt(root, f'{TAG}/source-1-1.json', {'kind': 'source', 'commit': 'a' * 40})
    with pytest.raises(ValueError, match='different data'):
        receipts.append_receipt(root, f'{TAG}/source-1-1.json', {'kind': 'source', 'commit': 'b' * 40})
