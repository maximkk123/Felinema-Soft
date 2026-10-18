"""Bounded, branch-only Windows diagnosis; never evidence of a full release check."""
from __future__ import annotations

import argparse
import ast
from datetime import datetime, timezone
import json
import math
import ntpath
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import time
import xml.etree.ElementTree as ET

import psutil

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts import release_progress, release_receipt, windows_mux_probe

BRANCH = 'codex/windows-diagnostic-0.9.3'
BASELINE = 'a1f430b80dcc0e2c78676cc8d0771593ce02ceff'
IDENTITY = ('ref_name', 'commit', 'run_id', 'run_attempt')
FIELDS = {'schema', 'kind', *IDENTITY, 'baseline_commit', 'sequence', 'phase', 'updated_utc',
          'child_alive', 'exit_code', 'timed_out', 'progress_status', 'progress', 'tests', 'measurements',
          'scope', 'test_file_count', 'selection', 'mux'}


def tracked_test_files(root):
    raw = subprocess.check_output(['git', 'ls-files', '--cached', '-z', '--', 'tests/test_*.py'],
                                  cwd=root, timeout=10)
    files = tuple(os.fsdecode(value) for value in raw.split(b'\0') if value)
    if not files or len(files) > 1000 or len(set(files)) != len(files):
        raise ValueError('Invalid tracked test selection')
    for name in files:
        path = root / name
        if (not re.fullmatch(r'tests/(?:[A-Za-z0-9_]+/)*test_[A-Za-z0-9_]+\.py', name)
                or not path.is_file() or path.is_symlink()
                or not path.resolve().is_relative_to(root.resolve())):
            raise ValueError('Unsafe tracked test selection')
    return files


FILES = ('tests/test_content_language_story.py',)
SELECTION = (FILES[0] + '::test_real_multilingual_story_preserves_sources_and_reuses_media_for_caption_and_packaging_changes',)
SCOPE = 'selected_story_mux_master_vs_stable'


def volume_letter(path):
    drive = ntpath.splitdrive(str(path))[0]
    return drive[0].upper() if re.fullmatch(r'[A-Za-z]:', drive) else None


def validate_measurements(value):
    if not isinstance(value, dict) or set(value) != {'selected_seconds', 'default_temp_volume', 'output_volume'}:
        raise ValueError('Invalid diagnostic measurements')
    seconds = value['selected_seconds']
    if seconds is not None and (type(seconds) not in (int, float) or not math.isfinite(seconds) or not 0 <= seconds <= 86400):
        raise ValueError('Invalid diagnostic duration')
    for key in ('default_temp_volume', 'output_volume'):
        if value[key] is not None and (not isinstance(value[key], str) or not re.fullmatch(r'[A-Z]', value[key])):
            raise ValueError('Invalid diagnostic volume')
    return value


def measurements(directory):
    seconds = None
    try:
        suites = list(ET.parse(directory / 'selected-tests.xml').getroot().iter('testsuite'))
        values = [float(suite.attrib['time']) for suite in suites]
        if values and all(math.isfinite(value) and value >= 0 for value in values) and sum(values) <= 86400:
            seconds = round(sum(values), 3)
    except (OSError, ET.ParseError, KeyError, ValueError):
        pass
    return validate_measurements({'selected_seconds': seconds,
        'default_temp_volume': volume_letter(tempfile.gettempdir()), 'output_volume': volume_letter(directory)})


def source_tests(root, files=FILES):
    result = set()
    for filename in files:
        tree = ast.parse((root / filename).read_text(encoding='utf-8'))
        for node in tree.body:
            if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith('test_'):
                result.add(filename + '::' + node.name)
            elif isinstance(node, ast.ClassDef):
                for method in node.body:
                    if isinstance(method, ast.FunctionDef) and method.name.startswith('test_'):
                        result.add(filename + '::' + node.name + '::' + method.name)
    return result


