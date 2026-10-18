"""Bounded candidate status, optional test identities and exact obsolete-run cancel."""
import argparse
import ast
from datetime import datetime, timezone
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import subprocess
import sys
import tempfile
import threading
import xml.etree.ElementTree as ET
import zipfile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from scripts.release_receipt import append_receipt, failure_diagnostic
from scripts.release_recovery import STAGES, OUTCOMES
from scripts.release_progress import test_identity
from scripts.release_diagnostics import categories

REPO = 'maximkk123/Felinema-Soft'
BRANCH = 'codex/windows-release-0.9.3'
WORKFLOW = '.github/workflows/desktop.yml'
PACKAGE_BRANCH = 'codex/windows-package-diagnostic-0.9.3'
PACKAGE_WORKFLOW = '.github/workflows/windows-package-diagnostic.yml'
PACKAGE_JOBS = {'started', 'windows', 'receipt'}
PACKAGE_FAILED_RUN = 39089216544
PACKAGE_FAILED_SHA = '1721ce1ab3ecf191c7c558d7a052136485de0d99'
PACKAGE_ARTIFACT_LIMIT = 32 * 1024 * 1024
GUI_LOG_LIMIT = 4 * 1024 * 1024
GUI_LOG_NAMES = ('felinema-gui/logs/desktop.log', 'felinema-gui/logs/desktop-error.log')
STORY_LOG_NAMES = tuple('felinema-story/logs/' + name for name in (
    'desktop.log', 'desktop-error.log', 'worker.log', 'worker-error.log', 'api.log', 'api-error.log'))
STORY_FAILED_RUN = 39090369187
STORY_FAILED_SHA = 'eefd4cfc78db41586ef270382e35218e9bc0e635'
DIAGNOSTIC_RUN = 39090933869
DIAGNOSTIC_SHA = 'a1c399c3cd07a84e5f811daef2ff4bca843a47cd'
DIAGNOSTIC_XML_SHA = 'f3b8dac93d18a1ee946069d0cc736b458916dc0ee8e32bd968c2095c89755634'
DIAGNOSTIC_XML_LIMIT = 16 * 1024 * 1024
CANDIDATE_FAILED_RUN = 39093455923
CANDIDATE_FAILED_SHA = '68557023beda887f8fb6d8117d689bc8acc9bcc0'
DIAGNOSTIC_TRACE_TESTS = {
    'tests/test_local_asr_compute_v7.py::test_shared_slots_serialize_distinct_asr_and_deduplicate_same_audio',
    'tests/test_provider_api.py::test_voice_preview_long_root_passes_short_relative_output_and_renders',
    'tests/test_story_job_revisions_v7.py::test_ready_scene_video_is_playable_during_pause_before_remaining_scenes',
}
OBSOLETE_RUN = 39087515297
OBSOLETE_WINDOWS_JOB = 117558277002
OBSOLETE_SHA = '295dd38ff62b380b492eaf55055fe0522139edfe'
STATUSES = {'queued', 'waiting', 'pending', 'requested', 'in_progress', 'completed', None}
JOBS = {'windows', 'reuse-windows', 'receipt-candidate-start', 'receipt-windows-candidate'}
RELEASE_JOBS = {'source', 'reuse-windows', 'windows', 'publish-source', 'publish-windows', 'receipt-source', 'receipt-windows'}
RECOVERY_BRANCH = 'codex/release-recovery-v093'
RECOVERY_WORKFLOW = '.github/workflows/release-recovery-v093.yml'
RECOVERY_JOBS = {'recover'}
RELEASE_COMMIT = 'e91430de9bfe122479a71285acde046156c83767'
RELEASE_ASSETS = {
    'Felinema-0.9.3-source.zip': 'source', 'Felinema-0.9.3-source.zip.sha256': 'checksum',
    'Felinema-0.9.3-source-tests.xml': 'test_report', 'Felinema-0.9.3-source-manifest.json': 'manifest',
    'Felinema-0.9.3-win32-AMD64.zip': 'portable', 'Felinema-0.9.3-win32-AMD64.zip.sha256': 'checksum',
    'Felinema-0.9.3-Windows-x64-Setup.exe': 'installer', 'Felinema-0.9.3-Windows-x64-Setup.exe.sha256': 'checksum',
    'Felinema-0.9.3-windows-tests.xml': 'test_report', 'Felinema-0.9.3-windows-manifest.json': 'manifest',
}
STAGES = STAGES | {'Install the Windows setup and verify the installed application': 'installer_smoke',
    'Record candidate workflow launch without claiming Windows results': 'candidate_started',
    'Save Windows candidate evidence without publishing a release': 'candidate_receipt',
    'Verify an existing Windows candidate for this exact tag commit': 'reuse_verification',
    'Install local media engines': 'media_dependencies', 'Verify immutable version identity': 'version',
    'Python and real local media checks': 'pytest', 'Verify source API and worker startup': 'api_smoke',
    'Build source archive and bind checks to tag': 'package',
    'Save source check and publication receipt': 'receipt', 'Run actions/upload-artifact@v4': 'upload_artifact',
    'Check out the immutable release source separately': 'checkout',
    'Record and validate both checkout identities': 'version',
    'Install the local voice dependency': 'voice',
    'Install the unchanged source dependency set': 'dependencies',
    'Build the unchanged frontend': 'frontend',
    'Download the pinned dated FFmpeg 8.1 archive': 'ffmpeg_download',
    'Verify exact engine binaries and record their provenance': 'ffmpeg_verification',
    'Run all 2039 source tests with stable media engines': 'pytest',
    'Verify the immutable source API and worker': 'api_smoke',
    'Preserve the source outcome and require a complete passing suite': 'source_verification',
    'Prepare the checked source archive and recovery manifest': 'package',
    'Reuse only the original verified Windows candidate': 'reuse_verification',
    'Publish the checked source preview without replacing assets': 'publish_source',
    'Publish the original checked Windows packages': 'publish_windows',
    'Always record finite recovery outcomes': 'receipt',
    'Verify original recovery artifact and every source and Windows proof': 'reuse_verification',
    'Resume publication of the exact checked source bytes': 'publish_source',
    'Resume publication of the original checked Windows bytes': 'publish_windows',
    'Always record finite resume outcomes': 'receipt'}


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


