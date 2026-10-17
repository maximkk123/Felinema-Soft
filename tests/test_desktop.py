import hashlib
import json
from pathlib import Path

import pytest

from desktop import app, build, install
from desktop.installer_progress import InstallProgress


def payload(tmp_path):
    source = tmp_path / "исходный архив"
    source.mkdir()
    (source / "Felinema.exe").write_bytes(b"real test payload" * 120000)
    (source / "_internal").mkdir()
    (source / "_internal" / "runtime.dll").write_bytes(b"runtime")
    for name in ("frontend/dist/index.html", "desktop/bin/ffmpeg.exe", "desktop/bin/ffprobe.exe"):
        asset = source / "_internal" / name
        asset.parent.mkdir(parents=True, exist_ok=True)
        asset.write_bytes(b"fixture")
    install.write_manifest(source)
    return source


def test_single_instance_uses_os_lock_and_recovers(tmp_path):
    lock = tmp_path / "session.lock"
    with app.SingleInstance(lock):
        with pytest.raises(app.AlreadyRunning):
            with app.SingleInstance(lock):
                pass
    with app.SingleInstance(lock):
        pass


def test_user_data_override_and_legacy(monkeypatch, tmp_path):
    monkeypatch.setenv("VIDFORGE_DATA", str(tmp_path / "legacy"))
    monkeypatch.delenv("FELINEMA_DATA", raising=False)
    assert app.data_directory() == tmp_path / "legacy"
    monkeypatch.setenv("FELINEMA_DATA", str(tmp_path / "new"))
    assert app.data_directory() == tmp_path / "new"


def test_install_verifies_bytes_preserves_user_data_and_repairs(tmp_path):
    source = payload(tmp_path)
    target = tmp_path / "Приложения" / "Felinema"
    data = tmp_path / "user-data"
    data.mkdir()
    (data / "project.json").write_text("preserve", encoding="utf-8")
    updates, calls = [], []
    progress = InstallProgress(lambda *args: updates.append(args))
    release = install.install(source, target, progress, lambda *args: calls.append(args))
    assert (release / "Felinema.exe").read_bytes() == (source / "Felinema.exe").read_bytes()
    assert (data / "project.json").read_text(encoding="utf-8") == "preserve"
    assert updates[-1][0] == 100
    assert [item[0] for item in updates] == sorted(item[0] for item in updates)
    assert len([item for item in updates if item[1] == "copy"]) > 1
    assert install.install(release, target, shortcuts=lambda *args: calls.append(args)) == release
    assert len(calls) == 2
    assert len(list((target / "releases").iterdir())) == 1


def test_corrupt_payload_fails_before_copy(tmp_path):
    source = payload(tmp_path)
    (source / "Felinema.exe").write_bytes(b"changed")
    target = tmp_path / "install"
    with pytest.raises(ValueError, match="incomplete"):
        install.install(source, target)
    assert not target.exists()


def test_hash_mismatch_even_with_same_size(tmp_path):
    source = payload(tmp_path)
    binary = source / "_internal" / "runtime.dll"
    binary.write_bytes(b"changed")
    with pytest.raises(ValueError, match="SHA-256"):
        install.install(source, tmp_path / "install")


@pytest.mark.parametrize("path", ["../outside", "/tmp/escape", "_internal/../escape", "_internal/a:stream", "_internal/CON.txt", "_internal/a.", "_internal\\bad", "unknown.txt"])
def test_installer_rejects_unsafe_manifest_paths(path):
    with pytest.raises(ValueError):
        install.safe_relative(path)


def test_symlink_is_rejected(tmp_path):
    source = payload(tmp_path)
    original = source / "_internal" / "runtime.dll"
    original.unlink()
    private = tmp_path / "private"
    private.write_bytes(b"runtime")
    try:
        original.symlink_to(private)
    except OSError:
        pytest.skip("symlink creation not allowed by this Windows account")
    with pytest.raises(ValueError, match="Links"):
        install.install(source, tmp_path / "install")


def test_shortcut_failure_preserves_verified_release_without_success(tmp_path):
    source = payload(tmp_path)
    updates = []
    def fail(*_):
        raise OSError("shortcut failure")
    target = tmp_path / "install"
    with pytest.raises(OSError, match="shortcut failure"):
        install.install(source, target, InstallProgress(lambda *args: updates.append(args)), fail)
    assert list((target / "releases").glob("*/Felinema.exe"))
    assert not list((target / "releases").glob(".staging-*"))
    assert max(item[0] for item in updates) < 100
    assert not (target / "current-release.json").exists()


def test_copy_failure_removes_only_staging(tmp_path, monkeypatch):
    source = payload(tmp_path)
    target = tmp_path / "install"
    target.mkdir()
    (target / "keep.txt").write_text("old installation", encoding="utf-8")
    original_open = Path.open
    def fail_copy(path, mode="r", *args, **kwargs):
        if mode == "xb":
            raise OSError("disk full")
        return original_open(path, mode, *args, **kwargs)
    monkeypatch.setattr(Path, "open", fail_copy)
    with pytest.raises(OSError, match="disk full"):
        install.install(source, target)
    assert (target / "keep.txt").read_text(encoding="utf-8") == "old installation"
    assert not list((target / "releases").iterdir())