def read_progress(path, identity, allowed):
    try:
        if path.stat().st_size > 65536:
            raise ValueError('Oversized progress')
        value = release_progress.validate_test_progress(json.loads(path.read_text(encoding='utf-8')))
        if any(value[key] != identity[key] for key in IDENTITY):
            raise ValueError('Unrelated progress')
        if value['current'] is not None and value['current'] not in allowed:
            raise ValueError('Unknown test source')
        if any(name not in allowed for name in value['failures']):
            raise ValueError('Unknown failure source')
        return 'valid', value
    except FileNotFoundError:
        return 'missing', None
    except (OSError, ValueError, TypeError, KeyError):
        return 'rejected', None


def validate_summary(value, root):
    if not isinstance(value, dict) or set(value) != {'reports', 'failures'}:
        raise ValueError('Invalid diagnostic JUnit summary')
    if not isinstance(value['reports'], list) or len(value['reports']) > 3:
        raise ValueError('Invalid diagnostic report count')
    names = {'collection-tests.xml', 'selected-tests.xml', 'stable-tests.xml'}
    reports = set()
    for row in value['reports']:
        if not isinstance(row, dict) or set(row) != {'name', 'artifact_path', 'tests', 'skipped', 'failures', 'sha256'}:
            raise ValueError('Invalid diagnostic report fields')
        if row['name'] not in names or row['artifact_path'] != row['name'] or row['name'] in reports:
            raise ValueError('Unknown diagnostic report')
        reports.add(row['name'])
        for key in ('tests', 'skipped', 'failures'):
            if type(row[key]) is not int or not 0 <= row[key] <= 100000:
                raise ValueError('Invalid diagnostic test count')
        if row['skipped'] + row['failures'] > row['tests']:
            raise ValueError('Inconsistent diagnostic test counts')
        if not isinstance(row['sha256'], str) or not re.fullmatch(r'[a-f0-9]{64}', row['sha256']):
            raise ValueError('Invalid diagnostic report hash')
    if not isinstance(value['failures'], list) or len(value['failures']) > 20:
        raise ValueError('Invalid diagnostic failure count')
    allowed = source_tests(root)
    for row in value['failures']:
        if not isinstance(row, dict) or set(row) != {'test', 'class', 'artifact_path', 'diagnostic'}:
            raise ValueError('Invalid diagnostic failure fields')
        if not isinstance(row['test'], str) or not isinstance(row['class'], str):
            raise ValueError('Invalid diagnostic test name')
        source = row['class'].replace('.', '/') + '.py::' + row['test']
        if source not in allowed or row['artifact_path'] not in reports:
            raise ValueError('Unknown diagnostic failure source')
        if not isinstance(row['diagnostic'], str) or len(row['diagnostic']) > 2000:
            raise ValueError('Invalid bounded failure diagnostic')
    return value


def summarize_tests(directory, root):
    # Tests create deliberately failing nested JUnit fixtures under --basetemp.
    # Summarize only our three outer reports, retaining the existing redactor.
    with tempfile.TemporaryDirectory(prefix='outer-junit-', dir=directory) as isolated:
        for name in ('collection-tests.xml', 'selected-tests.xml', 'stable-tests.xml'):
            report = directory / name
            if report.is_file() and not report.is_symlink():
                shutil.copyfile(report, Path(isolated) / name)
        value = release_receipt.summary(Path(isolated), include_test_diagnostics=True)
    allowed = source_tests(root)
    safe = []
    for row in value['failures']:
        row['test'] = row['test'].partition('[')[0]
        source = row['class'].replace('.', '/') + '.py::' + row['test']
        if source in allowed:
            safe.append(row)
    # Collection import errors may have no test identity. Their failure counts
    # remain in the receipt; detailed raw evidence remains in the artifact.
    value['failures'] = safe
    return validate_summary(value, root)


