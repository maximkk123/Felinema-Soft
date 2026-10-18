"""Observe visible Windows consoles during a native package regression check."""
from __future__ import annotations

import os
import threading


def visible_consoles():
    import ctypes
    from ctypes import wintypes

    user = ctypes.WinDLL('user32', use_last_error=True)
    callback_type = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
    user.EnumWindows.argtypes = (callback_type, wintypes.LPARAM)
    user.EnumWindows.restype = wintypes.BOOL
    user.IsWindowVisible.argtypes = (wintypes.HWND,)
    user.IsWindowVisible.restype = wintypes.BOOL
    user.GetClassNameW.argtypes = (wintypes.HWND, wintypes.LPWSTR, ctypes.c_int)
    user.GetClassNameW.restype = ctypes.c_int
    found = set()

    @callback_type
    def visit(handle, _):
        if user.IsWindowVisible(handle):
            name = ctypes.create_unicode_buffer(256)
            if not user.GetClassNameW(handle, name, len(name)):
                return True  # A window may close between enumeration and lookup.
            if name.value in {'ConsoleWindowClass', 'CASCADIA_HOSTING_WINDOW_CLASS'}:
                found.add(int(handle))
        return True

    if not user.EnumWindows(visit, 0):
        raise OSError('Cannot enumerate native windows for the console regression check.')
    return found


class ConsoleProbe:
    """Exclude the runner's existing console; observe new windows every 20 ms.

    No titles or process command lines are collected. This runs on a dedicated
    CI desktop; any newly visible console during the application check fails it.
    """

    def __init__(self, *, enabled=None, snapshot=visible_consoles):
        self.enabled = os.name == 'nt' if enabled is None else enabled
        self.snapshot = snapshot
        self.stop_event = threading.Event()
        self.new_windows = set()
        self.samples = 0
        self.failed = False

    def __enter__(self):
        if self.enabled:
            self.baseline = self.snapshot()
            self.thread = threading.Thread(target=self._observe, daemon=True)
            self.thread.start()
        return self

    def _observe(self):
        try:
            while not self.stop_event.is_set():
                self.new_windows.update(self.snapshot() - self.baseline)
                self.samples += 1
                self.stop_event.wait(.02)
        except Exception:
            # A crashed observer must never produce a successful native proof.
            self.failed = True

    def __exit__(self, kind, error, traceback):
        if self.enabled:
            self.stop_event.set()
            self.thread.join(timeout=5)
            if kind is None:
                if self.thread.is_alive() or self.failed or not self.samples:
                    raise RuntimeError('Native console observation did not complete.')
                if self.new_windows:
                    raise RuntimeError('A visible console window opened during the packaged application check.')

    def proof(self):
        return {'supported': self.enabled, 'samples': self.samples,
                'new_visible_consoles': len(self.new_windows)}
