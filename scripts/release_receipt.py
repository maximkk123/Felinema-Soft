"""Append a small workflow provenance receipt to the repository's receipt branch."""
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
import xml.etree.ElementTree as ET

BRANCH = 'codex/release-receipts'
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def native_regression_summary(proof):
    """Expose finite regression outcomes, never application paths or log content."""
    from scripts.reuse_windows_candidate import verified_story
    mapping = lambda value: value if isinstance(value, dict) else {}
    regression = mapping(mapping(proof).get('runtime_regression'))
    console = mapping(regression.get('console_observation'))
    preview = mapping(regression.get('russian_preview'))
    return {'checked': bool(verified_story(proof)),
            'unicode_paths': regression.get('unicode_paths') is True,
            'clean_system_path': regression.get('clean_system_path') is True,
            'russian_demo': regression.get('demo_language') == regression.get('demo_voice') == 'ru',
            'style_catalogues': preview.get('style_catalogues_checked') is True,
            'russian_preview': preview.get('language') == preview.get('voice') == 'ru'
                               and type(preview.get('frames')) is int and preview['frames'] > 0,
            'visible_consoles_absent': console.get('supported') is True
                                      and type(console.get('samples')) is int and console['samples'] > 0
                                      and type(console.get('new_visible_consoles')) is int
                                      and console.get('new_visible_consoles') == 0}


def failure_diagnostic(failure) -> str:
    """Opt-in diagnostic for the workflow's synthetic test suite, never logs/env."""
    from studio.runtime import redact
    body = '\n'.join(filter(None, (failure.get('message', ''), failure.text or '')))
    body = redact(body)
    for name in ('GH_TOKEN', 'GITHUB_TOKEN'):
        value = os.environ.get(name)
        if value and len(value) > 6:
            body = body.replace(value, '[REDACTED]')
    body = re.sub(r'(?i)(https?://)[^/\s:@]+:[^/@\s]+@', r'\1[REDACTED]@', body)
    body = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', body)
    body = ''.join(char for char in body if char in '\n\t' or ord(char) >= 32)
    return body[-2000:]


def summary(evidence: Path, *, include_test_diagnostics=False) -> dict:
    result = {'reports': [], 'failures': []}
    for path in sorted(evidence.rglob('*tests.xml')):
        try: cases = list(ET.parse(path).getroot().iter('testcase'))
        except (ET.ParseError, OSError): continue
        result['reports'].append({'name': path.name, 'artifact_path': path.relative_to(evidence).as_posix(), 'tests': len(cases),
            'skipped': sum(case.find('skipped') is not None for case in cases),
            'failures': sum(case.find('failure') is not None or case.find('error') is not None for case in cases),
            'sha256': hashlib.sha256(path.read_bytes()).hexdigest()})
        for case in cases:
            failure = case.find('failure')
            if failure is None: failure = case.find('error')
            if failure is not None:
                row = {'test': case.get('name', '')[:180], 'class': case.get('classname', '')[:180],
                       'artifact_path': path.relative_to(evidence).as_posix()}
                if include_test_diagnostics:
                    row['diagnostic'] = failure_diagnostic(failure)
                result['failures'].append(row)
    result['failures'] = result['failures'][:20]
    return result


def git(*args, cwd: Path, check=True):
    result = subprocess.run(['git', *args], cwd=cwd, capture_output=True, text=True)
    if check and result.returncode:
        raise RuntimeError('Receipt Git operation failed: ' + args[0])
    return result


