"""Actual portable two-track ASS output with imported and bundled glyphs."""
from dataclasses import replace
import json
import zipfile

import numpy as np
import pytest
from PIL import Image

from autotube.models import StoryConfig
from autotube.story import run_story
from scripts.verify_content_languages import settings
from studio.media import verify_video
from studio.subtitle_fonts import sha
from test_imported_subtitle_fonts import imported_font, context, pixels


def test_two_track_imported_font_export_reproduces_pixels_and_reuses_voice(tmp_path, monkeypatch):
    asset = imported_font(tmp_path/'selected.ttf')
    ctx = context(tmp_path/'data', {asset['id']:asset})
    raw = settings().model_dump()
    raw['thumbnail'] = False
    raw['subtitle_style'].update(font_asset=asset['id'], animation='none', word_mode='phrase',
                                 bold=False, outline=0, shadow=0, size=54)
    # Author-supplied mixed-script display text exercises both fallback fonts.
    # This checks byte/glyph preservation, not the meaning of a translation.
    for row, text in zip(raw['translations']['subtitles']['segments'],
                         ['猫回家 — مرحبا بالعالم', '灯照路 — عاد القارب']):
        row['text'] = text
    original = run_story(StoryConfig.model_validate(raw), tmp_path/'original', ctx)
    voice = sha(tmp_path/'original/narration.wav')
    images = [row['image']['sha256'] for row in original['plan']['scenes']]
    def forbidden(*args, **kwargs):
        pytest.fail('Changing subtitle delivery must not generate new media')
    monkeypatch.setattr('autotube.story._local_speech', forbidden)
    monkeypatch.setattr('autotube.illustrations.render_illustration', forbidden)
    monkeypatch.setattr('autotube.local_animation.procedural_animation', forbidden)
    raw.update(generation_policy='cache_only', subtitles=False, subtitle_delivery={
        'spoken':{'files':['ass'],'embed':True},
        'display':{'files':['ass'],'embed':True},'default_track':'none'})
    config = StoryConfig.model_validate(raw)
    output = tmp_path/'delivery'
    result = run_story(config, output, ctx)
    assert result['paid_api_calls'] == 0
    assert result['cache_hits'] == {'audio':2,'images':2,'motion':2}
    assert sha(output/'narration.wav') == voice
    assert [row['image']['sha256'] for row in result['plan']['scenes']] == images
    assert config.subtitle_style.font_asset == asset['id']
    assert sha(tmp_path/'selected.ttf') == asset['hash']
    assert {'captions-spoken.ass','captions-display.ass','subtitle-fonts.zip'} <= set(result['files'])
    receipt = json.loads((output/'subtitle-delivery.json').read_text())
    assert receipt['font_bundle']['sha256'] == sha(output/'subtitle-fonts.zip')
    assert receipt['font_bundle']['source_sha256'] == asset['hash']
    assert all(row['literal_utf8_text_match'] for row in receipt['embedded_verification'])
    extracted = tmp_path/'download'; extracted.mkdir()
    with zipfile.ZipFile(output/'subtitle-fonts.zip') as archive:
        assert {'NotoSansCJK-Regular.ttc','NotoSansArabic-Regular.ttf'} <= set(archive.namelist())
        archive.extractall(extracted)
    manifest = json.loads((extracted/'font-manifest.json').read_text())
    assert all(sha(extracted/name) == digest for name,digest in manifest['files'].items())
    bundle = ctx._subtitle_font_bundle
    for role in ('spoken','display'):
        ass = output/f'captions-{role}.ass'
        expected, log = pixels(ass, bundle, *config.output_size())
        downloaded, _ = pixels(ass, replace(bundle,directory=extracted), *config.output_size())
        assert np.array_equal(expected,downloaded)
        assert int(np.count_nonzero(expected > 200)) > 100
        Image.fromarray(downloaded).save(tmp_path/f'{role}-downloaded-fonts.png')
        if role == 'display':
            assert 'fontselect: (Noto Sans CJK SC,' in log
            assert 'fontselect: (Noto Sans Arabic,' in log
    verify_video(output/'output.mp4')
    completion = json.loads((output/'completion.json').read_text())
    assert completion['files']['subtitle-fonts.zip'] == sha(output/'subtitle-fonts.zip')
    assert run_story(config, output, ctx)['completed_result_reused'] is True
    (tmp_path/'verification.json').write_text(json.dumps({
        'scope':'Actual eSpeak/FFmpeg, procedural scenes and authored mixed-script captions; no semantic or artistic acceptance claim',
        'voice_sha256_before_and_after':voice, 'image_sha256_before_and_after':images,
        'source_font_sha256':asset['hash'], 'downloaded_font_pixels_equal':True,
        'cache_hits':result['cache_hits'], 'mp4_full_decode':True,
        'subtitle_packet_verification':receipt['embedded_verification'],
        'font_bundle_sha256':sha(output/'subtitle-fonts.zip'),
        'output_sha256':sha(output/'output.mp4'),
        'completed_replay':True,'new_media_requests_on_delivery_change':0,
        'paid_requests':0,'published':False},ensure_ascii=False,indent=2)+'\n')
