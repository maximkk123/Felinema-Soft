"""Update approved client descriptions while preserving the released v0.9.3 bytes."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.release_diagnostics import CommandFailure
from scripts.release_receipt import append_receipt

REPO = 'maximkk123/Felinema-Soft'
BRANCH = 'codex/release-status-0.9.3'
WORKFLOW = '.github/workflows/candidate-status.yml'
TAG = 'v0.9.3'
COMMIT = 'e91430de9bfe122479a71285acde046156c83767'
RELEASE_ID = 416259120
BODY_PATH = 'docs/releases/v0.9.3.md'
# The already verified published inventory; this task never uploads asset bytes.
ASSETS = {
    'Felinema-0.9.3-Windows-x64-Setup.exe': (652611263, 230369336, 'c6e7863b2631324550d94a29eaade27595bd81c69fae05dfedaef814a3e8dae2'),
    'Felinema-0.9.3-Windows-x64-Setup.exe.sha256': (652611635, 103, '1030fed595c0562cf7a4db02f57e6ceea4c4329dd5958b5d434bbb98f523b43e'),
    'Felinema-0.9.3-source-manifest.json': (652610651, 2304, '2cea3354ee759b46d35cdf2de2df19a9cdf3e3b20d8364ed37191d5852ce3d91'),
    'Felinema-0.9.3-source-tests.xml': (652610622, 315287, '8dec1c5717f2d517e10321ee9156f3155e34e6f38fa49a60364ddcdcc6089790'),
    'Felinema-0.9.3-source.zip': (652610528, 25185595, 'e52cae39803ae6783c34099c9b918ecef9995ef720d42da66a0ba7bec848d927'),
    'Felinema-0.9.3-source.zip.sha256': (652610591, 92, '68157dfc5a9dc85077dccb52a0c8877f47731839e207af456276b1971a09b851'),
    'Felinema-0.9.3-win32-AMD64.zip': (652610901, 335716074, '21d689123ac12ad08a2add9e100e65a7ba28c06dece94df3923dc88f462466dd'),
    'Felinema-0.9.3-win32-AMD64.zip.sha256': (652611602, 97, '0e7249590085e4f0b4a348bb91c453c8c4330e4f261104bf5c836df878babfb8'),
    'Felinema-0.9.3-windows-manifest.json': (652611716, 3289, '450b4f5b44d1594dd6bf4f87de65d44e78fde90b3e6cc64002753304a20a438c'),
    'Felinema-0.9.3-windows-tests.xml': (652611670, 315750, 'f3e9e0012bcd5869d2f6e017b78e07d8c3393384a94b854ce372dee033feb3c6'),
}


def sha(value: str | bytes) -> str:
    return hashlib.sha256(value.encode('utf-8') if isinstance(value, str) else value).hexdigest()


def git(root, *args):
    return subprocess.check_output(['git', *args], cwd=root, timeout=30)


def api(endpoint, payload=None):
    command = ['gh', 'api', endpoint]
    data = None
    if payload is not None:
        allowed = {f'repos/{REPO}/releases/{RELEASE_ID}': {'body'}, f'repos/{REPO}': {'description'}}
        if endpoint not in allowed or not isinstance(payload, dict) or set(payload) != allowed[endpoint]:
            raise ValueError('Unapproved metadata mutation')
        command += ['--method', 'PATCH', '--input', '-']
        data = json.dumps(payload, ensure_ascii=False).encode('utf-8')
    response = subprocess.run(command, input=data, capture_output=True, timeout=30)
    if response.returncode:
        raise CommandFailure(command, response.stderr, response.returncode)
    if len(response.stdout) > 4 * 1024**2:
        raise ValueError('Oversized API metadata')
    return json.loads(response.stdout)


def approved_content(plan, docs_root):
    if (not isinstance(plan, dict) or set(plan) != {'docs_commit', 'body_sha256', 'description'}
            or not re.fullmatch(r'[0-9a-f]{40}', plan.get('docs_commit', ''))
            or not re.fullmatch(r'[0-9a-f]{64}', plan.get('body_sha256', ''))
            or not isinstance(plan.get('description'), str) or not 1 <= len(plan['description']) <= 350
            or any(ord(char) < 32 for char in plan['description'])):
        raise ValueError('Invalid approved description plan')
    if (git(docs_root, 'rev-parse', 'HEAD').decode().strip() != plan['docs_commit']
            or git(docs_root, 'status', '--porcelain', '--untracked-files=no').strip()):
        raise ValueError('Approved documentation checkout differs')
    body = git(docs_root, 'show', 'HEAD:' + BODY_PATH)
    if not 0 < len(body) <= 65536 or b'\0' in body or sha(body) != plan['body_sha256']:
        raise ValueError('Approved release body differs')
    return body.decode('utf-8')


def checked_release():
    reference = api(f'repos/{REPO}/git/ref/tags/{TAG}')
    target = reference.get('object', {})
    if reference.get('ref') != f'refs/tags/{TAG}':
        raise ValueError('Release tag identity differs')
    if target.get('type') == 'tag' and re.fullmatch(r'[0-9a-f]{40}', target.get('sha', '')):
        annotation = api(f'repos/{REPO}/git/tags/{target["sha"]}')
        if annotation.get('sha') != target['sha'] or annotation.get('tag') != TAG:
            raise ValueError('Annotated release tag differs')
        target = annotation.get('object', {})
    if target.get('type') != 'commit' or target.get('sha') != COMMIT:
        raise ValueError('Immutable release commit differs')
    release = api(f'repos/{REPO}/releases/{RELEASE_ID}')
    if (release.get('id') != RELEASE_ID or release.get('tag_name') != TAG
            or release.get('draft') is not False or release.get('prerelease') is not True
            or release.get('html_url') != f'https://github.com/{REPO}/releases/tag/{TAG}'
            or not isinstance(release.get('body'), str)):
        raise ValueError('Published release identity differs')
    rows = api(f'repos/{REPO}/releases/{RELEASE_ID}/assets?per_page=100')
    if not isinstance(rows, list) or len(rows) != len(ASSETS):
        raise ValueError('Published asset inventory differs')
    saved = {}
    for row in rows:
        name = row.get('name')
        if name not in ASSETS or name in saved:
            raise ValueError('Published asset identity differs')
        observed = (row.get('id'), row.get('size'), (row.get('digest') or '').removeprefix('sha256:'))
        if (observed != ASSETS[name] or row.get('state') != 'uploaded'
                or row.get('digest') != 'sha256:' + ASSETS[name][2]
                or row.get('browser_download_url') != f'https://github.com/{REPO}/releases/download/{TAG}/{name}'):
            raise ValueError('Published asset bytes or URL differ')
        saved[name] = observed
    inventory_sha = sha(json.dumps(saved, sort_keys=True, separators=(',', ':')))
    return {'body': release['body'], 'body_sha256': sha(release['body']), 'assets_sha256': inventory_sha}


def repository_description(description):
    result = {'status': 'unverified', 'expected_sha256': sha(description)}
    try:
        before = api(f'repos/{REPO}')
        if before.get('full_name') != REPO:
            raise ValueError('Repository identity differs')
        if before.get('description') != description:
            try:
                api(f'repos/{REPO}', {'description': description})
            except CommandFailure as error:
                result['diagnostic'] = error.diagnostic
        after = api(f'repos/{REPO}')
        if after.get('full_name') != REPO:
            raise ValueError('Repository identity differs')
        observed = after.get('description')
        result['observed_sha256'] = sha(observed or '') if observed is None or isinstance(observed, str) else None
        result['status'] = 'verified' if observed == description else 'not_applied'
    except CommandFailure as error:
        result['diagnostic'] = error.diagnostic
    except (ValueError, TypeError, OSError, subprocess.SubprocessError):
        result['diagnostic'] = {'category': 'description_readback_unavailable'}
    return result


def maintain(plan, docs_root):
    body = approved_content(plan, docs_root)
    before = checked_release()
    if before['body'] != body:
        api(f'repos/{REPO}/releases/{RELEASE_ID}', {'body': body})
    after = checked_release()
    if after['body'] != body or after['assets_sha256'] != before['assets_sha256']:
        raise ValueError('Release description readback differs')
    return {'release_body': {'status': 'verified', 'before_sha256': before['body_sha256'],
                'body_sha256': after['body_sha256'], 'bytes': len(body.encode('utf-8'))},
            'assets_unchanged': True, 'asset_count': len(ASSETS), 'assets_sha256': after['assets_sha256'],
            'repository_description': repository_description(plan['description'])}


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--docs-root', required=True, type=Path)
    args = parser.parse_args(argv)
    tooling_commit = git(ROOT, 'rev-parse', 'HEAD').decode().strip()
    run, attempt = os.environ.get('GITHUB_RUN_ID', ''), os.environ.get('GITHUB_RUN_ATTEMPT', '')
    if (os.environ.get('GITHUB_REPOSITORY') != REPO or os.environ.get('GITHUB_REF_NAME') != BRANCH
            or os.environ.get('GITHUB_EVENT_NAME') != 'push' or os.environ.get('GITHUB_SHA') != tooling_commit
            or os.environ.get('GITHUB_WORKFLOW_REF') != f'{REPO}/{WORKFLOW}@refs/heads/{BRANCH}'
            or not re.fullmatch(r'[1-9][0-9]{0,29}', run) or not re.fullmatch(r'[1-9][0-9]{0,5}', attempt)):
        raise ValueError('Maintenance workflow identity differs')
    plan = json.loads((ROOT / 'scripts/release_description_plan.json').read_text(encoding='utf-8'))
    receipt = {'schema': 1, 'kind': 'release-description-maintenance', 'repository': REPO, 'tag': TAG,
        'commit': COMMIT, 'release_id': RELEASE_ID, 'docs_commit': plan.get('docs_commit'),
        'tooling_commit': tooling_commit, 'run_id': int(run), 'run_attempt': int(attempt),
        'run_url': f'https://github.com/{REPO}/actions/runs/{run}/attempts/{attempt}', 'status': 'failure'}
    try:
        receipt['result'] = maintain(plan, args.docs_root.resolve())
        receipt['status'] = 'success' if receipt['result']['repository_description']['status'] == 'verified' else 'partial'
    except CommandFailure as error:
        receipt['error'] = error.diagnostic
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        receipt['error'] = {'category': 'metadata_maintenance_failed'}
    append_receipt(ROOT, f'{TAG}/maintenance/{run}-{attempt}.json', receipt)
    print('Saved maintenance outcome: ' + receipt['status'])
    return 1 if receipt['status'] == 'failure' else 0


if __name__ == '__main__':
    raise SystemExit(main())