def source_tests():
    known = set()
    for path in (ROOT / 'tests').rglob('test_*.py'):
        module = ast.parse(path.read_text(encoding='utf-8-sig'))
        for node in module.body:
            parents = [(node, '')] if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) else [(child, node.name + '::') for child in node.body] if isinstance(node, ast.ClassDef) else []
            for item, prefix in parents:
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef)) and item.name.startswith('test_'):
                    known.add(test_identity(path.relative_to(ROOT).as_posix() + '::' + prefix + item.name))
    return known


def pytest_diagnostic(body):
    selected = ready = False
    output = []
    for line in body.splitlines():
        line = re.sub(r'^\d{4}-\d\d-\d\dT[0-9:.]+Z\s+', '', line)
        if line.startswith('##[group]'):
            if selected: break
            selected = bool(re.match(r'^##\[group\]Run uv run --no-sync pytest(?:\s|$)', line))
        elif selected and line == '##[endgroup]':
            ready = True
        elif selected and ready:
            output.append(line)
    failure = ET.Element('failure')
    failure.text = '\n'.join(output)
    return failure_diagnostic(failure)


def parse_test_log(body, known, include_pytest_diagnostic=False):
    body = re.sub(r'\x1b\[[0-?]*[ -/]*[@-~]', '', body)
    counts = {key: 0 for key in ('passed', 'failed', 'error', 'skipped', 'xfail', 'xpass', 'running')}
    recent, failed = [], []
    pattern = r'^(?:\d{4}-\d\d-\d\dT[0-9:.]+Z\s+)?(tests/[A-Za-z0-9_/]+\.py::[A-Za-z_][A-Za-z0-9_]*(?:::[A-Za-z_][A-Za-z0-9_]*)?)(?:\[[^\r\n]*?\])?(?:\s+(PASSED|FAILED|ERROR|SKIPPED|XFAIL|XPASS))?(?:\s+\[\s*\d+%\])?\s*$'
    for line in body.splitlines():
        match = re.fullmatch(pattern, line)
        if not match: continue
        try: ident = test_identity(match[1])
        except ValueError: continue
        if ident not in known: continue
        outcome = (match[2] or 'running').lower()
        counts[outcome] += 1
        if outcome in {'failed', 'error'} and ident not in failed and len(failed) < 20:
            failed.append(ident)
        recent.append({'test': ident, 'outcome': outcome})
        recent = recent[-5:]
    timeout = bool(re.search(r'\+{5,}\s*Timeout\s*\+{5,}|Timeout \(>[^\r\n]*\) from pytest-timeout', body))
    result = {'available': True, 'counts': counts, 'failed_tests': failed,
              'last_tests': recent, 'pytest_timeout_marker': timeout}
    if include_pytest_diagnostic: result['pytest_diagnostic'] = pytest_diagnostic(body)
    return result


def read_test_log(command, include_pytest_diagnostic=False, cli=False):
    try:
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            result = subprocess.run(command, stdout=output, stderr=errors, timeout=30)
            size = output.tell()
            if result.returncode or size > 16 * 1024 * 1024:
                error_size = errors.tell()
                output.seek(max(0, size - 65536))
                errors.seek(max(0, error_size - 65536))
                return {'available': False, 'transport': {
                    'returncode': result.returncode if type(result.returncode) is int and -255 <= result.returncode <= 255 else None,
                    'stdout_bytes': min(size, 16 * 1024 * 1024), 'stderr_bytes': min(error_size, 16 * 1024 * 1024),
                    'categories': categories(output.read(65536) + b'\n' + errors.read(65536))}}
            output.seek(0)
            body = output.read().decode('utf-8', errors='replace')
            if cli:
                rows = [line.split('\t', 2) for line in body.splitlines()]
                body = '\n'.join(row[2] for row in rows if len(row) == 3
                                 and row[0].strip() == 'windows' and row[1].strip() == 'Python checks')
            return parse_test_log(body, source_tests(), include_pytest_diagnostic)
    except (OSError, ValueError, subprocess.SubprocessError): return {'available': False}


def running_tests(job_id, include_pytest_diagnostic=False, fallback_run=None):
    primary = read_test_log(['gh', 'api', f'repos/{REPO}/actions/jobs/{job_id}/logs'], include_pytest_diagnostic)
    run = fallback_run or {}
    if (primary.get('available') or 'http_404' not in primary.get('transport', {}).get('categories', [])
            or job_id != OBSOLETE_WINDOWS_JOB or run.get('id') != OBSOLETE_RUN or run.get('run_attempt') != 1
            or run.get('head_sha') != OBSOLETE_SHA or run.get('status') != 'completed'
            or run.get('head_branch') != BRANCH or run.get('path') != WORKFLOW or run.get('event') != 'push'
            or run.get('head_repository', {}).get('full_name') != REPO): return primary
    fallback = read_test_log(['gh', 'run', 'view', str(OBSOLETE_RUN), '--repo', REPO,
        '--attempt', '1', '--job', str(OBSOLETE_WINDOWS_JOB), '--log'], include_pytest_diagnostic, cli=True)
    if fallback.get('available'):
        return fallback | {'source': 'gh_run_view', 'primary_transport': primary['transport']}
    return primary | {'fallback': fallback}


