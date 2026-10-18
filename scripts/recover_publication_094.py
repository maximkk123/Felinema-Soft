"""Publish only the two immutable, already checked v0.9.4 tag-run artifacts."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import shutil
import signal
import stat
import subprocess
import sys
import tempfile
import threading
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.release_diagnostics import CommandFailure, categories
from scripts.release_receipt import append_receipt
from scripts.publication_diagnostic_094 import REPO, COMMIT, OBSERVER, RUN, ATTEMPT, TAG

ARTIFACTS = {
    'source': {'id': 12130723223, 'bytes': 24722358, 'sha256': '685bb9746b905a101efe95658477f666aa67e1243b79d126bfdc7faf0386ce22'},
    'windows': {'id': 12130281802, 'bytes': 564219034, 'sha256': 'c329dba7cd64b48d9554878de5a4433eeb33b4819da69a1e0c1a993cbb856e03'},
}
REQUIRED = {
    'source': ('Install local media engines', 'Verify immutable version identity', 'Build frontend',
               'Python and real local media checks', 'Verify source API and worker startup',
               'Build source archive and bind checks to tag'),
    'reuse-windows': ('Verify an existing Windows candidate for this exact tag commit',),
}


def sha(path):
    with Path(path).open('rb') as stream: return hashlib.file_digest(stream, 'sha256').hexdigest()


def api(endpoint):
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        result = subprocess.run(['gh', 'api', '--method', 'GET', endpoint], stdout=out, stderr=err, timeout=30)
        size = out.tell(); out.seek(0); err.seek(0)
        if result.returncode: raise CommandFailure(('gh', 'api'), err.read(65536) + out.read(65536), result.returncode)
        if size > 4 * 1024**2: raise ValueError('metadata_limit')
        return json.load(out)


def original_checks():
    base = f'repos/{REPO}/actions/runs/{RUN}'
    run = api(base + '/attempts/1')
    if (run.get('id'), run.get('run_attempt'), run.get('head_sha'), run.get('head_branch'), run.get('event'),
        run.get('path'), run.get('status'), run.get('conclusion'), run.get('head_repository', {}).get('full_name')) != (
            RUN, ATTEMPT, COMMIT, TAG, 'push', '.github/workflows/desktop.yml', 'completed', 'failure', REPO):
        raise ValueError('original_run_identity')
    jobs = api(base + '/attempts/1/jobs?per_page=100')
    if jobs.get('total_count', 101) > 100 or len(jobs['jobs']) != jobs['total_count']: raise ValueError('original_jobs_limit')
    passed = {}
    for name, required in REQUIRED.items():
        rows = [job for job in jobs['jobs'] if job.get('name') == name]
        if len(rows) != 1: raise ValueError('original_job_missing')
        job = rows[0]
        if (job.get('run_id'), job.get('run_attempt', ATTEMPT), job.get('head_sha'), job.get('status'), job.get('conclusion')) != (
                RUN, ATTEMPT, COMMIT, 'completed', 'success'):
            raise ValueError('original_job_not_passed')
        for stage in required:
            rows = [step for step in job['steps'] if step.get('name') == stage]
            if len(rows) != 1 or (rows[0].get('status'), rows[0].get('conclusion')) != ('completed', 'success'):
                raise ValueError('original_step_not_passed')
        uploads = [step for step in job['steps'] if step.get('name') == 'Run actions/upload-artifact@v4']
        if len(uploads) != 2 or any((step.get('status'), step.get('conclusion')) != ('completed', 'success') for step in uploads):
            raise ValueError('original_artifact_upload_not_passed')
        passed[name] = job['id']
    artifacts = api(base + '/artifacts?per_page=100')
    if artifacts.get('total_count', 101) > 100 or len(artifacts['artifacts']) != artifacts['total_count']: raise ValueError('artifact_metadata_limit')
    for kind, expected in ARTIFACTS.items():
        rows = [item for item in artifacts['artifacts'] if item.get('name') == f'release-{kind}-{RUN}']
        if len(rows) != 1: raise ValueError('artifact_missing_or_duplicate')
        item = rows[0]; origin = item.get('workflow_run', {})
        if (item.get('id'), item.get('size_in_bytes'), item.get('digest'), item.get('expired'),
            origin.get('id'), origin.get('head_sha'), origin.get('head_branch')) != (
                expected['id'], expected['bytes'], 'sha256:' + expected['sha256'], False, RUN, COMMIT, TAG):
            raise ValueError('artifact_identity')
        if datetime.fromisoformat(item['expires_at'].replace('Z', '+00:00')) <= datetime.now(timezone.utc):
            raise ValueError('artifact_expired')
    return {'run_id': RUN, 'run_attempt': ATTEMPT, 'commit': COMMIT, 'tag': TAG,
            'workflow': '.github/workflows/desktop.yml', 'passed_jobs': passed, 'artifacts': ARTIFACTS}


def download(kind, target):
    expected = ARTIFACTS[kind]
    with tempfile.TemporaryFile() as err, Path(target).open('xb') as output:
        with subprocess.Popen(['gh', 'api', '--method', 'GET', f'repos/{REPO}/actions/artifacts/{expected["id"]}/zip'],
                              stdout=subprocess.PIPE, stderr=err) as child:
            timer = threading.Timer(180, child.kill); timer.start()
            try:
                size = 0
                while chunk := child.stdout.read(min(65536, expected['bytes'] + 1 - size)):
                    size += len(chunk)
                    if size > expected['bytes']: raise ValueError('archive_size')
                    output.write(chunk)
                result = child.wait(timeout=10)
                if result:
                    err.seek(0)
                    raise CommandFailure(('gh', 'api'), err.read(65536), result)
                if size != expected['bytes']: raise ValueError('archive_size')
            finally:
                timer.cancel()
                if child.poll() is None: child.kill(); child.wait(timeout=10)
    if sha(target) != expected['sha256']: raise ValueError('archive_digest')


def names(kind):
    binaries = ['Felinema-0.9.4-source.zip'] if kind == 'source' else ['Felinema-0.9.4-win32-AMD64.zip', 'Felinema-0.9.4-Windows-x64-Setup.exe']
    return {*binaries, *(name + '.sha256' for name in binaries),
            f'Felinema-0.9.4-{kind}-tests.xml', f'Felinema-0.9.4-{kind}-manifest.json'}


def extract(kind, archive, destination):
    if sha(archive) != ARTIFACTS[kind]['sha256']: raise ValueError('archive_digest')
    destination.mkdir()
    with zipfile.ZipFile(archive) as bundle:
        entries = bundle.infolist()
        if len(entries) != len(names(kind)): raise ValueError('archive_members')
        selected = {}
        for entry in entries:
            path = PurePosixPath(entry.filename)
            name = path.name
            if (path.is_absolute() or '..' in path.parts or '\\' in entry.filename or ':' in entry.filename
                    or name not in names(kind) or name in selected or entry.is_dir() or entry.flag_bits & 1
                    or stat.S_ISLNK(entry.external_attr >> 16) or not 0 < entry.file_size <= (3 * 1024**3 if name.endswith(('.zip', '.exe')) else 16 * 1024**2)):
                raise ValueError('archive_unsafe_member')
            selected[name] = entry
        if set(selected) != names(kind) or sum(item.file_size for item in selected.values()) > 4 * 1024**3:
            raise ValueError('archive_members')
        for name, entry in selected.items():
            with bundle.open(entry) as source, (destination / name).open('xb') as output:
                shutil.copyfileobj(source, output)


# Isolate imports: unchanged publisher/helpers come only from the checked commit.
PUBLISHER = '''import json,sys,xml.etree.ElementTree as ET
from pathlib import Path
root,directory,output=map(Path,sys.argv[1:])
sys.path.insert(0,str(root))
from scripts import release_assets as assets,reuse_windows_candidate as reuse
from scripts.release_diagnostics import CommandFailure,categories
tag,commit,repo='v0.9.4','396f1487c77ac7eda3671ff049c6444e5246c7e6','maximkk123/Felinema-Soft'
reports={'source':'d1a37c42a6b5674676d5b8c1179d6172311e3586f599b4ddf78713546d16072a','windows':'6ca0956cc27e1a659a02ea11ffe0cdb2348a3c57970918e9f733929537795872'}
result={'status':'failure','stage':'verify','manifests':{},'published':[]}
def save():
    temporary=output.with_suffix('.tmp')
    temporary.write_text(json.dumps(result,sort_keys=True),encoding='utf-8');temporary.replace(output)
try:
    if any(not Path(module.__file__).resolve().is_relative_to(root.resolve()) for module in (assets,reuse)):
        raise ValueError('publisher_module_identity')
    if assets.run('git','rev-parse','HEAD',cwd=root,text=True).strip()!=commit or assets.run('git','rev-parse',tag+'^{commit}',cwd=root,text=True).strip()!=commit:
        raise ValueError('publisher_checkout_identity')
    if assets.run('git','status','--porcelain','--untracked-files=no',cwd=root,text=True).strip():raise ValueError('publisher_checkout_dirty')
    origin=reuse.select(repo,'0.9.4',commit)
    if not origin or (origin['run_id'],origin['run_attempt'])!=(39107466938,1):raise ValueError('publisher_candidate_origin')
    paths={kind:directory/kind/f'Felinema-0.9.4-{kind}-manifest.json' for kind in reports}
    allowed={}
    for kind,path in paths.items():
        manifest=assets.verify_manifest(path,tag,root=root)
        if manifest['kind']!=kind or manifest['commit']!=commit or manifest['tests']!={'tests':2164,'skipped':4,'failures':0}:raise ValueError('publisher_test_manifest')
        report=path.parent/f'Felinema-0.9.4-{kind}-tests.xml'
        if assets.sha(report)!=reports[kind]:raise ValueError('publisher_junit_identity')
        if kind=='windows' and manifest.get('candidate_reuse')!=origin:raise ValueError('publisher_candidate_origin')
        result['manifests'][kind]={'sha256':assets.sha(path),'assets':manifest['assets'],'tests':manifest['tests'],'candidate_reuse':manifest.get('candidate_reuse')}
        allowed.update({item['name']:path.parent/item['name'] for item in manifest['assets']});allowed[path.name]=path
    assets.assert_remote_tag(repo,tag,commit)
    release=assets.find_release(repo,tag)
    if not release or release['id']!=416330488 or release['prerelease'] is not True:raise ValueError('publisher_release_identity')
    existing=list(assets.pages(f'repos/{repo}/releases/416330488/assets'))
    if len({item['name'] for item in existing})!=len(existing) or any(item['name'] not in allowed for item in existing):raise ValueError('publisher_unknown_assets')
    for item in existing:assets.assert_published_asset(repo,item,allowed[item['name']])
    result['verification']='success';save()
    for kind,path in paths.items():
        result['stage']='publish-'+kind;save()
        if any(assets.sha(paths[name])!=saved['sha256'] for name,saved in result['manifests'].items()):raise ValueError('publisher_manifest_changed')
        assets.publish(path,tag,repo,root=root)
        result['published'].append(kind);save()
    result.update(status='success',stage='complete',release_url=f'https://github.com/{repo}/releases/tag/{tag}');save()
except CommandFailure as exc:result['diagnostic']=exc.diagnostic;save()
except (ValueError,KeyError,TypeError,OSError,ET.ParseError) as exc:
    known={'publisher_module_identity','publisher_checkout_identity','publisher_checkout_dirty','publisher_candidate_origin','publisher_test_manifest','publisher_junit_identity','publisher_release_identity','publisher_unknown_assets','publisher_manifest_changed'}
    result['diagnostic']={'operation':'publisher_validation','exception_class':type(exc).__name__,'categories':categories(str(exc)) or ([str(exc)] if str(exc) in known else ['publisher_precondition_invalid'])};save()
raise SystemExit(0 if result['status']=='success' else 1)
'''


def identity():
    run, attempt, commit = (os.environ.get(key, '') for key in ('GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT', 'GITHUB_SHA'))
    if (os.environ.get('GITHUB_REPOSITORY') != REPO or os.environ.get('GITHUB_REF_NAME') != OBSERVER
            or os.environ.get('GITHUB_EVENT_NAME') != 'push' or not re.fullmatch(r'[1-9][0-9]{0,19}', run)
            or not re.fullmatch(r'[1-9][0-9]{0,5}', attempt) or not re.fullmatch(r'[0-9a-f]{40}', commit)):
        raise ValueError('Invalid recovery identity')
    return {'run_id': run, 'run_attempt': attempt, 'tooling_commit': commit, 'tooling_branch': OBSERVER,
            'checked_commit': COMMIT, 'tag': TAG, 'original_run_id': RUN, 'original_run_attempt': ATTEMPT}


def publisher_process(source, directory, output, *, timeout=600, code=PUBLISHER):
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        with subprocess.Popen([sys.executable, '-c', code, str(source), str(directory), str(output)],
                              cwd=source, stdout=out, stderr=err, start_new_session=True) as child:
            try: returncode = child.wait(timeout=timeout)
            except subprocess.TimeoutExpired:
                # Own process group: a gh upload must not survive its publisher.
                try: os.killpg(child.pid, signal.SIGKILL)
                except ProcessLookupError: pass
                child.wait(timeout=10)
                raise
        out.seek(0); err.seek(0)
        return returncode, out.read(65536) + err.read(65536)


def saved_result(path):
    try:
        if path.is_file() and path.stat().st_size <= 65536:
            result = json.loads(path.read_text(encoding='utf-8'))
            if isinstance(result, dict): return result
    except (ValueError, OSError): pass
    return None


def execute(source, directory):
    result = {'status': 'failure', 'stage': 'original-checks'}
    try:
        result['origin'] = original_checks()
        for kind in ARTIFACTS:
            result['stage'] = 'download-' + kind
            archive = directory / (kind + '.zip')
            download(kind, archive)
            extract(kind, archive, directory / kind)
        result['stage'] = 'publisher'
        output = directory / 'publisher.json'
        returncode, diagnostic = publisher_process(source, directory, output)
        result['publisher'] = saved_result(output) or {}
        if returncode == 0 and result['publisher'].get('status') == 'success':
            result.update(status='success', stage='complete')
        elif not result['publisher'].get('diagnostic'):
            raise CommandFailure(('publisher',), diagnostic, returncode)
    except CommandFailure as exc: result['diagnostic'] = exc.diagnostic
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, zipfile.BadZipFile) as exc:
        known = {'metadata_limit','original_run_identity','original_jobs_limit','original_job_missing','original_job_not_passed',
                 'original_step_not_passed','original_artifact_upload_not_passed','artifact_metadata_limit','artifact_missing_or_duplicate',
                 'artifact_identity','artifact_expired','archive_size','archive_digest','archive_members','archive_unsafe_member'}
        result['diagnostic'] = {'operation': 'recovery_validation', 'categories': [str(exc)] if str(exc) in known else
                                ['recovery_timeout' if isinstance(exc, subprocess.TimeoutExpired) else 'recovery_precondition_invalid']}
        output = directory / 'publisher.json'
        if saved_result(output): result['publisher'] = saved_result(output)
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, required=True)
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('--receipt-only', action='store_true')
    args = parser.parse_args(); current = identity()
    directory = args.evidence.resolve(); directory.mkdir(parents=True, exist_ok=True)
    path = directory / 'outcome.json'
    if args.receipt_only:
        result = saved_result(path) or {'status':'failure','stage':'workflow',
            'diagnostic':{'categories':['recovery_step_not_completed']}}
        publisher = directory / 'publisher.json'
        if saved_result(publisher): result['publisher'] = saved_result(publisher)
        receipt = {'schema': 1, 'kind': 'immutable-publication-recovery', 'recovery': current, **result}
        append_receipt(ROOT, f'v0.9.4/recovery-publication-{current["run_id"]}-{current["run_attempt"]}.json', receipt)
        print('Recovery receipt:', receipt['status'])
        return 0 if receipt['status'] == 'success' else 1
    result = execute(args.source_root.resolve(), directory)
    temporary = path.with_suffix('.tmp')
    temporary.write_text(json.dumps(result, indent=2, sort_keys=True) + '\n', encoding='utf-8'); temporary.replace(path)
    return 0 if result['status'] == 'success' else 1


if __name__ == '__main__': raise SystemExit(main())
