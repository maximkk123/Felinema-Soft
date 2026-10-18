"""Cancellation must release inherited output handles before deleting job files."""
import subprocess
import sys
import time

import psutil
import pytest

from studio import runtime


def exited(pid):
    try: return psutil.Process(pid).status() == psutil.STATUS_ZOMBIE
    except psutil.NoSuchProcess: return True


def recorded_pid(path):
    try:
        value = int(path.read_text())
        return value if value > 0 else None
    except (FileNotFoundError, ValueError): return None


@pytest.mark.parametrize('reason', ['cancel', 'timeout'])
def test_windows_stop_waits_for_inherited_stream_descendants_before_cleanup(tmp_path, monkeypatch, reason):
    # Exercise the Windows lifecycle even on Linux; Windows CI also exercises
    # its real venv launcher and sharing restrictions on the stderr file.
    monkeypatch.setattr(runtime, 'stop_process', runtime._stop_windows_process)
    unrelated = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(30)'])
    child_pid, parent_pid = tmp_path / 'child.pid', tmp_path / 'parent.pid'
    child = ('import os,sys,time; from pathlib import Path; '
             'Path(sys.argv[1]).write_text(str(os.getpid())); '
             "print('owned child stderr',file=sys.stderr,flush=True); time.sleep(30)")
    parent = ('import os,subprocess,sys,time; from pathlib import Path; '
              f'subprocess.Popen([sys.executable,"-c",{child!r},{str(child_pid)!r}]); '
              f'Path({str(parent_pid)!r}).write_text(str(os.getpid())); time.sleep(30)')
    ready_at = None
    def cancel():
        nonlocal ready_at
        if all(recorded_pid(path) is not None for path in (child_pid, parent_pid)) and ready_at is None:
            ready_at = time.monotonic()
        return reason == 'cancel' and ready_at is not None
    context = runtime.JobContext(tmp_path, 'cancel-tree', lambda _: None, cancel, lambda *args: None)
    started = time.monotonic()
    try:
        expected = runtime.Cancelled if reason == 'cancel' else TimeoutError
        with pytest.raises(expected):
            context.run([sys.executable, '-c', parent], timeout=1.5 if reason == 'timeout' else 10)
        assert child_pid.is_file() and parent_pid.is_file()
        assert exited(int(child_pid.read_text())) and exited(int(parent_pid.read_text()))
        assert not list((tmp_path / 'cache').glob('process-*'))
        assert unrelated.poll() is None
        assert time.monotonic() - started < (5 if reason == 'cancel' else 7)
    finally:
        runtime._stop_windows_process(unrelated)
        for path in (child_pid, parent_pid):
            ident = recorded_pid(path)
            if ident is not None and not exited(ident):
                try: psutil.Process(ident).kill()
                except psutil.NoSuchProcess: pass


def test_successful_process_still_returns_both_streams_and_removes_temporary_files(tmp_path):
    context = runtime.JobContext(tmp_path, 'normal', lambda _: None, lambda: False, lambda *args: None)
    result = context.run([sys.executable, '-c', 'import sys; print("out"); print("err", file=sys.stderr)'])
    assert result.returncode == 0 and result.stdout.strip() == b'out' and result.stderr.strip() == b'err'
    assert not list((tmp_path / 'cache').glob('process-*'))