def cancel_obsolete():
    result = {'run_id': OBSOLETE_RUN, 'attempt': 1, 'commit': OBSOLETE_SHA, 'outcome': 'failed'}
    try:
        run = api(f'repos/{REPO}/actions/runs/{OBSOLETE_RUN}')
        if (run.get('id') != OBSOLETE_RUN or run.get('run_attempt') != 1 or run.get('head_sha') != OBSOLETE_SHA
                or run.get('head_branch') != BRANCH or run.get('path') != WORKFLOW or run.get('event') != 'push'
                or run.get('head_repository', {}).get('full_name') != REPO): return result
        if run.get('status') == 'completed': return result | {'outcome': 'already_completed'}
        if run.get('status') not in {'queued', 'waiting', 'pending', 'requested', 'in_progress'}: return result
        branch = api(f'repos/{REPO}/git/ref/heads/{BRANCH}')
        tip = branch.get('object', {})
        if (branch.get('ref') != 'refs/heads/' + BRANCH or tip.get('type') != 'commit'
                or not re.fullmatch(r'[0-9a-f]{40}', tip.get('sha', ''))): return result
        if tip['sha'] == OBSOLETE_SHA: return result | {'outcome': 'branch_not_advanced'}
        response = subprocess.run(['gh', 'api', '--method', 'POST', f'repos/{REPO}/actions/runs/{OBSOLETE_RUN}/cancel'],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=30)
        if response.returncode == 0: result['outcome'] = 'accepted'
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError): pass
    return result


def snapshot(read_running_tests=False, include_pytest_diagnostic=False, *,
             branch=BRANCH, workflow=WORKFLOW, job_names=JOBS, expected_commit=None):
    result = {'schema': 1, 'branch': branch, 'observed_at': datetime.now(timezone.utc).isoformat(), 'runs': []}
    try:
        workflow_name = workflow.rsplit('/', 1)[-1]
        if expected_commit is not None and not re.fullmatch(r'[0-9a-f]{40}', expected_commit):
            raise ValueError('invalid_expected_commit')
        query = f'branch={branch}&event=push&per_page=5' + (f'&head_sha={expected_commit}' if expected_commit else '')
        runs = api(f'repos/{REPO}/actions/workflows/{workflow_name}/runs?{query}')['workflow_runs']
        for run in runs[:5]:
            if (run.get('head_branch') != branch or run.get('event') != 'push' or run.get('path') != workflow
                    or run.get('head_repository', {}).get('full_name') != REPO
                    or (expected_commit is not None and run.get('head_sha') != expected_commit)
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
                    if job.get('name') not in job_names or job.get('run_id') != ident or job.get('head_sha') != run['head_sha'] or not number(job.get('id')): continue
                    saved = {**states(job), 'id': job['id'], 'name': job['name'],
                        'runner_assigned': number(job.get('runner_id')), 'steps': [
                            {**states(step), 'number': step['number'], 'stage': STAGES.get(step.get('name'), 'other')}
                            for step in job.get('steps', [])[:100] if number(step.get('number'))]}
                    if (read_running_tests and branch == BRANCH and workflow == WORKFLOW
                            and job['name'] == 'windows' and job.get('status') in {'in_progress', 'completed'}):
                        saved['test_log'] = running_tests(job['id'], include_pytest_diagnostic=include_pytest_diagnostic,
                            fallback_run=run if job.get('status') == 'completed' else None)
                    record['jobs'].append(saved)
            except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError): record['jobs_error'] = 'metadata_unavailable'
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError): result['runs_error'] = 'metadata_unavailable'
    return result


def release_tag_snapshot(tag):
    result = {'tag': tag, 'available': False, 'runs': []}
    if tag != 'v0.9.3':
        return result | {'reason': 'unsupported_release_tag'}
    try:
        reference = api(f'repos/{REPO}/git/ref/tags/{tag}')
        target = reference.get('object', {})
        if (reference.get('ref') != f'refs/tags/{tag}' or target.get('type') not in {'commit', 'tag'}
                or not re.fullmatch(r'[0-9a-f]{40}', target.get('sha', ''))):
            raise ValueError('invalid_tag_identity')
        if target['type'] == 'tag':
            annotation = api(f'repos/{REPO}/git/tags/{target["sha"]}')
            if annotation.get('sha') != target['sha'] or annotation.get('tag') != tag:
                raise ValueError('invalid_tag_identity')
            target = annotation.get('object', {})
        if target.get('type') != 'commit' or not re.fullmatch(r'[0-9a-f]{40}', target.get('sha', '')):
            raise ValueError('invalid_tag_commit')
        observed = snapshot(branch=tag, workflow=WORKFLOW, job_names=RELEASE_JOBS, expected_commit=target['sha'])
        return result | observed | {'available': 'runs_error' not in observed, 'commit': target['sha']}
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        return result | {'reason': 'tag_unavailable_or_invalid'}


