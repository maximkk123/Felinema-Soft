"""Reproducible source packaging and native onedir builds on the target OS."""
from __future__ import annotations

import argparse
import hashlib
import importlib.metadata
import json
import os
from pathlib import Path
import platform
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import zipfile

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))
from desktop.install import write_manifest

from studio.version import __version__ as VERSION
PROJECT_DIRS = ("studio", "autotube", "desktop", "frontend", "scripts", "tests", "docs", "assets", "examples", ".github")
PROJECT_FILES = ("pyproject.toml", "uv.lock", "requirements.lock.txt", "README.md", "README_RU.md", "README_DESKTOP.md", "THIRD_PARTY_NOTICES.md", "LICENSE", ".gitignore", ".gitattributes", ".python-version", "run.py")
EXCLUDED = {".git", ".venv", ".bootstrap", ".aws", ".ssh", ".gnupg", "__pycache__", ".pytest_cache", ".mypy_cache", ".ruff_cache", ".cache", "node_modules", "dist", "build", "outputs", "data", "logs", ".idea", ".vscode", "test-results", "playwright-report", ".vite"}
# V7 A-L0521: demonstration/test media belong in repository evidence, not the
# public source distribution. Only these reviewed application icons are media
# dependencies; fonts and their licences remain part of the runnable source.
RUNTIME_MEDIA = {"desktop/felinema.ico", "desktop/felinema.png", "desktop/felinema.svg", "frontend/public/cat.svg"}
MEDIA_SUFFIXES = {".png", ".jpg", ".jpeg", ".webp", ".gif", ".bmp", ".tif", ".tiff", ".svg", ".ico", ".avif",
                  ".mp4", ".mov", ".mkv", ".webm", ".avi", ".m4v", ".mpeg", ".mpg", ".ts",
                  ".wav", ".mp3", ".aac", ".m4a", ".flac", ".ogg", ".opus", ".aiff"}
PAYLOAD_SUFFIXES = {".zip", ".7z", ".rar", ".tar", ".gz", ".bz2", ".xz", ".safetensors", ".ckpt", ".pt", ".pth", ".onnx", ".bin"}
START_NOTES = f"""Felinema {VERSION} — настольная студия

Готовый Windows-пакет: распакуйте архив целиком. Запустите Felinema.exe.
Для установки и ярлыков откройте Install-Felinema.vbs.
Не перемещайте EXE отдельно от папки _internal.

Архив исходников: установите Python 3.11–3.13, uv и Node.js 22.
В корне проекта: uv sync --frozen --extra desktop --extra dev --extra vision --extra asr
В frontend: npm ci && npm run build
Затем в корне: uv run --no-sync python -m desktop.app
На Windows также можно открыть scripts/launch_windows.vbs.
Системные FFmpeg/ffprobe обязательны при запуске из исходников.

Данные и проекты хранятся отдельно от приложения; обновление их не удаляет.
Подробная инструкция и ограничения: README_DESKTOP.md и README.md.
Тестовые медиа и архивы проектов исключены из source.zip по ТЗ A-L0521.
Для воспроизведения проверок с готовыми медиа используйте Git checkout:
https://github.com/maximkk123/Felinema-Soft
"""


def materialize_bundle_links(bundle: Path) -> None:
    """PyInstaller uses library symlinks on Linux; installer payloads are regular files."""
    for path in sorted(bundle.rglob("*")):
        if not path.is_symlink():
            continue
        target = path.resolve(strict=True)
        if not target.is_relative_to(bundle.resolve()) or not target.is_file():
            raise ValueError(f"Unsafe or unsupported bundle symlink: {path.relative_to(bundle)}")
        with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".library-", delete=False) as stream:
            temporary = Path(stream.name)
        try:
            shutil.copy2(target, temporary)
            os.replace(temporary, path)
        finally:
            temporary.unlink(missing_ok=True)


