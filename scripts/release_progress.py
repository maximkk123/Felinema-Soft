"""Record finite CI stage outcomes and timing, without collecting environment/logs."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import re
import subprocess

TEST_FIELDS = {'schema', 'kind', 'ref_name', 'commit', 'run_id', 'run_attempt',
               'updated_utc', 'state', 'current', 'last_report', 'completed', 'collected', 'failures', 'exit_code'}
_pytest_progress = None

PHASES = ('before-dependencies', 'before-tests', 'after-checks')
STEPS = ('checkout', 'python', 'node', 'uv', 'dependencies', 'version', 'frontend',
         'ffmpeg', 'voice', 'pytest', 'package', 'api_smoke', 'gui_smoke', 'story_smoke', 'prepare_artifacts')
OUTCOMES = ('success', 'failure', 'cancelled', 'skipped', 'not_reached')
FIELDS = {'schema', 'kind', 'phase', 'ref_name', 'commit', 'run_id', 'run_attempt',
          'created_utc', 'started_utc', 'elapsed_seconds', 'steps'}


def utc(value):
    if not isinstance(value, str) or len(value) > 40:
        raise ValueError('Invalid checkpoint timestamp')
    result = datetime.fromisoformat(value)
    if result.tzinfo != timezone.utc:
        raise ValueError('Checkpoint timestamp must be UTC')
    return result


def validate(data):
    if not isinstance(data, dict) or set(data) != FIELDS or data['schema'] != 1:
        raise ValueError('Invalid checkpoint schema')
    if data['kind'] not in ('windows', 'source') or data['phase'] not in PHASES:
        raise ValueError('Invalid checkpoint stage')
    patterns = {'ref_name': r'[A-Za-z0-9][A-Za-z0-9._/-]{0,199}', 'commit': r'[0-9a-f]{40}',
                'run_id': r'[1-9][0-9]{0,29}', 'run_attempt': r'[1-9][0-9]{0,5}'}
    for key, pattern in patterns.items():
        if not isinstance(data[key], str) or not re.fullmatch(pattern, data[key]):
            raise ValueError('Invalid checkpoint identity')
    if not isinstance(data['steps'], dict) or set(data['steps']) != set(STEPS) or any(
            value not in OUTCOMES for value in data['steps'].values()):
        raise ValueError('Invalid checkpoint outcome')
    created = utc(data['created_utc'])
    if data['started_utc'] is None:
        if data['elapsed_seconds'] is not None:
            raise ValueError('Unknown start cannot have measured elapsed time')
    else:
        delta = (created - utc(data['started_utc'])).total_seconds()
        elapsed = data['elapsed_seconds']
        if isinstance(elapsed, bool) or not isinstance(elapsed, (int, float)) or not math.isfinite(elapsed) or delta < 0 or abs(elapsed-delta) > .001:
            raise ValueError('Checkpoint elapsed time does not match timestamps')
    return data


def record(directory: Path, phase: str, kind: str, identity: dict, outcomes: dict, now=None):
    now = (now or datetime.now(timezone.utc)).replace(microsecond=0)
    initial = directory / (kind + '-progress-before-dependencies.json')
    started = now.isoformat() if phase == 'before-dependencies' else None
    if phase != 'before-dependencies' and initial.is_file():
        first = validate(json.loads(initial.read_text(encoding='utf-8')))
        if any(first[key] != identity[key] for key in ('ref_name', 'commit', 'run_id', 'run_attempt')):
            raise ValueError('Checkpoint identity changed within a job')
        started = first['started_utc']
    data = validate({'schema': 1, 'kind': kind, 'phase': phase, **identity,
        'created_utc': now.isoformat(), 'started_utc': started,
        'elapsed_seconds': (now-utc(started)).total_seconds() if started else None,
        'steps': {key: outcomes.get(key) or 'not_reached' for key in STEPS}})
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / (kind + '-progress-' + phase + '.json')
    if path.exists():
        raise ValueError('Checkpoint already exists; it is not overwritten')
    path.write_text(json.dumps(data, sort_keys=True, indent=2)+'\n', encoding='utf-8')
    return path


def summarize(evidence: Path, *, kind: str, tag: str, commit: str, run: str):
    result = {'checkpoints': [], 'rejected': 0}
    seen = set()
    for path in sorted(evidence.rglob(kind + '-progress-*.json'))[:64]:
        try:
            if path.stat().st_size > 65536:
                raise ValueError('Checkpoint too large')
            data = validate(json.loads(path.read_text(encoding='utf-8')))
            if (data['kind'], data['ref_name'], data['commit'], data['run_id']) != (kind, tag, commit, run):
                raise ValueError('Unrelated checkpoint')
            key = json.dumps(data, sort_keys=True)
            if key not in seen:
                result['checkpoints'].append(data)
                seen.add(key)
        except (OSError, ValueError, TypeError, KeyError):
            # Never copy rejected free-form content into a public receipt.
            result['rejected'] += 1
    result['checkpoints'].sort(key=lambda row: (int(row['run_attempt']), row['created_utc'], PHASES.index(row['phase'])))
    return result


def test_identity(nodeid):
    # Parameter representations can contain arbitrary fixture data. Only source
    # file/class/function identifiers are needed to locate a stalled test.
    identifier = nodeid.partition('[')[0]
    parts = identifier.split('::')
    if (len(parts) not in (2, 3) or not re.fullmatch(r'tests/(?:[A-Za-z0-9_]+/)*test_[A-Za-z0-9_]+\.py', parts[0])
            or any(not re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', part) for part in parts[1:])):
        raise ValueError('Invalid test source identity')
    return identifier


def validate_test_progress(data):
    if not isinstance(data, dict) or set(data) != TEST_FIELDS or data['schema'] != 1 or data['kind'] != 'windows':
        raise ValueError('Invalid test progress schema')
    patterns = {'ref_name': r'[A-Za-z0-9][A-Za-z0-9._/-]{0,199}', 'commit': r'[0-9a-f]{40}',
                'run_id': r'[1-9][0-9]{0,29}', 'run_attempt': r'[1-9][0-9]{0,5}'}
    for key, pattern in patterns.items():
        if not isinstance(data[key], str) or not re.fullmatch(pattern, data[key]):
            raise ValueError('Invalid test progress identity')
    utc(data['updated_utc'])
    if data['state'] not in ('collecting', 'running', 'between_tests', 'finished'):
        raise ValueError('Invalid test progress state')
    if data['current'] is not None and (not isinstance(data['current'], str) or test_identity(data['current']) != data['current']):
        raise ValueError('Invalid current test')
    if data['last_report'] not in (None, 'setup', 'call', 'teardown'):
        raise ValueError('Invalid test report phase')
    for field in ('completed', 'collected'):
        if type(data[field]) is not int or not 0 <= data[field] <= 100000:
            raise ValueError('Invalid test progress count')
    if not isinstance(data['failures'], list) or len(data['failures']) > 20 or any(
            not isinstance(item, str) or test_identity(item) != item for item in data['failures']):
        raise ValueError('Invalid failed test identities')
    if data['exit_code'] is not None and (type(data['exit_code']) is not int or not 0 <= data['exit_code'] <= 5):
        raise ValueError('Invalid pytest exit code')
    if (data['state'] == 'finished') != (data['exit_code'] is not None):
        raise ValueError('Test completion must include the actual exit code')
    return data


class PytestProgress:
    """Durable bounded identity survives pytest-timeout's Windows os._exit."""
    def __init__(self, path, identity):
        self.path = Path(path)
        self.data = {'schema': 1, 'kind': 'windows', **identity, 'updated_utc': '',
                     'state': 'collecting', 'current': None, 'last_report': None,
                     'completed': 0, 'collected': 0, 'failures': [], 'exit_code': None}
        self.save()

    def save(self):
        self.data['updated_utc'] = datetime.now(timezone.utc).replace(microsecond=0).isoformat()
        validate_test_progress(self.data)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = self.path.with_suffix('.tmp')
        temporary.write_text(json.dumps(self.data, sort_keys=True, indent=2) + '\n', encoding='utf-8')
        os.replace(temporary, self.path)