def validate_snapshot(value, root):
    if not isinstance(value, dict) or set(value) != FIELDS or value['schema'] != 1:
        raise ValueError('Invalid diagnostic fields')
    if value['kind'] != 'windows-diagnostic' or value['ref_name'] != BRANCH:
        raise ValueError('Diagnostic branch only')
    patterns = {'commit': r'[a-f0-9]{40}', 'baseline_commit': r'[a-f0-9]{40}',
                'run_id': r'[1-9][0-9]{0,29}', 'run_attempt': r'[1-9][0-9]{0,5}'}
    for key, pattern in patterns.items():
        if not isinstance(value[key], str) or not re.fullmatch(pattern, value[key]):
            raise ValueError('Invalid diagnostic identity')
    if (value['scope'] != SCOPE or value['selection'] != list(SELECTION)
            or type(value['test_file_count']) is not int or value['test_file_count'] != len(FILES)):
        raise ValueError('Invalid selected-test scope')
    if type(value['sequence']) is not int or not 0 <= value['sequence'] < 10000:
        raise ValueError('Invalid sequence')
    if value['phase'] not in ('starting', 'collection', 'selected', 'stable', 'finished'):
        raise ValueError('Invalid phase')
    release_progress.utc(value['updated_utc'])
    if type(value['child_alive']) is not bool or type(value['timed_out']) is not bool:
        raise ValueError('Invalid child state')
    code = value['exit_code']
    if code is not None and (type(code) is not int or not -(2**32) <= code <= 2**32):
        raise ValueError('Invalid child exit')
    if value['child_alive'] and code is not None:
        raise ValueError('Live child cannot have an exit code')
    if value['progress_status'] not in ('missing', 'valid', 'rejected'):
        raise ValueError('Invalid progress status')
    progress = value['progress']
    if (progress is None) != (value['progress_status'] != 'valid'):
        raise ValueError('Invalid progress status binding')
    if progress is not None:
        release_progress.validate_test_progress(progress)
        if any(progress[key] != value[key] for key in IDENTITY):
            raise ValueError('Unrelated test progress')
        allowed = source_tests(root)
        if progress['current'] is not None and progress['current'] not in allowed:
            raise ValueError('Unknown test source')
        if any(name not in allowed for name in progress['failures']):
            raise ValueError('Unknown failure source')
    if value['phase'] == 'finished':
        validate_summary(value['tests'], root)
        validate_measurements(value['measurements'])
        if not isinstance(value['mux'], dict) or not set(value['mux']) <= {'selected', 'stable'}:
            raise ValueError('Invalid mux comparison')
        for evidence in value['mux'].values():
            windows_mux_probe.validate(evidence)
    elif value['tests'] is not None or value['measurements'] is not None or value['mux'] is not None:
        raise ValueError('Only final diagnostic contains JUnit summary and measurements')
    return value


class OwnedProcess:
    """Track process identities frequently; no machine-wide process termination."""
    def __init__(self, command, log, *, cwd, env=None):
        self.stream = log.open('wb')
        self.process = subprocess.Popen(command, cwd=cwd, env=env, stdin=subprocess.DEVNULL,
            stdout=self.stream, stderr=subprocess.STDOUT,
            creationflags=(subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP) if os.name == 'nt' else 0)
        self.known = {}
        self.observe()

    def observe(self):
        try:
            root = psutil.Process(self.process.pid)
            if self.process.poll() is None:
                try:
                    children = root.children(recursive=True)
                except psutil.AccessDenied:
                    children = []
                for item in [root, *children]:
                    try:
                        self.known[item.pid] = (item, item.create_time())
                    except (psutil.NoSuchProcess, psutil.AccessDenied):
                        pass
        except (psutil.NoSuchProcess, psutil.AccessDenied):
            pass
        return self.process.poll()

    def close(self):
        self.observe()
        owned = []
        for item, created in reversed(list(self.known.values())):
            if item.pid == self.process.pid:
                continue
            try:
                if item.is_running() and item.create_time() == created:
                    item.kill()
                    owned.append(item)
            except psutil.NoSuchProcess:
                pass
        if self.process.poll() is None:
            self.process.kill()
        # Only Popen reaps its direct child: psutil.wait_procs(root) could consume
        # its exit status first and make Popen incorrectly report zero on POSIX.
        self.process.wait(timeout=3)
        psutil.wait_procs([item for item in owned if item.pid != self.process.pid], timeout=2)
        self.stream.close()


