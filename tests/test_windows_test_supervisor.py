"""Real subprocess deadlines and strict success evidence for the Windows runner."""
import json
from pathlib import Path
import subprocess
import sys
import time

import psutil
import pytest

from scripts import run_windows_tests as runner
from scripts.release_progress import PytestProgress


IDENTITY = {'ref_name': 'codex/windows-release-0.9.3', 'commit': 'a' * 40,
            'run_id': '123', 'run_attempt': '1'}


def status(directory):
    return json.loads((directory / 'windows-test-supervisor.json').read_text())


def dead(pid):
    try: return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess: return True


@pytest.mark.parametrize('abrupt', [False, True])
def test_deadline_and_abrupt_exit_kill_owned_descendants_only(tmp_path, abrupt):
    other = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
    pid = tmp_path / 'owned.pid'
    body = ('import os,subprocess,sys,time; from pathlib import Path; '
            "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
            'Path(sys.argv[1]).write_text(str(p.pid)); time.sleep(.8); '
            + ('os._exit(7)' if abrupt else 'time.sleep(30)'))
    started = time.monotonic()
    try:
        assert runner.supervise([sys.executable, '-c', body, str(pid)], root=tmp_path,
            directory=tmp_path, identity=IDENTITY, timeout_seconds=1.5) == 1
        value = status(tmp_path)
        assert value['state'] == 'failed' and value['cleanup_ok'] and not value['proof_valid']
        assert value['timed_out'] is (not abrupt)
        assert value['child_exit_code'] != 0
        if abrupt: assert value['child_exit_code'] == 7
        assert dead(int(pid.read_text())) and other.poll() is None
        assert time.monotonic() - started < 10
    finally:
        other.kill()
        other.wait(timeout=5)


@pytest.mark.parametrize('failure', [False, True])
def test_real_pytest_keeps_progress_junit_and_actual_outcome(tmp_path, monkeypatch, failure):
    root, output = tmp_path / 'repository', tmp_path / 'evidence'
    root.mkdir()
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    subprocess.run(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
        'commit', '-q', '--allow-empty', '-m', 'fixture'], cwd=root, check=True, capture_output=True)
    identity = IDENTITY | {'commit': subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()}
    tests = root / 'tests'; tests.mkdir()
    (tests / 'test_fixture.py').write_text('def test_real_fixture():\n    assert ' + str(not failure) + '\n')
    monkeypatch.setenv('PYTHONPATH', str(Path(runner.__file__).resolve().parents[1]))
    command = [sys.executable, '-m', 'pytest', '-q', '-p', 'scripts.release_progress',
               '-p', 'no:cacheprovider', '--junitxml', str(output / 'windows-tests.xml')]
    assert runner.supervise(command, root=root, directory=output, identity=identity, timeout_seconds=20) == int(failure)
    value = status(output)
    assert value['child_exit_code'] == int(failure) and value['proof_valid'] is (not failure)
    progress = json.loads((output / 'release-progress/windows-test-progress.json').read_text())
    assert progress['state'] == 'finished' and progress['completed'] == progress['collected'] == 1
    assert (output / 'windows-tests.xml').is_file() and (output / 'windows-tests.log').is_file()
    assert value['state'] == ('failed' if failure else 'passed')


