"""Recover v0.9.3 publication without changing its checked source or Windows bytes."""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import shutil
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.release_receipt import append_receipt, summary

REPO = 'maximkk123/Felinema-Soft'
TAG = 'v0.9.3'
COMMIT = 'e91430de9bfe122479a71285acde046156c83767'
BRANCH = 'codex/release-recovery-v093'
WORKFLOW = '.github/workflows/release-recovery-v093.yml'
FAILED_RUN = 39098213030
WINDOWS_RUN = 39095449327
WINDOWS_JOB = 117580823234
WINDOWS_REPORT_SHA = 'f3e9e0012bcd5869d2f6e017b78e07d8c3393384a94b854ce372dee033feb3c6'
TEST_COUNT = 2039
PIXEL_CASES = {
    ('tests.test_native_cutout_layers_v7', 'test_off_frame_interval_curves_share_composition_grid'),
    ('tests.test_native_mask_transitions_v7', 'test_actual_mask_endpoints_motion_tail_progress_music_and_cache'),
    ('tests.test_native_mask_transitions_v7', 'test_actual_alpha_4k_and_mixed_cut_chain'),
}
ENGINE_ASSET = 'ffmpeg-n8.1.3-18-g46d899d7a0-linux64-gpl-8.1.tar.xz'
ENGINE_URL = 'https://github.com/BtbN/FFmpeg-Builds/releases/download/autobuild-2026-10-17-20-51/' + ENGINE_ASSET
ENGINE_SHA = '44a434bd1b3f98ab92f8e6545b17fc64c2e8af508688c912eb4e8447c115680c'
BINARIES = {'ffmpeg': '19db849412a987cbe085084a35f29294cd3bb2f6bf216a9c36d6223a52eb134b',
            'ffprobe': '45440199eda686b15baf2a844b5366ce5521b47997b31017246378710e91cbeb'}
STAGES = ('start', 'engines', 'source-checks', 'prepare-source', 'reuse-windows',
          'publish-source', 'publish-windows', 'final')
STEPS = ('tools_checkout', 'python', 'source_checkout', 'start', 'node', 'uv', 'system',
         'dependencies', 'frontend', 'download', 'engines', 'pytest', 'smoke', 'source_checks',
         'prepare_source', 'reuse_windows', 'publish_source', 'publish_windows')
OUTCOMES = {'success', 'failure', 'cancelled', 'skipped', 'not_reached'}


def sha(path):
    with Path(path).open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def git(root, *args):
    return subprocess.check_output(['git', *args], cwd=root, text=True, timeout=30).strip()


def identity():
    commit = git(ROOT, 'rev-parse', 'HEAD')
    if (os.environ.get('GITHUB_REPOSITORY') != REPO or os.environ.get('GITHUB_REF_NAME') != BRANCH
            or os.environ.get('GITHUB_SHA') != commit or os.environ.get('GITHUB_EVENT_NAME') != 'push'
            or os.environ.get('GITHUB_WORKFLOW_REF') != f'{REPO}/{WORKFLOW}@refs/heads/{BRANCH}'):
        raise ValueError('Recovery tooling identity differs')
    run, attempt = os.environ['GITHUB_RUN_ID'], os.environ['GITHUB_RUN_ATTEMPT']
    if not re.fullmatch(r'[1-9][0-9]{0,29}', run) or not re.fullmatch(r'[1-9][0-9]{0,5}', attempt):
        raise ValueError('Invalid recovery run identity')
    return {'schema': 1, 'repository': REPO, 'tag': TAG, 'checked_commit': COMMIT,
        'tooling_branch': BRANCH, 'tooling_commit': commit, 'workflow': WORKFLOW,
        'failed_tag_run': FAILED_RUN, 'original_windows_run': WINDOWS_RUN,
        'run_id': int(run), 'run_attempt': int(attempt),
        'run_url': f'https://github.com/{REPO}/actions/runs/{run}/attempts/{attempt}'}


def checked_source(root):
    if (root.resolve() == ROOT.resolve() or git(root, 'rev-parse', 'HEAD') != COMMIT
            or git(root, 'rev-parse', TAG + '^{commit}') != COMMIT
            or git(root, 'status', '--porcelain', '--untracked-files=no')):
        raise ValueError('Immutable checked source differs')