def download_package_artifact(artifact_id):
    command = ['gh', 'api', f'repos/{REPO}/actions/artifacts/{artifact_id}/zip']
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        deadline = threading.Timer(30, process.kill)
        deadline.start()
        try:
            chunks, size = [], 0
            while chunk := process.stdout.read(min(65536, PACKAGE_ARTIFACT_LIMIT + 1 - size)):
                size += len(chunk)
                if size > PACKAGE_ARTIFACT_LIMIT:
                    raise ValueError('artifact_too_large')
                chunks.append(chunk)
            if process.wait(timeout=5) != 0:
                raise ValueError('artifact_download_failed')
            return b''.join(chunks)
        finally:
            deadline.cancel()
            if process.poll() is None:
                process.kill()
                process.wait(timeout=5)


def diagnostic_excerpt(content, limit):
    lines = []
    for line in content[-65536:].splitlines():
        failure = ET.Element('failure')
        failure.text = line
        lines.append(failure_diagnostic(failure))
    return '\n'.join(lines)[-limit:]


def gui_log_tails(body, names=GUI_LOG_NAMES, diagnostic_limit=2000):
    if len(body) > PACKAGE_ARTIFACT_LIMIT:
        raise ValueError('artifact_too_large')
    output = []
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        if len(archive.infolist()) > 1000:
            raise ValueError('too_many_entries')
        for name in names:
            matches = [entry for entry in archive.infolist()
                       if entry.filename == name or entry.filename.endswith('/' + name)]
            if not matches:
                output.append({'name': name, 'status': 'missing'})
                continue
            if len(matches) != 1:
                raise ValueError('duplicate_log')
            entry = matches[0]
            path = PurePosixPath(entry.filename)
            if (entry.is_dir() or path.is_absolute() or '..' in path.parts or '\\' in entry.filename
                    or (entry.external_attr >> 16) & 0o170000 == 0o120000
                    or not 0 <= entry.file_size <= GUI_LOG_LIMIT):
                raise ValueError('invalid_log_entry')
            with archive.open(entry) as stream:
                content = stream.read(GUI_LOG_LIMIT + 1)
            if len(content) != entry.file_size or len(content) > GUI_LOG_LIMIT:
                raise ValueError('invalid_log_size')
            output.append({'name': name, 'status': 'read', 'size_bytes': len(content),
                           'sha256': hashlib.sha256(content).hexdigest(),
                           'diagnostic': diagnostic_excerpt(content[-65536:].decode('utf-8-sig', errors='replace'), diagnostic_limit)})
    return output


def package_log_failure(run_id, commit, names, *, branch=PACKAGE_BRANCH,
                        workflow=PACKAGE_WORKFLOW, artifact_prefix='windows-package-diagnostic', reader=None):
    result = {'run_id': run_id, 'attempt': 1, 'commit': commit, 'available': False}
    try:
        run = api(f'repos/{REPO}/actions/runs/{run_id}/attempts/1')
        if (run.get('id') != run_id or run.get('run_attempt') != 1
                or run.get('head_sha') != commit or run.get('head_branch') != branch
                or run.get('path') != workflow or run.get('event') != 'push'
                or run.get('head_repository', {}).get('full_name') != REPO
                or run.get('status') != 'completed' or run.get('conclusion') != 'failure'):
            return result | {'reason': 'run_identity_mismatch'}
        artifacts = api(f'repos/{REPO}/actions/runs/{run_id}/artifacts?per_page=100')
        name = f'{artifact_prefix}-{run_id}-1'
        matches = [item for item in artifacts['artifacts'] if item.get('name') == name]
        if artifacts.get('total_count', 101) > 100 or len(matches) != 1:
            return result | {'reason': 'artifact_identity_mismatch'}
        artifact = matches[0]
        origin = artifact.get('workflow_run', {})
        if (artifact.get('expired') is not False
                or datetime.fromisoformat(artifact['expires_at'].replace('Z', '+00:00')) <= datetime.now(timezone.utc)
                or origin.get('id') != run_id or origin.get('head_sha') != commit
                or origin.get('head_branch') != branch or not number(artifact.get('id'))
                or not re.fullmatch(r'sha256:[0-9a-f]{64}', artifact.get('digest', ''))
                or type(artifact.get('size_in_bytes')) is not int
                or not 0 < artifact['size_in_bytes']):
            return result | {'reason': 'artifact_identity_mismatch'}
        result |= {'artifact_id': artifact['id'], 'artifact_sha256': artifact['digest'][7:],
                   'artifact_size_bytes': artifact['size_in_bytes']}
        if artifact['size_in_bytes'] > PACKAGE_ARTIFACT_LIMIT:
            return result | {'reason': 'artifact_size_exceeds_limit'}
        body = download_package_artifact(artifact['id'])
        digest = hashlib.sha256(body).hexdigest()
        if len(body) > PACKAGE_ARTIFACT_LIMIT or digest != artifact['digest'][7:]:
            return result | {'reason': 'artifact_digest_or_size_mismatch'}
        inspection = reader(body) if reader is not None else {'files': gui_log_tails(body, names)}
        return result | {'available': True, 'artifact_id': artifact['id'], 'artifact_sha256': digest,
                         'archive_bytes': len(body)} | inspection
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError, zipfile.BadZipFile, ET.ParseError) as error:
        allowed = {'artifact_too_large', 'artifact_download_failed', 'invalid_xml_entry_count', 'invalid_xml_entry',
                   'invalid_xml_bytes', 'invalid_test_count', 'invalid_failure_count', 'invalid_test_classname',
                   'Invalid test source identity', 'too_many_error_summaries', 'diagnostic_counts_mismatch'}
        detail = str(error) if isinstance(error, ValueError) and str(error) in allowed else (
            'xml_parse_error' if isinstance(error, ET.ParseError) else 'unavailable_or_invalid')
        return result | {'reason': 'artifact_unavailable_or_invalid', 'detail': detail}