def pytest_configure(config):
    global _pytest_progress
    filename = os.environ.get('FELINEMA_TEST_PROGRESS')
    _pytest_progress = None
    if filename:
        commit = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
        identity = {'ref_name': os.environ['GITHUB_REF_NAME'], 'commit': commit,
                    'run_id': os.environ['GITHUB_RUN_ID'], 'run_attempt': os.environ['GITHUB_RUN_ATTEMPT']}
        _pytest_progress = PytestProgress(filename, identity)


def pytest_collection_finish(session):
    if _pytest_progress is not None:
        _pytest_progress.data['collected'] = len(session.items)
        _pytest_progress.save()


def pytest_runtest_logstart(nodeid, location):
    if _pytest_progress is not None:
        _pytest_progress.data.update(state='running', current=test_identity(nodeid), last_report=None)
        _pytest_progress.save()


def pytest_runtest_logreport(report):
    if _pytest_progress is not None:
        _pytest_progress.data['last_report'] = report.when
        identifier = test_identity(report.nodeid)
        failures = _pytest_progress.data['failures']
        if report.failed and identifier not in failures and len(failures) < 20:
            failures.append(identifier)
        _pytest_progress.save()


def pytest_runtest_logfinish(nodeid, location):
    if _pytest_progress is not None:
        _pytest_progress.data['completed'] += 1
        _pytest_progress.data['state'] = 'between_tests'
        _pytest_progress.save()