def source_tests(report):
    if report.stat().st_size > 16 * 1024**2:
        raise ValueError('Oversized source report')
    cases = list(ET.parse(report).getroot().iter('testcase'))
    names = {(row.get('classname'), row.get('name')) for row in cases}
    if (len(cases) != TEST_COUNT or len(names) != TEST_COUNT
            or any(not row.get('classname') or not row.get('name') for row in cases)
            or any(row.find('failure') is not None or row.find('error') is not None for row in cases)):
        raise ValueError('Source report is incomplete or failed')
    skipped = sum(row.find('skipped') is not None for row in cases)
    if skipped > 2:
        raise ValueError('Source report has unexpected skipped tests')
    executed = {(row.get('classname'), row.get('name')) for row in cases if row.find('skipped') is None}
    if not PIXEL_CASES <= executed:
        raise ValueError('Previously failing pixel checks must execute and pass')
    return {'tests': len(cases), 'skipped': skipped, 'failures': 0, 'sha256': sha(report)}


def engines(archive, folder):
    if sha(archive) != ENGINE_SHA:
        raise ValueError('Pinned engine archive differs')
    result = {'archive_url': ENGINE_URL, 'archive_sha256': ENGINE_SHA, 'binaries': {}}
    for name, digest in BINARIES.items():
        binary = folder / name
        if binary.is_symlink() or sha(binary) != digest:
            raise ValueError('Pinned engine binary differs')
        output = subprocess.check_output([str(binary), '-version'], timeout=10)
        if len(output) > 16384:
            raise ValueError('Oversized engine identity')
        version = output.decode('utf-8').splitlines()[0]
        if not version.startswith(name + ' version n8.1.3-18-g46d899d7a0-20261017 '):
            raise ValueError('Pinned engine version differs')
        result['binaries'][name] = {'sha256': digest, 'version': version}
    return result


def source_command(root, script, *args, env=None):
    # Run immutable helpers from their own tree: their ROOT derives from __file__.
    subprocess.run([str(root / '.venv/bin/python'), str(root / script), *map(str, args)],
                   cwd=root, env=env, check=True)


def previous(evidence, stage):
    result = json.loads((evidence / (stage + '.json')).read_text(encoding='utf-8'))
    if result['status'] != 'success' or result['recovery'] != identity():
        raise ValueError('Required recovery stage did not succeed in this run')
    return result['result']


def provenance(evidence):
    return {**identity(), 'source_platform': 'linux', 'source_engine': previous(evidence, 'engines'),
            'source_tests': previous(evidence, 'source-checks')['tests']}


def bind_manifest(path, evidence):
    value = json.loads(path.read_text(encoding='utf-8'))
    if value['commit'] != COMMIT or value['tag'] != TAG:
        raise ValueError('Prepared release identity differs')
    value['recovery'] = provenance(evidence)
    path.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    return {'manifest_sha256': sha(path), 'tests': value['tests']}


def pinned_windows(value):
    origin = value.get('candidate_reuse', {})
    if (value.get('commit') != COMMIT or value.get('tag') != TAG or value.get('kind') != 'windows'
            or value.get('tests') != {'tests': TEST_COUNT, 'skipped': 4, 'failures': 0}
            or origin.get('repository') != REPO or origin.get('commit') != COMMIT
            or origin.get('run_id') != WINDOWS_RUN or origin.get('run_attempt') != 1
            or origin.get('job_id') != WINDOWS_JOB
            or origin.get('branch') != 'codex/windows-release-0.9.3'
            or origin.get('workflow') != '.github/workflows/desktop.yml'):
        raise ValueError('Windows origin differs from the verified original candidate')
    reports = [row for row in value.get('assets', []) if row.get('name') == 'Felinema-0.9.3-windows-tests.xml']
    if len(reports) != 1 or reports[0].get('sha256') != WINDOWS_REPORT_SHA:
        raise ValueError('Original Windows JUnit differs')
    return origin