def diagnostic_xml_failures(body, include_traces=False, *, candidate=False):
    name = 'windows-tests.xml' if candidate else 'selected-tests.xml'
    with zipfile.ZipFile(io.BytesIO(body)) as archive:
        entries = archive.infolist()
        matches = [entry for entry in entries if PurePosixPath(entry.filename).name == name]
        if not matches and candidate and len(entries) <= 1000:
            return {'report': {'name': name, 'status': 'missing'}, 'complete_failure_summary': False}
        if len(entries) > 1000 or len(matches) != 1:
            raise ValueError('invalid_xml_entry_count')
        entry = matches[0]
        path = PurePosixPath(entry.filename)
        if (entry.is_dir() or path.is_absolute() or '..' in path.parts or '\\' in entry.filename
                or (entry.external_attr >> 16) & 0o170000 == 0o120000
                or not 0 < entry.file_size <= DIAGNOSTIC_XML_LIMIT):
            raise ValueError('invalid_xml_entry')
        with archive.open(entry) as stream:
            content = stream.read(DIAGNOSTIC_XML_LIMIT + 1)
    digest = hashlib.sha256(content).hexdigest()
    if (len(content) != entry.file_size or len(content) > DIAGNOSTIC_XML_LIMIT
            or (not candidate and digest != DIAGNOSTIC_XML_SHA) or b'<!DOCTYPE' in content or b'<!ENTITY' in content):
        raise ValueError('invalid_xml_bytes')
    cases = list(ET.fromstring(content).iter('testcase'))
    if not 0 < len(cases) <= 10000:
        raise ValueError('invalid_test_count')
    identities, summaries, counts = {}, {}, {'tests': len(cases), 'failures': 0, 'skipped': 0}
    error_nodes = 0
    traces = {}
    for case in cases:
        counts['skipped'] += case.find('skipped') is not None
        errors = [node for node in case if node.tag in {'failure', 'error'}]
        if not errors:
            continue
        counts['failures'] += 1
        error_nodes += len(errors)
        if counts['failures'] > 1000 or len(errors) > 16 or error_nodes > 4000:
            raise ValueError('invalid_failure_count')
        match = re.fullmatch(r'(tests(?:\.[A-Za-z_][A-Za-z0-9_]*)*\.test_[A-Za-z0-9_]+)(?:\.([A-Za-z_][A-Za-z0-9_]*))?', case.get('classname', ''))
        if not match:
            raise ValueError('invalid_test_classname')
        nodeid = match[1].replace('.', '/') + '.py::' + (match[2] + '::' if match[2] else '') + case.get('name', '')
        identity = test_identity(nodeid)
        record = identities.setdefault(identity, {'test': identity, 'count': 0, 'summary_ids': []})
        record['count'] += 1
        for error in errors:
            failure = ET.Element('failure')
            failure.text = (error.get('message') or error.text or '')[-65536:]
            diagnostic = failure_diagnostic(failure)
            if diagnostic not in summaries:
                if len(summaries) >= 512:
                    raise ValueError('too_many_error_summaries')
                summaries[diagnostic] = {'id': len(summaries), 'count': 0, 'diagnostic': diagnostic}
            summary = summaries[diagnostic]
            summary['count'] += 1
            if summary['id'] not in record['summary_ids']:
                record['summary_ids'].append(summary['id'])
            if include_traces and ((candidate and counts['failures'] <= 20)
                                   or (not candidate and identity in DIAGNOSTIC_TRACE_TESTS)):
                trace = '\n'.join(filter(None, (error.get('message', ''), error.text or '')))
                traces[identity] = diagnostic_excerpt(traces.get(identity, '') + '\n' + trace, 6000)
    if not candidate and counts != {'tests': 2030, 'failures': 179, 'skipped': 4}:
        raise ValueError('diagnostic_counts_mismatch')
    result = {'report': {'name': name, 'sha256': digest, 'size_bytes': len(content), **counts},
            'complete_failure_summary': True, 'error_nodes': error_nodes, 'failed_tests': list(identities.values()),
            'error_summaries': list(summaries.values())}
    if include_traces:
        result['failure_traces'] = [{'test': identity, 'diagnostic': traces[identity]} for identity in sorted(traces)]
        if candidate: result['failure_traces_truncated'] = counts['failures'] > 20
    if candidate:
        result['expected_tests'] = 2038
        result['expected_test_count_matches'] = counts['tests'] == 2038
    return result


def full_diagnostic_failures(include_traces=False):
    return package_log_failure(DIAGNOSTIC_RUN, DIAGNOSTIC_SHA, (),
        branch='codex/windows-diagnostic-0.9.3', workflow='.github/workflows/windows-diagnostic.yml',
        artifact_prefix='windows-diagnostic', reader=lambda body: diagnostic_xml_failures(body, include_traces))


def candidate_test_failure():
    def inspect(body):
        result = {'files': gui_log_tails(body, ('windows-tests.log', 'windows-test-supervisor.json'), diagnostic_limit=8000)}
        try:
            return result | diagnostic_xml_failures(body, include_traces=True, candidate=True)
        except (ValueError, ET.ParseError, zipfile.BadZipFile):
            return result | {'report': {'name': 'windows-tests.xml', 'status': 'invalid'}, 'complete_failure_summary': False}
    return package_log_failure(CANDIDATE_FAILED_RUN, CANDIDATE_FAILED_SHA, (),
        branch=BRANCH, workflow=WORKFLOW, artifact_prefix='windows-tests', reader=inspect)


