import shutil
from pathlib import Path

import pytest

from scripts.check_version import ROOT, check_version
from studio.version import __version__


def test_release_metadata_and_imported_runtime_versions_agree():
    from desktop import app, build, install, installer_progress
    assert check_version(tag='v' + __version__) == __version__
    assert {app.VERSION, build.VERSION, install.VERSION, installer_progress.VERSION} == {__version__}
    assert 'Felinema ' + __version__ in build.START_NOTES


def test_wrong_tag_is_rejected_before_packaging():
    with pytest.raises(ValueError, match='does not match'):
        check_version(tag='v0.0.0')


def test_metadata_reads_are_explicit_utf8_on_every_os(monkeypatch):
    original = Path.read_text
    def read(path, *args, **kwargs):
        assert kwargs.get('encoding') == 'utf-8', f'Metadata read used the platform locale: {path}'
        return original(path, *args, **kwargs)
    monkeypatch.setattr(Path, 'read_text', read)
    assert check_version(tag='v' + __version__) == __version__


def test_stale_native_version_is_rejected(tmp_path):
    files = ['studio/version.py', 'pyproject.toml', 'uv.lock', 'frontend/package.json',
             'frontend/package-lock.json', 'desktop/version_info.txt']
    for relative in files:
        target = tmp_path / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(ROOT / relative, target)
    path = tmp_path / 'desktop/version_info.txt'
    current = 'filevers=' + str(tuple(map(int, __version__.split('.'))) + (0,))
    original = path.read_text(encoding='utf-8')
    assert original.count(current) == 1
    path.write_text(original.replace(current, 'filevers=(0, 0, 0, 0)'), encoding='utf-8')
    with pytest.raises(ValueError, match='Native numeric'):
        check_version(tmp_path)


def test_source_archive_is_identical_after_checkout_mtimes_change(tmp_path, monkeypatch):
    import os
    from desktop import build
    root = tmp_path / 'project'; root.mkdir()
    source = root / 'pyproject.toml'; source.write_text('fixture source')
    monkeypatch.setattr(build, 'ROOT', root)
    first = build.source_archive(tmp_path / 'one.zip').read_bytes()
    os.utime(source, (1700000000, 1700000000))
    second = build.source_archive(tmp_path / 'two.zip').read_bytes()
    assert first == second