@pytest.mark.parametrize('damage', ['commit', 'attempt', 'ref', 'run', 'unfinished', 'exit', 'failure', 'count', 'empty', 'xml', 'junit_failure'])
def test_success_gate_rejects_inconsistent_or_incomplete_evidence(tmp_path, damage):
    progress = PytestProgress(tmp_path / 'release-progress/windows-test-progress.json', IDENTITY)
    progress.data.update(state='finished', exit_code=0, collected=1, completed=1)
    progress.save()
    report = tmp_path / 'windows-tests.xml'
    report.write_text('<testsuite><testcase name="real"/></testsuite>')
    assert runner.complete_proof(tmp_path, IDENTITY) == 1
    if damage == 'commit': progress.data['commit'] = 'b' * 40
    if damage == 'attempt': progress.data['run_attempt'] = '2'
    if damage == 'ref': progress.data['ref_name'] = 'main'
    if damage == 'run': progress.data['run_id'] = '456'
    if damage == 'unfinished': progress.data.update(state='running', exit_code=None)
    if damage == 'exit': progress.data['exit_code'] = 1
    if damage == 'failure': progress.data['failures'] = ['tests/test_fixture.py::test_real']
    if damage == 'count': progress.data['collected'] = 2
    if damage == 'empty': report.write_text('<testsuite/>')
    if damage == 'xml': report.write_text('not XML')
    if damage == 'junit_failure': report.write_text('<testsuite><testcase><failure/></testcase></testsuite>')
    progress.save()
    with pytest.raises(ValueError): runner.complete_proof(tmp_path, IDENTITY)


def test_zero_exit_without_fresh_proof_cannot_reuse_stale_success(tmp_path):
    progress = PytestProgress(tmp_path / 'release-progress/windows-test-progress.json', IDENTITY)
    progress.data.update(state='finished', exit_code=0, collected=1, completed=1); progress.save()
    (tmp_path / 'windows-tests.xml').write_text('<testsuite><testcase/></testsuite>')
    assert runner.supervise([sys.executable, '-c', 'pass'], root=tmp_path, directory=tmp_path,
        identity=IDENTITY, timeout_seconds=5) == 1
    assert status(tmp_path)['child_exit_code'] == 0 and not status(tmp_path)['proof_valid']


def test_malformed_junit_still_writes_final_failed_supervisor_status(tmp_path):
    progress = PytestProgress(tmp_path / 'release-progress/windows-test-progress.json', IDENTITY)
    progress.data.update(state='finished', exit_code=0, collected=1, completed=1)
    body = ('import os; from pathlib import Path; '
            "path=Path(os.environ['FELINEMA_TEST_PROGRESS']); path.parent.mkdir(parents=True,exist_ok=True); "
            f'path.write_text({json.dumps(progress.data)!r}); '
            f'Path({str(tmp_path / "windows-tests.xml")!r}).write_text("not XML")')
    assert runner.supervise([sys.executable, '-c', body], root=tmp_path, directory=tmp_path,
        identity=IDENTITY, timeout_seconds=5) == 1
    value = status(tmp_path)
    assert value['state'] == 'failed' and value['child_exit_code'] == 0 and not value['proof_valid']


def test_main_selects_entire_suite_with_exact_workflow_identity(tmp_path, monkeypatch):
    for name, value in {'GITHUB_SHA': IDENTITY['commit'], 'GITHUB_REF_NAME': IDENTITY['ref_name'],
                       'GITHUB_RUN_ID': '123', 'GITHUB_RUN_ATTEMPT': '1'}.items(): monkeypatch.setenv(name, value)
    monkeypatch.setattr(sys, 'argv', ['run_windows_tests.py', '--directory', str(tmp_path)])
    monkeypatch.setattr(runner.subprocess, 'check_output', lambda *a, **kw: IDENTITY['commit'] + '\n')
    calls = []
    monkeypatch.setattr(runner, 'supervise', lambda command, **kwargs: calls.append((command, kwargs)) or 0)
    assert runner.main() == 0
    command, options = calls[0]
    assert command == [sys.executable, '-m', 'pytest', '-vv', '-p', 'scripts.release_progress',
        '--basetemp', str(tmp_path / 'felinema-pytest'), '--timeout=180', '--timeout-method=thread',
        '--junitxml', str(tmp_path / 'windows-tests.xml')]
    assert options['identity'] == IDENTITY and runner.DEADLINE_SECONDS == 3300
    monkeypatch.setenv('GITHUB_SHA', 'b' * 40)
    with pytest.raises(ValueError, match='Checkout differs'): runner.main()
    assert len(calls) == 1
