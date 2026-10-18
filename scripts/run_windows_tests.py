"""Run the complete Windows pytest suite with an independent child deadline."""
from __future__ import annotations

import argparse
from datetime import datetime, timezone
import json
import math
import os
from pathlib import Path
import subprocess
import sys
import time
import xml.etree.ElementTree as ET

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.release_assets import checked_junit
from scripts.release_progress import validate_test_progress
from studio.runtime import atomic_json

IDENTITY = ('ref_name', 'commit', 'run_id', 'run_attempt')
DEADLINE_SECONDS = 55 * 60


class OwnedProcess:
    """Track PID creation times; terminate only this child's observed descendants."""
    def __init__(self, command, log, *, cwd, env):
        self.stream = log.open('wb')
        try:
            self.process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
                stdout=self.stream, stderr=subprocess.STDOUT,
                creationflags=(subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == 'nt' else 0)
        except BaseException:
            self.stream.close()
            raise
        self.known = {}
        self.observe()

    def observe(self):
        try:
            root = psutil.Process(self.process.pid)
            if self.process.poll() is None:
                try: children = root.children(recursive=True)
                except psutil.AccessDenied: children = []
                for item in [root, *children]:
                    try: self.known[item.pid] = (item, item.create_time())
                    except (psutil.NoSuchProcess, psutil.AccessDenied): pass
        except (psutil.NoSuchProcess, psutil.AccessDenied): pass
        return self.process.poll()

    def close(self):
        self.observe()
        killed, ok = [], True
        try:
            for item, created in reversed(list(self.known.values())):
                if item.pid == self.process.pid: continue
                try:
                    if item.is_running() and item.create_time() == created:
                        item.kill()
                        killed.append(item)
                except psutil.NoSuchProcess: pass
                except psutil.AccessDenied: ok = False
            try:
                if self.process.poll() is None: self.process.kill()
                # Only Popen reaps its direct child; psutil must not consume its exit status.
                self.process.wait(timeout=3)
            except (OSError, subprocess.SubprocessError): ok = False
            _, alive = psutil.wait_procs(killed, timeout=2)
            for item in alive:
                try:
                    if item.is_running() and item.status() != psutil.STATUS_ZOMBIE: ok = False
                except psutil.NoSuchProcess: pass
                except psutil.AccessDenied: ok = False
            return ok
        finally:
            self.stream.close()


def complete_proof(directory, identity):
    progress = directory / 'release-progress/windows-test-progress.json'
    report = directory / 'windows-tests.xml'
    if progress.stat().st_size > 65536 or report.stat().st_size > 16 * 1024 * 1024:
        raise ValueError('Oversized test evidence')
    data = validate_test_progress(json.loads(progress.read_text(encoding='utf-8')))
    if (any(data[key] != identity[key] for key in IDENTITY) or data['state'] != 'finished'
            or data['exit_code'] != 0 or data['failures']):
        raise ValueError('Incomplete or unrelated test progress')
    try: tests = checked_junit(report)
    except ET.ParseError as exc: raise ValueError('Invalid JUnit report') from exc
    if not 0 < data['collected'] == data['completed'] == tests['tests']:
        raise ValueError('Test evidence counts differ')
    return data['completed']


def supervise(command, *, root, directory, identity, timeout_seconds=DEADLINE_SECONDS):
    if not math.isfinite(timeout_seconds) or not 0 < timeout_seconds <= DEADLINE_SECONDS:
        raise ValueError('Invalid child deadline')
    directory.mkdir(parents=True, exist_ok=True)
    progress = directory / 'release-progress/windows-test-progress.json'
    report = directory / 'windows-tests.xml'
    # Fresh evidence only; these fixed files belong solely to this invocation.
    progress.unlink(missing_ok=True)
    report.unlink(missing_ok=True)
    status = {'schema': 1, 'kind': 'windows-test-supervisor', **identity, 'state': 'starting',
              'elapsed_seconds': 0, 'deadline_seconds': timeout_seconds, 'child_exit_code': None,
              'timed_out': False, 'cleanup_ok': None, 'proof_valid': False, 'completed': None}
    destination = directory / 'windows-test-supervisor.json'
    atomic_json(destination, status)
    environment = os.environ.copy()
    environment.update(FELINEMA_TEST_PROGRESS=str(progress), GITHUB_REF_NAME=identity['ref_name'],
                       GITHUB_RUN_ID=identity['run_id'], GITHUB_RUN_ATTEMPT=identity['run_attempt'])
    for key in ('GH_TOKEN', 'GITHUB_TOKEN', 'ACTIONS_RUNTIME_TOKEN'): environment.pop(key, None)
    child, started, next_snapshot = None, time.monotonic(), 0
    try:
        child = OwnedProcess(command, directory / 'windows-tests.log', cwd=root, env=environment)
        while True:
            code = child.observe()
            elapsed = time.monotonic() - started
            status.update(state='running', elapsed_seconds=round(elapsed, 3), child_exit_code=code)
            if elapsed >= next_snapshot:
                atomic_json(destination, status)
                next_snapshot = elapsed + 30
            if code is not None: break
            if elapsed >= timeout_seconds:
                status['timed_out'] = True
                break
            time.sleep(.2)
    except (OSError, subprocess.SubprocessError):
        pass
    finally:
        if child is not None:
            try: status['cleanup_ok'] = child.close()
            except (OSError, psutil.Error, subprocess.SubprocessError): status['cleanup_ok'] = False
            status['child_exit_code'] = child.process.returncode
        status['elapsed_seconds'] = round(time.monotonic() - started, 3)
        if status['child_exit_code'] == 0 and status['cleanup_ok'] and not status['timed_out']:
            try:
                status['completed'] = complete_proof(directory, identity)
                status['proof_valid'] = True
            except (OSError, ValueError, TypeError, KeyError): pass
        status['state'] = 'passed' if status['proof_valid'] else 'failed'
        atomic_json(destination, status)
    print('Windows tests:', json.dumps({key: status[key] for key in
          ('state', 'child_exit_code', 'completed', 'timed_out')}, sort_keys=True))
    return 0 if status['proof_valid'] else 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory', required=True, type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True, timeout=10).strip()
    if commit != os.environ.get('GITHUB_SHA'): raise ValueError('Checkout differs from workflow SHA')
    identity = {'ref_name': os.environ['GITHUB_REF_NAME'], 'commit': commit,
                'run_id': os.environ['GITHUB_RUN_ID'], 'run_attempt': os.environ['GITHUB_RUN_ATTEMPT']}
    # Validate the same identity schema as the actual pytest plugin before launching.
    validate_test_progress({'schema': 1, 'kind': 'windows', **identity,
        'updated_utc': datetime.now(timezone.utc).isoformat(), 'state': 'collecting', 'current': None,
        'last_report': None, 'completed': 0, 'collected': 0, 'failures': [], 'exit_code': None})
    directory = args.directory.resolve()
    command = [sys.executable, '-m', 'pytest', '-vv', '-p', 'scripts.release_progress',
        '--basetemp', str(directory / 'felinema-pytest'), '--timeout=180', '--timeout-method=thread',
        '--junitxml', str(directory / 'windows-tests.xml')]
    return supervise(command, root=root, directory=directory, identity=identity)


if __name__ == '__main__':
    raise SystemExit(main())