class Publisher:
    """Git transport runs separately and cannot stop the pytest watchdog."""
    def __init__(self, root, directory, *, enabled=True, timeout=30):
        self.root, self.directory, self.enabled, self.timeout = root, directory, enabled, timeout
        self.pending = []
        self.active = None
        self.failed = False

    def enqueue(self, path):
        if self.enabled:
            self.pending.append(path)
        self.tick()

    def tick(self):
        if self.active:
            process, started = self.active
            code = process.observe()
            if code is not None or time.monotonic() - started >= self.timeout:
                self.failed |= code != 0
                process.close()
                self.active = None
        if self.active is None and self.pending:
            path = self.pending.pop(0)
            command = [sys.executable, str(Path(__file__).resolve()), '--publish', str(path)]
            self.active = (OwnedProcess(command, path.with_suffix('.publish.log'), cwd=self.root), time.monotonic())

    def finish(self, timeout=35):
        until = time.monotonic() + timeout
        while (self.active or self.pending) and time.monotonic() < until:
            self.tick()
            time.sleep(.1)
        if self.active:
            self.active[0].close()
            self.active = None
            self.failed = True
        self.failed |= bool(self.pending)
        self.pending.clear()
        return not self.failed


def run_phase(command, *, phase, root, directory, identity, allowed, deadline, emit, publisher, engine_environment=None):
    progress = directory / phase / 'windows-test-progress.json'
    progress.parent.mkdir(parents=True, exist_ok=True)
    environment = os.environ.copy()
    environment.update(FELINEMA_TEST_PROGRESS=str(progress), GITHUB_REF_NAME=identity['ref_name'],
                       GITHUB_RUN_ID=identity['run_id'], GITHUB_RUN_ATTEMPT=identity['run_attempt'])
    if phase in ('selected', 'stable'):
        environment['FELINEMA_MUX_DIAGNOSTIC'] = str(progress.parent)
    environment.update(engine_environment or {})
    for key in ('GH_TOKEN', 'GITHUB_TOKEN', 'ACTIONS_RUNTIME_TOKEN'):
        environment.pop(key, None)
    child = OwnedProcess(command, directory / (phase + '.log'), cwd=root, env=environment)
    next_snapshot = 0
    timed_out = False
    try:
        while True:
            code = child.observe()
            now = time.monotonic()
            if now >= next_snapshot or code is not None:
                status, data = read_progress(progress, identity, allowed)
                emit(phase, code is None, code, False, status, data)
                next_snapshot = now + 45
            publisher.tick()
            if code is not None:
                break
            if now >= deadline:
                timed_out = True
                break
            time.sleep(.2)
    finally:
        child.close()
    status, data = read_progress(progress, identity, allowed)
    emit(phase, False, child.process.returncode, timed_out, status, data)
    return child.process.returncode, timed_out, status, data


