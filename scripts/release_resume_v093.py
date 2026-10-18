"""Resume only the already verified, immutable artifacts from recovery 39100386037."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import release_recovery_v093 as recovery
from scripts.release_diagnostics import CommandFailure, categories
from scripts.release_receipt import append_receipt

RUN = 39100386037
ATTEMPT = 1
TOOLS_COMMIT = '5a00fd9d1361dcb34fdab02b4e011bdd80cf6df9'
ARTIFACT_ID = 12126541848
ARTIFACT_SHA = 'd6feb40c4a26ffc7d9b323aeaf4d6c67e46168a7aa4b009bbc47435ebc343439'
JOB_ID = 117595279259
SOURCE_REPORT_SHA = '8dec1c5717f2d517e10321ee9156f3155e34e6f38fa49a60364ddcdcc6089790'
MANIFEST_SHA = {'source': '2cea3354ee759b46d35cdf2de2df19a9cdf3e3b20d8364ed37191d5852ce3d91',
                'windows': '450b4f5b44d1594dd6bf4f87de65d44e78fde90b3e6cc64002753304a20a438c'}
REQUIRED_STEPS = ('Record and validate both checkout identities',
    'Build the unchanged frontend',
    'Verify exact engine binaries and record their provenance',
    'Run all 2039 source tests with stable media engines', 'Verify the immutable source API and worker',
    'Preserve the source outcome and require a complete passing suite',
    'Prepare the checked source archive and recovery manifest', 'Reuse only the original verified Windows candidate')
RECEIPTS = ('start', 'engines', 'source-checks', 'prepare-source', 'reuse-windows')


def original_identity():
    return {'schema': 1, 'repository': recovery.REPO, 'tag': recovery.TAG, 'checked_commit': recovery.COMMIT,
        'tooling_branch': recovery.BRANCH, 'tooling_commit': TOOLS_COMMIT, 'workflow': recovery.WORKFLOW,
        'failed_tag_run': recovery.FAILED_RUN, 'original_windows_run': recovery.WINDOWS_RUN,
        'run_id': RUN, 'run_attempt': ATTEMPT,
        'run_url': f'https://github.com/{recovery.REPO}/actions/runs/{RUN}/attempts/{ATTEMPT}'}


def api(endpoint):
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        result = subprocess.run(['gh', 'api', endpoint], stdout=out, stderr=err, timeout=60)
        size = out.tell()
        if result.returncode:
            out.seek(0); err.seek(0)
            raise CommandFailure(('gh', 'api'), out.read(524288) + err.read(524288), result.returncode)
        if size > 4 * 1024**2:
            raise ValueError('Oversized Actions metadata')
        out.seek(0)
        return json.load(out)


def artifact_origin():
    base = f'repos/{recovery.REPO}/actions/runs/{RUN}/attempts/{ATTEMPT}'
    run = api(base)
    if (run.get('id') != RUN or run.get('run_attempt') != ATTEMPT or run.get('head_sha') != TOOLS_COMMIT
            or run.get('head_branch') != recovery.BRANCH or run.get('path') != recovery.WORKFLOW
            or run.get('event') != 'push' or run.get('status') != 'completed' or run.get('conclusion') != 'failure'
            or run.get('head_repository', {}).get('full_name') != recovery.REPO):
        raise ValueError('Original recovery run differs')
    jobs = api(base + '/jobs?per_page=100')
    rows = [job for job in jobs['jobs'] if job.get('name') == 'recover']
    if jobs.get('total_count', 101) > 100 or len(rows) != 1:
        raise ValueError('Original recovery job is not unique')
    job = rows[0]
    if (job.get('id') != JOB_ID or job.get('run_id') != RUN or job.get('run_attempt', ATTEMPT) != ATTEMPT
            or job.get('head_sha') != TOOLS_COMMIT or job.get('status') != 'completed'
            or job.get('conclusion') != 'failure'):
        raise ValueError('Original recovery job differs')
    for name in REQUIRED_STEPS:
        steps = [step for step in job['steps'] if step.get('name') == name]
        if len(steps) != 1 or steps[0].get('status') != 'completed' or steps[0].get('conclusion') != 'success':
            raise ValueError('Original verification step did not pass')
    artifacts = api(f'repos/{recovery.REPO}/actions/runs/{RUN}/artifacts?per_page=100')
    name = f'release-recovery-v093-{RUN}-{ATTEMPT}'
    rows = [row for row in artifacts['artifacts'] if row.get('name') == name]
    if artifacts.get('total_count', 101) > 100 or len(rows) != 1:
        raise ValueError('Original recovery artifact is not unique')
    artifact = rows[0]
    workflow = artifact.get('workflow_run', {})
    if (artifact.get('expired') is not False
            or datetime.fromisoformat(artifact['expires_at'].replace('Z', '+00:00')) <= datetime.now(timezone.utc)
            or workflow.get('id') != RUN or workflow.get('head_sha') != TOOLS_COMMIT
            or workflow.get('head_branch') != recovery.BRANCH
            or artifact.get('digest') != 'sha256:' + ARTIFACT_SHA
            or artifact.get('id') != ARTIFACT_ID
            or artifact.get('size_in_bytes') != 588956141):
        raise ValueError('Original recovery artifact identity differs')
    return {'run_id': RUN, 'run_attempt': ATTEMPT, 'job_id': job['id'],
            'artifact_id': artifact['id'], 'artifact_name': name, 'artifact_sha256': artifact['digest'][7:]}


def selected_files():
    files = [name + '.json' for name in RECEIPTS]
    for kind in ('source', 'windows'):
        binaries = ['Felinema-0.9.3-source.zip'] if kind == 'source' else [
            'Felinema-0.9.3-win32-AMD64.zip', 'Felinema-0.9.3-Windows-x64-Setup.exe']
        files += [f'release-{kind}/' + name for name in [*binaries,
            *(name + '.sha256' for name in binaries),
            f'Felinema-0.9.3-{kind}-tests.xml', f'Felinema-0.9.3-{kind}-manifest.json']]
    return files


def extract(archive, origin, destination):
    if recovery.sha(archive) != origin['artifact_sha256']:
        raise ValueError('Recovery artifact digest differs')
    with zipfile.ZipFile(archive) as bundle:
        for name in selected_files():
            rows = [entry for entry in bundle.infolist()
                    if entry.filename == name or entry.filename.endswith('/' + name)]
            if len(rows) != 1:
                raise ValueError('Recovery artifact entry missing or ambiguous')
            entry = rows[0]
            limit = 3 * 1024**3 if name.endswith(('.zip', '.exe')) else 16 * 1024**2
            if (entry.is_dir() or entry.flag_bits & 1 or stat.S_ISLNK(entry.external_attr >> 16)
                    or not 0 < entry.file_size <= limit):
                raise ValueError('Unsafe recovery artifact entry')
            target = destination / name
            target.parent.mkdir(parents=True, exist_ok=True)
            with bundle.open(entry) as source, target.open('xb') as output:
                shutil.copyfileobj(source, output)


def inspect_proofs(directory):
    results = {}
    for stage in RECEIPTS:
        receipt = json.loads((directory / (stage + '.json')).read_text(encoding='utf-8'))
        if (receipt.get('recovery') != original_identity() or receipt.get('status') != 'success'
                or receipt.get('kind') != 'immutable-release-recovery' or receipt.get('stage') != stage):
            raise ValueError('Original verified stage receipt differs')
        results[stage] = receipt['result']
    expected_tests = {'tests': 2039, 'skipped': 2, 'failures': 0, 'sha256': SOURCE_REPORT_SHA}
    if (results['source-checks'] != {'headless_smoke': 'success', 'tests': expected_tests}
            or results['engines'].get('archive_sha256') != recovery.ENGINE_SHA
            or results['engines'].get('archive_url') != recovery.ENGINE_URL
            or any(results['engines']['binaries'][name]['sha256'] != digest for name, digest in recovery.BINARIES.items())):
        raise ValueError('Original source/engine proof differs')
    report = directory / 'release-source/Felinema-0.9.3-source-tests.xml'
    if recovery.source_tests(report) != expected_tests:
        raise ValueError('Original full source JUnit differs')
    manifests = {}
    for kind, stage in (('source', 'prepare-source'), ('windows', 'reuse-windows')):
        path = directory / f'release-{kind}/Felinema-0.9.3-{kind}-manifest.json'
        if recovery.sha(path) != MANIFEST_SHA[kind] or results[stage]['manifest_sha256'] != MANIFEST_SHA[kind]:
            raise ValueError('Original prepared manifest differs')
        value = json.loads(path.read_text(encoding='utf-8'))
        if value.get('recovery') != {**original_identity(), 'source_platform': 'linux',
                'source_engine': results['engines'], 'source_tests': expected_tests}:
            raise ValueError('Original manifest recovery provenance differs')
        if kind == 'windows' and recovery.pinned_windows(value) != results[stage]['candidate_reuse']:
            raise ValueError('Original Windows reuse receipt differs')
        manifests[kind] = value
    return manifests


# This child imports the publisher from the immutable source checkout, never the
# tooling branch, and records finite failures instead of losing its diagnostic.
PUBLISHER = '''import json,sys
from pathlib import Path
root, manifest, mode, output = map(Path, sys.argv[1:])
sys.path.insert(0,str(root))
from scripts import release_assets as assets
from scripts.release_diagnostics import CommandFailure,categories
result={'status':'failure'}
try:
    if not Path(assets.__file__).resolve().is_relative_to(root.resolve()):
        raise ValueError('Publication checkout differs from the tested commit')
    value=assets.verify_manifest(manifest,'v0.9.3',root=root)
    if str(mode)=='publish': assets.publish(manifest,'v0.9.3','maximkk123/Felinema-Soft',root=root)
    result={'status':'success'}
except CommandFailure as exc: result['diagnostic']=exc.diagnostic
except (ValueError,KeyError,TypeError,OSError) as exc:
    result['diagnostic']={'operation':'publisher_validation','categories':categories(str(exc)) or ['publisher_precondition_invalid']}
output.write_text(json.dumps(result),encoding='utf-8')
raise SystemExit(0 if result['status']=='success' else 1)
'''


def publisher(root, manifest, mode, output):
    with tempfile.TemporaryFile() as out, tempfile.TemporaryFile() as err:
        result = subprocess.run([sys.executable, '-c', PUBLISHER, str(root), str(manifest), mode, str(output)],
                                cwd=root, stdout=out, stderr=err, timeout=600)
        if output.is_file() and output.stat().st_size <= 16384:
            value = json.loads(output.read_text(encoding='utf-8'))
            if result.returncode == 0 and value.get('status') == 'success':
                return
            if value.get('diagnostic'):
                failure = CommandFailure(('gh', 'api'), '', result.returncode)
                failure.diagnostic = value['diagnostic']
                raise failure
        out.seek(0); err.seek(0)
        raise CommandFailure(('publisher',), out.read(524288) + err.read(524288), result.returncode)


def execute(stage, source, directory):
    if stage == 'final':
        return {'stages': {name: os.environ.get('RESUME_' + name.upper()) or 'not_reached'
                          for name in ('source_checkout', 'inspect', 'publish_source', 'publish_windows')}}
    recovery.checked_source(source)
    payload = directory / 'original'
    if stage == 'inspect':
        origin = artifact_origin()
        archive = directory.parent / 'recovery-origin.zip'
        with archive.open('xb') as output, tempfile.TemporaryFile() as errors:
            result = subprocess.run(['gh', 'api', f'repos/{recovery.REPO}/actions/artifacts/{origin["artifact_id"]}/zip'],
                                    stdout=output, stderr=errors, timeout=300)
            if result.returncode:
                errors.seek(0)
                raise CommandFailure(('gh', 'api'), errors.read(524288), result.returncode)
        extract(archive, origin, payload)
        manifests = inspect_proofs(payload)
        for kind in manifests:
            publisher(source, payload / f'release-{kind}/Felinema-0.9.3-{kind}-manifest.json', 'verify', directory / f'verify-{kind}.json')
        return {'artifact': origin, 'origin': original_identity(), 'manifest_sha256': MANIFEST_SHA,
                'tests': {kind: value['tests'] for kind, value in manifests.items()}}
    inspected = json.loads((directory / 'inspect.json').read_text(encoding='utf-8'))
    if inspected.get('status') != 'success' or inspected.get('resume') != recovery.identity():
        raise ValueError('Current resume inspection did not pass')
    kind = stage.removeprefix('publish-')
    if kind == 'windows':
        prior = json.loads((directory / 'publish-source.json').read_text(encoding='utf-8'))
        if prior.get('status') != 'success' or prior.get('resume') != recovery.identity():
            raise ValueError('Source publication did not succeed')
    manifests = inspect_proofs(payload)
    path = payload / f'release-{kind}/Felinema-0.9.3-{kind}-manifest.json'
    publisher(source, path, 'publish', directory / f'publisher-{kind}.json')
    value = manifests[kind]
    return {'publication': 'success', 'release_url': f'https://github.com/{recovery.REPO}/releases/tag/{recovery.TAG}',
            'manifest_sha256': recovery.sha(path), 'assets': value['assets'], 'tests': value['tests'],
            'candidate_reuse': value.get('candidate_reuse'), 'original_recovery': value['recovery']}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=('inspect', 'publish-source', 'publish-windows', 'final'), required=True)
    parser.add_argument('--source-root', type=Path, required=True)
    parser.add_argument('--evidence', type=Path, required=True)
    args = parser.parse_args(argv)
    directory = args.evidence.resolve(); directory.mkdir(parents=True, exist_ok=True)
    receipt = {'schema': 1, 'kind': 'immutable-release-resume', 'resume': recovery.identity(),
               'origin': original_identity(), 'stage': args.stage, 'status': 'failure'}
    try:
        receipt['result'] = execute(args.stage, args.source_root.resolve(), directory)
        receipt['status'] = 'success'
        if args.stage == 'final' and any(receipt['result']['stages'][name] != 'success' for name in ('publish_source', 'publish_windows')):
            receipt['status'] = 'failure'
    except CommandFailure as exc:
        receipt['diagnostic'] = exc.diagnostic
    except (ValueError, OSError, KeyError, TypeError, ET.ParseError, subprocess.SubprocessError, zipfile.BadZipFile):
        receipt['diagnostic'] = {'operation': 'resume_validation', 'categories': ['resume_precondition_invalid']}
    path = directory / (args.stage + '.json')
    path.write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    current = receipt['resume']
    append_receipt(ROOT, f'{recovery.TAG}/resume/{current["run_id"]}-{current["run_attempt"]}/{args.stage}.json', receipt)
    print('Resume stage ' + args.stage + ': ' + receipt['status'])
    return 0 if receipt['status'] == 'success' else 1


if __name__ == '__main__':
    raise SystemExit(main())
