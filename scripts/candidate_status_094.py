"""Discover and observe the exact release tag workflow; metadata GETs only."""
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
COMMIT = '396f1487c77ac7eda3671ff049c6444e5246c7e6'
BRANCH = 'v0.9.4'
OBSERVER = 'codex/release-status-0.9.4'
DISCOVERY = f'repos/{REPO}/actions/workflows/desktop.yml/runs?event=push&head_sha={COMMIT}&per_page=20'
JOBS = {'windows', 'reuse-windows', 'receipt-candidate-start', 'receipt-windows-candidate',
        'source', 'publish-source', 'publish-windows', 'receipt-source', 'receipt-windows'}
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
               'Install local media engines': 'media_dependencies',
               'Verify immutable version identity': 'version',
               'Python and real local media checks': 'pytest',
               'Verify source API and worker startup': 'api_smoke',
               'Build source archive and bind checks to tag': 'package',
               'Run actions/upload-artifact@v4': 'upload_artifact'})


def api(endpoint, *, allowed=(DISCOVERY,)):
    if endpoint not in allowed:
        raise ValueError('Only allowlisted metadata endpoints are permitted')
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


def target(run):
    return ((run.get('head_sha'), run.get('head_branch'), run.get('path'), run.get('event'),
             run.get('head_repository', {}).get('full_name')) ==
            (COMMIT, BRANCH, '.github/workflows/desktop.yml', 'push', REPO)
            and number(run.get('id')) and number(run.get('run_attempt')))


def endpoints(run_id, attempt):
    if not number(run_id) or not number(attempt): raise ValueError('Invalid run identity')
    base = f'repos/{REPO}/actions/runs/{run_id}'
    return (f'{base}/attempts/{attempt}', f'{base}/attempts/{attempt}/jobs?per_page=100',
            f'{base}/artifacts?per_page=100')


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
    result = {'schema': 1, 'commit': COMMIT, 'branch': BRANCH,
              'observed_at': datetime.now(timezone.utc).isoformat(), 'available': False}
    try:
        listing = api(DISCOVERY)
        if type(listing.get('total_count')) is not int or not 0 <= listing['total_count'] <= 20 or len(listing['workflow_runs']) != listing['total_count']:
            raise ValueError('Workflow list exceeds limit')
        matches = [row for row in listing['workflow_runs'] if target(row)]
        if len(matches) != 1:
            return result | {'error': {'categories': ['tag_run_unavailable_or_ambiguous']}}
        run_id, attempt = matches[0]['id'], matches[0]['run_attempt']
        allowed = endpoints(run_id, attempt)
        run = api(allowed[0], allowed=allowed)
        if not target(run) or (run.get('id'), run.get('run_attempt')) != (run_id, attempt):
            raise ValueError('Run identity mismatch')
        result.update(states(run), available=True, run_id=run_id, attempt=attempt, jobs=[], artifacts=[],
                      url=f'https://github.com/{REPO}/actions/runs/{run_id}/attempts/{attempt}')
        jobs = api(allowed[1], allowed=allowed)
        if type(jobs.get('total_count')) is not int or not 0 <= jobs['total_count'] <= 100 or len(jobs['jobs']) != jobs['total_count']:
            raise ValueError('Jobs exceed limit')
        for job in jobs['jobs']:
            if (job.get('run_id'), job.get('run_attempt'), job.get('head_sha')) != (run_id, attempt, COMMIT) or not number(job.get('id')):
                raise ValueError('Job identity mismatch')
            if job.get('name') not in JOBS: continue
            if len(job.get('steps', [])) > 100: raise ValueError('Steps exceed limit')
            saved = job_summary(job) | states(job) | {'runner_assigned': number(job.get('runner_id'))}
            for item, raw in zip(saved['steps'], job.get('steps', [])):
                item.update(states(raw))
            result['jobs'].append(saved)
        artifacts = api(allowed[2], allowed=allowed)
        if type(artifacts.get('total_count')) is not int or not 0 <= artifacts['total_count'] <= 100 or len(artifacts['artifacts']) != artifacts['total_count']:
            raise ValueError('Artifacts exceed limit')
        names = {f'windows-evidence-{run_id}-{attempt}{suffix}' for suffix in
                 ('', '-reused', '-progress-before-dependencies', '-progress-before-tests')}
        names |= {f'windows-tests-{run_id}-{attempt}', f'release-windows-{run_id}',
                  f'release-source-{run_id}', f'source-evidence-{run_id}-{attempt}'}
        for artifact in artifacts['artifacts']:
            if artifact.get('name') not in names: continue
            origin = artifact.get('workflow_run', {})
            if (origin.get('id'), origin.get('head_sha'), origin.get('head_branch')) != (run_id, COMMIT, BRANCH) or not number(artifact.get('id')):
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
