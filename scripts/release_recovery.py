"""Read-only diagnostics for one immutable checked release run (no raw log export)."""
from __future__ import annotations

import json
from datetime import datetime
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.release_diagnostics import CommandFailure, categories
from scripts.release_receipt import append_receipt

REPO = 'maximkk123/Felinema-Soft'
TAG = 'v0.9.2'
COMMIT = 'dbd4ae1340d77613c17225e2f4ffa805ed0facb1'
SOURCE_RUN = '39077197940'
SOURCE_ATTEMPT = '1'
REPORT_SHA = '08cf350b6df5c039d674e302ae3cb1a748a5b86b1788770e0440e715455c094a'
OUTCOMES = {'success', 'failure', 'cancelled', 'skipped', 'neutral', 'timed_out', 'action_required', 'stale', None}
STAGES = {
    'Set up job': 'setup', 'Complete job': 'complete',
    'Run actions/checkout@v4': 'checkout', 'Post Run actions/checkout@v4': 'checkout_cleanup',
    'Run actions/download-artifact@v4': 'download_artifact',
    'Publish checked source preview without replacing assets': 'publish',
    'Attach Windows packages after packaged runtime checks': 'publish',
    'Run actions/setup-python@v5': 'python', 'Run actions/setup-node@v4': 'node',
    'Run astral-sh/setup-uv@v6': 'uv',
    'Run uv sync --frozen --extra desktop --extra dev --extra vision --extra asr': 'dependencies',
    'Verify package version and release tag': 'version', 'Build frontend': 'frontend',
    'Download and verify FFmpeg and ffprobe': 'ffmpeg',
    'Extract verified local voice runtime for tests and packaging': 'voice',
    'Python checks': 'pytest', 'Package Windows executable and installer': 'package',
    'Verify packaged API and worker startup': 'api_smoke', 'Native Windows GUI smoke': 'gui_smoke',
    'Free Story using only packaged engines and voice': 'story_smoke',
    'Prepare verified Windows release artifacts': 'prepare_artifacts',
    'Save Windows check and publication receipt': 'receipt',
}
RECOVERY_STAGES = ('tools_checkout', 'python', 'source_checkout', 'download_artifact', 'inspect')
RECOVERY_OUTCOMES = {'success', 'failure', 'cancelled', 'skipped', 'not_reached'}


def api(endpoint, *, binary=False):
    # File capture bounds what we parse. No gh response, stderr, argv or secret
    # environment is printed, even on transport failures.
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        result = subprocess.run(['gh', 'api', endpoint], stdout=output, stderr=errors)
        output_size, error_size = output.tell(), errors.tell()
        errors.seek(0)
        if result.returncode:
            output.seek(0)
            failure = CommandFailure(('gh', 'api'), errors.read(524288) + b'\n' + output.read(524288), result.returncode)
            failure.diagnostic['phase'] = ('publication_log' if endpoint.endswith('/logs') else
                'source_jobs' if '/jobs?' in endpoint else 'source_run_identity')
            failure.diagnostic['stdout_bytes'] = min(output_size, 1048577)
            failure.diagnostic['stderr_bytes'] = min(error_size, 1048577)
            raise failure
        size = output.tell()
        if size > (1048576 if binary else 4194304):
            raise ValueError('Actions response exceeds diagnostic limit')
        output.seek(0)
        data = output.read()
    return data if binary else json.loads(data)


def source_jobs():
    base = f'repos/{REPO}/actions/runs/{SOURCE_RUN}/attempts/{SOURCE_ATTEMPT}'
    run = api(base)
    if (str(run.get('id')), run.get('head_sha'), run.get('event'), run.get('path'), run.get('head_branch')) != (
            SOURCE_RUN, COMMIT, 'push', '.github/workflows/desktop.yml', TAG):
        raise ValueError('Source workflow identity differs from pinned release')
    jobs = []
    for page in range(1, 11):
        value = api(base + f'/jobs?per_page=100&page={page}')
        rows = value.get('jobs')
        if not isinstance(rows, list):
            raise ValueError('Invalid Actions jobs response')
        jobs.extend(rows)
        if len(rows) < 100:
            break
    else:
        raise ValueError('Too many workflow jobs')
    return jobs


def job_summary(job):
    def timestamp(value):
        if isinstance(value, str) and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', value):
            try: datetime.fromisoformat(value.replace('Z', '+00:00'))
            except ValueError: return None
            return value
        return None
    ident = job.get('id')
    result = {'job': job['name'], 'id': ident if type(ident) is int and 0 < ident < 2**63 else None,
        'status': job.get('status') if job.get('status') in ('queued', 'waiting', 'pending', 'in_progress', 'completed', None) else 'unknown',
        'conclusion': job.get('conclusion') if job.get('conclusion') in OUTCOMES else 'unknown', 'steps': []}
    for key in ('started_at', 'completed_at'):
        result[key] = timestamp(job.get(key))
    for step in job.get('steps', [])[:100]:
        number = step.get('number')
        result['steps'].append({'number': number if type(number) is int and 0 <= number <= 1000 else None,
            'stage': STAGES.get(step.get('name'), 'other'),
            'conclusion': step.get('conclusion') if step.get('conclusion') in OUTCOMES else 'unknown'})
    return result


