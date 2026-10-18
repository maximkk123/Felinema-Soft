"""Launch background engines and probes without creating Windows console windows.

Keep the standard subprocess contracts for streams, errors, timeouts and process
ownership. Explicit user actions that open another application's GUI do not use
these helpers.
"""
from __future__ import annotations

import subprocess
import sys

_WINDOWS = sys.platform == "win32"


def _options(kwargs):
    if _WINDOWS:
        kwargs["creationflags"] = kwargs.get("creationflags", 0) | subprocess.CREATE_NO_WINDOW
    return kwargs


def run(*args, **kwargs):
    return subprocess.run(*args, **_options(kwargs))


def popen(*args, **kwargs):
    return subprocess.Popen(*args, **_options(kwargs))