def package_gui_failure():
    return package_log_failure(PACKAGE_FAILED_RUN, PACKAGE_FAILED_SHA, GUI_LOG_NAMES)


def package_gui_annotations():
    job_id = 117562132034
    result = {'run_id': PACKAGE_FAILED_RUN, 'attempt': 1, 'job_id': job_id, 'available': False}
    try:
        run = api(f'repos/{REPO}/actions/runs/{PACKAGE_FAILED_RUN}/attempts/1')
        if (run.get('id') != PACKAGE_FAILED_RUN or run.get('run_attempt') != 1
                or run.get('head_sha') != PACKAGE_FAILED_SHA or run.get('head_branch') != PACKAGE_BRANCH
                or run.get('path') != PACKAGE_WORKFLOW or run.get('event') != 'push'
                or run.get('head_repository', {}).get('full_name') != REPO
                or run.get('status') != 'completed' or run.get('conclusion') != 'failure'):
            return result | {'reason': 'run_identity_mismatch'}
        job = api(f'repos/{REPO}/actions/jobs/{job_id}')
        match = re.fullmatch(r'https://api\.github\.com/repos/' + re.escape(REPO)
                             + r'/check-runs/([1-9][0-9]{0,29})', job.get('check_run_url', ''))
        if (job.get('id') != job_id or job.get('run_id') != PACKAGE_FAILED_RUN
                or job.get('head_sha') != PACKAGE_FAILED_SHA or job.get('name') != 'windows'
                or job.get('status') != 'completed' or job.get('conclusion') != 'failure' or not match
                or not any(STAGES.get(step.get('name')) == 'gui_smoke' and step.get('conclusion') == 'failure'
                           for step in job.get('steps', [])[:100])):
            return result | {'reason': 'job_identity_mismatch'}
        rows = api(f'repos/{REPO}/check-runs/{match[1]}/annotations?per_page=100')
        if not isinstance(rows, list) or len(rows) > 100:
            return result | {'reason': 'annotations_invalid'}
        messages = []
        for row in rows:
            if row.get('annotation_level') != 'failure' or not isinstance(row.get('message'), str): continue
            failure = ET.Element('failure')
            failure.text = row['message'][-65536:]
            messages.append(failure_diagnostic(failure))
            if len(messages) == 5: break
        return result | {'available': True, 'check_run_id': int(match[1]), 'messages': messages}
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        return result | {'reason': 'annotations_unavailable'}


def published_release_snapshot(include_drafts=False):
    tag = 'v0.9.3'
    result = {'tag': tag, 'commit': RELEASE_COMMIT, 'available': False, 'complete': False}
    try:
        reference = api(f'repos/{REPO}/git/ref/tags/{tag}')
        target = reference.get('object', {})
        if (reference.get('ref') != f'refs/tags/{tag}' or target.get('type') not in {'tag', 'commit'}
                or not re.fullmatch(r'[0-9a-f]{40}', target.get('sha', ''))):
            return result | {'reason': 'tag_identity_mismatch'}
        if target['type'] == 'tag':
            annotation = api(f'repos/{REPO}/git/tags/{target["sha"]}')
            if annotation.get('sha') != target['sha'] or annotation.get('tag') != tag:
                return result | {'reason': 'tag_identity_mismatch'}
            target = annotation.get('object', {})
        if target.get('type') != 'commit' or target.get('sha') != RELEASE_COMMIT:
            return result | {'reason': 'tag_commit_mismatch'}
        if include_drafts:
            releases = api(f'repos/{REPO}/releases?per_page=100')
            if not isinstance(releases, list) or len(releases) > 100:
                return result | {'reason': 'release_list_invalid'}
            matches = [row for row in releases if row.get('tag_name') == tag]
            if len(matches) != 1:
                return result | {'reason': 'release_absent_or_ambiguous', 'matching_releases': min(len(matches), 2)}
            release = matches[0]
        else:
            release = api(f'repos/{REPO}/releases/tags/{tag}')
        url = f'https://github.com/{REPO}/releases/tag/{tag}'
        if (release.get('tag_name') != tag or (release.get('html_url') != url and not include_drafts)
                or type(release.get('draft')) is not bool or (release['draft'] and not include_drafts)
                or type(release.get('prerelease')) is not bool or (not release['prerelease'] and not include_drafts)
                or not number(release.get('id'))):
            return result | {'reason': 'release_identity_or_visibility_mismatch'}
        rows = api(f'repos/{REPO}/releases/{release["id"]}/assets?per_page=100')
        if not isinstance(rows, list) or len(rows) > 10:
            return result | {'reason': 'asset_set_mismatch'}
        assets, seen = [], set()
        for row in rows:
            name = row.get('name')
            if name not in RELEASE_ASSETS or name in seen or not number(row.get('id')):
                return result | {'reason': 'asset_identity_mismatch'}
            seen.add(name)
            download = f'https://github.com/{REPO}/releases/download/{tag}/{name}'
            if ((row.get('browser_download_url') != download and not include_drafts)
                    or row.get('url') != f'https://api.github.com/repos/{REPO}/releases/assets/{row["id"]}'):
                return result | {'reason': 'asset_url_mismatch'}
            size = row.get('size')
            digest = row.get('digest')
            assets.append({'name': name, 'kind': RELEASE_ASSETS[name], 'id': row['id'],
                'bytes': size if type(size) is int and 0 < size <= 10 * 1024**3 else None,
                'sha256': digest[7:] if isinstance(digest, str) and re.fullmatch(r'sha256:[0-9a-f]{64}', digest) else None,
                'state': row.get('state') if row.get('state') in {'uploaded', 'open', 'starter'} else 'unknown',
                'download_url': download if row.get('browser_download_url') == download else None})
        complete = (not release['draft'] and release['prerelease'] and release.get('html_url') == url
                    and seen == set(RELEASE_ASSETS)
                    and all(row['state'] == 'uploaded' and row['bytes'] and row['sha256'] and row['download_url'] for row in assets))
        return result | {'available': True, 'complete': bool(complete), 'release_id': release['id'],
                         'release_url': url, 'canonical_url': release.get('html_url') == url,
                         'prerelease': release['prerelease'], 'draft': release['draft'],
                         'published_at': timestamp(release.get('published_at')), 'assets': sorted(assets, key=lambda row: row['name'])}
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        return result | {'reason': 'metadata_unavailable'}


