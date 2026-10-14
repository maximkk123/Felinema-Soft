import json
import subprocess

import pytest
from PIL import Image

from studio.models import ProjectConfig
from studio.reference_profiles import analyze_reference, profiles
from studio.runtime import Cancelled, JobContext, ffmpeg


def test_measured_profiles_have_sources_and_valid_editable_overrides():
    values = profiles()
    assert {value['id'] for value in values} == {f'ref_edit{n}' for n in range(2, 10)}
    original = ProjectConfig(resolution=2160, clips=[{'asset_id': 'private-film'}])
    for profile in values:
        data = original.model_dump()
        for group, override in profile['overrides'].items():
            data[group].update(override)
        modified = ProjectConfig.model_validate(data)
        assert modified.resolution == 2160 and modified.clips == original.clips
        assert modified.automation == original.automation
        assert profile['coverage']['reference_seen']
        assert not profile['coverage']['reference_parity_verified']
        assert len(profile['measurements']['sha256']) == 64
        assert profile['observed'] and profile['source_reference_ids']
    values[0]['overrides']['effects']['contrast'] = 999
    assert profiles()[0]['overrides']['effects']['contrast'] != 999


def test_real_image_measurements_cache_and_content_invalidation(tmp_path):
    path = tmp_path / 'reference.png'
    Image.new('RGB', (160, 90), '#dd3311').save(path)
    result = analyze_reference(path, tmp_path)
    assert result['media_type'] == 'image'
    assert result['metadata']['width'] == 160
    assert result['observations']['visual']['mean_rgb'] == [221, 51, 17]
    assert not result['cache_hit']
    assert analyze_reference(path, tmp_path)['cache_hit']
    assert 'plot' not in result and 'niche' not in result
    Image.new('RGB', (160, 90), '#111133').save(path)
    changed = analyze_reference(path, tmp_path)
    assert not changed['cache_hit'] and changed['hash'] != result['hash']
    assert changed['observations']['visual']['mean_luminance'] < result['observations']['visual']['mean_luminance']
    cache = tmp_path / 'cache' / 'reference-analysis' / f"{changed['hash']}.json"
    cache.write_text('broken', encoding='utf-8')
    assert not analyze_reference(path, tmp_path)['cache_hit']
    assert json.loads(cache.read_text(encoding='utf-8'))['hash'] == changed['hash']


def test_video_samples_beginning_and_ending_with_real_audio(tmp_path):
    path = tmp_path / 'reference.mp4'
    subprocess.run([ffmpeg(), '-v', 'error', '-f', 'lavfi', '-i', 'color=c=red:s=160x90:r=12:d=1',
                    '-f', 'lavfi', '-i', 'color=c=blue:s=160x90:r=12:d=1',
                    '-f', 'lavfi', '-i', 'sine=frequency=440:duration=2',
                    '-filter_complex', '[0:v][1:v]concat=n=2:v=1:a=0[v]', '-map', '[v]', '-map', '2:a',
                    '-c:v', 'libx264', '-threads', '2', '-pix_fmt', 'yuv420p', '-c:a', 'aac', str(path)], check=True)
    ctx = JobContext(tmp_path / 'data', 'reference-test', lambda _: None, lambda: False, lambda *args: None)
    result = analyze_reference(path, tmp_path / 'data', ctx)
    assert result['media_type'] == 'video'
    assert result['metadata']['duration_seconds'] == pytest.approx(2, abs=.1)
    visual = result['observations']['visual']
    first, last = visual['samples'][0], visual['samples'][-1]
    assert first['mean_rgb'][0] > first['mean_rgb'][2] + 100
    assert last['mean_rgb'][2] > last['mean_rgb'][0] + 100
    assert visual['sampled_interval_seconds'][1] >= 1.7
    assert result['observations']['audio']['samples'][0]['rms_dbfs'] > -40
    assert analyze_reference(path, tmp_path / 'data', ctx)['cache_hit']


def test_reference_analysis_honors_cancellation_before_decode(tmp_path):
    path = tmp_path / 'image.png'
    Image.new('RGB', (16, 16)).save(path)
    ctx = JobContext(tmp_path / 'data', 'cancelled-ref', lambda _: None, lambda: True, lambda *args: None)
    with pytest.raises(Cancelled):
        analyze_reference(path, tmp_path / 'data', ctx)
