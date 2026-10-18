"""One bounded Actions status snapshot; never fetch logs or alter source runs."""
from datetime import datetime, timezone
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.release_receipt import append_receipt
from scripts.release_recovery import STAGES, OUTCOMES

REPO = 'maximkk123/Felinema-Soft'
BRANCH = 'codex/windows-release-0.9.3'
WORKFLOW = '.github/workflows/desktop.yml'
STATUSES = {'queued', 'waiting', 'pending', 'requested', 'in_progress', 'completed', None}
JOBS = {'windows', 'reuse-windows', 'receipt-candidate-start', 'receipt-windows-candidate'}
STAGES = STAGES | {'Install the Windows setup and verify the installed application': 'installer_smoke',
    'Record candidate workflow launch without claiming Windows results': 'candidate_started',
    'Save Windows candidate evidence without publishing a release': 'candidate_receipt'}


def api(endpoint):
    result = subprocess.run(['gh', 'api', endpoint], capture_output=True, timeout=30)
    if result.returncode or len(result.stdout) > 4 * 1024 * 1024:
        raise ValueError('metadata_unavailable')
    return json.loads(result.stdout)


def number(value):
    return type(value) is int and 0 < value < 10**30


def timestamp(value):
    if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', value):
        return None
    try: datetime.fromisoformat(value.replace('Z', '+00:00'))
    except ValueError: return None
    return value


def states(row):
    return {'status': row.get('status') if row.get('status') in STATUSES else 'unknown',
            'conclusion': row.get('conclusion') if row.get('conclusion') in OUTCOMES else 'unknown',
            **{key: timestamp(row.get(key)) for key in ('created_at', 'started_at', 'completed_at', 'updated_at')}}


def snapshot():
    result = {'schema': 1, 'branch': BRANCH, 'observed_at': datetime.now(timezone.utc).isoformat(), 'runs': []}
    try:
        runs = api(f'repos/{REPO}/actions/workflows/desktop.yml/runs?branch={BRANCH}&event=push&per_page=5')['workflow_runs']
        for run in runs[:5]:
            if (run.get('head_branch') != BRANCH or run.get('event') != 'push' or run.get('path') != WORKFLOW
                    or run.get('head_repository', {}).get('full_name') != REPO
                    or not number(run.get('id')) or not number(run.get('run_attempt'))
                    or not re.fullmatch(r'[0-9a-f]{40}', run.get('head_sha', ''))): continue
            ident, attempt = run['id'], run['run_attempt']
            record = {**states(run), 'id': ident, 'attempt': attempt, 'commit': run['head_sha'],
                'url': f'https://github.com/{REPO}/actions/runs/{ident}/attempts/{attempt}', 'jobs': []}
            result['runs'].append(record)
            try:
                jobs = api(f'repos/{REPO}/actions/runs/{ident}/attempts/{attempt}/jobs?per_page=100')
                if jobs['total_count'] > 100: raise ValueError('too_many_jobs')
                for job in jobs['jobs'][:100]:
                    if job.get('name') not in JOBS or job.get('run_id') != ident or job.get('head_sha') != run['head_sha'] or not number(job.get('id')): continue
                    record['jobs'].append({**states(job), 'id': job['id'], 'name': job['name'],
                        'runner_assigned': number(job.get('runner_id')), 'steps': [
                            {**states(step), 'number': step['number'], 'stage': STAGES.get(step.get('name'), 'other')}
                            for step in job.get('steps', [])[:100] if number(step.get('number'))]})
            except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError): record['jobs_error'] = 'metadata_unavailable'
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError): result['runs_error'] = 'metadata_unavailable'
    return result


def main():
    run, attempt = os.environ['GITHUB_RUN_ID'], os.environ['GITHUB_RUN_ATTEMPT']
    if (os.environ.get('GITHUB_REPOSITORY') != REPO or os.environ.get('GITHUB_REF_NAME') != 'codex/release-status-0.9.3'
            or not re.fullmatch(r'[1-9][0-9]{0,29}', run) or not re.fullmatch(r'[1-9][0-9]{0,5}', attempt)):
        raise ValueError('Invalid diagnostic identity')
    result = snapshot()
    result['diagnostic_url'] = f'https://github.com/{REPO}/actions/runs/{run}/attempts/{attempt}'
    append_receipt(ROOT, f'status/windows-0.9.3/{run}-{attempt}.json', result)
    print('Saved bounded candidate status snapshot.')


if __name__ == '__main__': main()
