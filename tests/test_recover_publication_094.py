from datetime import datetime, timedelta, timezone
import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import zipfile

import psutil
import pytest

from scripts import recover_publication_094 as recovery


def original_metadata():
    run = {'id': recovery.RUN, 'run_attempt': 1, 'head_sha': recovery.COMMIT, 'head_branch': recovery.TAG,
           'event': 'push', 'path': '.github/workflows/desktop.yml', 'status': 'completed', 'conclusion': 'failure',
           'head_repository': {'full_name': recovery.REPO}}
    jobs = []
    for index, (name, required) in enumerate(recovery.REQUIRED.items()):
        jobs.append({'id': index + 1, 'name': name, 'run_id': recovery.RUN, 'run_attempt': 1, 'head_sha': recovery.COMMIT,
                     'status': 'completed', 'conclusion': 'success', 'steps': [
                         {'name': stage, 'status': 'completed', 'conclusion': 'success'}
                         for stage in (*required, 'Run actions/upload-artifact@v4', 'Run actions/upload-artifact@v4')]})
    artifacts = [{'name': f'release-{kind}-{recovery.RUN}', 'id': item['id'], 'size_in_bytes': item['bytes'],
                  'digest': 'sha256:' + item['sha256'], 'expired': False, 'expires_at': '2099-01-01T00:00:00Z',
                  'workflow_run': {'id': recovery.RUN, 'head_sha': recovery.COMMIT, 'head_branch': recovery.TAG}}
                 for kind, item in recovery.ARTIFACTS.items()]
    return [run, {'total_count': 2, 'jobs': jobs}, {'total_count': 2, 'artifacts': artifacts}]


@pytest.mark.parametrize('mutation', [None, 'sha', 'size', 'id', 'expired', 'step', 'job', 'commit'])
def test_original_checks_bind_actual_passed_jobs_and_pinned_artifacts(monkeypatch, mutation):
    data = original_metadata()
    if mutation == 'sha': data[2]['artifacts'][0]['digest'] = 'sha256:' + '0' * 64
    if mutation == 'size': data[2]['artifacts'][0]['size_in_bytes'] += 1
    if mutation == 'id': data[2]['artifacts'][0]['id'] += 1
    if mutation == 'expired': data[2]['artifacts'][0]['expires_at'] = '2000-01-01T00:00:00Z'
    if mutation == 'step': data[1]['jobs'][0]['steps'][3]['conclusion'] = 'failure'
    if mutation == 'job': data[1]['jobs'][1]['conclusion'] = 'skipped'
    if mutation == 'commit': data[0]['head_sha'] = '0' * 40
    values = iter(data)
    monkeypatch.setattr(recovery, 'api', lambda _: next(values))
    if mutation:
        with pytest.raises(ValueError): recovery.original_checks()
    else:
        result = recovery.original_checks()
        assert result['passed_jobs'] == {'source': 1, 'reuse-windows': 2}
        assert result['artifacts'] == recovery.ARTIFACTS


@pytest.mark.parametrize('mutation', [None, 'digest', 'traversal', 'duplicate', 'symlink'])
def test_safe_archive_selection_preserves_bytes_and_rejects_unsafe_members(tmp_path, monkeypatch, mutation):
    archive = tmp_path / 'artifact.zip'
    members = sorted(recovery.names('source'))
    with zipfile.ZipFile(archive, 'w') as bundle:
        for index, name in enumerate(members):
            if index == 0 and mutation == 'traversal': name = '../' + name
            info = zipfile.ZipInfo(name)
            if index == 0 and mutation == 'symlink': info.external_attr = (stat.S_IFLNK | 0o777) << 16
            bundle.writestr(info, b'original artifact bytes')
        if mutation == 'duplicate': bundle.writestr('another/' + members[0], b'other')
    expected = {**recovery.ARTIFACTS['source'], 'sha256': recovery.sha(archive)}
    if mutation == 'digest': expected['sha256'] = '0' * 64
    monkeypatch.setitem(recovery.ARTIFACTS, 'source', expected)
    if mutation:
        with pytest.raises(ValueError): recovery.extract('source', archive, tmp_path / 'selected')
    else:
        recovery.extract('source', archive, tmp_path / 'selected')
        assert {path.name for path in (tmp_path / 'selected').iterdir()} == set(members)
        assert all(path.read_bytes() == b'original artifact bytes' for path in (tmp_path / 'selected').iterdir())


