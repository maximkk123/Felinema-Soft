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
