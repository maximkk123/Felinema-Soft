"""Cancellable subprocesses and progress shared by all production workflows."""
from __future__ import annotations

from .processes import popen as popen_process

from contextlib import nullcontext
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import time
from typing import Callable, Any

from .paths import resource_root


class Cancelled(RuntimeError):
    pass


class Paused(RuntimeError):
    """A safe stage boundary was reached after active work drained."""
    pass


def executable(name: str, variable: str) -> str:
    configured = os.environ.get(variable)
    if configured:
        result = shutil.which(configured)
        if not result:
            raise RuntimeError(f"{variable}: исполняемый файл недоступен.")
        return result
    for folder in (resource_root() / "desktop/bin", resource_root() / "bin"):
        candidate = folder / (name + (".exe" if os.name == "nt" else ""))
        if candidate.is_file():
            return str(candidate)
    result = shutil.which(name)
    if result:
        return result
    raise RuntimeError(f"Не найден {name}. Установите FFmpeg с ffprobe или полную сборку Felinema.")


def ffmpeg() -> str:
    return executable("ffmpeg", "FELINEMA_FFMPEG")


def ffprobe() -> str:
    return executable("ffprobe", "FELINEMA_FFPROBE")


def atomic_json(path: Path, value: Any) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary: Path | None = None
    try:
        # Immutable recipe hashes cover UTF-8 JSON with LF on every platform.
        # Windows text-mode CRLF translation would invalidate our own snapshots.
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", newline="\n", dir=path.parent, suffix=".tmp", delete=False) as out:
            temporary = Path(out.name)
            json.dump(value, out, ensure_ascii=False, indent=2, allow_nan=False)
            out.write("\n")
            out.flush()
            os.fsync(out.fileno())
        os.replace(temporary, path)
    finally:
        if temporary:
            temporary.unlink(missing_ok=True)


