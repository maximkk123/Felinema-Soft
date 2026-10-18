"""Verified per-user installation into immutable release directories."""
from __future__ import annotations

import argparse
import base64
import hashlib
import json
import logging
import os
from pathlib import Path, PurePosixPath
import shutil
import subprocess
import sys
import tempfile
import uuid
from typing import Callable

from desktop.installer_progress import InstallProgress, ProgressWindow

from studio.processes import run as run_process
from studio.version import __version__ as VERSION
MANIFEST = "INSTALL_MANIFEST.json"
ALLOWED_DIRS = {"_internal", "desktop", "frontend", "assets", "bin", "runtime", "docs", "prerequisites", "third-party-licenses"}
ALLOWED_FILES = {"Felinema.exe", "Felinema", "Felinema.vbs", "Install-Felinema.vbs", "README_DESKTOP.md", "README.md", "README_RU.md", "START-HERE-RU.txt", "THIRD_PARTY_NOTICES.md", "LICENSE"}
RESERVED = {"CON", "PRN", "AUX", "NUL", *(f"COM{i}" for i in range(1, 10)), *(f"LPT{i}" for i in range(1, 10))}
CHUNK = 1024 * 1024
LOG = logging.getLogger("felinema.install")


def safe_relative(value: str) -> Path:
    if not isinstance(value, str) or not value or "\\" in value or "\x00" in value:
        raise ValueError("Invalid manifest path")
    path = PurePosixPath(value)
    if path.is_absolute() or any(part in {".", "..", ""} or ":" in part or part.endswith((" ", "."))
        or part.split(".")[0].upper() in RESERVED for part in value.split("/")):
        raise ValueError(f"Unsafe manifest path: {value}")
    if (len(path.parts) == 1 and value not in ALLOWED_FILES) or (len(path.parts) > 1 and path.parts[0] not in ALLOWED_DIRS):
        raise ValueError(f"Payload path is not allowlisted: {value}")
    return Path(*path.parts)


def reject_links(root: Path, relative: Path) -> Path:
    if root.is_symlink() or (hasattr(root, "is_junction") and root.is_junction()):
        raise ValueError("Links/junctions are not allowed as the payload root")
    source = root
    for part in relative.parts:
        source = source / part
        if source.is_symlink() or (hasattr(source, "is_junction") and source.is_junction()):
            raise ValueError(f"Links/junctions are not allowed in the payload: {relative}")
    if not source.resolve().is_relative_to(root.resolve()):
        raise ValueError(f"Payload leaves source directory: {relative}")
    return source


def load_manifest(source: Path) -> dict:
    manifest_path = reject_links(source, Path(MANIFEST))
    if manifest_path.stat().st_size > 16 * 1024 * 1024:
        raise ValueError("Manifest is too large")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    if manifest.get("version") != VERSION or not isinstance(manifest.get("files"), list) or not manifest["files"]:
        raise ValueError("Manifest version or file list is invalid")
    seen = set()
    for entry in manifest["files"]:
        relative = safe_relative(entry["path"])
        normalized = relative.as_posix().casefold()
        if normalized in seen:
            raise ValueError(f"Duplicate manifest path: {relative}")
        seen.add(normalized)
        if type(entry.get("bytes")) is not int or entry["bytes"] < 0:
            raise ValueError(f"Invalid byte count: {relative}")
        digest = entry.get("sha256", "")
        if len(digest) != 64 or any(char not in "0123456789abcdef" for char in digest):
            raise ValueError(f"Invalid checksum: {relative}")
    executable = "felinema.exe" if "felinema.exe" in seen else "felinema"
    suffix = ".exe" if executable.endswith(".exe") else ""
    required = {executable, "_internal/frontend/dist/index.html",
                f"_internal/desktop/bin/ffmpeg{suffix}", f"_internal/desktop/bin/ffprobe{suffix}"}
    missing = required - seen
    if missing:
        raise ValueError("Incomplete application manifest: " + ", ".join(sorted(missing)))
    return manifest


def verify(source: Path, manifest: dict, progress: InstallProgress, stage: str) -> None:
    total = sum(entry["bytes"] for entry in manifest["files"])
    done = 0
    progress.update(stage, 0, total)
    for entry in manifest["files"]:
        path = reject_links(source, safe_relative(entry["path"]))
        if not path.is_file() or path.stat().st_size != entry["bytes"]:
            raise ValueError(f"Missing/incomplete payload file: {entry['path']}")
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while chunk := stream.read(CHUNK):
                digest.update(chunk)
                done += len(chunk)
                progress.update(stage, done, total, entry["path"])
        if digest.hexdigest() != entry["sha256"]:
            raise ValueError(f"SHA-256 mismatch: {entry['path']}")
    progress.update(stage, total, total)


