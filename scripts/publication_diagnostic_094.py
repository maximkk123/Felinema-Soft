"""Read bounded metadata and finite failure categories for one failed tag run."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.candidate_status_094 import REPO, COMMIT, OBSERVER, api, number, states, target
from scripts.release_diagnostics import CommandFailure, categories
from scripts.release_receipt import append_receipt
from scripts.release_recovery import job_summary

RUN, ATTEMPT, TAG = 39110820499, 1, 'v0.9.4'
BASE = f'repos/{REPO}/actions/runs/{RUN}'
ENDPOINTS = (f'{BASE}/attempts/1', f'{BASE}/attempts/1/jobs?per_page=100',
             f'{BASE}/artifacts?per_page=100', f'repos/{REPO}/releases?per_page=100')
ARTIFACTS = {f'release-source-{RUN}', f'release-windows-{RUN}'}
ASSETS = {f'Felinema-0.9.4-{kind}' for kind in (
    'source.zip', 'source.zip.sha256', 'source-tests.xml', 'source-manifest.json',
    'win32-AMD64.zip', 'win32-AMD64.zip.sha256', 'Windows-x64-Setup.exe',
    'Windows-x64-Setup.exe.sha256', 'windows-tests.xml', 'windows-manifest.json')}
ERRORS = {'CommandFailure', 'ValueError', 'RuntimeError', 'CalledProcessError', 'PermissionError',
          'FileNotFoundError', 'JSONDecodeError', 'ModuleNotFoundError', 'TimeoutExpired'}
OPERATIONS = {'gh_release_create', 'gh_release_upload', 'gh_release_edit', 'gh_api', 'git', 'subprocess'}
CATEGORIES = {'unclassified', 'integration_permission', 'api_rate_limit', 'release_not_found', 'already_exists',
    'authentication_required', 'authentication_invalid', 'forbidden', 'not_found', 'permission_denied',
    'access_denied', 'network_connect', 'network_refused', 'network_reset', 'network_proxy', 'network_unreachable',
    'network_eof', 'authentication_token_unset', 'authentication_login_required', 'cli_no_repository',
    'network_timeout', 'network_dns', 'network_tls', 'unknown_cli_flag', 'subprocess_failed'}
CATEGORIES |= {f'http_{code}' for code in (400, 401, 403, 404, 409, 413, 422, 429, 500, 502, 503, 504)}
READ_ERRORS = (CommandFailure, ValueError, KeyError, TypeError, AttributeError, OSError, subprocess.SubprocessError)


def failure(error):
    if isinstance(error, CommandFailure): return error.diagnostic
    return {'categories': ['metadata_timeout' if isinstance(error, subprocess.TimeoutExpired)
                           else 'metadata_unavailable_or_identity_mismatch']}


def log_categories(body):
    """No exception message/body, path, environment line or arbitrary name escapes."""
    body = body.decode('utf-8', errors='replace') if isinstance(body, bytes) else body
    body = re.sub(r'(?m)^\d{4}-\d\d-\d\dT[0-9:.]+Z\s*', '', body)
    found = set(categories(body))
    operations = set()
    for operation, values in re.findall(r'Release command failed: ([a-z_]+); categories=([a-z0-9_,]+)', body):
        if operation in OPERATIONS: operations.add(operation)
        found.update(set(values.split(',')) & CATEGORIES)
    classes = sorted({name for name in ERRORS if re.search(r'(?m)^(?:[A-Za-z_][A-Za-z0-9_]*\.)*' + name + r':', body)})
    literals = {'checkout_tag_mismatch': 'Checkout does not match the immutable release tag',
                'source_unpublished': 'Source release has not passed publication',
                'checked_source_missing': 'Checked source release does not exist',
                'github_list_invalid': 'Unexpected GitHub list response',
                'manifest_file_missing': 'Missing release artifact:'}
    found.update(code for code, literal in literals.items() if literal in body)
    return {'categories': sorted(found), 'exception_classes': classes, 'operations': sorted(operations)}


def job_log(job):
    if ((job.get('name'), job.get('status'), job.get('conclusion'), job.get('run_id'), job.get('run_attempt'), job.get('head_sha'))
            != ('publish-source', 'completed', 'failure', RUN, ATTEMPT, COMMIT) or not number(job.get('id'))):
        return {'available': False, 'reason': 'failed_publication_job_required'}
    endpoint = f'repos/{REPO}/actions/jobs/{job["id"]}/logs'
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        result = subprocess.run(['gh', 'api', '--method', 'GET', endpoint], stdout=output, stderr=errors, timeout=30)
        size = output.tell()
        output.seek(0); errors.seek(0)
        if result.returncode:
            return {'available': False, 'transport': CommandFailure(('gh', 'api'), errors.read(65536) + output.read(65536), result.returncode).diagnostic}
        if size > 4 * 1024 * 1024: return {'available': False, 'reason': 'log_exceeds_limit'}
        return {'available': True, 'bytes': size, **log_categories(output.read())}


def release_state():
    rows = api(ENDPOINTS[3], allowed=ENDPOINTS)
    if not isinstance(rows, list) or len(rows) >= 100: raise ValueError('Release list incomplete')
    matches = [row for row in rows if row.get('tag_name') == TAG]
    if not matches: return {'available': True, 'exists': False}
    if len(matches) != 1: raise ValueError('Release identity ambiguous')
    row = matches[0]
    if not number(row.get('id')) or type(row.get('draft')) is not bool or type(row.get('prerelease')) is not bool:
        raise ValueError('Invalid release metadata')
    endpoint = f'repos/{REPO}/releases/{row["id"]}/assets?per_page=100'
    assets = api(endpoint, allowed=(endpoint,))
    if not isinstance(assets, list) or len(assets) >= 100: raise ValueError('Asset list incomplete')
    selected = []
    for item in assets:
        if item.get('name') not in ASSETS: continue
        digest = item.get('digest', '')
        selected.append({'name': item['name'], 'id': item['id'] if number(item.get('id')) else None,
                         'bytes': item['size'] if number(item.get('size')) else None,
                         'sha256': digest[7:] if isinstance(digest, str) and re.fullmatch(r'sha256:[0-9a-f]{64}', digest) else None,
                         'state': item.get('state') if item.get('state') in {'uploaded', 'open', 'starter'} else 'unknown'})
    return {'available': True, 'exists': True, 'id': row['id'], 'tag': TAG, 'draft': row['draft'],
            'prerelease': row['prerelease'], 'canonical_url': row.get('html_url') == f'https://github.com/{REPO}/releases/tag/{TAG}',
            'published_at': states({'completed_at': row.get('published_at')})['completed_at'],
            'assets': selected, 'other_asset_count': len(assets) - len(selected)}


def snapshot():
    result = {'schema': 1, 'run_id': RUN, 'attempt': ATTEMPT, 'commit': COMMIT, 'tag': TAG,
              'observed_at': datetime.now(timezone.utc).isoformat(), 'available': False}
    try:
        run = api(ENDPOINTS[0], allowed=ENDPOINTS)
        if not target(run) or (run.get('id'), run.get('run_attempt'), run.get('status'), run.get('conclusion')) != (RUN, ATTEMPT, 'completed', 'failure'):
            raise ValueError('Pinned failed tag run differs')
        result.update(states(run), available=True)
    except READ_ERRORS as exc:
        return result | {'error': failure(exc)}
    try:
        value = api(ENDPOINTS[1], allowed=ENDPOINTS)
        if type(value.get('total_count')) is not int or not 0 <= value['total_count'] <= 100 or len(value['jobs']) != value['total_count']:
            raise ValueError('Jobs incomplete')
        jobs = [job for job in value['jobs'] if job.get('name') == 'publish-source']
        if len(jobs) != 1: raise ValueError('Publication job ambiguous')
        job = jobs[0]
        if (job.get('run_id'), job.get('run_attempt'), job.get('head_sha')) != (RUN, ATTEMPT, COMMIT) or not number(job.get('id')):
            raise ValueError('Job identity differs')
        result['publication_job'] = job_summary(job) | states(job)
        result['publication_log'] = job_log(job)
    except READ_ERRORS as exc:
        result['publication_error'] = failure(exc)
    try:
        value = api(ENDPOINTS[2], allowed=ENDPOINTS)
        if type(value.get('total_count')) is not int or not 0 <= value['total_count'] <= 100 or len(value['artifacts']) != value['total_count']:
            raise ValueError('Artifacts incomplete')
        result['artifacts'] = []
        for item in value['artifacts']:
            if item.get('name') not in ARTIFACTS: continue
            origin, digest = item.get('workflow_run', {}), item.get('digest', '')
            if (origin.get('id'), origin.get('head_sha'), origin.get('head_branch')) != (RUN, COMMIT, TAG) or not number(item.get('id')):
                raise ValueError('Artifact identity differs')
            result['artifacts'].append({'name': item['name'], 'id': item['id'],
                'bytes': item['size_in_bytes'] if number(item.get('size_in_bytes')) else None,
                'sha256': digest[7:] if isinstance(digest, str) and re.fullmatch(r'sha256:[0-9a-f]{64}', digest) else None,
                'expired': item.get('expired') if type(item.get('expired')) is bool else None})
    except READ_ERRORS as exc:
        result['artifact_error'] = failure(exc)
    try: result['release'] = release_state()
    except READ_ERRORS as exc:
        result['release_error'] = failure(exc)
    return result


def main():
    run, attempt, commit = (os.environ.get(name, '') for name in ('GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT', 'GITHUB_SHA'))
    if (os.environ.get('GITHUB_REPOSITORY') != REPO or os.environ.get('GITHUB_REF_NAME') != OBSERVER
            or os.environ.get('GITHUB_EVENT_NAME') != 'push' or not re.fullmatch(r'[1-9][0-9]{0,19}', run)
            or not re.fullmatch(r'[1-9][0-9]{0,5}', attempt) or not re.fullmatch(r'[0-9a-f]{40}', commit)):
        raise ValueError('Invalid observer identity')
    result = snapshot() | {'observer_commit': commit, 'observer_run_id': int(run), 'observer_attempt': int(attempt)}
    append_receipt(ROOT, f'diagnostics/v0.9.4/publication/{run}-{attempt}.json', result)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__': main()
