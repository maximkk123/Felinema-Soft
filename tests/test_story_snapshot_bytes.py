"""Content-addressed Story snapshots keep the same bytes on Windows and Unix."""
import hashlib
import json

import pytest

from autotube.story import _write_story_blocks, demo_config
from studio import runtime


@pytest.fixture
def windows_text_defaults(monkeypatch):
    original = runtime.tempfile.NamedTemporaryFile

    def windows_temporary_file(*args, **kwargs):
        # Emulate Windows text mode on any host while honoring an explicit
        # newline policy chosen by the actual atomic writer.
        kwargs.setdefault('newline', '\r\n')
        return original(*args, **kwargs)

    monkeypatch.setattr(runtime.tempfile, 'NamedTemporaryFile', windows_temporary_file)


def test_repeated_story_snapshot_is_hash_valid_with_windows_text_defaults(tmp_path, windows_text_defaults):
    script = 'Кот вернулся домой.\n猫が帰宅した。\r\nمرحبا بالعالم.'
    config = demo_config().model_copy(update={'script_text': script})
    _write_story_blocks(tmp_path, config, {'status': 'in_progress', 'scenes': []})
    first = json.loads((tmp_path / 'blocks.json').read_bytes())
    proof = first['config_snapshot']
    snapshot = tmp_path / proof['file']
    original = snapshot.read_bytes()

    assert hashlib.sha256(original).hexdigest() == proof['sha256']
    assert snapshot.name == f"story-config-{proof['sha256']}.json"
    assert b'\r\n' not in original
    assert json.loads(original)['script_text'] == script
    assert json.loads(original) == config.model_dump(mode='json')

    scenes = [{'id': 'scene-1', 'text': script}]
    _write_story_blocks(tmp_path, config, {'status': 'rendered_and_decoded', 'scenes': scenes})
    updated = json.loads((tmp_path / 'blocks.json').read_bytes())
    assert updated['status'] == 'rendered_and_decoded' and updated['scenes'] == scenes
    assert updated['config_snapshot'] == proof
    assert snapshot.read_bytes() == original


def test_corrupt_story_snapshot_is_rejected_without_replacing_evidence(tmp_path, windows_text_defaults):
    config = demo_config()
    _write_story_blocks(tmp_path, config, {'status': 'in_progress', 'scenes': [{'id': 'original'}]})
    blocks_path = tmp_path / 'blocks.json'
    original_blocks = blocks_path.read_bytes()
    proof = json.loads(original_blocks)['config_snapshot']
    snapshot = tmp_path / proof['file']
    corrupted = snapshot.read_bytes() + b' '
    snapshot.write_bytes(corrupted)
    # Even semantically identical JSON must fail its immutable byte proof.
    assert json.loads(corrupted) == config.model_dump(mode='json')

    with pytest.raises(ValueError, match='Неизменяемая конфигурация готовых блоков повреждена'):
        _write_story_blocks(tmp_path, config, {'status': 'rendered_and_decoded', 'scenes': []})
    assert snapshot.read_bytes() == corrupted
    assert blocks_path.read_bytes() == original_blocks
    assert list(tmp_path.glob('story-config-*.json')) == [snapshot]