def selected_passed(result, tests, collection_count, report_name='selected-tests.xml'):
    code, timed_out, status, progress = result
    reports = [row for row in tests['reports'] if row['name'] == report_name]
    return (type(collection_count) is int and collection_count > 0
            and code == 0 and not timed_out and status == 'valid' and progress is not None
            and progress['state'] == 'finished' and progress['exit_code'] == 0
            and progress['completed'] == progress['collected'] == collection_count
            and len(reports) == 1 and reports[0]['tests'] == collection_count
            and reports[0]['failures'] == 0)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output', type=Path)
    parser.add_argument('--publish', type=Path)
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if args.publish:
        if args.publish.stat().st_size > 131072:
            raise ValueError('Oversized diagnostic')
        value = validate_snapshot(json.loads(args.publish.read_text(encoding='utf-8')), root)
        if any(value[key] != os.environ[env] for key, env in (
                ('ref_name', 'GITHUB_REF_NAME'), ('run_id', 'GITHUB_RUN_ID'), ('run_attempt', 'GITHUB_RUN_ATTEMPT'))):
            raise ValueError('Publisher workflow identity mismatch')
        commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True, timeout=10).strip()
        if commit != value['commit']:
            raise ValueError('Publisher checkout mismatch')
        relative = f"diagnostics/{value['commit']}/{value['run_id']}-{value['run_attempt']}/{value['sequence']:04d}.json"
        release_receipt.append_receipt(root, relative, value)
        return 0
    if args.output is None:
        parser.error('--output is required')
    directory = args.output.resolve()
    directory.mkdir(parents=True, exist_ok=True)
    identity = {'ref_name': os.environ['GITHUB_REF_NAME'], 'run_id': os.environ['GITHUB_RUN_ID'],
                'run_attempt': os.environ['GITHUB_RUN_ATTEMPT'],
                'commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True, timeout=10).strip()}
    baseline = subprocess.check_output(['git', 'rev-parse', BASELINE], cwd=root, text=True, timeout=10).strip()
    publisher = Publisher(root, directory)
    sequence = 0
    mux = {}
    def emit(phase, alive, code, timed_out, status, progress, tests=None):
        nonlocal sequence
        value = validate_snapshot({'schema': 1, 'kind': 'windows-diagnostic', **identity,
            'baseline_commit': baseline, 'sequence': sequence, 'phase': phase,
            'scope': SCOPE, 'test_file_count': len(FILES), 'selection': list(SELECTION),
            'mux': mux if phase == 'finished' else None,
            'updated_utc': datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
            'child_alive': alive, 'exit_code': code, 'timed_out': timed_out,
            'progress_status': status, 'progress': progress, 'tests': tests,
            'measurements': measurements(directory) if phase == 'finished' else None}, root)
        path = directory / f'progress-{sequence:04d}.json'
        path.write_text(json.dumps(value, indent=2, sort_keys=True) + '\n', encoding='utf-8')
        sequence += 1
        publisher.enqueue(path)
    emit('starting', False, None, False, 'missing', None)
    base = [sys.executable, '-m', 'pytest', '-vv', '-s', '-p', 'scripts.release_progress',
            '-p', 'scripts.windows_mux_probe', '--timeout=60', '--timeout-method=thread']
    result = run_phase([*base, '--collect-only', '--basetemp', str(directory / 'collection' / 'tmp'),
                       '--junitxml', str(directory / 'collection-tests.xml'), *SELECTION],
        phase='collection', root=root, directory=directory, identity=identity, allowed=set(),
        deadline=time.monotonic()+120, emit=emit, publisher=publisher)
    collection_count = (result[3]['collected'] if result[2] == 'valid'
                        and result[3]['state'] == 'finished' and result[3]['exit_code'] == 0 else 0)
    selected = False
    if result[0] == 0 and not result[1]:
        selected = True
        result = run_phase([*base, '--basetemp', str(directory / 'selected' / 'tmp'),
                           '--junitxml', str(directory / 'selected-tests.xml'), *SELECTION],
            phase='selected', root=root, directory=directory, identity=identity, allowed=source_tests(root),
            deadline=time.monotonic()+90, emit=emit, publisher=publisher)
        mux['selected'] = windows_mux_probe.collect(directory / 'selected',
            {'ffmpeg': os.environ['FELINEMA_FFMPEG'], 'ffprobe': os.environ['FELINEMA_FFPROBE']})
        stable_environment = {'FELINEMA_FFMPEG': os.environ['FELINEMA_DIAGNOSTIC_STABLE_FFMPEG'],
                              'FELINEMA_FFPROBE': os.environ['FELINEMA_DIAGNOSTIC_STABLE_FFPROBE']}
        result = run_phase([*base, '--basetemp', str(directory / 'stable' / 'tmp'),
                           '--junitxml', str(directory / 'stable-tests.xml'), *SELECTION],
            phase='stable', root=root, directory=directory, identity=identity, allowed=set(SELECTION),
            deadline=time.monotonic()+90, emit=emit, publisher=publisher, engine_environment=stable_environment)
        mux['stable'] = windows_mux_probe.collect(directory / 'stable',
            {'ffmpeg': stable_environment['FELINEMA_FFMPEG'], 'ffprobe': stable_environment['FELINEMA_FFPROBE']})
    code, timed_out, status, progress = result
    tests = summarize_tests(directory, root)
    emit('finished', False, code, timed_out, status, progress, tests)
    published = publisher.finish()
    passed = selected and selected_passed(result, tests, collection_count, 'stable-tests.xml')
    print('Stable engine selected-test diagnostic only:', 'passed' if passed else 'failed or incomplete', '; receipts:', published)
    return 0 if passed and published else 1


if __name__ == '__main__':
    raise SystemExit(main())