def source_archive(output: Path) -> Path:
    # A Git checkout publishes tracked files only: unrelated local notes must
    # not become public merely because they live under a source directory.
    try:
        tracked = subprocess.run(["git", "ls-files", "--cached", "-z"], cwd=ROOT, capture_output=True, check=True)
        candidates = {ROOT / os.fsdecode(name) for name in tracked.stdout.split(b"\0") if name}
    except (OSError, subprocess.CalledProcessError):
        # Re-packaging an extracted source archive does not require Git.
        candidates = {ROOT / name for name in PROJECT_FILES}
        for directory in PROJECT_DIRS:
            candidates.update((ROOT / directory).rglob("*"))
    output.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(candidates):
            relative = path.relative_to(ROOT)
            if not path.is_file() or any(part in EXCLUDED or part.endswith(".egg-info") for part in relative.parts):
                continue
            if any(parent.is_symlink() for parent in (path, *path.parents) if parent != ROOT):
                continue
            if any(part.startswith(".env") and part not in {".env.example", ".env.template"} for part in relative.parts):
                continue
            if path.suffix.lower() in {".pyc", ".pyo", ".log", ".pem", ".key", ".p12", ".pfx", ".sqlite", ".db", ".tsbuildinfo"}:
                continue
            if path.name in {".DS_Store", "credentials.json", "secrets.json", "id_rsa", "id_ed25519"}:
                continue
            if any(part.lower() in {"private", ".private", "secrets", "credentials"} for part in relative.parts):
                continue
            if path.suffix.lower() in PAYLOAD_SUFFIXES:
                continue
            # .ts is also TypeScript, so only transport-stream media outside
            # the source trees are excluded by that ambiguous extension.
            media = path.suffix.lower() in MEDIA_SUFFIXES and not (
                path.suffix.lower() == ".ts" and relative.parts[0] in {"frontend", "scripts", "tests"})
            if media and relative.as_posix() not in RUNTIME_MEDIA:
                continue
            # Checkout mtimes differ between runners. Fixed ZIP timestamps and
            # modes keep identical source commits byte-for-byte reproducible.
            info = zipfile.ZipInfo((Path(f"Felinema-{VERSION}") / relative).as_posix())
            info.compress_type = zipfile.ZIP_DEFLATED
            info.external_attr = (0o100755 if path.stat().st_mode & 0o111 else 0o100644) << 16
            with path.open('rb') as source, archive.open(info, 'w') as target:
                shutil.copyfileobj(source, target)
        info = zipfile.ZipInfo(f"Felinema-{VERSION}/START-HERE-RU.txt")
        info.compress_type = zipfile.ZIP_DEFLATED
        info.external_attr = 0o100644 << 16
        archive.writestr(info, START_NOTES)
    with output.open('rb') as source:
        digest = hashlib.file_digest(source, 'sha256').hexdigest()
    output.with_name(output.name + ".sha256").write_text(f"{digest}  {output.name}\n", encoding="utf-8")
    return output


