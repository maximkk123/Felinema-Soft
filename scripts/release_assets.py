"""Bind checked release assets to one immutable tag and publish without replacing bytes."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.check_version import check_version
from scripts.release_diagnostics import CommandFailure


def run(*args, **kwargs):
    try:
        return subprocess.run(args, check=True, capture_output=True, **kwargs).stdout
    except subprocess.CalledProcessError as exc:
        # Captured provider text/argv can contain credentials. Emit only finite
        # categories, retaining useful HTTP/operation evidence for recovery.
        diagnostic = '\n'.join(value[-524288:].decode('utf-8', errors='replace') if isinstance(value, bytes)
                               else value[-524288:] for value in (exc.stderr, exc.stdout) if value)
        raise CommandFailure(args, diagnostic, exc.returncode) from None


def sha(path: Path) -> str:
    with path.open('rb') as stream: return hashlib.file_digest(stream, 'sha256').hexdigest()


def checked_junit(path: Path) -> dict:
    root = ET.parse(path).getroot()
    cases = list(root.iter('testcase'))
    if not cases or all(case.find('skipped') is not None for case in cases) or any(case.find('failure') is not None or case.find('error') is not None for case in cases):
        raise ValueError('Release test report is empty or contains failures')
    return {'tests': len(cases), 'skipped': sum(case.find('skipped') is not None for case in cases), 'failures': 0}


def prepare(kind: str, tag: str, report: Path, output: Path, root: Path = ROOT) -> Path:
    version = check_version(root, tag)
    commit = run('git', 'rev-parse', 'HEAD', cwd=root, text=True).strip()
    tagged = run('git', 'rev-parse', tag + '^{commit}', cwd=root, text=True).strip()
    if commit != tagged: raise ValueError('Checkout does not match the immutable release tag')
    if run('git', 'status', '--porcelain', '--untracked-files=no', cwd=root, text=True).strip():
        raise ValueError('Tracked files changed after checkout; refusing a mixed release')
    tests = checked_junit(report)
    names = ([f'Felinema-{version}-source.zip'] if kind == 'source' else
             [f'Felinema-{version}-win32-AMD64.zip', f'Felinema-{version}-Windows-x64-Setup.exe'])
    output.mkdir(parents=True, exist_ok=True)
    for name in names:
        path = root / 'dist' / name
        if not path.is_file() or path.stat().st_size == 0: raise ValueError('Missing release artifact: ' + name)
        shutil.copyfile(path, output / name)
        (output / (name + '.sha256')).write_text(sha(path) + '  ' + name + '\n', encoding='utf-8')
    report_name = f'Felinema-{version}-{kind}-tests.xml'
    shutil.copyfile(report, output / report_name)
    files = names + [name + '.sha256' for name in names] + [report_name]
    manifest = {'schema': 1, 'version': version, 'tag': tag, 'commit': commit, 'kind': kind,
                'prerelease': True, 'tests': tests,
                'assets': [{'name': name, 'bytes': (output / name).stat().st_size, 'sha256': sha(output / name)} for name in files]}
    target = output / f'Felinema-{version}-{kind}-manifest.json'
    target.write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return target


def verify_manifest(path: Path, tag: str, *, root: Path | None = None) -> dict:
    manifest = json.loads(path.read_text(encoding='utf-8'))
    version = check_version(root or ROOT, tag=tag)
    if manifest.get('schema') != 1 or manifest.get('version') != version or manifest.get('tag') != tag or not manifest.get('prerelease'):
        raise ValueError('Invalid release manifest identity')
    if not re.fullmatch(r'[0-9a-f]{40}', manifest.get('commit', '')): raise ValueError('Invalid release commit')
    kind = manifest.get('kind')
    if 'candidate_reuse' in manifest:
        validate_candidate_reuse(manifest['candidate_reuse'], manifest)
    names = ([f'Felinema-{version}-source.zip'] if kind == 'source' else
             [f'Felinema-{version}-win32-AMD64.zip', f'Felinema-{version}-Windows-x64-Setup.exe'] if kind == 'windows' else [])
    expected = set(names + [name + '.sha256' for name in names] + [f'Felinema-{version}-{kind}-tests.xml'])
    assets = manifest.get('assets', [])
    if not names or len(assets) != len(expected) or {item['name'] for item in assets} != expected:
        raise ValueError('Manifest does not contain the exact required artifacts')
    for item in assets:
        asset = path.parent / item['name']
        if asset.is_symlink() or not asset.is_file() or asset.stat().st_size != item['bytes'] or sha(asset) != item['sha256']:
            raise ValueError('Release asset changed: ' + item['name'])
    for name in names:
        if (path.parent / (name + '.sha256')).read_text(encoding='utf-8').strip() != sha(path.parent / name) + '  ' + name:
            raise ValueError('Invalid checksum receipt: ' + name)
    report = checked_junit(path.parent / f'Felinema-{version}-{kind}-tests.xml')
    if report != manifest['tests']: raise ValueError('Test summary differs from its report')
    return manifest


def validate_candidate_reuse(origin: dict, manifest: dict):
    """Preserve the original tested run rather than claiming new Windows tests."""
    fields = {'schema', 'repository', 'version', 'commit', 'branch', 'workflow', 'run_id',
              'run_attempt', 'job_id', 'artifact_id', 'artifact_name', 'artifact_sha256', 'run_url'}
    if not isinstance(origin, dict) or set(origin) != fields or origin['schema'] != 1 or manifest['kind'] != 'windows':
        raise ValueError('Invalid candidate reuse provenance')
    if (origin['commit'] != manifest['commit'] or origin['version'] != manifest['version']
            or origin['branch'] != 'codex/windows-release-' + manifest['version']
            or origin['workflow'] != '.github/workflows/desktop.yml'
            or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', origin['repository'])
            or not re.fullmatch(r'[0-9a-f]{64}', origin['artifact_sha256'])):
        raise ValueError('Candidate reuse identity differs from release')
    if any(type(origin[key]) is not int or not 0 < origin[key] < 10**30 for key in ('run_id', 'run_attempt', 'job_id', 'artifact_id')):
        raise ValueError('Invalid candidate run identity')
    if (origin['artifact_name'] != f'windows-evidence-{origin["run_id"]}-{origin["run_attempt"]}'
            or origin['run_url'] != f'https://github.com/{origin["repository"]}/actions/runs/{origin["run_id"]}/attempts/{origin["run_attempt"]}'):
        raise ValueError('Candidate artifact/run identity mismatch')
    return origin


def api(endpoint: str):
    return json.loads(run('gh', 'api', endpoint, text=True))


def pages(endpoint: str):
    page = 1
    while True:
        rows = api(f'{endpoint}?per_page=100&page={page}')
        if not isinstance(rows, list): raise ValueError('Unexpected GitHub list response')
        yield from rows
        if len(rows) < 100: return
        page += 1


def find_release(repo: str, tag: str):
    # /releases/tags/{tag} is documented for published releases. The
    # authenticated list includes drafts and makes interrupted uploads resumable.
    matches = [row for row in pages(f'repos/{repo}/releases') if row['tag_name'] == tag]
    if len(matches) > 1: raise ValueError('More than one release has the selected tag')
    return matches[0] if matches else None


def assert_remote_tag(repo: str, tag: str, commit: str):
    remote = api(f'repos/{repo}/git/ref/tags/{tag}')['object']
    while remote['type'] == 'tag': remote = api(f'repos/{repo}/git/tags/{remote["sha"]}')['object']
    if remote['type'] != 'commit' or remote['sha'] != commit:
        raise ValueError('Remote tag moved; refusing publication')


def assert_published_asset(repo: str, saved: dict, asset: Path):
    digest = saved.get('digest')
    if saved.get('state') != 'uploaded' or saved.get('size') != asset.stat().st_size:
        raise ValueError('Published asset is incomplete: ' + asset.name)
    if not digest:
        digest = 'sha256:' + hashlib.sha256(run('gh', 'api', f'repos/{repo}/releases/assets/{saved["id"]}',
            '--header', 'Accept: application/octet-stream')).hexdigest()
    if digest != 'sha256:' + sha(asset): raise ValueError('Published bytes are immutable: ' + asset.name)


def publish(path: Path, tag: str, repo: str, *, root: Path | None = None):
    root = root or ROOT
    manifest = verify_manifest(path, tag, root=root)
    if run('git', 'rev-parse', 'HEAD', cwd=root, text=True).strip() != manifest['commit']:
        raise ValueError('Publication checkout differs from the tested commit')
    if run('git', 'status', '--porcelain', '--untracked-files=no', cwd=root, text=True).strip():
        raise ValueError('Tracked files changed after checkout; refusing a mixed release')
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo): raise ValueError('Invalid repository')
    assert_remote_tag(repo, tag, manifest['commit'])
    release = find_release(repo, tag)
    if release is None:
        if manifest['kind'] != 'source': raise ValueError('Checked source release does not exist')
        run('gh', 'release', 'create', tag, '--repo', repo, '--verify-tag', '--target', manifest['commit'],
            '--draft', '--prerelease', '--title', 'Felinema ' + manifest['version'] + ' — preview',
            '--notes-file', str(root / 'docs/releases' / (tag + '.md')))
        release = find_release(repo, tag)
        if release is None: raise ValueError('Created draft is not readable; publication remains incomplete')
    if not release['prerelease']: raise ValueError('Refusing to modify a non-preview release')
    if manifest['kind'] == 'windows' and release['draft']: raise ValueError('Source release has not passed publication')
    endpoint = f'repos/{repo}/releases/{release["id"]}/assets'
    existing = {asset['name']: asset for asset in pages(endpoint)}
    assets = [*(path.parent / item['name'] for item in manifest['assets']), path]
    for asset in assets:
        if asset.name in existing:
            assert_published_asset(repo, existing[asset.name], asset)
        else:
            run('gh', 'release', 'upload', tag, str(asset), '--repo', repo)
    observed = {asset['name']: asset for asset in pages(endpoint)}
    for asset in assets:
        if asset.name not in observed: raise ValueError('Uploaded release asset was not found: ' + asset.name)
        assert_published_asset(repo, observed[asset.name], asset)
    assert_remote_tag(repo, tag, manifest['commit'])
    if manifest['kind'] == 'source' and release['draft']:
        run('gh', 'release', 'edit', tag, '--repo', repo, '--draft=false', '--prerelease')
    published = find_release(repo, tag)
    if published is None or published.get('draft') is not False or published.get('prerelease') is not True:
        raise ValueError('Release visibility was not confirmed after publication')
    if published.get('id') != release['id']:
        raise ValueError('Release identity changed during publication')
    final_assets = {asset['name']: asset for asset in pages(endpoint)}
    for asset in assets:
        if asset.name not in final_assets:
            raise ValueError('Uploaded release asset was not found: ' + asset.name)
        assert_published_asset(repo, final_assets[asset.name], asset)
    assert_remote_tag(repo, tag, manifest['commit'])
    print(f'Published verified {manifest["kind"]} assets for {tag} at {manifest["commit"]}')


if __name__ == '__main__':
    parser = argparse.ArgumentParser(description=__doc__)
    command = parser.add_subparsers(dest='command', required=True)
    make = command.add_parser('prepare')
    make.add_argument('--kind', choices=['source', 'windows'], required=True)
    make.add_argument('--tag', required=True)
    make.add_argument('--report', type=Path, required=True)
    make.add_argument('--output', type=Path, required=True)
    send = command.add_parser('publish')
    send.add_argument('--manifest', type=Path, required=True)
    send.add_argument('--tag', required=True)
    send.add_argument('--repo', default=os.environ.get('GITHUB_REPOSITORY', ''))
    send.add_argument('--source-root', type=Path)
    args = parser.parse_args()
    if args.command == 'prepare': print(prepare(args.kind, args.tag, args.report, args.output))
    else: publish(args.manifest, args.tag, args.repo, root=args.source_root)