def pytest_sessionfinish(session, exitstatus):
    if _pytest_progress is not None:
        _pytest_progress.data.update(state='finished', exit_code=int(exitstatus))
        _pytest_progress.save()


def summarize_tests(evidence: Path, *, kind: str, ref: str, commit: str, run: str):
    result = {'snapshots': [], 'rejected': 0}
    for path in sorted(evidence.rglob(kind + '-test-progress.json'))[:64]:
        try:
            if path.stat().st_size > 65536:
                raise ValueError('Test progress too large')
            data = validate_test_progress(json.loads(path.read_text(encoding='utf-8')))
            if (data['kind'], data['ref_name'], data['commit'], data['run_id']) != (kind, ref, commit, run):
                raise ValueError('Unrelated test progress')
            if data not in result['snapshots']:
                result['snapshots'].append(data)
        except (OSError, ValueError, TypeError, KeyError):
            result['rejected'] += 1
    result['snapshots'].sort(key=lambda row: (int(row['run_attempt']), row['updated_utc']))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', type=Path, required=True)
    parser.add_argument('--kind', choices=('windows', 'source'), required=True)
    parser.add_argument('--phase', choices=PHASES, required=True)
    args = parser.parse_args()
    commit = subprocess.run(['git', 'rev-parse', 'HEAD'], capture_output=True, text=True, check=True).stdout.strip()
    identity = {'ref_name': os.environ['GITHUB_REF_NAME'], 'commit': commit,
                'run_id': os.environ['GITHUB_RUN_ID'], 'run_attempt': os.environ['GITHUB_RUN_ATTEMPT']}
    # Read only known outcome variables; arbitrary environment/step outputs are not serialized.
    outcomes = {name: os.environ.get('FELINEMA_OUTCOME_' + name.upper(), '') for name in STEPS}
    path = record(args.directory, args.phase, args.kind, identity, outcomes)
    print('Saved stage checkpoint:', path.name)


if __name__ == '__main__':
    main()