def collect_licenses(destination: Path, ffmpeg_dir: Path) -> None:
    destination.mkdir(parents=True, exist_ok=True)
    versions = []
    for distribution in importlib.metadata.distributions():
        name = distribution.metadata.get("Name", "unknown")
        versions.append(f"{name}=={distribution.version}")
        for relative in distribution.files or ():
            if any(word in relative.name.lower() for word in ("license", "licence", "notice", "copying")):
                source = Path(distribution.locate_file(relative))
                if source.is_file():
                    target = destination / name / str(relative).replace("..", "_")
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source, target)
    (destination / "versions.txt").write_text("\n".join(sorted(set(versions))) + "\n", encoding="utf-8")
    executable = ffmpeg_dir / ("ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    receipts = []
    for name in ("ffmpeg", "ffprobe"):
        binary = ffmpeg_dir / (name + (".exe" if os.name == "nt" else ""))
        digest = hashlib.sha256()
        with binary.open("rb") as source:
            while chunk := source.read(1024 * 1024):
                digest.update(chunk)
        receipts.append({"name": binary.name, "bytes": binary.stat().st_size, "sha256": digest.hexdigest()})
    (destination / "FFmpeg-binaries.json").write_text(json.dumps(receipts, indent=2), encoding="utf-8")
    for argument, filename in (("-L", "FFmpeg-license.txt"), ("-version", "FFmpeg-build.txt")):
        result = subprocess.run([str(executable), argument], capture_output=True, text=True, check=True)
        (destination / filename).write_text(result.stdout + result.stderr, encoding="utf-8")
    for directory in (ffmpeg_dir, ffmpeg_dir.parent):
        for pattern in ("LICENSE*", "COPYING*", "NOTICE*", "LICENSES/*"):
            for source in directory.glob(pattern):
                if source.is_file():
                    shutil.copy2(source, destination / f"FFmpeg-{source.name}")
    if sys.platform.startswith("linux") and shutil.which("dpkg-query"):
        libraries = {executable}
        linked = subprocess.run(["ldd", str(executable)], capture_output=True, text=True)
        libraries.update(Path(path) for path in re.findall(r"(/[^\s()]+)", linked.stdout))
        packages = set()
        for library in libraries:
            for candidate in (library, library.resolve()):
                owner = subprocess.run(["dpkg-query", "-S", str(candidate)], capture_output=True, text=True)
                if owner.returncode == 0:
                    packages.update(line.rpartition(": ")[0] for line in owner.stdout.splitlines())
                    break
        versions = []
        for package in sorted(packages):
            copyright_file = Path("/usr/share/doc") / package.split(":")[0] / "copyright"
            if copyright_file.is_file():
                target = destination / "system" / package.replace(":", "-")
                target.mkdir(parents=True, exist_ok=True)
                shutil.copy2(copyright_file, target / "copyright")
            details = subprocess.run(["dpkg-query", "-W", "-f=${binary:Package} ${Version} source=${source:Package} ${source:Version}\\n", package], capture_output=True, text=True)
            if details.returncode == 0:
                versions.append(details.stdout.strip())
        (destination / "FFmpeg-system-packages.txt").write_text(
            "\n".join(versions) + "\nCorresponding Debian sources: https://sources.debian.org/\n", encoding="utf-8")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-only", action="store_true")
    parser.add_argument("--skip-frontend", action="store_true")
    parser.add_argument("--ffmpeg-dir", type=Path)
    parser.add_argument("--installer", action="store_true", help="Build an Inno Setup installer on Windows.")
    args = parser.parse_args(argv)
    if args.installer and os.name != "nt":
        parser.error("Windows installers must be built on Windows.")
    source = source_archive(ROOT / "dist" / f"Felinema-{VERSION}-source.zip")
    print(f"Source project: {source}", flush=True)
    if args.source_only:
        return 0
    if not args.skip_frontend:
        npm = shutil.which("npm.cmd" if os.name == "nt" else "npm")
        if not npm:
            parser.error("Node.js/npm is required to build the frontend.")
        subprocess.run([npm, "ci"], cwd=ROOT / "frontend", check=True)
        subprocess.run([npm, "run", "build"], cwd=ROOT / "frontend", check=True)
    if not (ROOT / "frontend" / "dist" / "index.html").is_file():
        parser.error("frontend/dist is missing; build the frontend first.")
    binary_suffix = ".exe" if os.name == "nt" else ""
    ffmpeg_path = shutil.which("ffmpeg" + binary_suffix)
    ffmpeg_dir = args.ffmpeg_dir or (Path(ffmpeg_path).parent if ffmpeg_path else None)
    if not ffmpeg_dir or any(not (ffmpeg_dir / (name + binary_suffix)).is_file() for name in ("ffmpeg", "ffprobe")):
        parser.error("Supply --ffmpeg-dir containing both real ffmpeg and ffprobe executables.")
    environment = os.environ.copy()
    environment["FELINEMA_BUILD_FFMPEG"] = str(ffmpeg_dir.resolve())
    environment.setdefault("PYINSTALLER_CONFIG_DIR", str(ROOT / "build" / ".pyinstaller-cache"))
    subprocess.run([sys.executable, "-m", "PyInstaller", "--noconfirm", "--clean", str(ROOT / "desktop" / "Felinema.spec")], cwd=ROOT, env=environment, check=True)
    bundle = ROOT / "dist" / "Felinema"
    materialize_bundle_links(bundle)
    collect_licenses(bundle / "third-party-licenses", ffmpeg_dir)
    for filename in ("README.md", "README_RU.md", "README_DESKTOP.md", "THIRD_PARTY_NOTICES.md", "LICENSE"):
        if (ROOT / filename).is_file():
            shutil.copy2(ROOT / filename, bundle / filename)
    (bundle / "START-HERE-RU.txt").write_text(START_NOTES, encoding="utf-8")
    if os.name == "nt":
        for filename in ("Install-Felinema.vbs", "Felinema.vbs"):
            shutil.copy2(ROOT / "desktop" / filename, bundle / filename)
    manifest_path = write_manifest(bundle)
    archive_base = ROOT / "dist" / f"Felinema-{VERSION}-{sys.platform}-{platform.machine()}"
    if os.name == "nt":
        archive = Path(shutil.make_archive(str(archive_base), "zip", bundle.parent, bundle.name))
    else:
        archive = Path(str(archive_base) + ".tar.gz")
        with tarfile.open(archive, "w:gz") as output:
            output.add(bundle, arcname=bundle.name)
    digest = hashlib.sha256(archive.read_bytes()).hexdigest()
    (archive.parent / (archive.name + ".sha256")).write_text(f"{digest}  {archive.name}\n", encoding="utf-8")
    print(f"Native {sys.platform} package: {archive}")
    if args.installer:
        compiler = shutil.which("ISCC.exe") or str(Path(os.environ.get("PROGRAMFILES(X86)", "C:/Program Files (x86)")) / "Inno Setup 6" / "ISCC.exe")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        release_id = VERSION + "-" + hashlib.sha256(json.dumps(manifest, sort_keys=True).encode()).hexdigest()[:12]
        subprocess.run([compiler, f"/DReleaseId={release_id}", str(ROOT / "desktop" / "installer.iss")], cwd=ROOT, check=True)
        installer = ROOT / 'dist' / f'Felinema-{VERSION}-Windows-x64-Setup.exe'
        digest = hashlib.sha256(installer.read_bytes()).hexdigest()
        installer.with_name(installer.name + '.sha256').write_text(f'{digest}  {installer.name}\n', encoding='utf-8')
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