def publisher_fixture(tmp_path, monkeypatch):
    root = tmp_path / 'checked'; root.mkdir()
    scripts = root / 'scripts'; scripts.mkdir(); (scripts / '__init__.py').write_text('')
    for name in ('release_assets.py', 'release_diagnostics.py', 'check_version.py'):
        (scripts / name).write_bytes((recovery.ROOT / 'scripts' / name).read_bytes())
    origin = {'schema': 1, 'repository': recovery.REPO, 'version': '0.9.4', 'commit': recovery.COMMIT,
              'branch': 'codex/windows-release-0.9.4', 'workflow': '.github/workflows/desktop.yml',
              'run_id': 39107466938, 'run_attempt': 1, 'job_id': 2, 'artifact_id': 3,
              'artifact_name': 'windows-evidence-39107466938-1', 'artifact_sha256': 'a' * 64,
              'run_url': f'https://github.com/{recovery.REPO}/actions/runs/39107466938/attempts/1'}
    (scripts / 'reuse_windows_candidate.py').write_text('def select(*args): return ' + repr(origin))
    # Real verify_manifest/checksum/JUnit implementation, with only external
    # metadata/publication and git identity replaced by local test doubles.
    with (scripts / 'release_assets.py').open('a') as stream:
        stream.write('''
check_version=lambda *args,**kwargs:'0.9.4'
def run(*args,**kwargs): return '' if args[1]=='status' else '396f1487c77ac7eda3671ff049c6444e5246c7e6'
def assert_remote_tag(*args): pass
def find_release(*args): return {'id':416330488,'prerelease':True,'draft':True}
def pages(*args): return []
def publish(path,tag,repo,*,root):
    value=verify_manifest(path,tag,root=root)
    with (root/'published.txt').open('a') as output: output.write(value['kind']+'\\n')
''')
    directory = tmp_path / 'payload'; directory.mkdir()
    code = recovery.PUBLISHER
    for kind, old_sha in [('source', 'd1a37c42a6b5674676d5b8c1179d6172311e3586f599b4ddf78713546d16072a'),
                          ('windows', '6ca0956cc27e1a659a02ea11ffe0cdb2348a3c57970918e9f733929537795872')]:
        folder = directory / kind; folder.mkdir()
        for name in recovery.names(kind):
            if name.endswith(('.zip', '.exe')):
                (folder / name).write_bytes(name.encode())
                (folder / (name + '.sha256')).write_text(recovery.sha(folder / name) + '  ' + name + '\n')
        report = folder / f'Felinema-0.9.4-{kind}-tests.xml'
        report.write_text('<testsuite>' + '<testcase/>' * 2160 + '<testcase><skipped/></testcase>' * 4 + '</testsuite>')
        code = code.replace(old_sha, recovery.sha(report))
        manifest_name = f'Felinema-0.9.4-{kind}-manifest.json'
        manifest = {'schema': 1, 'version': '0.9.4', 'tag': 'v0.9.4', 'kind': kind, 'commit': recovery.COMMIT,
                    'prerelease': True, 'tests': {'tests': 2164, 'skipped': 4, 'failures': 0}, 'assets': [
                        {'name': name, 'bytes': (folder / name).stat().st_size, 'sha256': recovery.sha(folder / name)}
                        for name in sorted(recovery.names(kind) - {manifest_name})]}
        if kind == 'windows': manifest['candidate_reuse'] = origin
        (folder / manifest_name).write_text(json.dumps(manifest))
    return root, directory, code


