"""Observe one immutable candidate using three metadata GETs; no run mutations."""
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
from scripts.release_diagnostics import CommandFailure
from scripts.release_receipt import append_receipt
from scripts.release_recovery import STAGES, OUTCOMES, job_summary

REPO = 'maximkk123/Felinema-Soft'
RUN = 39107466938
ATTEMPT = 1
COMMIT = '396f1487c77ac7eda3671ff049c6444e5246c7e6'
BRANCH = 'codex/windows-release-0.9.4'
OBSERVER = 'codex/release-status-0.9.4'
BASE = f'repos/{REPO}/actions/runs/{RUN}'
ENDPOINTS = (f'{BASE}/attempts/{ATTEMPT}', f'{BASE}/attempts/{ATTEMPT}/jobs?per_page=100',
             f'{BASE}/artifacts?per_page=100')
JOBS = {'windows', 'reuse-windows', 'receipt-candidate-start', 'receipt-windows-candidate',
        'source', 'publish-source', 'publish-windows', 'receipt-source', 'receipt-windows'}
ARTIFACTS = {f'windows-evidence-{RUN}-{ATTEMPT}{suffix}' for suffix in
             ('', '-progress-before-dependencies', '-progress-before-tests')}
ARTIFACTS |= {f'windows-tests-{RUN}-{ATTEMPT}', f'release-windows-{RUN}'}
STATUSES = {'queued', 'waiting', 'pending', 'requested', 'in_progress', 'completed', None}
STAGES.update({'Record candidate workflow launch without claiming Windows results': 'candidate_started',
               'Verify an existing Windows candidate for this exact tag commit': 'reuse_verification',
               'Record Windows stage checkpoint before-dependencies': 'before_dependencies',
               'Record Windows stage checkpoint before-tests': 'before_tests',
               'Record Windows stage checkpoint after-checks': 'after_checks',
               'Preserve test evidence before packaging': 'test_artifact',
               'Publish actionable test failure annotations': 'test_annotations',
               'Install the Windows setup and verify the installed application': 'installer_smoke',
               'Save Windows candidate evidence without publishing a release': 'candidate_receipt',
               'Run actions/upload-artifact@v4': 'upload_artifact'})


def api(endpoint):
    if endpoint not in ENDPOINTS:
        raise ValueError('Only the three pinned metadata endpoints are permitted')
    with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
        result = subprocess.run(['gh', 'api', '--method', 'GET', endpoint], stdout=output, stderr=errors, timeout=30)
        size = output.tell()
        output.seek(0); errors.seek(0)
        if result.returncode:
            raise CommandFailure(('gh', 'api'), errors.read(65536) + output.read(65536), result.returncode)
        if size > 4 * 1024 * 1024:
            raise ValueError('Metadata exceeds limit')
        return json.load(output)


def number(value):
    return type(value) is int and 0 < value < 2**63


def states(row):
    result = {'status': row.get('status') if row.get('status') in STATUSES else 'unknown',
              'conclusion': row.get('conclusion') if row.get('conclusion') in OUTCOMES else 'unknown'}
    for key in ('created_at', 'started_at', 'completed_at', 'updated_at'):
        value = row.get(key)
        result[key] = None
        if isinstance(value, str) and re.fullmatch(r'\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ', value):
            try: datetime.fromisoformat(value.replace('Z', '+00:00'))
            except ValueError: continue
            result[key] = value
    return result


def snapshot():
    result = {'schema': 1, 'run_id': RUN, 'attempt': ATTEMPT, 'commit': COMMIT, 'branch': BRANCH,
              'observed_at': datetime.now(timezone.utc).isoformat(), 'available': False,
              'url': f'https://github.com/{REPO}/actions/runs/{RUN}/attempts/{ATTEMPT}'}
    try:
        run = api(ENDPOINTS[0])
        if (run.get('id'), run.get('run_attempt'), run.get('head_sha'), run.get('head_branch'),
            run.get('path'), run.get('event'), run.get('head_repository', {}).get('full_name')) != (
                RUN, ATTEMPT, COMMIT, BRANCH, '.github/workflows/desktop.yml', 'push', REPO):
            raise ValueError('Run identity mismatch')
        result.update(states(run), available=True, jobs=[], artifacts=[])
        jobs = api(ENDPOINTS[1])
        if type(jobs.get('total_count')) is not int or not 0 <= jobs['total_count'] <= 100 or len(jobs['jobs']) != jobs['total_count']:
            raise ValueError('Jobs exceed limit')
        for job in jobs['jobs']:
            if (job.get('run_id'), job.get('run_attempt'), job.get('head_sha')) != (RUN, ATTEMPT, COMMIT) or not number(job.get('id')):
                raise ValueError('Job identity mismatch')
            if job.get('name') not in JOBS: continue
            if len(job.get('steps', [])) > 100: raise ValueError('Steps exceed limit')
            saved = job_summary(job) | states(job) | {'runner_assigned': number(job.get('runner_id'))}
            for item, raw in zip(saved['steps'], job.get('steps', [])):
                item.update(states(raw))
            result['jobs'].append(saved)
        artifacts = api(ENDPOINTS[2])
        if type(artifacts.get('total_count')) is not int or not 0 <= artifacts['total_count'] <= 100 or len(artifacts['artifacts']) != artifacts['total_count']:
            raise ValueError('Artifacts exceed limit')
        for artifact in artifacts['artifacts']:
            if artifact.get('name') not in ARTIFACTS: continue
            origin = artifact.get('workflow_run', {})
            if (origin.get('id'), origin.get('head_sha'), origin.get('head_branch')) != (RUN, COMMIT, BRANCH) or not number(artifact.get('id')):
                raise ValueError('Artifact identity mismatch')
            result['artifacts'].append({'id': artifact['id'], 'name': artifact['name'],
                'expired': artifact.get('expired') if type(artifact.get('expired')) is bool else None,
                'bytes': artifact.get('size_in_bytes') if number(artifact.get('size_in_bytes')) else None})
        result['metadata_complete'] = True
    except CommandFailure as exc:
        result['error'] = exc.diagnostic
    except subprocess.TimeoutExpired:
        result['error'] = {'categories': ['metadata_timeout']}
    except (ValueError, KeyError, TypeError, AttributeError, OSError):
        result['error'] = {'categories': ['metadata_unavailable_or_identity_mismatch']}
    return result


def main():
    run, attempt, commit = (os.environ.get(name, '') for name in ('GITHUB_RUN_ID', 'GITHUB_RUN_ATTEMPT', 'GITHUB_SHA'))
    if (os.environ.get('GITHUB_REPOSITORY') != REPO or os.environ.get('GITHUB_REF_NAME') != OBSERVER
            or os.environ.get('GITHUB_EVENT_NAME') != 'push' or not re.fullmatch(r'[1-9][0-9]{0,19}', run)
            or not re.fullmatch(r'[1-9][0-9]{0,5}', attempt) or not re.fullmatch(r'[0-9a-f]{40}', commit)):
        raise ValueError('Invalid observer identity')
    result = snapshot() | {'observer_commit': commit, 'observer_run_id': int(run), 'observer_attempt': int(attempt)}
    # Fixed prefix plus validated decimal identities cannot escape the receipt tree.
    relative = f'diagnostics/v0.9.4/status/{run}-{attempt}.json'
    append_receipt(ROOT, relative, result)
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))


if __name__ == '__main__': main()
