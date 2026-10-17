"""Real byte/stage progress with an optional standard-library Win32 window."""
from __future__ import annotations

import os
import queue
import threading
from typing import Callable

from studio.version import __version__ as VERSION


class InstallProgress:
    def __init__(self, callback: Callable[[int, str, str], None] | None = None):
        self.callback = callback or (lambda *_: None)
        self.percent = 0

    def update(self, stage: str, done: int = 0, total: int = 1, detail: str = "") -> None:
        ranges = {"verify_source": (0, 20), "copy": (20, 80), "verify_install": (80, 95),
                  "shortcuts": (96, 96), "finish": (99, 99), "success": (100, 100)}
        low, high = ranges[stage]
        fraction = min(1, max(0, done / max(1, total)))
        value = int(low + (high - low) * fraction)
        self.percent = max(self.percent, value)
        self.callback(self.percent, stage, detail)


class ProgressWindow:
    """UI failure never turns a verified installation into a failure."""
    def __init__(self):
        self.updates: queue.Queue = queue.Queue()
        self.stop = threading.Event()
        self.thread = None

    def __enter__(self):
        if os.name == "nt":
            self.thread = threading.Thread(target=self._run, daemon=True, name="Felinema installer progress")
            self.thread.start()
        return self

    def update(self, percent: int, stage: str, detail: str) -> None:
        self.updates.put((percent, stage, detail))

    def __exit__(self, *_):
        self.stop.set()
        if self.thread:
            self.thread.join(timeout=2)

    def _run(self):
        try:
            import ctypes
            from ctypes import wintypes
            user = ctypes.windll.user32
            user.CreateWindowExW.argtypes = [wintypes.DWORD, wintypes.LPCWSTR, wintypes.LPCWSTR,
                wintypes.DWORD, ctypes.c_int, ctypes.c_int, ctypes.c_int, ctypes.c_int,
                wintypes.HWND, wintypes.HMENU, wintypes.HINSTANCE, wintypes.LPVOID]
            user.CreateWindowExW.restype = wintypes.HWND
            user.SendMessageW.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
            user.SetWindowTextW.argtypes = [wintypes.HWND, wintypes.LPCWSTR]
            user.DestroyWindow.argtypes = [wintypes.HWND]
            ctypes.windll.comctl32.InitCommonControls()
            window = user.CreateWindowExW(0, "STATIC", f"Установка Felinema {VERSION}", 0x10C00000,
                240, 240, 540, 145, None, None, None, None)
            if not window:
                return
            label = user.CreateWindowExW(0, "STATIC", "Проверка файлов…", 0x50000000,
                20, 18, 495, 30, window, None, None, None)
            bar = user.CreateWindowExW(0, "msctls_progress32", "", 0x50000000,
                20, 58, 495, 24, window, None, None, None)
            user.SendMessageW(bar, 0x0406, 0, 100)
            names = {"verify_source": "Проверка исходных файлов", "copy": "Копирование",
                "verify_install": "Проверка установки", "shortcuts": "Создание ярлыков",
                "finish": "Завершение", "success": "Готово"}
            message = wintypes.MSG()
            while not self.stop.wait(.04):
                while user.PeekMessageW(ctypes.byref(message), None, 0, 0, 1):
                    user.TranslateMessage(ctypes.byref(message))
                    user.DispatchMessageW(ctypes.byref(message))
                latest = None
                while True:
                    try:
                        latest = self.updates.get_nowait()
                    except queue.Empty:
                        break
                if latest:
                    percent, stage, detail = latest
                    user.SetWindowTextW(label, f"{names.get(stage, stage)} — {percent}%\n{detail[-65:]}")
                    user.SendMessageW(bar, 0x0402, percent, 0)
            user.DestroyWindow(window)
        except Exception:
            return
