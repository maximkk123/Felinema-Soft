"""Exercise a native desktop package through its real private API and worker."""
from __future__ import annotations

import argparse
import json
import os
from pathlib import Path
import subprocess
import time
from urllib.request import Request, ProxyHandler, build_opener

from .app import EngineSession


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


def verify(binary: Path, data: Path) -> dict:
    binary, data = Path(binary).resolve(), Path(data).resolve()
    bundled, required, suffix = runtime_requirements(binary)
    external = []
    if not suffix:
        # The Linux archive currently requires an installed system voice. Make
        # that dependency explicit instead of reporting a standalone package.
        from studio.languages import espeak_executable
        voice = espeak_executable()
        if not voice:
            raise RuntimeError('Linux package verification requires system eSpeak NG; install it or set FELINEMA_ESPEAK.')
        voice_probe = subprocess.run([voice, '--version'], capture_output=True, text=True,
                                     encoding='utf-8', errors='replace', check=True, timeout=10)
        external.append({'name': 'eSpeak', 'path': voice, 'bundled': False,
                         'version': (voice_probe.stdout or voice_probe.stderr).strip()})
    data.mkdir(parents=True, exist_ok=True)
    (data / 'logs').mkdir(exist_ok=True)
    # Do not let the build runner's external FFmpeg/eSpeak overrides mask a
    # missing dependency in the shipped application.
    names = ('FELINEMA_FFMPEG', 'FELINEMA_FFPROBE')
    if suffix:
        names += ('FELINEMA_ESPEAK', 'ESPEAK_DATA_PATH')
    previous = {name: os.environ.pop(name, None) for name in names}
    session = EngineSession(data, binary=binary)
    local = build_opener(ProxyHandler({}))

    def request(path, payload=None):
        req = Request(session.url + path, data=None if payload is None else json.dumps(payload).encode(),
                      headers={'Content-Type': 'application/json', 'X-Felinema': '1'})
        with local.open(req, timeout=15) as response:
            return json.load(response)

    try:
        health = session.start(timeout=90)
        config = request('/api/story/demo')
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
        probe = subprocess.run([str(bundled / f'desktop/bin/ffprobe{suffix}'), '-v', 'error', '-show_format',
                                '-show_streams', '-of', 'json', str(output)], capture_output=True, check=True)
        measured = json.loads(probe.stdout)
        video = next(stream for stream in measured['streams'] if stream['codec_type'] == 'video')
        audio = next(stream for stream in measured['streams'] if stream['codec_type'] == 'audio')
        if video['codec_name'] != 'h264' or audio['codec_name'] != 'aac' or float(measured['format']['duration']) <= 0:
            raise RuntimeError('Packaged Story did not produce the expected real H.264/AAC MP4.')
        if (video['width'], video['height']) != (854, 480):
            raise RuntimeError('Packaged Story did not preserve the selected landscape 480p export.')
        subprocess.run([str(bundled / f'desktop/bin/ffmpeg{suffix}'), '-v', 'error', '-nostdin', '-i', str(output),
                        '-f', 'null', '-'], capture_output=True, check=True, timeout=60)
        result = {'health': health, 'job_id': job['id'], 'cost_usd': estimate['total'],
                  'output': str(output), 'ffprobe': measured, 'decoded': True, 'bundled_dependencies': required,
                  'external_dependencies': external}
        (data / 'packaged-story-verification.json').write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding='utf-8')
        return result
    finally:
        session.stop()
        for name, value in previous.items():
            if value is not None:
                os.environ[name] = value


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--binary', required=True, type=Path)
    parser.add_argument('--data-dir', required=True, type=Path)
    args = parser.parse_args()
    result = verify(args.binary, args.data_dir)
    print('Packaged free Story verified:', result['output'])


if __name__ == '__main__':
    main()