def create_shortcuts(release: Path, destination: Path) -> None:
    if os.name != "nt":
        raise RuntimeError("Создание Windows-ярлыков доступно только в Windows.")
    executable = release / "Felinema.exe"
    if not executable.is_file():
        raise FileNotFoundError(executable)
    # UTF-16 encoded PowerShell handles spaces/Cyrillic without command injection.
    def quote(value: Path) -> str:
        return "'" + str(value).replace("'", "''") + "'"
    script = (
        "$ErrorActionPreference='Stop';$s=New-Object -ComObject WScript.Shell;"
        "$dirs=@([Environment]::GetFolderPath('Desktop'),[Environment]::GetFolderPath('Programs'));"
        "foreach($d in $dirs){$link=$s.CreateShortcut((Join-Path $d 'Felinema.lnk'));"
        f"$link.TargetPath={quote(executable)};$link.WorkingDirectory={quote(release)};"
        f"$link.IconLocation={quote(executable)};$link.Save()}}"
    )
    encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
    run_process(["powershell.exe", "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded],
        check=True, capture_output=True, timeout=30)


def install(source: Path, destination: Path, progress: InstallProgress | None = None,
            shortcuts: Callable[[Path, Path], None] = create_shortcuts) -> Path:
    reject_links(source, Path("."))
    reject_links(destination, Path("releases"))
    source, destination = source.resolve(), destination.resolve()
    progress = progress or InstallProgress()
    manifest = load_manifest(source)
    LOG.info("verify source=%s destination=%s", source, destination)
    verify(source, manifest, progress, "verify_source")
    fingerprint = hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()[:12]
    releases = destination / "releases"
    release = releases / f"{VERSION}-{fingerprint}"
    reject_links(destination, release.relative_to(destination))
    if release.exists():
        LOG.info("repair existing release=%s", release)
        verify(release, manifest, progress, "verify_install")
    else:
        releases.mkdir(parents=True, exist_ok=True)
        staging = releases / f".staging-{uuid.uuid4().hex}"
        staging.mkdir()
        try:
            total = sum(entry["bytes"] for entry in manifest["files"])
            done = 0
            for entry in manifest["files"]:
                relative = safe_relative(entry["path"])
                original = reject_links(source, relative)
                target = staging / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                with original.open("rb") as reader, target.open("xb") as writer:
                    while chunk := reader.read(CHUNK):
                        writer.write(chunk)
                        done += len(chunk)
                        progress.update("copy", done, total, entry["path"])
                shutil.copymode(original, target)
            (staging / MANIFEST).write_text(json.dumps(manifest, ensure_ascii=False, indent=2), encoding="utf-8")
            verify(staging, manifest, progress, "verify_install")
            # Never overwrite a live installed release. Racing installs fail safely.
            staging.rename(release)
            LOG.info("release ready=%s", release)
        except BaseException:
            shutil.rmtree(staging, ignore_errors=True)
            LOG.exception("staging failed source=%s destination=%s", source, staging)
            raise
    progress.update("shortcuts", detail=str(release))
    try:
        shortcuts(release, destination)
    except Exception:
        LOG.exception("Shortcut creation failed; verified release preserved=%s", release)
        raise
    progress.update("finish")
    with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=destination, delete=False, prefix=".current-") as output:
        json.dump({"version": VERSION, "release": str(release)}, output)
        temporary = Path(output.name)
    os.replace(temporary, destination / "current-release.json")
    progress.update("success")
    return release


def write_manifest(source: Path) -> Path:
    files = []
    for path in sorted(source.rglob("*")):
        if path.name == MANIFEST or path.is_dir():
            continue
        relative = path.relative_to(source)
        safe_relative(relative.as_posix())
        reject_links(source, relative)
        digest = hashlib.sha256()
        with path.open("rb") as stream:
            while chunk := stream.read(CHUNK):
                digest.update(chunk)
        files.append({"path": relative.as_posix(), "bytes": path.stat().st_size, "sha256": digest.hexdigest()})
    output = source / MANIFEST
    output.write_text(json.dumps({"version": VERSION, "files": files}, ensure_ascii=False, indent=2), encoding="utf-8")
    return output


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path(sys.executable).parent if getattr(sys, "frozen", False) else Path(__file__).resolve().parents[1])
    parser.add_argument("--destination", type=Path, default=Path(os.environ.get("LOCALAPPDATA", Path.home())) / "Programs" / "Felinema")
    arguments = parser.parse_args(argv)
    log_path = Path(tempfile.gettempdir()) / "Felinema-install.log"
    logging.basicConfig(filename=log_path, level=logging.INFO, encoding="utf-8", format="%(asctime)s %(levelname)s %(message)s")
    try:
        with ProgressWindow() as window:
            release = install(arguments.source, arguments.destination, InstallProgress(window.update))
        if os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, f"Felinema установлена.\n{release}\nЯрлыки добавлены на рабочий стол и в меню Пуск.", "Felinema", 0x40)
        return 0
    except Exception as exc:
        LOG.exception("Installation failed")
        message = f"Установка Felinema не завершена: {exc}\nЖурнал: {log_path}"
        if os.name == "nt":
            import ctypes
            ctypes.windll.user32.MessageBoxW(None, message, "Felinema", 0x10)
        else:
            print(message, file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