def diagnose():
    rows = source_jobs()
    selected = [job for job in rows if job.get('name') in ('source', 'publish-source')]
    if sorted(job['name'] for job in selected) != ['publish-source', 'source']:
        raise ValueError('Expected source and publication jobs are not unique')
    result = {'jobs': [job_summary(job) for job in selected], 'publication_categories': [], 'publication_log_state': 'not_needed'}
    result['windows_jobs'] = [job_summary(job) for job in rows if job.get('name') in ('windows', 'publish-windows', 'receipt-windows')]
    publish = next(job for job in selected if job['name'] == 'publish-source')
    if publish.get('conclusion') == 'failure':
        job_id = str(publish.get('id', ''))
        if not re.fullmatch(r'[1-9][0-9]{0,29}', job_id):
            raise ValueError('Invalid publication job identity')
        try:
            result['publication_categories'] = categories(api(f'repos/{REPO}/actions/jobs/{job_id}/logs', binary=True))
            result['publication_log_state'] = 'read'
        except CommandFailure as exc:
            result['publication_log_state'] = 'unavailable'
            result['publication_log_error'] = exc.diagnostic
        except (ValueError, OSError):
            result['publication_log_state'] = 'unavailable'
            result['publication_log_error'] = {'categories': ['log_response_invalid']}
    return result


def main():
    if os.environ.get('GITHUB_REPOSITORY') != REPO:
        raise ValueError('Recovery is restricted to the original repository')
    run, attempt = os.environ['GITHUB_RUN_ID'], os.environ['GITHUB_RUN_ATTEMPT']
    if not re.fullmatch(r'[1-9][0-9]{0,29}', run) or not re.fullmatch(r'[1-9][0-9]{0,5}', attempt):
        raise ValueError('Invalid recovery run identity')
    receipt = {'schema': 1, 'tag': TAG, 'commit': COMMIT, 'source_run': SOURCE_RUN, 'source_attempt': SOURCE_ATTEMPT,
        'mode': 'diagnose', 'recovery_run': run, 'recovery_attempt': attempt,
        'run_url': f'https://github.com/{REPO}/actions/runs/{run}/attempts/{attempt}', 'status': 'failure'}
    try:
        receipt['diagnostic'] = diagnose()
        receipt['status'] = 'partial' if receipt['diagnostic']['publication_log_state'] == 'unavailable' else 'success'
    except CommandFailure as exc:
        receipt['diagnostic_error'] = exc.diagnostic
    except (ValueError, KeyError, TypeError):
        receipt['diagnostic_error'] = {'categories': ['diagnostic_identity_or_response_invalid']}
    append_receipt(ROOT, f'{TAG}/recovery-diagnostic-{run}-{attempt}.json', receipt)
    print('Saved bounded release diagnostic receipt; status=' + receipt['status'])
    # Unavailable logs do not erase authenticated source/job metadata. The next
    # inspect-only step independently validates all original source evidence.
    return 0 if receipt['status'] in ('success', 'partial') else 1


def save_current_stages():
    """Always receipt for failures before the artifact-inspection script starts."""
    if os.environ.get('GITHUB_REPOSITORY') != REPO:
        raise ValueError('Recovery is restricted to the original repository')
    run, attempt = os.environ['GITHUB_RUN_ID'], os.environ['GITHUB_RUN_ATTEMPT']
    if not re.fullmatch(r'[1-9][0-9]{0,29}', run) or not re.fullmatch(r'[1-9][0-9]{0,5}', attempt):
        raise ValueError('Invalid recovery run identity')
    outcomes = {}
    for stage in RECOVERY_STAGES:
        value = os.environ.get('FELINEMA_RECOVERY_' + stage.upper()) or 'not_reached'
        outcomes[stage] = value if value in RECOVERY_OUTCOMES else 'unknown'
    receipt = {'schema': 1, 'tag': TAG, 'commit': COMMIT, 'source_run': SOURCE_RUN,
        'source_attempt': SOURCE_ATTEMPT, 'recovery_run': run, 'recovery_attempt': attempt,
        'run_url': f'https://github.com/{REPO}/actions/runs/{run}/attempts/{attempt}',
        'kind': 'recovery_stage_outcomes', 'stages': outcomes}
    append_receipt(ROOT, f'{TAG}/recovery-progress-{run}-{attempt}.json', receipt)
    print('Saved finite recovery stage outcomes')
    return 0


if __name__ == '__main__':
    if sys.argv[1:] == ['--current-stages']:
        raise SystemExit(save_current_stages())
    if sys.argv[1:]:
        raise SystemExit('Unsupported diagnostic arguments')
    raise SystemExit(main())
