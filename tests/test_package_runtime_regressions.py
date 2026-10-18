"""Regression gates must detect real missing/silent RU audio and visible consoles."""
import io
import os
import struct
import threading
import wave

import pytest

from desktop.console_probe import ConsoleProbe
from desktop.verify_package import isolated_engines, russian_preview, unicode_path


def wav_bytes(*, silent=False):
    buffer = io.BytesIO()
    with wave.open(buffer, 'wb') as output:
        output.setnchannels(1)
        output.setsampwidth(2)
        output.setframerate(22050)
        output.writeframes(struct.pack('<10h', *([0] * 10 if silent else [0, 100, -100, 200, -200] * 2)))
    return buffer.getvalue()


@pytest.mark.parametrize('damage', [None, 'style_catalogue', 'catalogue', 'language', 'voice', 'silent', 'invalid_wav'])
def test_russian_preview_requires_installed_ru_voice_and_real_nonempty_wav(damage):
    calls = []
    def request(path, payload=None):
        calls.append((path, payload))
        if path == '/api/languages':
            return [] if damage == 'style_catalogue' else [{'id': 'ru', 'capabilities': {'local_tts': True},
                                                          'local_voices': [{'id': 'ru', 'available': True}]}]
        if payload is None:
            assert path == '/api/voices?provider=local&language=ru'
            return [] if damage == 'catalogue' else [{'id': 'ru', 'available': True}]
        assert path == '/api/voices/preview'
        assert payload['language'] == payload['voice'] == 'ru' and payload['provider'] == 'local'
        return {'provider': 'local', 'language': 'en' if damage == 'language' else 'ru',
                'voice': 'en' if damage == 'voice' else 'ru', 'api_cost_usd': 0,
                'audio_url': '/api/voices/preview/' + 'a' * 64 + '.wav'}
    read = lambda _: b'invalid RIFF' if damage == 'invalid_wav' else wav_bytes(silent=damage == 'silent')
    if damage:
        with pytest.raises((RuntimeError, wave.Error, EOFError)):
            russian_preview(request, read)
    else:
        result = russian_preview(request, read)
        assert result['language'] == result['voice'] == 'ru'
        assert result['frames'] == 10 and len(result['sha256']) == 64
        assert len(calls) == 3 and result['style_catalogues_checked'] is True


def test_windows_gate_removes_runner_engine_overrides_and_restores_on_failure(monkeypatch, tmp_path):
    root = tmp_path / 'Windows'
    monkeypatch.setenv('SystemRoot', str(root))
    names = ('FELINEMA_FFMPEG', 'FELINEMA_FFPROBE', 'FELINEMA_ESPEAK', 'ESPEAK_DATA_PATH', 'PATH')
    for name in names:
        monkeypatch.setenv(name, 'external tool ' + name)
    with pytest.raises(RuntimeError, match='probe failed'):
        with isolated_engines(True):
            assert all(name not in os.environ for name in names[:-1])
            assert os.environ['PATH'].split(os.pathsep) == [str(root / 'System32'), str(root), str(root / 'System32/Wbem')]
            raise RuntimeError('probe failed')
    assert all(os.environ[name] == 'external tool ' + name for name in names)


def test_unicode_gate_requires_cyrillic_and_spaces_in_each_path(tmp_path):
    assert unicode_path(tmp_path / 'Данные пользователя')
    assert not unicode_path(tmp_path / 'Данные')
    assert not unicode_path(tmp_path / 'User data')


@pytest.mark.parametrize('new_console', [False, True])
def test_console_observer_ignores_existing_runner_console_but_catches_new_window(new_console):
    sampled = threading.Event()
    calls = 0
    def snapshot():
        nonlocal calls
        calls += 1
        if calls > 1:
            sampled.set()
        return {1, 2} if new_console and calls > 1 else {1}
    def observe():
        with ConsoleProbe(enabled=True, snapshot=snapshot) as monitor:
            assert sampled.wait(2)
        return monitor.proof()
    if new_console:
        with pytest.raises(RuntimeError, match='visible console'):
            observe()
    else:
        assert observe()['new_visible_consoles'] == 0


@pytest.mark.parametrize('error', [OSError, ValueError])
def test_console_observation_error_does_not_turn_into_passing_evidence(error):
    failed = threading.Event()
    calls = 0
    def snapshot():
        nonlocal calls
        calls += 1
        if calls > 1:
            failed.set()
            raise error('native enumeration unavailable')
        return set()
    with pytest.raises(RuntimeError, match='did not complete'):
        with ConsoleProbe(enabled=True, snapshot=snapshot):
            assert failed.wait(2)