def append_receipt(root: Path, relative: str, payload: dict):
    """Concurrent jobs append unique paths; a push race rebases onto the winner."""
    remote = git('remote', 'get-url', 'origin', cwd=root).stdout.strip()
    # Checkout's scoped HTTP auth is reused without printing or persisting it in
    # a receipt. Never copy credentials into the URL or the committed tree.
    auth = git('config', '--local', '--get-regexp', r'^http\..*\.extraheader$', cwd=root, check=False).stdout.splitlines()
    with tempfile.TemporaryDirectory(prefix='felinema-release-receipt-') as name:
        checkout = Path(name)
        git('init', cwd=checkout)
        git('remote', 'add', 'origin', remote, cwd=checkout)
        for row in auth:
            key, value = row.split(' ', 1)
            git('config', '--local', key, value, cwd=checkout)
        git('config', 'user.name', 'github-actions[bot]', cwd=checkout)
        git('config', 'user.email', '41898282+github-actions[bot]@users.noreply.github.com', cwd=checkout)
        content = json.dumps(payload, ensure_ascii=False, indent=2, sort_keys=True) + '\n'
        for attempt in range(5):
            fetched = git('fetch', '--depth=1', 'origin', f'refs/heads/{BRANCH}', cwd=checkout, check=False)
            if fetched.returncode == 0:
                git('checkout', '--detach', '--force', 'FETCH_HEAD', cwd=checkout)
            elif attempt == 0:
                # A missing branch is expected on its first publication. Other
                # transport/auth failures are not turned into an empty branch.
                if "couldn't find remote ref" not in fetched.stderr:
                    raise RuntimeError('Receipt branch fetch failed')
                git('checkout', '--orphan', 'receipt-root', cwd=checkout)
            else: raise RuntimeError('Receipt branch refresh failed')
            path = checkout / relative
            if path.exists():
                if path.read_text(encoding='utf-8') != content: raise ValueError('Receipt identity already contains different data')
                return
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content, encoding='utf-8')
            git('add', relative, cwd=checkout)
            git('commit', '-m', 'Record ' + relative, cwd=checkout)
            if git('push', 'origin', f'HEAD:refs/heads/{BRANCH}', cwd=checkout, check=False).returncode == 0:
                return
        raise RuntimeError('Concurrent receipt updates did not converge after five attempts')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--kind', choices=['source', 'windows'], required=True)
    parser.add_argument('--check-result', required=True)
    parser.add_argument('--publish-result', required=True)
    parser.add_argument('--evidence', type=Path, required=True)
    parser.add_argument('--candidate', action='store_true',
                        help='Record a checked branch candidate without claiming release publication')
    parser.add_argument('--started', action='store_true',
                        help='Record only that the candidate workflow launched, before Windows results exist')
    parser.add_argument('--include-test-diagnostics', action='store_true',
                        help='Include redacted bounded failures from this workflow synthetic test suite only')
    args = parser.parse_args()
    repo, tag = os.environ['GITHUB_REPOSITORY'], os.environ['GITHUB_REF_NAME']
    run, attempt = os.environ['GITHUB_RUN_ID'], os.environ['GITHUB_RUN_ATTEMPT']
    ref_pattern = r'codex/windows-release-[A-Za-z0-9][A-Za-z0-9._-]{0,99}' if args.candidate else r'v\d+\.\d+\.\d+'
    if (not re.fullmatch(ref_pattern, tag) or not re.fullmatch(r'[1-9][0-9]{0,29}', run)
            or not re.fullmatch(r'[1-9][0-9]{0,5}', attempt)
            or not re.fullmatch(r'[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+', repo)):
        raise ValueError('Invalid receipt identity')
    if args.candidate and (args.kind != 'windows' or args.publish_result != 'not_requested'):
        raise ValueError('Candidate receipts cannot claim a published release')
    if args.started and (not args.candidate or args.check_result != 'in_progress'):
        raise ValueError('Start receipts require an in-progress candidate workflow')
    root = Path(__file__).resolve().parents[1]
    commit = git('rev-parse', 'HEAD', cwd=root).stdout.strip()
    if not re.fullmatch(r'[0-9a-f]{40}', commit):
        raise ValueError('Invalid receipt commit')
    if args.started:
        event = os.environ.get('GITHUB_EVENT_NAME')
        if event not in ('push', 'workflow_dispatch'):
            raise ValueError('Invalid candidate workflow event')
        relative = f'candidates/{commit}/started-{run}-{attempt}.json'
        receipt = {'schema': 1, 'candidate': True, 'kind': 'workflow', 'phase': 'started',
                   'checks': 'in_progress', 'event': event, 'ref_name': tag, 'commit': commit,
                   'run_id': run, 'run_attempt': attempt,
                   'run_url': f'https://github.com/{repo}/actions/runs/{run}/attempts/{attempt}'}
        append_receipt(root, relative, receipt)
        print('Saved workflow launch receipt:', relative)
        return
    receipt = {'schema': 1, 'tag': tag, 'commit': commit, 'kind': args.kind,
        'checks': args.check_result, 'publication': args.publish_result,
        'run_url': f'https://github.com/{repo}/actions/runs/{run}/attempts/{attempt}',
        'tests': summary(args.evidence, include_test_diagnostics=args.include_test_diagnostics), 'native_proofs': []}
    if args.candidate:
        receipt.pop('tag')
        receipt['ref_name'] = tag
        receipt['candidate'] = True
    from scripts.release_progress import summarize as progress_summary, summarize_tests
    receipt['progress'] = progress_summary(args.evidence, kind=args.kind, tag=tag, commit=commit, run=run)
    receipt['test_execution'] = summarize_tests(args.evidence, kind=args.kind, ref=tag, commit=commit, run=run)
    for name in ('desktop-smoke.json', 'packaged-story-verification.json', 'installed-story-verification.json', 'installer-smoke.json'):
        for path in args.evidence.rglob(name):
            data = json.loads(path.read_text(encoding='utf-8'))
            receipt['native_proofs'].append({'name': name, 'artifact_path': path.relative_to(args.evidence).as_posix(),
                'sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                'dom_loaded': bool(data.get('root') and data.get('text')) if name == 'desktop-smoke.json' else None,
                'video_decoded': data.get('decoded') if name.endswith('story-verification.json') else None,
                'native_regressions_checked': native_regression_summary(data) if name.endswith('story-verification.json') else None,
                'installer_verified': data.get('setup_exit_code') == 0 and data.get('headless_exit_code') == 0 if name == 'installer-smoke.json' else None})
    if args.publish_result == 'success':
        from scripts.release_assets import verify_manifest
        manifests = list(args.evidence.rglob(f'Felinema-{tag[1:]}-{args.kind}-manifest.json'))
        if len(manifests) != 1: raise ValueError('Successful publication must have exactly one asset manifest')
        manifest = verify_manifest(manifests[0], tag)
        if manifest['commit'] != commit: raise ValueError('Published manifest commit differs from receipt checkout')
        receipt['release_url'] = f'https://github.com/{repo}/releases/tag/{tag}'
        receipt['assets'] = manifest['assets']
        receipt['manifest_sha256'] = hashlib.sha256(manifests[0].read_bytes()).hexdigest()
        if 'candidate_reuse' in manifest:
            receipt['candidate_reuse'] = manifest['candidate_reuse']
            origin = manifest['candidate_reuse']
            receipt['reused_test_execution'] = summarize_tests(args.evidence, kind='windows',
                ref=origin['branch'], commit=origin['commit'], run=str(origin['run_id']))
    directory = f'candidates/{commit}' if args.candidate else tag
    relative = f'{directory}/{args.kind}-{run}-{attempt}.json'
    append_receipt(root, relative, receipt)
    print('Saved workflow receipt:', relative)


if __name__ == '__main__': main()
