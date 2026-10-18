"""Boundaries of the opt-in synthetic Windows mux diagnostic."""
import json
from pathlib import Path
import subprocess
from types import SimpleNamespace

import pytest

from scripts import windows_mux_probe as probe
from studio.runtime import JobContext


def test_plugin_changes_only_known_engines_inside_isolated_fixture(tmp_path, monkeypatch, capsys):
    directory = tmp_path / 'selected'
    monkeypatch.setenv('FELINEMA_MUX_DIAGNOSTIC', str(directory))
    monkeypatch.setenv('GH_TOKEN', 'synthetic-github-token-private')
    calls = []
    def original(ctx, command, **kwargs):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0)
    monkeypatch.setattr(JobContext, 'run', original)
    cleanup = []
    probe.pytest_configure(SimpleNamespace(add_cleanup=cleanup.append))
    try:
        inside = SimpleNamespace(data_dir=directory / 'tmp' / 'test_story')
        outside = SimpleNamespace(data_dir=tmp_path / 'other')
        command = ['ffmpeg', '-v', 'error', '-i', 'fixture.wav', '-metadata', 'token=private-token', 'output.mp4']
        JobContext.run(inside, command)
        assert calls[-1][2] == 'verbose' and command[2] == 'error'
        JobContext.run(outside, command)
        assert calls[-1] == command
        JobContext.run(inside, ['private-engine', 'PRIVATE_CONFIG'])
        assert len(json.loads((directory / 'mux-commands.json').read_text())) == 1
        value = probe.collect(directory)
        assert value['commands'][0]['state'] == 'passed'
        assert 'private-token' not in json.dumps(value)
        assert 'PRIVATE_CONFIG' not in capsys.readouterr().out
    finally:
        cleanup[0]()
    assert JobContext.run is original


def test_retained_tails_are_bounded_redacted_and_exclude_unrelated_files(tmp_path, monkeypatch):
    monkeypatch.setenv('GH_TOKEN', 'synthetic-github-token-private')
    process = tmp_path / 'tmp' / 'test_story' / 'cache' / 'process-fixture'
    process.mkdir(parents=True)
    (process / 'stderr').write_text('x' * 17000 + '\ntoken=private-token\nBearer private-bearer\n'
        'https://private-user:private-password@example.invalid/\nsynthetic-github-token-private\nfinal mux frame=65')
    (process / 'ffmpeg-progress.txt').write_text('frame=65\nout_time=00:00:02.625\nprogress=continue\n')
    (process / 'environment').write_text('PRIVATE_CONFIG')
    value = probe.collect(tmp_path)
    rendered = json.dumps(value)
    assert len(value['retained']) == 1 and 'final mux frame=65' in rendered
    assert all(len(text) <= 2000 for text in value['retained'][0].values())
    for secret in ('private-token', 'private-bearer', 'private-password', 'synthetic-github-token-private', 'PRIVATE_CONFIG'):
        assert secret not in rendered


@pytest.mark.parametrize('change', ['unknown-engine', 'oversized-command', 'unknown-file', 'oversized-tail'])
def test_receipt_rejects_unbounded_or_unrelated_evidence(change):
    value = {'commands': [{'engine': 'ffmpeg.exe', 'argv': '[]', 'state': 'running', 'seconds': 0}],
             'retained': [{'stderr': 'synthetic stderr'}], 'engines': {}}
    if change == 'unknown-engine': value['commands'][0]['engine'] = 'private-engine'
    if change == 'oversized-command': value['commands'][0]['argv'] = 'x' * 1601
    if change == 'unknown-file': value['retained'][0]['environment'] = 'PRIVATE_CONFIG'
    if change == 'oversized-tail': value['retained'][0]['stderr'] = 'x' * 2001
    with pytest.raises(ValueError):
        probe.validate(value)