def publication_step_diagnostic(body):
    selected = ready = False
    lines = []
    for line in body.splitlines():
        line = re.sub(r'^\d{4}-\d\d-\d\dT[0-9:.]+Z\s+', '', line)
        if line.startswith('##[group]'):
            if selected: break
            selected = bool(re.match(r'^##\[group\]Run python scripts/release_recovery_v093.py --stage publish-source(?:\s|$)', line))
        elif selected and line == '##[endgroup]':
            ready = True
        elif selected and ready:
            lines.append(line)
    scoped = '\n'.join(lines)
    return {'step_found': selected and ready, 'categories': categories(scoped),
            'diagnostic': diagnostic_excerpt(scoped, 4000)}


def recovery_publication_failure():
    run_id, job_id = 39100386037, 117595279259
    commit = '5a00fd9d1361dcb34fdab02b4e011bdd80cf6df9'
    result = {'run_id': run_id, 'attempt': 1, 'job_id': job_id, 'commit': commit, 'available': False}
    try:
        run = api(f'repos/{REPO}/actions/runs/{run_id}/attempts/1')
        if (run.get('id') != run_id or run.get('run_attempt') != 1 or run.get('head_sha') != commit
                or run.get('head_branch') != RECOVERY_BRANCH or run.get('path') != RECOVERY_WORKFLOW
                or run.get('event') != 'push' or run.get('head_repository', {}).get('full_name') != REPO
                or run.get('status') != 'completed' or run.get('conclusion') != 'failure'):
            return result | {'reason': 'run_identity_mismatch'}
        job = api(f'repos/{REPO}/actions/jobs/{job_id}')
        if (job.get('id') != job_id or job.get('run_id') != run_id or job.get('head_sha') != commit
                or job.get('name') != 'recover' or job.get('status') != 'completed'
                or job.get('conclusion') != 'failure'
                or not any(STAGES.get(row.get('name')) == 'publish_source' and row.get('conclusion') == 'failure'
                           for row in job.get('steps', [])[:100])):
            return result | {'reason': 'job_identity_mismatch'}
        rows = api(f'repos/{REPO}/actions/runs/{run_id}/artifacts?per_page=100')
        name = f'release-recovery-v093-{run_id}-1'
        matches = [row for row in rows['artifacts'] if row.get('name') == name]
        if rows.get('total_count', 101) > 100 or len(matches) != 1:
            return result | {'reason': 'artifact_identity_mismatch'}
        artifact = matches[0]
        origin = artifact.get('workflow_run', {})
        if (origin.get('id') != run_id or origin.get('head_sha') != commit or origin.get('head_branch') != RECOVERY_BRANCH
                or not number(artifact.get('id')) or artifact.get('expired') is not False
                or datetime.fromisoformat(artifact['expires_at'].replace('Z', '+00:00')) <= datetime.now(timezone.utc)
                or not re.fullmatch(r'sha256:[0-9a-f]{64}', artifact.get('digest', ''))
                or type(artifact.get('size_in_bytes')) is not int or not 0 < artifact['size_in_bytes'] <= 10 * 1024**3):
            return result | {'reason': 'artifact_identity_mismatch'}
        result |= {'available': True, 'artifact': {'id': artifact['id'], 'name': name, 'sha256': artifact['digest'][7:],
            'bytes': artifact['size_in_bytes'], 'expired': False, 'expires_at': timestamp(artifact['expires_at'])},
            'release': published_release_snapshot(include_drafts=True)}
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            response = subprocess.run(['gh', 'api', f'repos/{REPO}/actions/jobs/{job_id}/logs'],
                                      stdout=output, stderr=errors, timeout=30)
            size = output.tell()
            if response.returncode or size > 16 * 1024**2:
                errors.seek(0)
                return result | {'log': {'available': False, 'reason': 'logs_unavailable', 'categories': categories(errors.read(65536))}}
            output.seek(0)
            return result | {'log': {'available': True, 'bytes': size,
                **publication_step_diagnostic(output.read().decode('utf-8', errors='replace'))}}
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        return result | {'reason': 'metadata_or_logs_unavailable'}


