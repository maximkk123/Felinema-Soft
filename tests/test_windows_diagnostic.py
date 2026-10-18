"""Offline subprocess checks for the isolated diagnostic, never a release gate."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

import psutil
import pytest

from scripts import windows_diagnostic as diagnostic
from scripts.release_progress import PytestProgress


def identity(root):
    subprocess.run(['git', 'init', '-q', str(root)], check=True)
    subprocess.run(['git', '-c', 'user.name=Fixture', '-c', 'user.email=fixture@example.invalid',
                    'commit', '-q', '--allow-empty', '-m', 'fixture'], cwd=root, check=True)
    commit = subprocess.check_output(['git', 'rev-parse', 'HEAD'], cwd=root, text=True).strip()
    return {'ref_name': diagnostic.BRANCH, 'commit': commit, 'run_id': '123', 'run_attempt': '1'}


def dead(pid):
    try:
        return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess:
        return True


@pytest.mark.parametrize('abrupt', [False, True])
def test_owned_timeout_and_abrupt_exit_clean_child_without_touching_other_process(tmp_path, abrupt):
    other = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
    pid = tmp_path / 'child.pid'
    body = ('import os,subprocess,sys,time; from pathlib import Path; '
            "p=subprocess.Popen([sys.executable,'-c','import time; time.sleep(30)']); "
            'Path(sys.argv[1]).write_text(str(p.pid)); time.sleep(.8); '
            + ('os._exit(7)' if abrupt else 'time.sleep(30)'))
    publisher = diagnostic.Publisher(tmp_path, tmp_path, enabled=False)
    rows = []
    ident = {'ref_name': diagnostic.BRANCH, 'commit': 'a'*40, 'run_id': '123', 'run_attempt': '1'}
    started = time.monotonic()
    try:
        result = diagnostic.run_phase([sys.executable, '-c', body, str(pid)], phase='selected',
            root=tmp_path, directory=tmp_path, identity=ident, allowed=set(),
            deadline=started+1.4, emit=lambda *row: rows.append(row), publisher=publisher)
        assert result[0] == 7 if abrupt else result[0] != 0
        assert result[1] is not abrupt
        assert time.monotonic()-started < 6
        assert dead(int(pid.read_text()))
        assert other.poll() is None
        assert rows[0][1] and rows[-1][1] is False
        assert rows[-1][4:] == ('missing', None)
    finally:
        other.kill()
        other.wait(timeout=5)


def test_real_pytest_collection_and_selected_results_are_separate(tmp_path, monkeypatch):
    root = tmp_path / 'repo'; root.mkdir()
    ident = identity(root)
    tests = root / 'tests'; tests.mkdir()
    marker = root / 'executed'
    (tests / 'test_fixture.py').write_text(
        "from pathlib import Path\ndef test_pass(tmp_path):\n    Path('executed').write_text(str(tmp_path))\n"
        "def test_fail():\n    assert False, 'synthetic failure'\n", encoding='utf-8')
    monkeypatch.setenv('PYTHONPATH', str(Path(diagnostic.__file__).resolve().parents[1]))
    monkeypatch.setenv('PYTEST_DISABLE_PLUGIN_AUTOLOAD', '1')
    output = tmp_path / 'evidence'; output.mkdir()
    publisher = diagnostic.Publisher(root, output, enabled=False)
    command = [sys.executable, '-m', 'pytest', '-p', 'scripts.release_progress', '-p', 'no:cacheprovider', '-q']
    rows = []
    common = dict(root=root, directory=output, identity=ident, emit=lambda *row: rows.append(row), publisher=publisher)
    collection = diagnostic.run_phase([*command, '--collect-only', '--basetemp', str(output/'collection/tmp')], phase='collection', allowed=set(),
                                     deadline=time.monotonic()+15, **common)
    assert collection[0] == 0 and collection[3]['collected'] == 2 and collection[3]['completed'] == 0
    assert not marker.exists()
    selected = diagnostic.run_phase([*command, '--basetemp', str(output/'selected/tmp'), '--junitxml', str(output/'selected-tests.xml')],
        phase='selected', allowed={'tests/test_fixture.py::test_pass', 'tests/test_fixture.py::test_fail'},
        deadline=time.monotonic()+15, **common)
    assert selected[0] == 1 and selected[3]['completed'] == 2
    assert selected[3]['failures'] == ['tests/test_fixture.py::test_fail']
    assert Path(marker.read_text()).is_relative_to(output/'selected/tmp')
    report = diagnostic.release_receipt.summary(output, include_test_diagnostics=True)
    assert report['reports'][0]['tests'] == 2 and report['reports'][0]['failures'] == 1
    assert 'synthetic failure' in report['failures'][0]['diagnostic']
    assert (output/'collection/windows-test-progress.json').is_file()
    assert (output/'selected/windows-test-progress.json').is_file()
    measured = diagnostic.measurements(output)
    assert measured['selected_seconds'] > 0
    assert set(measured) == {'selected_seconds', 'default_temp_volume', 'output_volume'}


@pytest.mark.parametrize('change', ['attempt', 'parameter', 'unknown-source', 'extra', 'oversized'])
def test_untrusted_progress_never_enters_live_receipt(tmp_path, change):
    ident = {'ref_name': diagnostic.BRANCH, 'commit': 'a'*40, 'run_id': '123', 'run_attempt': '1'}
    path = tmp_path / 'windows-test-progress.json'
    state = PytestProgress(path, ident)
    name = 'tests/test_fixture.py::test_pass'
    state.data.update(state='running', current=name)
    state.save()
    assert diagnostic.read_progress(path, ident, {name})[0] == 'valid'
    data = json.loads(path.read_text())
    if change == 'attempt': data['run_attempt'] = '2'
    if change == 'parameter': data['current'] += '[PRIVATE_SECRET]'
    if change == 'unknown-source': data['current'] = 'tests/test_private.py::test_secret'
    if change == 'extra': data['environment'] = {'SECRET': 'PRIVATE_SECRET'}
    path.write_text('x'*65537 if change == 'oversized' else json.dumps(data))
    assert diagnostic.read_progress(path, ident, {name}) == ('rejected', None)


def test_stalled_publisher_does_not_extend_test_watchdog(tmp_path, monkeypatch):
    publisher = diagnostic.Publisher(tmp_path, tmp_path, timeout=.5)
    sleeper = diagnostic.OwnedProcess([sys.executable, '-c', 'import time; time.sleep(30)'],
                                     tmp_path/'publisher.log', cwd=tmp_path)
    publisher.active = sleeper, time.monotonic()
    ident = {'ref_name': diagnostic.BRANCH, 'commit': 'a'*40, 'run_id': '123', 'run_attempt': '1'}
    start = time.monotonic()
    result = diagnostic.run_phase([sys.executable, '-c', 'import time; time.sleep(30)'],
        phase='selected', root=tmp_path, directory=tmp_path, identity=ident, allowed=set(),
        deadline=start+.8, emit=lambda *_: None, publisher=publisher)
    assert result[1] and time.monotonic()-start < 5
    assert publisher.failed and sleeper.process.poll() is not None


@pytest.mark.parametrize('change', ['unknown-source', 'unbounded-diagnostic', 'environment', 'arbitrary-report'])
def test_final_summary_rejects_freeform_or_unrelated_data(change):
    root = Path(diagnostic.__file__).resolve().parents[1]
    value = {'reports': [{'name': 'selected-tests.xml', 'artifact_path': 'selected-tests.xml',
                          'tests': 1, 'skipped': 0, 'failures': 1, 'sha256': 'a'*64}],
             'failures': [{'class': 'tests.test_content_language_story',
                           'test': 'test_real_multilingual_story_preserves_sources_and_reuses_media_for_caption_and_packaging_changes',
                           'artifact_path': 'selected-tests.xml', 'diagnostic': 'Synthetic failure'}]}
    diagnostic.validate_summary(value, root)
    if change == 'unknown-source': value['failures'][0]['test'] = 'PRIVATE_SECRET'
    if change == 'unbounded-diagnostic': value['failures'][0]['diagnostic'] = 'x'*2001
    if change == 'environment': value['environment'] = {'SECRET': 'PRIVATE_SECRET'}
    if change == 'arbitrary-report': value['reports'][0]['artifact_path'] = '../private.xml'
    with pytest.raises(ValueError):
        diagnostic.validate_summary(value, root)


def test_collection_import_failure_keeps_count_without_copying_unknown_details(tmp_path):
    (tmp_path/'collection-tests.xml').write_text('''<testsuite><testcase classname="" name="unknown.py">
<error message="PRIVATE_SECRET">Unknown import failure</error></testcase></testsuite>''')
    root = Path(diagnostic.__file__).resolve().parents[1]
    result = diagnostic.summarize_tests(tmp_path, root)
    assert result['reports'][0]['failures'] == 1 and result['failures'] == []
    assert 'PRIVATE_SECRET' not in json.dumps(result)


def test_measurements_disclose_only_drive_letters_and_finite_report_duration(tmp_path):
    assert diagnostic.volume_letter(r'C:\Users\PRIVATE_USER\AppData\Temp') == 'C'
    assert diagnostic.volume_letter(r'd:\a\_temp\PRIVATE_JOB') == 'D'
    assert diagnostic.volume_letter(r'\\PRIVATE_SERVER\PRIVATE_SHARE\folder') is None
    assert diagnostic.volume_letter('/tmp/private-user') is None
    (tmp_path/'selected-tests.xml').write_text('<testsuites><testsuite time="12.3456"/></testsuites>')
    assert diagnostic.measurements(tmp_path)['selected_seconds'] == 12.346
    (tmp_path/'selected-tests.xml').write_text('<testsuites><testsuite time="nan"/></testsuites>')
    assert diagnostic.measurements(tmp_path)['selected_seconds'] is None
    for changed in ({'selected_seconds': float('nan')}, {'output_volume': 'D:\\private'}, {'default_temp_volume': 'PRIVATE'}):
        with pytest.raises(ValueError):
            diagnostic.validate_measurements({'selected_seconds': 1, 'default_temp_volume': 'C', 'output_volume': 'D', **changed})


def test_full_suite_selects_only_safe_tracked_test_files(tmp_path):
    identity(tmp_path)
    tests = tmp_path / 'tests'; tests.mkdir()
    for name in ('test_tracked.py', 'test_untracked.py', 'test_bad-name.py'):
        (tests / name).write_text('def test_example(): pass\n', encoding='utf-8')
    subprocess.run(['git', 'add', 'tests/test_tracked.py'], cwd=tmp_path, check=True)
    assert diagnostic.tracked_test_files(tmp_path) == ('tests/test_tracked.py',)
    subprocess.run(['git', 'add', 'tests/test_bad-name.py'], cwd=tmp_path, check=True)
    with pytest.raises(ValueError, match='Unsafe tracked test selection'):
        diagnostic.tracked_test_files(tmp_path)


def test_outer_summary_ignores_nested_deliberately_failing_junit_fixtures(tmp_path):
    report = '<testsuite><testcase classname="tests.test_example" name="test_example"/></testsuite>'
    (tmp_path / 'selected-tests.xml').write_text(report, encoding='utf-8')
    nested = tmp_path / 'selected' / 'tmp' / 'fixture'
    nested.mkdir(parents=True)
    (nested / 'selected-tests.xml').write_text('''<testsuite><testcase classname="tests.test_private" name="test_secret">
<failure>PRIVATE_SECRET</failure></testcase></testsuite>''', encoding='utf-8')
    root = Path(diagnostic.__file__).resolve().parents[1]
    result = diagnostic.summarize_tests(tmp_path, root)
    assert len(result['reports']) == 1
    assert result['reports'][0]['tests'] == 1 and result['reports'][0]['failures'] == 0
    assert result['failures'] == [] and 'PRIVATE_SECRET' not in json.dumps(result)
    assert (nested / 'selected-tests.xml').is_file()


def test_selected_receipt_scope_and_sequences_are_bounded():
    root = Path(diagnostic.__file__).resolve().parents[1]
    value = {'schema': 1, 'kind': 'windows-diagnostic', 'ref_name': diagnostic.BRANCH,
        'commit': 'a'*40, 'run_id': '123', 'run_attempt': '1', 'baseline_commit': diagnostic.BASELINE,
        'sequence': 100, 'phase': 'starting', 'updated_utc': '2026-10-18T02:00:00+00:00',
        'child_alive': False, 'exit_code': None, 'timed_out': False, 'progress_status': 'missing',
        'progress': None, 'tests': None, 'measurements': None, 'scope': diagnostic.SCOPE, 'selection': list(diagnostic.SELECTION), 'mux': None,
        'test_file_count': len(diagnostic.FILES)}
    diagnostic.validate_snapshot(value, root)
    for changed in ({'sequence': 10000}, {'scope': 'representative'}, {'test_file_count': 4}):
        with pytest.raises(ValueError):
            diagnostic.validate_snapshot({**value, **changed}, root)


def test_selected_pass_requires_matching_complete_collection_and_junit():
    progress = {'state': 'finished', 'exit_code': 0, 'completed': 2, 'collected': 2}
    report = {'name': 'selected-tests.xml', 'tests': 2, 'failures': 0}
    result = (0, False, 'valid', progress)
    assert diagnostic.selected_passed(result, {'reports': [report]}, 2)
    for changed in ({'completed': 1}, {'collected': 1}, {'state': 'running'}, {'exit_code': 1}):
        assert not diagnostic.selected_passed((0, False, 'valid', {**progress, **changed}), {'reports': [report]}, 2)
    for changed in ({'tests': 1}, {'failures': 1}):
        assert not diagnostic.selected_passed(result, {'reports': [{**report, **changed}]}, 2)
    assert not diagnostic.selected_passed(result, {'reports': []}, 2)
    assert not diagnostic.selected_passed(result, {'reports': [report]}, 0)
    assert not diagnostic.selected_passed(result, {'reports': [report]}, 3)
