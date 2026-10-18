"""Opt-in instrumentation for the isolated, synthetic multilingual Story test."""
from __future__ import annotations

import json
import hashlib
import os
from pathlib import Path
import re
import subprocess
import time
import xml.etree.ElementTree as ET

from scripts.release_receipt import failure_diagnostic

ENGINES = {'ffmpeg', 'ffmpeg.exe', 'ffprobe', 'ffprobe.exe',
           'espeak', 'espeak.exe', 'espeak-ng', 'espeak-ng.exe'}


def bounded(text):
    node = ET.Element('failure')
    node.text = str(text)
    return failure_diagnostic(node)


def verbose_command(command):
    command = [str(value) for value in command]
    if Path(command[0]).name.lower() in {'ffmpeg', 'ffmpeg.exe'}:
        command = command.copy()
        for index in range(1, len(command) - 1):
            if command[index] in {'-v', '-loglevel'}:
                command[index + 1] = 'verbose'
                break
        else:
            command[1:1] = ['-loglevel', 'verbose']
    return command


def pytest_configure(config):
    selected = os.environ.get('FELINEMA_MUX_DIAGNOSTIC')
    if not selected:
        return
    directory = Path(selected).resolve()
    directory.mkdir(parents=True, exist_ok=True)
    allowed = (directory / 'tmp').resolve()
    from studio.runtime import JobContext
    original = JobContext.run
    commands = []

    def save():
        temporary = directory / 'mux-commands.tmp'
        temporary.write_text(json.dumps(commands, ensure_ascii=False), encoding='utf-8')
        os.replace(temporary, directory / 'mux-commands.json')

    def run(ctx, command, **kwargs):
        engine = Path(str(command[0])).name.lower()
        if engine not in ENGINES or not ctx.data_dir.resolve().is_relative_to(allowed):
            return original(ctx, command, **kwargs)
        command = verbose_command(command)
        row = {'engine': engine, 'argv': bounded(json.dumps(command[1:], ensure_ascii=False))[-1600:],
               'state': 'running', 'seconds': 0.0}
        commands.append(row)
        del commands[:-12]
        save()
        print('MUX_DIAGNOSTIC ' + json.dumps(row, ensure_ascii=False), flush=True)
        started = time.monotonic()
        try:
            result = original(ctx, command, **kwargs)
            row['state'] = 'passed'
            return result
        except BaseException:
            row['state'] = 'failed'
            raise
        finally:
            row['seconds'] = round(time.monotonic() - started, 3)
            save()
    JobContext.run = run
    config.add_cleanup(lambda: setattr(JobContext, 'run', original))


def collect(directory, executables=None):
    """Read only known synthetic command records and retained process file tails."""
    commands = []
    path = directory / 'mux-commands.json'
    if path.is_file() and not path.is_symlink() and path.stat().st_size <= 65536:
        try:
            commands = json.loads(path.read_text(encoding='utf-8'))
        except (ValueError, OSError):
            pass
    retained = []
    root = directory / 'tmp'
    for cache in root.rglob('cache'):
        if cache.is_symlink() or not cache.resolve().is_relative_to(root.resolve()):
            continue
        for process in cache.glob('process-*'):
            if len(retained) >= 4:
                break
            if process.is_symlink() or not process.is_dir():
                continue
            row = {}
            for name in ('stderr', 'ffmpeg-progress.txt'):
                source = process / name
                if source.is_file() and not source.is_symlink():
                    with source.open('rb') as stream:
                        stream.seek(max(0, source.stat().st_size - 16000))
                        row[name] = bounded(stream.read(16000).decode('utf-8', errors='replace'))
            if row:
                retained.append(row)
    engines = {}
    for name, executable in (executables or {}).items():
        with Path(executable).open('rb') as stream:
            digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        result = subprocess.run([executable, '-version'], capture_output=True, timeout=5, check=True)
        engines[name] = {'sha256': digest, 'version': bounded(result.stdout.decode('utf-8', errors='replace').splitlines()[0])}
    return validate({'commands': commands, 'retained': retained, 'engines': engines})


def validate(value):
    if not isinstance(value, dict) or set(value) != {'commands', 'retained', 'engines'}:
        raise ValueError('Invalid mux evidence')
    if not isinstance(value['engines'], dict) or not set(value['engines']) <= {'ffmpeg', 'ffprobe'}:
        raise ValueError('Invalid mux engine identities')
    for row in value['engines'].values():
        if (not isinstance(row, dict) or set(row) != {'sha256', 'version'}
                or not isinstance(row['sha256'], str) or not re.fullmatch(r'[0-9a-f]{64}', row['sha256'])
                or not isinstance(row['version'], str) or not 0 < len(row['version']) <= 2000):
            raise ValueError('Invalid mux engine identity')
    if not isinstance(value['commands'], list) or len(value['commands']) > 12:
        raise ValueError('Invalid mux command count')
    for row in value['commands']:
        if (not isinstance(row, dict) or set(row) != {'engine', 'argv', 'state', 'seconds'}
                or row['engine'] not in ENGINES or row['state'] not in {'running', 'passed', 'failed'}
                or not isinstance(row['argv'], str) or len(row['argv']) > 1600
                or type(row['seconds']) not in (int, float) or not 0 <= row['seconds'] <= 180):
            raise ValueError('Invalid mux command')
    if not isinstance(value['retained'], list) or len(value['retained']) > 4:
        raise ValueError('Invalid retained process count')
    for row in value['retained']:
        if (not isinstance(row, dict) or not row or not set(row) <= {'stderr', 'ffmpeg-progress.txt'}
                or any(not isinstance(text, str) or len(text) > 2000 for text in row.values())):
            raise ValueError('Invalid retained process evidence')
    return value
