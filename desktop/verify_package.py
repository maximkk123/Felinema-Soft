"""Exercise a native desktop package through its real private API and worker."""
from __future__ import annotations

import argparse
from contextlib import contextmanager
import hashlib
import io
import json
import os
from pathlib import Path
import re
import time
import wave
from urllib.request import Request, ProxyHandler, build_opener

from .app import EngineSession
from .console_probe import ConsoleProbe
from studio.processes import run as run_process


@contextmanager
def isolated_engines(windows: bool):
    """Require bundled Windows engines, even on a build runner with tools installed."""
    names = ['FELINEMA_FFMPEG', 'FELINEMA_FFPROBE']
    if windows:
        names += ['FELINEMA_ESPEAK', 'ESPEAK_DATA_PATH', 'PATH']
    previous = {name: os.environ.pop(name, None) for name in names}
    try:
        if windows:
            root = Path(os.environ['SystemRoot'])
            os.environ['PATH'] = os.pathsep.join(str(root / part) for part in ('System32', '', 'System32/Wbem'))
        yield
    finally:
        for name, value in previous.items():
            if value is None:
                os.environ.pop(name, None)
            else:
                os.environ[name] = value


def unicode_path(path: Path) -> bool:
    return ' ' in str(path) and bool(re.search('[\u0400-\u04ff]', str(path)))


def russian_preview(request, read_audio):
    # These are the exact two catalogue requests made when Style mounts its
    # language/voice controls; both used to spawn visible console windows.
    languages = request('/api/languages')
    if not any(language.get('id') == 'ru' and language.get('capabilities', {}).get('local_tts') is True
               and any(voice.get('id') == 'ru' and voice.get('available') is True
                       for voice in language.get('local_voices', [])) for language in languages):
        raise RuntimeError('The packaged Style language catalogue has no installed Russian local voice.')
    voices = request('/api/voices?provider=local&language=ru')
    if not any(voice.get('id') == 'ru' and voice.get('available') is True for voice in voices):
        raise RuntimeError('The packaged Russian local voice is missing from the actual catalogue.')
    preview = request('/api/voices/preview', {'provider': 'local', 'language': 'ru', 'voice': 'ru',
                                             'text': 'Феликс проверяет русский голос.'})
    if (preview.get('language') != 'ru' or preview.get('voice') != 'ru'
            or preview.get('provider') != 'local' or preview.get('api_cost_usd') != 0
            or not re.fullmatch(r'/api/voices/preview/[0-9a-f]{64}\.wav', preview.get('audio_url', ''))):
        raise RuntimeError('The packaged Russian preview changed language or voice.')
    audio = read_audio(preview['audio_url'])
    with wave.open(io.BytesIO(audio)) as wav:
        frames = wav.getnframes()
        pcm = wav.readframes(frames)
        if frames <= 0 or wav.getframerate() <= 0 or not pcm or not any(pcm):
            raise RuntimeError('The packaged Russian preview contains no audible PCM samples.')
    return {'language': 'ru', 'voice': 'ru', 'frames': frames, 'sha256': hashlib.sha256(audio).hexdigest(),
            'style_catalogues_checked': True}


def runtime_requirements(binary: Path) -> tuple[Path, list[str], str]:
    binary = Path(binary).resolve()
    bundled = binary.parent / '_internal'
    suffix = '.exe' if binary.suffix.lower() == '.exe' else ''
    required = [f'desktop/bin/ffmpeg{suffix}', f'desktop/bin/ffprobe{suffix}', 'assets/fonts/NotoSansCJK-Regular.ttc',
                'assets/fonts/NotoSansArabic-Regular.ttf', 'frontend/dist/index.html',
                'autotube/local_animation.py', 'studio/local_image_worker.py',
                'studio/local_asr_worker.py']
    if suffix:
        required += ['desktop/bin/espeak-ng.exe', 'desktop/bin/espeak-ng-data/phondata']
    for relative in required:
        if not (bundled / relative).is_file():
            raise RuntimeError(f'Required packaged runtime missing: {relative}')
    return bundled, required, suffix


