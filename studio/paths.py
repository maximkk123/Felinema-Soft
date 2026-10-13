"""Data belongs to the user, separately from the executable and checkout."""
from __future__ import annotations

import os
from pathlib import Path
import sys


def data_root(override: str | Path | None = None) -> Path:
    selected = override or os.environ.get("FELINEMA_DATA") or os.environ.get("VIDFORGE_DATA")
    if selected:
        root = Path(selected).expanduser().resolve()
    elif sys.platform == "win32":
        root = Path(os.environ.get("LOCALAPPDATA", Path.home() / "AppData/Local")) / "Felinema"
    elif sys.platform == "darwin":
        root = Path.home() / "Library/Application Support/Felinema"
    else:
        root = Path(os.environ.get("XDG_DATA_HOME", Path.home() / ".local/share")) / "Felinema"
    root.mkdir(parents=True, exist_ok=True)
    for name in ("assets", "jobs", "cache", "logs", "models", "backups"):
        (root / name).mkdir(exist_ok=True)
    return root


def resource_root() -> Path:
    return Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parents[1]))


def contained_file(directory: Path, relative: str, *, required: bool = True) -> Path:
    """Never serve arbitrary paths, symlinks, Windows ADS or parent traversal."""
    if not relative or ":" in relative or "\\" in relative:
        raise ValueError("Некорректное имя файла.")
    rel = Path(relative)
    if rel.is_absolute() or ".." in rel.parts:
        raise ValueError("Недопустимый путь.")
    directory = Path(directory).absolute()
    for component in (directory, *directory.parents):
        if component.is_symlink() or (hasattr(component, "is_junction") and component.is_junction()):
            raise ValueError("Каталог содержит символическую ссылку или junction.")
    root = directory.resolve()
    candidate = directory / rel
    current = directory
    for part in rel.parts:
        current = current / part
        if current.is_symlink() or (hasattr(current, "is_junction") and current.is_junction()):
            raise ValueError("Символические ссылки недопустимы.")
    if not candidate.resolve().is_relative_to(root):
        raise ValueError("Файл находится вне каталога задания.")
    if required and not candidate.is_file():
        raise FileNotFoundError(relative)
    return candidate