def test_source_archive_contains_project_and_omits_local_private_files(tmp_path, monkeypatch):
    import zipfile
    root = tmp_path / "project"
    (root / "desktop").mkdir(parents=True)
    (root / "frontend" / "node_modules").mkdir(parents=True)
    (root / "studio" / "__pycache__").mkdir(parents=True)
    for relative in ("desktop/app.py", "frontend/package-lock.json", "pyproject.toml", "uv.lock", ".gitignore", ".gitattributes", "studio/.env", "frontend/node_modules/local.js", "studio/__pycache__/cache.pyc"):
        (root / relative).write_text("fixture", encoding="utf-8")
    monkeypatch.setattr(build, "ROOT", root)
    archive = build.source_archive(tmp_path / "source.zip")
    with zipfile.ZipFile(archive) as stream:
        names = stream.namelist()
    assert any(name.endswith("/.gitignore") for name in names)
    assert any(name.endswith("/frontend/package-lock.json") for name in names)
    assert any(name.endswith("/desktop/app.py") for name in names)
    assert not any("node_modules" in name or "__pycache__" in name or name.endswith(".env") for name in names)
    assert archive.with_name(archive.name + '.sha256').read_text(encoding="utf-8").split()[0] == hashlib.sha256(archive.read_bytes()).hexdigest()


def test_public_source_excludes_test_media_and_untracked_private_files(tmp_path, monkeypatch):
    import subprocess
    import zipfile
    root = tmp_path / 'project'
    root.mkdir()
    included = ['studio/app.py', 'desktop/felinema.png', 'frontend/public/cat.svg',
                'assets/fonts/Example.ttf', 'docs/demo/verification.json', 'tests/test_story.py']
    excluded = ['docs/demo/output.MP4', 'docs/demo/contact.png', 'tests/fixtures/voice.wav',
                'examples/reference.mov', 'docs/evidence/project.zip', 'assets/test-movie.mkv',
                'docs/private/notes.txt', 'studio/credentials.json']
    for name in included + excluded:
        target = root / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(b'fixture')
    subprocess.run(['git', 'init', '--quiet', str(root)], check=True)
    subprocess.run(['git', '-C', str(root), 'add', '.'], check=True)
    private = root / 'studio/local-customer-notes.txt'
    private.write_text('private untracked material', encoding='utf-8')
    monkeypatch.setattr(build, 'ROOT', root)
    archive = build.source_archive(tmp_path / 'source.zip')
    with zipfile.ZipFile(archive) as stream:
        names = {name.split('/', 1)[1] for name in stream.namelist()}
    assert set(included) <= names
    assert not set(excluded) & names
    assert 'studio/local-customer-notes.txt' not in names
    assert all((root / name).is_file() for name in included + excluded)


def test_packaged_voice_requires_complete_data_and_license(tmp_path):
    from desktop.runtime_payloads import espeak_payload
    voice = tmp_path / 'espeak-ng.exe'
    voice.write_bytes(b'executable fixture')
    with pytest.raises(ValueError, match='phondata'):
        espeak_payload(voice)
    data = tmp_path / 'espeak-ng-data'
    data.mkdir()
    (data / 'phondata').write_bytes(b'voice data fixture')
    with pytest.raises(ValueError, match='COPYING'):
        espeak_payload(voice)
    (tmp_path / 'COPYING-Felinema-eSpeak.txt').write_text('GPL fixture', encoding='utf-8')
    (tmp_path / 'libespeak-ng.dll').write_bytes(b'library fixture')
    binaries, datas = espeak_payload(voice)
    assert (str(voice), 'desktop/bin') in binaries
    assert (str(tmp_path / 'libespeak-ng.dll'), 'desktop/bin') in binaries
    assert (str(data), 'desktop/bin/espeak-ng-data') in datas


@pytest.mark.parametrize('parent_voice_configured', [False, True])
def test_packaged_voice_environment_uses_bundled_data(monkeypatch, tmp_path, parent_voice_configured):
    voice = tmp_path / 'desktop/bin/espeak-ng.exe'
    voice.parent.mkdir(parents=True)
    voice.write_bytes(b'fixture')
    voice_names = ('FELINEMA_ESPEAK', 'ESPEAK_DATA_PATH')
    for name in voice_names:
        if parent_voice_configured:
            monkeypatch.setenv(name, 'parent-voice-configuration')
        else:
            monkeypatch.delenv(name, raising=False)
    names = (*voice_names, 'FELINEMA_DATA', 'PYTHONUTF8', 'PYTHONIOENCODING', 'PATH', 'QT_API')
    before = {name: app.os.environ.get(name) for name in names}
    with monkeypatch.context() as isolated:
        isolated.setattr(app, 'resource_root', lambda: tmp_path)
        # delenv does not register undo when a key was absent. Register every
        # production mutation first, then exercise real missing-key discovery.
        for name in names:
            isolated.setenv(name, app.os.environ.get(name, ''))
        for name in voice_names:
            isolated.delenv(name)
        app.configure_environment(tmp_path / 'data')
        assert app.os.environ['FELINEMA_ESPEAK'] == str(voice)
        assert app.os.environ['ESPEAK_DATA_PATH'] == str(voice.parent)
    assert {name: app.os.environ.get(name) for name in names} == before


def test_windowed_engine_initializes_streams_before_uvicorn(tmp_path, monkeypatch):
    import sys
    recorded = []
    monkeypatch.setattr(app, "configure_environment", lambda _: None)
    monkeypatch.setattr(sys, "stdout", None)
    monkeypatch.setattr(sys, "stderr", None)
    def run_module(name, run_name, alter_sys):
        assert alter_sys is True
        recorded.append((name, run_name, list(sys.argv), sys.stdout is not None, sys.stderr is not None))
    monkeypatch.setattr(app.runpy, "run_module", run_module)
    monkeypatch.setattr(sys, "argv", ["Felinema.exe"])
    try:
        assert app.main(["--engine", "api", "--data-dir", str(tmp_path), "--port", "9123"]) == 0
        assert recorded == [("studio.api", "__main__", ["studio.api", "--port", "9123", "--data-dir", str(tmp_path)], True, True)]
    finally:
        sys.stdout.close()
        sys.stderr.close()