def failed_source_engine():
    run_id, job_id = 39098213030, 117588936057
    commit = 'e91430de9bfe122479a71285acde046156c83767'
    result = {'run_id': run_id, 'attempt': 1, 'job_id': job_id, 'commit': commit, 'available': False}
    try:
        run = api(f'repos/{REPO}/actions/runs/{run_id}/attempts/1')
        if (run.get('id') != run_id or run.get('run_attempt') != 1 or run.get('head_sha') != commit
                or run.get('head_branch') != 'v0.9.3' or run.get('path') != WORKFLOW
                or run.get('event') != 'push' or run.get('head_repository', {}).get('full_name') != REPO
                or run.get('status') != 'completed' or run.get('conclusion') != 'failure'):
            return result | {'reason': 'run_identity_mismatch'}
        job = api(f'repos/{REPO}/actions/jobs/{job_id}')
        if (job.get('id') != job_id or job.get('run_id') != run_id or job.get('head_sha') != commit
                or job.get('name') != 'source' or job.get('status') != 'completed'
                or job.get('conclusion') != 'failure'):
            return result | {'reason': 'job_identity_mismatch'}
        with tempfile.TemporaryFile() as output, tempfile.TemporaryFile() as errors:
            response = subprocess.run(['gh', 'api', f'repos/{REPO}/actions/jobs/{job_id}/logs'],
                                      stdout=output, stderr=errors, timeout=30)
            size = output.tell()
            if response.returncode or size > 16 * 1024 * 1024:
                errors.seek(0)
                return result | {'reason': 'logs_unavailable', 'categories': categories(errors.read(65536))}
            output.seek(0)
            body = output.read().decode('utf-8', errors='replace')
        apt = sorted(set(re.findall(r'Setting up ffmpeg \(([0-9][A-Za-z0-9.+:~_-]{0,79})\)', body)))[:5]
        binary = sorted(set(re.findall(r'ffmpeg version ([0-9nN][A-Za-z0-9.+:~_-]{0,79})(?:\s|$)', body)))[:5]
        return result | {'available': True, 'log_bytes': size, 'apt_versions': apt, 'binary_versions': binary}
    except (ValueError, KeyError, TypeError, OSError, subprocess.SubprocessError):
        return result | {'reason': 'metadata_or_logs_unavailable'}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--read-running-tests', action='store_true')
    parser.add_argument('--include-pytest-diagnostic', action='store_true')
    parser.add_argument('--cancel-obsolete', action='store_true')
    parser.add_argument('--read-package-gui-failure', action='store_true')
    parser.add_argument('--read-package-gui-annotations', action='store_true')
    parser.add_argument('--read-package-story-failure', action='store_true')
    parser.add_argument('--read-full-diagnostic-failures', action='store_true')
    parser.add_argument('--read-full-diagnostic-traces', action='store_true')
    parser.add_argument('--read-candidate-test-failure', action='store_true')
    parser.add_argument('--include-release-tag', choices=['v0.9.3'])
    parser.add_argument('--read-failed-source-engine', action='store_true')
    parser.add_argument('--include-release-recovery', metavar='COMMIT')
    parser.add_argument('--include-published-release', action='store_true')
    parser.add_argument('--read-recovery-publication-failure', action='store_true')
    parser.add_argument('--include-draft-release', action='store_true')
    args = parser.parse_args()
    run, attempt = os.environ['GITHUB_RUN_ID'], os.environ['GITHUB_RUN_ATTEMPT']
    if (os.environ.get('GITHUB_REPOSITORY') != REPO or os.environ.get('GITHUB_REF_NAME') != 'codex/release-status-0.9.3'
            or not re.fullmatch(r'[1-9][0-9]{0,29}', run) or not re.fullmatch(r'[1-9][0-9]{0,5}', attempt)):
        raise ValueError('Invalid diagnostic identity')
    result = snapshot(args.read_running_tests, include_pytest_diagnostic=args.include_pytest_diagnostic)
    result['package_diagnostic'] = snapshot(branch=PACKAGE_BRANCH, workflow=PACKAGE_WORKFLOW, job_names=PACKAGE_JOBS)
    if args.include_release_tag: result['release_tag'] = release_tag_snapshot(args.include_release_tag)
    if args.read_failed_source_engine: result['failed_source_engine'] = failed_source_engine()
    if args.include_release_recovery:
        result['release_recovery'] = snapshot(branch=RECOVERY_BRANCH, workflow=RECOVERY_WORKFLOW,
            job_names=RECOVERY_JOBS, expected_commit=args.include_release_recovery)
    if args.include_published_release: result['published_release'] = published_release_snapshot()
    if args.read_recovery_publication_failure: result['recovery_publication_failure'] = recovery_publication_failure()
    if args.include_draft_release: result['draft_release'] = published_release_snapshot(include_drafts=True)
    if args.read_package_gui_failure: result['package_gui_failure'] = package_gui_failure()
    if args.read_package_gui_annotations: result['package_gui_annotations'] = package_gui_annotations()
    if args.read_package_story_failure:
        result['package_story_failure'] = package_log_failure(STORY_FAILED_RUN, STORY_FAILED_SHA, STORY_LOG_NAMES)
    if args.read_full_diagnostic_failures or args.read_full_diagnostic_traces:
        result['full_diagnostic_failures'] = full_diagnostic_failures(args.read_full_diagnostic_traces)
    if args.read_candidate_test_failure: result['candidate_test_failure'] = candidate_test_failure()
    if args.cancel_obsolete: result['obsolete_cancellation'] = cancel_obsolete()
    result['diagnostic_url'] = f'https://github.com/{REPO}/actions/runs/{run}/attempts/{attempt}'
    append_receipt(ROOT, f'status/windows-0.9.3/{run}-{attempt}.json', result)
    print('Saved bounded candidate status snapshot.')


if __name__ == '__main__': main()