def verify(binary: Path, data: Path, *, require_unicode_paths=False,
           proof_name='packaged-story-verification.json') -> dict:
    binary, data = Path(binary).resolve(), Path(data).resolve()
    bundled, required, suffix = runtime_requirements(binary)
    if proof_name not in {'packaged-story-verification.json', 'installed-story-verification.json'}:
        raise ValueError('Unsupported package proof filename.')
    paths_verified = unicode_path(binary.parent) and unicode_path(data)
    if require_unicode_paths and not paths_verified:
        raise RuntimeError('Native regression requires Cyrillic and spaces in both binary and data paths.')
    external = []
    if not suffix:
        # The Linux archive currently requires an installed system voice. Make
        # that dependency explicit instead of reporting a standalone package.
        from studio.languages import espeak_executable
        voice = espeak_executable()
        if not voice:
            raise RuntimeError('Linux package verification requires system eSpeak NG; install it or set FELINEMA_ESPEAK.')
        voice_probe = run_process([voice, '--version'], capture_output=True, text=True,
                                     encoding='utf-8', errors='replace', check=True, timeout=10)
        external.append({'name': 'eSpeak', 'path': voice, 'bundled': False,
                         'version': (voice_probe.stdout or voice_probe.stderr).strip()})
    data.mkdir(parents=True, exist_ok=True)
    (data / 'logs').mkdir(exist_ok=True)
    session = EngineSession(data, binary=binary)
    local = build_opener(ProxyHandler({}))

    def request(path, payload=None):
        req = Request(session.url + path, data=None if payload is None else json.dumps(payload).encode(),
                      headers={'Content-Type': 'application/json', 'X-Felinema': '1'})
        with local.open(req, timeout=15) as response:
            return json.load(response)

    def read_audio(path):
        with local.open(session.url + path, timeout=15) as response:
            audio = response.read(2 * 1024 * 1024 + 1)
        if len(audio) > 2 * 1024 * 1024:
            raise RuntimeError('Packaged voice preview exceeds the bounded WAV check.')
        return audio

    with isolated_engines(bool(suffix)), ConsoleProbe() as console:
        try:
            health = session.start(timeout=90)
            preview = russian_preview(request, read_audio)
            config = request('/api/story/demo')
            if config.get('language') != 'ru' or config.get('voice') != 'ru' or config.get('tts_provider') != 'local':
                raise RuntimeError('The free demo no longer uses its original Russian local voice.')
            config.update(script_text='Кот Феликс вернулся домой.', generation_count=1,
                          target_duration_seconds=3, clip_seconds=3, output_resolution='480p', orientation='landscape')
            estimate = request('/api/story/estimate', config)
            if estimate['total'] != 0 or estimate.get('requires_keys'):
                raise RuntimeError('Packaged free Story unexpectedly requires a payment or API key.')
            submitted = request('/api/story/run', config)
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                job = request('/api/jobs/' + submitted['id'])
                if job['status'] == 'completed':
                    break
                if job['status'] in {'failed', 'cancelled', 'partial'}:
                    raise RuntimeError('Packaged Story failed: ' + str(job.get('error') or job.get('result')))
                time.sleep(.3)
            else:
                raise TimeoutError('Packaged Story exceeded 180 seconds.')
            output = data / 'jobs' / job['id'] / job['result']['output']
            probe = run_process([str(bundled / f'desktop/bin/ffprobe{suffix}'), '-v', 'error', '-show_format',
                                 '-show_streams', '-of', 'json', str(output)], capture_output=True, check=True, timeout=30)
            measured = json.loads(probe.stdout)
            video = next(stream for stream in measured['streams'] if stream['codec_type'] == 'video')
            audio = next(stream for stream in measured['streams'] if stream['codec_type'] == 'audio')
            if video['codec_name'] != 'h264' or audio['codec_name'] != 'aac' or float(measured['format']['duration']) <= 0:
                raise RuntimeError('Packaged Story did not produce the expected real H.264/AAC MP4.')
            if (video['width'], video['height']) != (854, 480):
                raise RuntimeError('Packaged Story did not preserve the selected landscape 480p export.')
            run_process([str(bundled / f'desktop/bin/ffmpeg{suffix}'), '-v', 'error', '-nostdin', '-i', str(output),
                            '-f', 'null', '-'], capture_output=True, check=True, timeout=60)
            result = {'health': health, 'job_id': job['id'], 'cost_usd': estimate['total'],
                      'output': str(output), 'ffprobe': measured, 'decoded': True, 'bundled_dependencies': required,
                      'external_dependencies': external,
                      'runtime_regression': {'schema': 1, 'unicode_paths': paths_verified,
                                             'clean_system_path': bool(suffix), 'russian_preview': preview,
                                             'demo_language': config['language'], 'demo_voice': config['voice']}}
        finally:
            session.stop()
    result['runtime_regression']['console_observation'] = console.proof()
    (data / proof_name).write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', required=True, type=Path)
    parser.add_argument('--data-dir', required=True, type=Path)
    parser.add_argument('--require-unicode-paths', action='store_true')
    parser.add_argument('--proof-name', default='packaged-story-verification.json',
                        choices=('packaged-story-verification.json', 'installed-story-verification.json'))
    args = parser.parse_args()
    result = verify(args.binary, args.data_dir, require_unicode_paths=args.require_unicode_paths, proof_name=args.proof_name)
    print('Packaged free Story verified:', result['output'])


if __name__ == '__main__':
    main()
