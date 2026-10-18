"""Reuse only complete Windows evidence from this exact candidate commit."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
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
from scripts import release_assets
from scripts.release_progress import validate_test_progress

WORKFLOW = '.github/workflows/desktop.yml'
REQUIRED_STEPS = ('Verify package version and release tag', 'Build frontend', 'Python checks',
                  'Package Windows executable and installer', 'Verify packaged API and worker startup',
                  'Native Windows GUI smoke', 'Free Story using only packaged engines and voice',
                  'Install the Windows setup and verify the installed application')
PROOFS = ('windows-tests.xml', 'windows-test-progress.json', 'desktop-smoke.json',
          'packaged-story-verification.json', 'installer-smoke.json', 'installed-story-verification.json')


def verified_story(proof):
    if not isinstance(proof, dict):
        return False
    regression = proof.get('runtime_regression', {})
    if not isinstance(regression, dict):
        return False
    preview = regression.get('russian_preview', {})
    console = regression.get('console_observation', {})
    health = proof.get('health', {})
    if (not isinstance(preview, dict) or not isinstance(console, dict) or not isinstance(health, dict)
            or not isinstance(health.get('worker'), dict)):
        return False
    return (proof.get('decoded') is True and proof.get('cost_usd') == 0
            and proof.get('external_dependencies') == [] and health.get('ok') is True
            and health['worker'].get('alive') is True
            and regression.get('schema') == 1 and regression.get('unicode_paths') is True
            and regression.get('clean_system_path') is True
            and regression.get('demo_language') == regression.get('demo_voice') == 'ru'
            and preview.get('language') == preview.get('voice') == 'ru'
            and preview.get('style_catalogues_checked') is True
            and type(preview.get('frames')) is int and preview['frames'] > 0
            and isinstance(preview.get('sha256'), str) and bool(re.fullmatch('[0-9a-f]{64}', preview['sha256']))
            and console.get('supported') is True and type(console.get('samples')) is int
            and console['samples'] > 0 and type(console.get('new_visible_consoles')) is int
            and console['new_visible_consoles'] == 0)


def api(endpoint):
    result = subprocess.run(['gh', 'api', endpoint], capture_output=True, timeout=60)
    if result.returncode or len(result.stdout) > 4 * 1024 * 1024:
        raise ValueError('Candidate metadata unavailable')
    return json.loads(result.stdout)


def valid_run(run, repo, branch, commit):
    return (type(run.get('id')) is int and run['id'] > 0
            and type(run.get('run_attempt')) is int and run['run_attempt'] > 0
            and run.get('head_sha') == commit and run.get('head_branch') == branch
            and run.get('path') == WORKFLOW and run.get('event') == 'push'
            and run.get('status') == 'completed' and run.get('conclusion') == 'success'
            and run.get('head_repository', {}).get('full_name') == repo)


def select(repo, version, commit):
    branch = 'codex/windows-release-' + version
    endpoint = f'repos/{repo}/actions/workflows/desktop.yml/runs'
    runs = api(endpoint + f'?branch={branch}&event=push&head_sha={commit}&status=completed&per_page=20')['workflow_runs']
    for listed in runs[:20]:
        if not valid_run(listed, repo, branch, commit):
            continue
        base = f'repos/{repo}/actions/runs/{listed["id"]}/attempts/{listed["run_attempt"]}'
        run = api(base)
        if not valid_run(run, repo, branch, commit) or (run['id'], run['run_attempt']) != (listed['id'], listed['run_attempt']):
            continue
        jobs = api(base + '/jobs?per_page=100')
        windows = [job for job in jobs['jobs'] if job.get('name') == 'windows']
        if jobs.get('total_count', 101) > 100 or len(windows) != 1:
            continue
        job = windows[0]
        # The attempt-specific endpoint is authoritative even when the optional
        # run_attempt field is absent from the returned job object.
        if (job.get('head_sha') != commit or job.get('run_id') != run['id']
                or job.get('run_attempt', run['run_attempt']) != run['run_attempt']
                or job.get('status') != 'completed' or job.get('conclusion') != 'success'):
            continue
        if any(len(matches := [step for step in job['steps'] if step.get('name') == name]) != 1
               or matches[0].get('status') != 'completed' or matches[0].get('conclusion') != 'success'
               for name in REQUIRED_STEPS):
            continue
        artifacts = api(f'repos/{repo}/actions/runs/{run["id"]}/artifacts?per_page=100')
        name = f'windows-evidence-{run["id"]}-{run["run_attempt"]}'
        matches = [item for item in artifacts['artifacts'] if item.get('name') == name]
        if artifacts.get('total_count', 101) > 100 or len(matches) != 1:
            continue
        artifact = matches[0]
        origin = artifact.get('workflow_run', {})
        expires = datetime.fromisoformat(artifact['expires_at'].replace('Z', '+00:00'))
        if (artifact.get('expired') is not False or expires <= datetime.now(timezone.utc)
                or origin.get('id') != run['id'] or origin.get('head_sha') != commit
                or origin.get('head_branch') != branch or not re.fullmatch(r'sha256:[0-9a-f]{64}', artifact.get('digest', ''))
                or type(artifact.get('id')) is not int or artifact['id'] <= 0
                or not 0 < artifact.get('size_in_bytes', 0) <= 4 * 1024**3):
            continue
        return {'schema': 1, 'repository': repo, 'version': version, 'commit': commit, 'branch': branch,
                'workflow': WORKFLOW, 'run_id': run['id'], 'run_attempt': run['run_attempt'],
                'job_id': job['id'], 'artifact_id': artifact['id'], 'artifact_name': name,
                'artifact_sha256': artifact['digest'][7:],
                'run_url': f'https://github.com/{repo}/actions/runs/{run["id"]}/attempts/{run["run_attempt"]}'}
    return None


def download(repo, artifact_id, target):
    with target.open('wb') as stream:
        result = subprocess.run(['gh', 'api', f'repos/{repo}/actions/artifacts/{artifact_id}/zip'],
                                stdout=stream, stderr=subprocess.PIPE, timeout=300)
    if result.returncode:
        raise ValueError('Candidate artifact download failed')


def inspect_archive(archive, origin, destination):
    if release_assets.sha(archive) != origin['artifact_sha256']:
        raise ValueError('Candidate artifact digest mismatch')
    version = origin['version']
    binaries = [f'Felinema-{version}-win32-AMD64.zip', f'Felinema-{version}-Windows-x64-Setup.exe']
    names = binaries + [name + '.sha256' for name in binaries] + list(PROOFS)
    destination.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(archive) as bundle:
        for name in names:
            entries = [entry for entry in bundle.infolist() if PurePosixPath(entry.filename).name == name]
            if len(entries) != 1:
                raise ValueError('Candidate evidence missing or duplicated: ' + name)
            entry = entries[0]
            limit = 3 * 1024**3 if name in binaries else 16 * 1024**2
            if (entry.is_dir() or not 0 < entry.file_size <= limit or entry.flag_bits & 1
                    or stat.S_ISLNK(entry.external_attr >> 16)):
                raise ValueError('Invalid candidate evidence member')
            # Copy only selected basenames; never extract archive paths.
            with bundle.open(entry) as source, (destination / name).open('wb') as output:
                shutil.copyfileobj(source, output)
    for name in binaries:
        if (destination / (name + '.sha256')).read_text().strip() != release_assets.sha(destination / name) + '  ' + name:
            raise ValueError('Candidate binary checksum mismatch')
    tests = release_assets.checked_junit(destination / 'windows-tests.xml')
    read = lambda name: json.loads((destination / name).read_text(encoding='utf-8-sig'))
    progress = validate_test_progress(read('windows-test-progress.json'))
    if ((progress['ref_name'], progress['commit'], progress['run_id'], progress['run_attempt'])
            != (origin['branch'], origin['commit'], str(origin['run_id']), str(origin['run_attempt']))
            or progress['state'] != 'finished' or progress['exit_code'] != 0 or progress['failures']
            or not 0 < progress['completed'] == progress['collected'] == tests['tests']):
        raise ValueError('Candidate test execution is incomplete or unrelated')
    gui, story, installer = (read(name) for name in PROOFS[2:5])
    if any(not isinstance(proof, dict) for proof in (gui, story, installer)):
        raise ValueError('Invalid candidate native proof')
    if not gui.get('root') or not isinstance(gui.get('text'), str) or not gui['text'].strip():
        raise ValueError('Candidate native GUI was not verified')
    if not verified_story(story) or not verified_story(read('installed-story-verification.json')):
        raise ValueError('Candidate packaged Story was not verified')
    if (installer.get('schema') != 1 or installer.get('version') != version
            or type(installer.get('setup_exit_code')) is not int or installer['setup_exit_code'] != 0
            or type(installer.get('headless_exit_code')) is not int or installer['headless_exit_code'] != 0
            or installer.get('installer_sha256') != release_assets.sha(destination / binaries[1])
            or installer.get('installed_story_sha256') != release_assets.sha(destination / 'installed-story-verification.json')):
        raise ValueError('Candidate installer proof differs from the binary')
    return binaries


def reuse(root, tag, output, evidence, *, repo):
    version = release_assets.check_version(root, tag)
    commit = release_assets.run('git', 'rev-parse', 'HEAD', cwd=root, text=True).strip()
    tagged = release_assets.run('git', 'rev-parse', tag + '^{commit}', cwd=root, text=True).strip()
    if tagged != commit:
        raise ValueError('Candidate reuse requires the exact tag checkout')
    origin = select(repo, version, commit)
    if origin is None:
        return False
    with tempfile.TemporaryDirectory(prefix='felinema-candidate-') as temporary:
        staging = Path(temporary)
        archive = staging / 'artifact.zip'
        download(repo, origin['artifact_id'], archive)
        extracted = staging / 'selected'
        binaries = inspect_archive(archive, origin, extracted)
        dist = root / 'dist'
        dist.mkdir(exist_ok=True)
        for name in binaries:
            if (dist / name).exists():
                raise ValueError('Candidate destination already exists')
            shutil.copyfile(extracted / name, dist / name)
        manifest_path = release_assets.prepare('windows', tag, extracted / 'windows-tests.xml', output, root)
        manifest = json.loads(manifest_path.read_text())
        manifest['candidate_reuse'] = origin
        manifest_path.write_text(json.dumps(manifest, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        release_assets.verify_manifest(manifest_path, tag, root=root)
        evidence.mkdir(parents=True, exist_ok=True)
        for name in PROOFS:
            shutil.copyfile(extracted / name, evidence / name)
        (evidence / 'candidate-reuse.json').write_text(json.dumps(origin, indent=2) + '\n', encoding='utf-8')
    return True


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tag', required=True)
    parser.add_argument('--output', required=True, type=Path)
    parser.add_argument('--evidence', required=True, type=Path)
    args = parser.parse_args()
    repo = os.environ['GITHUB_REPOSITORY']
    if not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo):
        raise ValueError('Invalid repository')
    try:
        available = reuse(ROOT, args.tag, args.output, args.evidence, repo=repo)
    except (ValueError, OSError, KeyError, TypeError, ET.ParseError, zipfile.BadZipFile,
            subprocess.SubprocessError, release_assets.CommandFailure):
        # Failure to prove reuse never means success; the normal Windows job runs.
        available = False
        print('Candidate reuse could not be verified; running the full Windows checks.')
    with open(os.environ['GITHUB_OUTPUT'], 'a', encoding='utf-8') as stream:
        stream.write('available=' + str(available).lower() + '\n')


if __name__ == '__main__':
    main()
