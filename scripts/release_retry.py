"""Inspect or resume only the original checked v0.9.2 source artifact."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import re
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts import release_assets as assets
from scripts.release_diagnostics import CommandFailure, categories
from scripts.release_receipt import append_receipt
from scripts.release_recovery import REPO, TAG, COMMIT, SOURCE_RUN, SOURCE_ATTEMPT, REPORT_SHA, source_jobs


def request(path):
    value = json.loads(path.read_text(encoding='utf-8'))
    if not isinstance(value, dict) or set(value) != {'mode', 'approved_manifest_sha256'}:
        raise ValueError('Invalid recovery request')
    digest = value['approved_manifest_sha256']
    if value['mode'] == 'inspect' and digest is None:
        return value
    if value['mode'] == 'retry' and isinstance(digest, str) and re.fullmatch(r'[a-f0-9]{64}', digest):
        return value
    raise ValueError('Retry requires the previously inspected manifest digest')


def inspect(source: Path, manifest_path: Path):
    rows = source_jobs()
    source_rows = [row for row in rows if row.get('name') == 'source']
    if len(source_rows) != 1 or source_rows[0].get('conclusion') != 'success' or source_rows[0].get('status') != 'completed':
        raise ValueError('Original source job did not pass')
    if assets.run('git', 'rev-parse', 'HEAD', cwd=source, text=True).strip() != COMMIT:
        raise ValueError('Pinned checkout differs from the checked source')
    if assets.run('git', 'status', '--porcelain', '--untracked-files=no', cwd=source, text=True).strip():
        raise ValueError('Pinned checkout contains modified tracked files')
    manifest = assets.verify_manifest(manifest_path, TAG, root=source)
    if manifest['commit'] != COMMIT or manifest['kind'] != 'source' or manifest['tests'] != {'tests': 1278, 'skipped': 2, 'failures': 0}:
        raise ValueError('Original checked manifest identity differs')
    report = manifest_path.parent / 'Felinema-0.9.2-source-tests.xml'
    if assets.sha(report) != REPORT_SHA:
        raise ValueError('Original JUnit differs from the saved source receipt')
    assets.assert_remote_tag(REPO, TAG, COMMIT)
    return manifest


def recover(source: Path, manifest_path: Path, selection: dict):
    # Inspection is always repeated with the current authenticated tag and CI
    # state. The selection authorizes only this exact previously observed file.
    manifest = inspect(source, manifest_path)
    digest = assets.sha(manifest_path)
    result = {'manifest_sha256': digest, 'tests': manifest['tests'], 'report_sha256': REPORT_SHA,
              'assets': manifest['assets'], 'publication': 'not_requested'}
    if selection['mode'] == 'retry':
        if selection['approved_manifest_sha256'] != digest:
            raise ValueError('Approved manifest digest differs from original artifact')
        assets.publish(manifest_path, TAG, REPO, root=source)
        result['publication'] = 'success'
        result['release_url'] = f'https://github.com/{REPO}/releases/tag/{TAG}'
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-root', type=Path, required=True)
    parser.add_argument('--manifest', type=Path, required=True)
    parser.add_argument('--request', type=Path, required=True)
    args = parser.parse_args(argv)
    if os.environ.get('GITHUB_REPOSITORY') != REPO:
        raise ValueError('Recovery is restricted to the original repository')
    run, attempt = os.environ['GITHUB_RUN_ID'], os.environ['GITHUB_RUN_ATTEMPT']
    if not re.fullmatch(r'[1-9][0-9]{0,29}', run) or not re.fullmatch(r'[1-9][0-9]{0,5}', attempt):
        raise ValueError('Invalid recovery run identity')
    receipt = {'schema': 1, 'tag': TAG, 'commit': COMMIT, 'source_run': SOURCE_RUN, 'source_attempt': SOURCE_ATTEMPT,
        'recovery_run': run, 'recovery_attempt': attempt, 'status': 'failure',
        'run_url': f'https://github.com/{REPO}/actions/runs/{run}/attempts/{attempt}'}
    try:
        selection = request(args.request)
        receipt['mode'] = selection['mode']
        receipt.update(recover(args.source_root, args.manifest, selection))
        receipt['status'] = 'success'
    except CommandFailure as exc:
        receipt['error'] = exc.diagnostic
    except (ValueError, KeyError, TypeError, OSError) as exc:
        # Never export free-form exception bodies or user paths.
        receipt['error'] = {'categories': categories(str(exc)) or ['recovery_precondition_invalid']}
    append_receipt(ROOT, f'{TAG}/recovery-artifact-{run}-{attempt}.json', receipt)
    print('Saved immutable artifact recovery receipt; status=' + receipt['status'])
    return 0 if receipt['status'] == 'success' else 1


if __name__ == '__main__':
    raise SystemExit(main())