def execute(stage, root, evidence, archive, folder):
    if stage == 'final':
        return {'stages': {name: os.environ.get('RECOVERY_' + name.upper(), '') or 'not_reached' for name in STEPS}}
    checked_source(root)
    if stage == 'start':
        return {'checked_source_clean': True}
    if stage == 'engines':
        return engines(archive, folder)
    if stage == 'source-checks':
        if any(os.environ.get('RECOVERY_' + name) != 'success' for name in ('PYTEST', 'SMOKE')):
            raise ValueError('Full source tests and API smoke must both pass')
        return {'tests': source_tests(evidence / 'source-tests.xml'), 'headless_smoke': 'success'}
    source_manifest = evidence / 'release-source/Felinema-0.9.3-source-manifest.json'
    windows_manifest = evidence / 'release-windows/Felinema-0.9.3-windows-manifest.json'
    if stage == 'prepare-source':
        previous(evidence, 'source-checks')
        source_command(root, 'desktop/build.py', '--source-only')
        source_command(root, 'scripts/release_assets.py', 'prepare', '--kind', 'source', '--tag', TAG,
                       '--report', evidence / 'source-tests.xml', '--output', source_manifest.parent)
        return bind_manifest(source_manifest, evidence)
    if stage == 'reuse-windows':
        previous(evidence, 'prepare-source')
        output = evidence / 'reuse-output.txt'
        output.unlink(missing_ok=True)
        environment = {**os.environ, 'GITHUB_OUTPUT': str(output)}
        source_command(root, 'scripts/reuse_windows_candidate.py', '--tag', TAG,
            '--output', windows_manifest.parent, '--evidence', evidence / 'windows', env=environment)
        if output.read_text(encoding='utf-8').splitlines() != ['available=true']:
            raise ValueError('Original Windows artifact could not be verified')
        origin = pinned_windows(json.loads(windows_manifest.read_text(encoding='utf-8')))
        return {**bind_manifest(windows_manifest, evidence), 'candidate_reuse': origin}
    if stage == 'publish-source':
        previous(evidence, 'reuse-windows')
        path, prerequisite = source_manifest, 'prepare-source'
    else:
        previous(evidence, 'publish-source')
        path, prerequisite = windows_manifest, 'reuse-windows'
        pinned_windows(json.loads(path.read_text(encoding='utf-8')))
    prepared = previous(evidence, prerequisite)
    if sha(path) != prepared['manifest_sha256']:
        raise ValueError('Prepared recovery manifest changed')
    source_command(root, 'scripts/release_assets.py', 'publish', '--tag', TAG, '--manifest', path, '--repo', REPO)
    manifest = json.loads(path.read_text(encoding='utf-8'))
    return {'publication': 'success', 'manifest_sha256': sha(path),
            'release_url': f'https://github.com/{REPO}/releases/tag/{TAG}',
            'assets': manifest['assets'], 'tests': manifest['tests'],
            'candidate_reuse': manifest.get('candidate_reuse'), 'recovery': manifest['recovery']}


def source_failure_summary(evidence):
    report = evidence / 'source-tests.xml'
    if not report.is_file() or report.stat().st_size > 16 * 1024**2:
        return {'reports': [], 'failures': []}
    # Do not traverse fixture directories or accidentally include nested JUnit.
    with tempfile.TemporaryDirectory() as directory:
        shutil.copyfile(report, Path(directory) / report.name)
        value = summary(Path(directory), include_test_diagnostics=True)
    safe = []
    for failure in value['failures']:
        failure['test'] = failure['test'].partition('[')[0]
        if (re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', failure['test'])
                and re.fullmatch(r'tests(?:\.[A-Za-z_][A-Za-z0-9_]*)+', failure['class'])):
            safe.append(failure)
    value['failures'] = safe
    return value


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--stage', choices=STAGES, required=True)
    parser.add_argument('--source-root', required=True, type=Path)
    parser.add_argument('--evidence', required=True, type=Path)
    parser.add_argument('--engine-archive', type=Path)
    parser.add_argument('--engine-folder', type=Path)
    args = parser.parse_args(argv)
    args.source_root, args.evidence = args.source_root.resolve(), args.evidence.resolve()
    receipt = {'schema': 1, 'kind': 'immutable-release-recovery', 'recovery': identity(),
               'stage': args.stage, 'status': 'failure'}
    try:
        receipt['result'] = execute(args.stage, args.source_root, args.evidence, args.engine_archive, args.engine_folder)
        if args.stage == 'final' and any(value not in OUTCOMES for value in receipt['result']['stages'].values()):
            raise ValueError('Invalid workflow outcome')
        receipt['status'] = 'success'
        if args.stage == 'final' and any(receipt['result']['stages'][name] != 'success'
                                         for name in ('publish_source', 'publish_windows')):
            receipt['status'] = 'failure'
    except (ValueError, OSError, KeyError, TypeError, ET.ParseError, subprocess.SubprocessError):
        receipt['error'] = {'category': 'recovery_stage_failed'}
        if args.stage == 'source-checks':
            try:
                receipt['tests'] = source_failure_summary(args.evidence)
            except (ValueError, OSError, ET.ParseError):
                receipt['tests'] = {'reports': [], 'failures': []}
    args.evidence.mkdir(parents=True, exist_ok=True)
    (args.evidence / (args.stage + '.json')).write_text(json.dumps(receipt, indent=2, sort_keys=True) + '\n', encoding='utf-8')
    origin = receipt['recovery']
    append_receipt(ROOT, f'{TAG}/recovery/{origin["run_id"]}-{origin["run_attempt"]}/{args.stage}.json', receipt)
    print('Recovery stage ' + args.stage + ': ' + receipt['status'])
    return 0 if receipt['status'] == 'success' else 1


if __name__ == '__main__':
    raise SystemExit(main())