def redact(text: str) -> str:
    text = re.sub(r"AIza[0-9A-Za-z_-]{35}", "[REDACTED]", text)
    text = re.sub(r"(?i)(bearer\s+)[^\s\"']+", r"\1[REDACTED]", text)
    text = re.sub(r"(?i)((?:api[_-]?key|token|secret|authorization)\s*[=:]\s*)[^\s,;&]+", r"\1[REDACTED]", text)
    for name in ("FAL_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "ELEVENLABS_API_KEY", "ANTHROPIC_API_KEY"):
        value = os.environ.get(name)
        if value and len(value) > 6:
            text = text.replace(value, "[REDACTED]")
    return text


def _stop_windows_process(process: subprocess.Popen) -> None:
    import psutil

    # A venv python.exe can be a launcher. Its interpreter inherits stdout and
    # stderr, so waiting only for the launcher can leave temporary files locked.
    try:
        descendants = psutil.Process(process.pid).children(recursive=True)
    except psutil.NoSuchProcess:
        descendants = []
    # Retain Process objects: psutil checks PID reuse before signalling them.
    for child in reversed(descendants):
        try: child.terminate()
        except psutil.NoSuchProcess: pass
    try:
        if process.poll() is None: process.terminate()
        process.wait(timeout=3)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        if process.poll() is None: process.kill()
        process.wait(timeout=3)
    # Popen alone reaps its direct child; wait_procs receives descendants only.
    _, alive = psutil.wait_procs(descendants, timeout=3)
    remaining = []
    for child in alive:
        try:
            if child.status() != psutil.STATUS_ZOMBIE:
                child.kill()
                remaining.append(child)
        except psutil.NoSuchProcess: pass
    _, alive = psutil.wait_procs(remaining, timeout=3) if remaining else ([], [])
    for child in alive:
        try:
            if child.is_running() and child.status() != psutil.STATUS_ZOMBIE:
                raise RuntimeError("Не удалось завершить дочерний процесс локального задания.")
        except psutil.NoSuchProcess: pass


def stop_process(process: subprocess.Popen) -> None:
    if os.name == "nt":
        _stop_windows_process(process)
        return
    if process.poll() is not None:
        return
    try:
        os.killpg(process.pid, signal.SIGTERM)
        process.wait(timeout=3)
    except (ProcessLookupError, subprocess.TimeoutExpired):
        if process.poll() is None:
            try:
                os.killpg(process.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            process.wait()


class JobContext:
    def __init__(self, data_dir: Path, job_id: str, asset_lookup: Callable,
                 cancel_check: Callable[[], bool], progress_callback: Callable,
                 execution_context: dict | None = None, pause_check: Callable[[], bool] | None = None):
        self.data_dir = Path(data_dir)
        self.job_id = job_id
        # A durable snapshot: retries retain the channel's billing and routing identity.
        self.execution_context = dict(execution_context or {})
        for name in ("channel_id", "channel_daily_limit_usd", "channel_monthly_limit_usd", "channel_timezone"):
            if name in self.execution_context:
                setattr(self, name, self.execution_context[name])
        self._asset_lookup = asset_lookup
        self._cancel_check = cancel_check
        self._pause_check = pause_check or (lambda: False)
        self._progress_callback = progress_callback
        self._value = 0.0
        self._stage = "prepare"
        (self.data_dir / "cache").mkdir(parents=True, exist_ok=True)

    def asset(self, ident: str) -> dict:
        value = self._asset_lookup(ident)
        if not value:
            raise ValueError(f"Материал {ident} не найден в медиатеке.")
        path = Path(value["path"])
        if not path.is_file():
            raise ValueError(f"Файл материала «{value.get('name', ident)}» недоступен.")
        return value

    def check_cancel(self) -> None:
        if self._cancel_check():
            raise Cancelled("Создание видео отменено. Сохранённые материалы доступны для продолжения.")

    def check_pause(self) -> None:
        # Deliberately separate from check_cancel: never interrupt provider
        # polling/downloads or FFmpeg while waiting to edit a saved stage.
        self.check_cancel()
        if self._pause_check():
            raise Paused("Текущий этап завершён. Задание приостановлено для редактирования.")

    def progress(self, value: float, stage: str, message: str = "") -> None:
        self.check_cancel()
        self._value = max(0.0, min(1.0, float(value)))
        self._stage = stage
        self._progress_callback(self._value, stage, redact(message))

    def log(self, stage: str, message: str) -> None:
        self._progress_callback(self._value, stage, redact(message))

    def run(self, command: list[str], *, timeout: float | None = None,
            cwd: Path | None = None, capture_output: bool = True,
            inherited_fds: tuple[int, ...] = (), stdin_file: Path | None = None) -> subprocess.CompletedProcess:
        self.check_cancel()
        if not isinstance(inherited_fds, tuple) or any(type(fd) is not int or fd < 3 for fd in inherited_fds):
            raise ValueError("Передавать дочернему процессу можно только внутренние файловые дескрипторы.")
        if inherited_fds and os.name != "posix":
            raise ValueError("Передача блокировки локальной модели дочернему процессу поддерживается только на POSIX.")
        cmd = [str(arg) for arg in command]
        started = time.monotonic()
        is_encoder = Path(cmd[0]).name.lower().startswith("ffmpeg")
        with tempfile.TemporaryDirectory(prefix="process-", dir=self.data_dir / "cache") as temp:
            directory = Path(temp)
            progress_path = directory / "ffmpeg-progress.txt"
            if is_encoder and "-progress" not in cmd:
                cmd = [cmd[0], "-progress", str(progress_path), "-nostats", *cmd[1:]]
            with (Path(stdin_file).open("rb") if stdin_file is not None else nullcontext(subprocess.DEVNULL)) as source, \
                    (directory / "stdout").open("w+b") as out, (directory / "stderr").open("w+b") as err:
                process = popen_process(
                    cmd, stdin=source, stdout=out, stderr=err, cwd=cwd,
                    start_new_session=os.name != "nt",
                    **({"pass_fds": inherited_fds} if inherited_fds else {}),
                )
                last_progress = 0.0
                try:
                    while process.poll() is None:
                        self.check_cancel()
                        elapsed = time.monotonic() - started
                        if timeout is not None and elapsed > timeout:
                            raise TimeoutError(f"Процесс превысил заданное время ожидания ({timeout:g} сек.).")
                        if is_encoder and elapsed - last_progress > 1.0 and progress_path.exists():
                            pairs = dict(line.split("=", 1) for line in progress_path.read_text(encoding="utf-8", errors="replace").splitlines()[-24:] if "=" in line)
                            if pairs.get("out_time"):
                                self.log(self._stage, f"FFmpeg · {pairs['out_time']} · кадр {pairs.get('frame', '?')} · {pairs.get('speed', '?')}")
                            last_progress = elapsed
                        time.sleep(0.1)
                except BaseException:
                    stop_process(process)
                    raise
                out.seek(0)
                err.seek(0)
                stdout = out.read() if capture_output else b""
                stderr = err.read() if capture_output or process.returncode else b""
                if process.returncode:
                    detail = redact(stderr.decode("utf-8", errors="replace")[-8000:])
                    raise RuntimeError(f"{Path(cmd[0]).name}: код {process.returncode}. {detail}")
                return subprocess.CompletedProcess(command, process.returncode, stdout, stderr)
