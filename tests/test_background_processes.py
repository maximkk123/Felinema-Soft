"""Background processes retain subprocess behavior without Windows consoles."""
import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from studio import processes


@pytest.mark.parametrize("launcher,target", [(processes.run, "run"), (processes.popen, "Popen")])
@pytest.mark.parametrize("windows", [False, True])
def test_launch_preserves_options_and_existing_process_group(monkeypatch, launcher, target, windows):
    monkeypatch.setattr(processes, "_WINDOWS", windows)
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    calls = []
    returned = object()

    def launch(*args, **kwargs):
        calls.append((args, kwargs))
        return returned

    monkeypatch.setattr(subprocess, target, launch)
    # CREATE_NEW_PROCESS_GROUP must survive suppression. On POSIX the wrapper
    # must not inject Windows flags or change session / inherited fd settings.
    options = {"cwd": "folder with spaces", "env": {"LANG": "C"}, "stdin": object(),
               "stdout": object(), "stderr": object(), "creationflags": 0x200,
               "start_new_session": True, "pass_fds": (7,)}
    assert launcher(["engine", "--probe"], **options) is returned
    expected = dict(options)
    if windows:
        expected["creationflags"] |= subprocess.CREATE_NO_WINDOW
    assert calls == [((["engine", "--probe"],), expected)]
    assert options["creationflags"] == 0x200


def test_run_preserves_input_streams_cwd_and_environment(tmp_path):
    folder = tmp_path / "folder with spaces"
    folder.mkdir()
    command = [sys.executable, "-c",
               "import json,os,sys; print(json.dumps([os.getcwd(),os.environ['FELINEMA_PROCESS_TEST'],sys.stdin.read()])); sys.stderr.write('diagnostic')"]
    result = processes.run(command, input="input text", capture_output=True, text=True,
                           cwd=folder, env={**os.environ, "FELINEMA_PROCESS_TEST": "local-value"},
                           check=True, timeout=10)
    assert json.loads(result.stdout) == [str(folder), "local-value", "input text"]
    assert result.stderr == "diagnostic"
    assert result.returncode == 0 and result.args == command


def test_run_preserves_failure_output_and_missing_executable(tmp_path):
    with pytest.raises(subprocess.CalledProcessError) as failure:
        processes.run([sys.executable, "-c", "import sys; print('out'); sys.stderr.write('err'); sys.exit(7)"],
                      check=True, capture_output=True, text=True, timeout=10)
    assert (failure.value.returncode, failure.value.stdout, failure.value.stderr) == (7, "out\n", "err")
    with pytest.raises(FileNotFoundError):
        processes.run([str(tmp_path / "missing-engine")], capture_output=True, timeout=10)


def test_run_timeout_reaps_owned_child(tmp_path, monkeypatch):
    child_pid = tmp_path / "child.pid"
    # A Windows venv python.exe may redirect to a second interpreter. This
    # stdlib run contract covers its direct child, so launch the base interpreter
    # and prove the script's PID is exactly the process owned by Popen.
    executable = sys._base_executable if sys.platform == "win32" else sys.executable
    command = [executable, "-c",
               "import pathlib,os,sys,time; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(30)",
               str(child_pid)]
    owned = []
    real_popen = subprocess.Popen

    def observe(*args, **kwargs):
        process = real_popen(*args, **kwargs)
        owned.append(process)
        return process

    monkeypatch.setattr(subprocess, "Popen", observe)
    with pytest.raises(subprocess.TimeoutExpired):
        processes.run(command, capture_output=True, timeout=2)
    assert len(owned) == 1
    child = owned[0]
    assert child_pid.is_file()
    assert child.pid == int(child_pid.read_text())
    # run() must already have killed and waited, before this test does any wait.
    assert child.returncode is not None and child.returncode != 0
    if sys.platform == "win32":
        import _winapi
        # Windows can retain an exited process/PID while Popen or the exception
        # traceback retains its handle. A signaled handle proves termination,
        # independently of PID lifetime, and cannot refer to a reused PID.
        assert _winapi.WaitForSingleObject(child._handle, 0) == _winapi.WAIT_OBJECT_0
        assert child.returncode != _winapi.STILL_ACTIVE
        assert _winapi.GetExitCodeProcess(child._handle) == child.returncode
    else:
        import psutil
        assert child.poll() == child.returncode
        assert not psutil.pid_exists(child.pid)


def test_popen_returns_live_owned_process_and_preserves_exit_code():
    with processes.popen([sys.executable, "-c", "import sys; sys.stdout.write(sys.stdin.read().upper()); sys.exit(3)"],
                         stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as child:
        stdout, stderr = child.communicate("hello", timeout=10)
        assert child.pid > 0 and child.returncode == 3
        assert (stdout, stderr) == ("HELLO", "")


def test_ffprobe_and_desktop_prerequisite_checks_use_hidden_launch(monkeypatch, tmp_path):
    from desktop import app
    from studio import media, runtime
    monkeypatch.setattr(processes, "_WINDOWS", True)
    monkeypatch.setattr(subprocess, "CREATE_NO_WINDOW", 0x08000000, raising=False)
    monkeypatch.setattr(runtime, "ffmpeg", lambda: "ffmpeg")
    monkeypatch.setattr(runtime, "ffprobe", lambda: "ffprobe")
    monkeypatch.setattr(media, "ffprobe", lambda: "ffprobe")
    calls = []

    def launch(args, **kwargs):
        calls.append((args, kwargs))
        assert kwargs["creationflags"] & subprocess.CREATE_NO_WINDOW
        payload = {"streams": [{"codec_type": "audio", "codec_name": "pcm_s16le"}], "format": {"duration": "1"}}
        return subprocess.CompletedProcess(args, 0, json.dumps(payload), "")

    monkeypatch.setattr(subprocess, "run", launch)
    app.prerequisites()
    audio = tmp_path / "probe.wav"
    audio.write_bytes(b"probe fixture")
    assert media.probe(audio)["has_audio"] is True
    assert len(calls) == 3
    assert calls[-1][1]["timeout"] == 30


@pytest.mark.skipif(sys.platform != "win32", reason="Checks the actual native Windows child console")
@pytest.mark.parametrize("launcher", ["run", "popen"])
def test_native_windows_background_child_has_no_console(launcher):
    command = [sys.executable, "-c", "import ctypes; print(ctypes.windll.kernel32.GetConsoleWindow())"]
    if launcher == "run":
        result = processes.run(command, capture_output=True, text=True, check=True, timeout=10)
        output = result.stdout
    else:
        with processes.popen(command, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) as child:
            output, error = child.communicate(timeout=10)
            assert child.returncode == 0, error
    assert output.strip() == "0"