@pytest.mark.parametrize('mutation', [None, 'manifest_bytes', 'junit_hash', 'candidate', 'release', 'source_failure'])
def test_real_child_publisher_gates_both_kinds_before_source_and_preserves_diagnostics(tmp_path, monkeypatch, mutation):
    root, directory, code = publisher_fixture(tmp_path, monkeypatch)
    if mutation == 'manifest_bytes': (directory / 'windows/Felinema-0.9.4-Windows-x64-Setup.exe').write_bytes(b'changed')
    if mutation == 'junit_hash': code = code.replace(recovery.sha(directory / 'source/Felinema-0.9.4-source-tests.xml'), '0' * 64)
    if mutation == 'candidate':
        path = root / 'scripts/reuse_windows_candidate.py'
        path.write_text(path.read_text().replace("'artifact_id': 3", "'artifact_id': 4"))
    if mutation == 'release':
        path = root / 'scripts/release_assets.py'
        path.write_text(path.read_text().replace("'id':416330488", "'id':416330489"))
    if mutation == 'source_failure':
        with (root / 'scripts/release_assets.py').open('a') as stream:
            stream.write("\ndef publish(*args,**kwargs): raise CommandFailure(('gh','release','upload'), 'HTTP 403 Forbidden SECRET', 1)\n")
    hashes = {path: recovery.sha(path) for path in directory.rglob('*') if path.is_file()}
    output = tmp_path / 'publisher.json'
    returncode, _ = recovery.publisher_process(root, directory, output, timeout=10, code=code)
    result = recovery.saved_result(output)
    assert all(recovery.sha(path) == digest for path, digest in hashes.items())
    if mutation:
        assert returncode == 1 and result['status'] == 'failure'
        assert not (root / 'published.txt').exists()
        if mutation == 'source_failure':
            assert result['diagnostic']['operation'] == 'gh_release_upload'
            assert result['diagnostic']['categories'] == ['forbidden', 'http_403']
            assert 'SECRET' not in json.dumps(result)
    else:
        assert returncode == 0 and result['status'] == 'success'
        assert (root / 'published.txt').read_text().splitlines() == ['source', 'windows']
        assert result['published'] == ['source', 'windows'] and result['verification'] == 'success'


def test_timeout_kills_only_owned_publisher_group_including_upload_child(tmp_path):
    code = """import pathlib,subprocess,sys,time,os
root=pathlib.Path(sys.argv[1])
child=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)'])
(root/'pids').write_text(str(os.getpid())+' '+str(child.pid))
time.sleep(30)
"""
    with subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)']) as sentinel:
        try:
            with pytest.raises(subprocess.TimeoutExpired):
                recovery.publisher_process(tmp_path, tmp_path, tmp_path / 'out.json', timeout=1.5, code=code)
            parent_pid, upload_pid = map(int, (tmp_path / 'pids').read_text().split())
            assert not psutil.pid_exists(parent_pid)
            try: assert psutil.Process(upload_pid).status() == psutil.STATUS_ZOMBIE
            except psutil.NoSuchProcess: pass
            assert sentinel.poll() is None
        finally:
            sentinel.terminate(); sentinel.wait(timeout=5)


def test_final_receipt_survives_missing_or_interrupted_execution(tmp_path, monkeypatch):
    environment = {'GITHUB_REPOSITORY': recovery.REPO, 'GITHUB_REF_NAME': recovery.OBSERVER, 'GITHUB_EVENT_NAME': 'push',
                   'GITHUB_RUN_ID': '123', 'GITHUB_RUN_ATTEMPT': '1', 'GITHUB_SHA': 'a' * 40}
    for key, value in environment.items(): monkeypatch.setenv(key, value)
    monkeypatch.setattr(sys, 'argv', ['recover', '--receipt-only', '--source-root', str(tmp_path / 'missing'), '--evidence', str(tmp_path)])
    (tmp_path / 'outcome.json').write_text('{interrupted')
    saved = []
    monkeypatch.setattr(recovery, 'append_receipt', lambda root, path, result: saved.append((path, result)))
    assert recovery.main() == 1
    assert saved[0][0] == 'v0.9.4/recovery-publication-123-1.json'
    assert saved[0][1]['status'] == 'failure' and saved[0][1]['recovery']['original_run_id'] == recovery.RUN
