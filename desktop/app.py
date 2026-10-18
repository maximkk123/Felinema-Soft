"""Native Felinema window and lifecycle for its private API/worker processes."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import json
import logging
import os
from pathlib import Path
import runpy
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.error import URLError
from urllib.request import ProxyHandler, build_opener

from studio.version import __version__ as VERSION
LOG = logging.getLogger("felinema.desktop")


def resource_root() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))


def data_directory() -> Path:
    override = os.environ.get("FELINEMA_DATA") or os.environ.get("VIDFORGE_DATA")
    if override:
        return Path(override).expanduser().resolve()
    if sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData" / "Local"))
    elif sys.platform == "darwin":
        base = Path.home() / "Library" / "Application Support"
    else:
        base = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local" / "share"))
    return base / "Felinema"


class AlreadyRunning(RuntimeError):
    pass


class SingleInstance:
    """An OS-owned lock; abandoned files never imply a running process."""
    def __init__(self, path: Path):
        self.path = path
        self.handle = None

    def __enter__(self):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.handle = self.path.open("a+b")
        self.handle.seek(0)
        # Windows byte-range locks may extend beyond EOF. Do not read or write
        # the first byte before acquiring it: an existing Windows owner denies
        # that I/O before we can translate lock contention to AlreadyRunning.
        try:
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.handle.close()
            self.handle = None
            raise AlreadyRunning("Felinema уже запущена с этим хранилищем данных.") from exc
        return self

    def __exit__(self, *_):
        if self.handle:
            if os.name == "nt":
                import msvcrt
                self.handle.seek(0)
                msvcrt.locking(self.handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.handle.fileno(), fcntl.LOCK_UN)
            self.handle.close()
            self.handle = None


def configure_environment(data: Path) -> None:
    root = resource_root()
    os.environ["FELINEMA_DATA"] = str(data)
    os.environ["PYTHONUTF8"] = "1"
    os.environ["PYTHONIOENCODING"] = "utf-8"
    os.environ["PATH"] = os.pathsep.join([str(root / "desktop" / "bin"), str(root / "bin"), os.environ.get("PATH", "")])
    packaged_voice = root / "desktop" / "bin" / "espeak-ng.exe"
    if packaged_voice.is_file():
        os.environ.setdefault("FELINEMA_ESPEAK", str(packaged_voice))
        os.environ.setdefault("ESPEAK_DATA_PATH", str(packaged_voice.parent))
    if sys.platform.startswith("linux"):
        os.environ.setdefault("QT_API", "pyside6")


def configure_logging(data: Path, stream_name: str = "desktop") -> None:
    (data / "logs").mkdir(parents=True, exist_ok=True)
    logging.basicConfig(filename=data / "logs" / "desktop.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
    if sys.stdout is None:
        sys.stdout = (data / "logs" / f"{stream_name}.log").open("a", encoding="utf-8", buffering=1)
    if sys.stderr is None:
        sys.stderr = (data / "logs" / f"{stream_name}-error.log").open("a", encoding="utf-8", buffering=1)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def engine_command(engine: str, *arguments: str) -> list[str]:
    if getattr(sys, "frozen", False):
        return [sys.executable, "--engine", engine, *arguments]
    return [sys.executable, "-m", f"studio.{engine}", *arguments]


def prerequisites() -> None:
    if not (resource_root() / "frontend" / "dist" / "index.html").is_file():
        raise RuntimeError("Не найдены файлы интерфейса frontend/dist. Для исходников выполните npm ci и npm run build в frontend; готовый архив распакуйте целиком.")
    from studio.runtime import ffmpeg, ffprobe
    for name, locate in (("FFmpeg", ffmpeg), ("ffprobe", ffprobe)):
        try:
            binary = locate()
            subprocess.run([binary, "-version"], check=True, capture_output=True, timeout=10,
                           creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0)
        except (OSError, subprocess.SubprocessError, RuntimeError) as exc:
            raise RuntimeError(f"{name} отсутствует или не запускается. Восстановите полную поставку приложения.") from exc


class EngineSession:
    def __init__(self, data: Path, port: int | None = None, binary: Path | None = None):
        self.data = data
        self.port = port or free_port()
        self.binary = Path(binary).resolve() if binary else None
        self.processes: list[subprocess.Popen] = []
        self.handles = []
        self.url = f"http://127.0.0.1:{self.port}"
        self.session_file = data / "desktop-session.json"

    def start(self, timeout: float = 45) -> dict:
        try:
            (self.data / "desktop-shutdown.json").unlink(missing_ok=True)
            for engine, arguments in (("worker", []), ("api", ["--port", str(self.port)])):
                log = (self.data / "logs" / f"{engine}.log").open("ab", buffering=0)
                self.handles.append(log)
                command = ([str(self.binary), "--engine", engine, "--data-dir", str(self.data), *arguments]
                           if self.binary else engine_command(engine, "--data-dir", str(self.data), *arguments))
                process = subprocess.Popen(
                    command,
                    cwd=resource_root(), stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                    creationflags=subprocess.CREATE_NO_WINDOW if os.name == "nt" else 0,
                    start_new_session=os.name != "nt",
                )
                self.processes.append(process)
            self.session_file.write_text(json.dumps({"version": VERSION, "pid": os.getpid(), "port": self.port,
                "worker_pid": self.processes[0].pid, "api_pid": self.processes[1].pid}), encoding="utf-8")
            deadline = time.monotonic() + timeout
            local_http = build_opener(ProxyHandler({}))
            while time.monotonic() < deadline:
                if any(process.poll() is not None for process in self.processes):
                    raise RuntimeError(f"Процесс движка завершился до запуска. Подробности: {self.data / 'logs'}")
                try:
                    with local_http.open(self.url + "/api/health", timeout=1) as response:
                        health = json.load(response)
                    if health.get("ok") and health.get("worker", {}).get("alive"):
                        LOG.info("Desktop engine ready: port=%s", self.port)
                        return health
                except (URLError, OSError, ValueError):
                    pass
                time.sleep(.15)
            raise RuntimeError(f"Движок не ответил за {timeout:g} секунд. Проверьте {self.data / 'logs'}.")
        except BaseException:
            self.stop()
            raise

    def stop(self) -> None:
        # Signal only the process groups created by this instance. Let the worker
        # finish/cancel its current bounded step before escalating on shutdown.
        import psutil
        owned_descendants = []
        for process in self.processes:
            try:
                owned_descendants.extend(psutil.Process(process.pid).children(recursive=True))
            except psutil.NoSuchProcess:
                pass
        if self.processes and self.processes[0].poll() is None:
            try:
                from studio.runtime import atomic_json
                atomic_json(self.data / "desktop-shutdown.json", {"worker_pid": self.processes[0].pid})
                self.processes[0].wait(timeout=10)
            except (OSError, subprocess.TimeoutExpired, ImportError):
                pass
        for process in reversed(self.processes):
            if process.poll() is None:
                try:
                    if os.name == "nt":
                        process.terminate()
                    else:
                        os.killpg(process.pid, signal.SIGTERM)
                except ProcessLookupError:
                    pass
        deadline = time.monotonic() + 3
        for process in self.processes:
            try:
                process.wait(timeout=max(.1, deadline - time.monotonic()))
            except subprocess.TimeoutExpired:
                if os.name == "nt":
                    subprocess.run(["taskkill", "/PID", str(process.pid), "/T", "/F"], capture_output=True,
                                   creationflags=subprocess.CREATE_NO_WINDOW)
                else:
                    try:
                        os.killpg(process.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
                process.wait(timeout=5)
        # A worker that crashed before shutdown can leave its media subprocess
        # orphaned. psutil remembers process identity and guards against PID reuse.
        for process in reversed(owned_descendants):
            try:
                if process.is_running():
                    process.terminate()
            except psutil.NoSuchProcess:
                pass
        _, alive = psutil.wait_procs(owned_descendants, timeout=2)
        for process in alive:
            try:
                process.kill()
            except psutil.NoSuchProcess:
                pass
        for handle in self.handles:
            handle.close()
        self.processes.clear()
        self.handles.clear()
        self.session_file.unlink(missing_ok=True)
        (self.data / "desktop-shutdown.json").unlink(missing_ok=True)


def show_error(message: str, data: Path) -> None:
    path = data / "logs" / "desktop-error.log"
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open("a", encoding="utf-8") as output:
            output.write(message + "\n")
    except OSError:
        path = Path(tempfile.gettempdir()) / "Felinema-desktop-error.log"
        try:
            with path.open("a", encoding="utf-8") as output:
                output.write(message + "\n")
        except OSError:
            path = None
    message += f"\n\nЖурнал: {path}" if path else "\n\nНе удалось записать журнал: проверьте свободное место и права записи."
    if os.name == "nt":
        import ctypes
        ctypes.windll.user32.MessageBoxW(None, message, "Felinema — ошибка запуска", 0x10)
    else:
        print(message, file=sys.stderr)
        try:
            subprocess.run(["zenity", "--error", "--title=Felinema", "--text", message], timeout=20, capture_output=True)
        except (OSError, subprocess.SubprocessError):
            pass


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Felinema desktop")
    parser.add_argument("--engine", choices=("api", "worker", "local_asr_worker"))
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--data-dir", type=Path)
    parser.add_argument("--headless-check", action="store_true", help="Check owned API/worker startup, then exit.")
    parser.add_argument("--smoke-test", action="store_true", help="Open the native window, verify DOM, then exit.")
    parser.add_argument("--smoke-seconds", type=float, default=5)
    arguments, remaining = parser.parse_known_args(argv)
    if arguments.engine:
        engine_data = (arguments.data_dir or data_directory()).resolve()
        configure_environment(engine_data)
        configure_logging(engine_data, arguments.engine)
        sys.argv = [f"studio.{arguments.engine}", *remaining]
        if arguments.data_dir and arguments.engine in {"api", "worker"}:
            sys.argv.extend(["--data-dir", str(arguments.data_dir)])
        # Pydantic resolves postponed annotations through sys.modules. Match
        # `python -m`: the running engine must own __main__ for its lifetime.
        runpy.run_module(f"studio.{arguments.engine}", run_name="__main__", alter_sys=True)
        return 0
    if arguments.install:
        from desktop.install import main as install_main
        return install_main(remaining)
    if remaining:
        parser.error("unrecognized arguments: " + " ".join(remaining))
    data = (arguments.data_dir or data_directory()).resolve()
    try:
        data.mkdir(parents=True, exist_ok=True)
        configure_environment(data)
        configure_logging(data)
        with ExitStack() as lifecycle:
            lifecycle.enter_context(SingleInstance(data / "session.lock"))
            prerequisites()
            session = EngineSession(data)
            lifecycle.callback(session.stop)
            health = session.start()
            if arguments.headless_check:
                print(json.dumps(health, ensure_ascii=False))
                return 0
            import webview
            if os.name == "nt":
                import ctypes
                ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID("Felinema.Desktop")
            window = webview.create_window("Felinema", session.url, width=1440, height=960,
                min_size=(1024, 680), background_color="#111115", text_select=True)
            smoke = {"ok": not arguments.smoke_test}
            smoke_finished = threading.Event()
            def loaded():
                if os.name == "nt":
                    try:
                        import ctypes
                        handle = int(window.native.Handle)
                        enabled = ctypes.c_int(1)
                        ctypes.windll.dwmapi.DwmSetWindowAttribute(handle, 20, ctypes.byref(enabled), 4)
                    except Exception:
                        pass
                if arguments.smoke_test:
                    time.sleep(arguments.smoke_seconds)
                    try:
                        detail = window.evaluate_js("({title:document.title, root:!!document.getElementById('root'), text:document.body.innerText.slice(0,2000)})")
                        smoke["ok"] = bool(detail and detail.get("root") and detail.get("text"))
                        (data / "logs" / "desktop-smoke.json").write_text(json.dumps(detail, ensure_ascii=False), encoding="utf-8")
                    finally:
                        smoke_finished.set()
                        window.destroy()
            window.events.loaded += loaded
            if arguments.smoke_test:
                def smoke_timeout():
                    if not smoke_finished.wait(60):
                        LOG.error("Native GUI smoke timed out before a usable document loaded")
                        window.destroy()
                threading.Thread(target=smoke_timeout, daemon=True).start()
            gui = "qt" if sys.platform.startswith("linux") else "edgechromium" if os.name == "nt" else None
            # WinForms loads this through System.Drawing.Icon, which requires ICO.
            icon = "felinema.ico" if os.name == "nt" else "felinema.png"
            webview.start(gui=gui,
                          debug=False, private_mode=True, icon=str(resource_root() / "desktop" / icon))
            return 0 if smoke["ok"] else 1
    except Exception as exc:
        LOG.exception("Desktop startup failed")
        show_error(str(exc), data)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
