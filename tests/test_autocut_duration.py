"""AutoCut keeps complete source excerpts without an inherited exact target."""
import json
import subprocess

import pytest

from studio.film_index import _raw_candidates, _selection_request, candidates, plans
from studio.models import ProjectConfig
from studio.media import probe
from studio.render import execute, preflight
from studio.runtime import ffmpeg
from test_editor import media
from test_editor_features import _index


def config(**changes):
    return ProjectConfig(
        mode='autocut', clips=[{'asset_id': 'video'}],
        resolution=360, format='16:9', fps=24,
        autocut={'min_duration': .5, 'max_duration': 2, 'count': 3, **changes},
        automation={'max_index_frames': 0}, subtitles={'enabled': False},
    )


def test_old_saved_target_and_strict_mode_migrate_without_affecting_range_or_edits():
    old = config().model_dump()
    old['autocut'].update(target_duration=.1, duration_priority='strict')
    old['automation']['target_duration'] = 900
    old['edits'].update(target_duration=10, duration_priority='strict')
    restored = ProjectConfig.model_validate(old)
    assert restored.autocut.min_duration == .5
    assert restored.autocut.max_duration == 2
    assert not {'target_duration', 'duration_priority'} & restored.autocut.model_dump().keys()
    assert restored.edits.target_duration == 10 and restored.edits.duration_priority == 'strict'
    assert _selection_request(restored)['target_seconds'] is None
    assert _selection_request(restored)['duration_priority'] == 'completion'
    found = _raw_candidates(_index([(0, 1, 'The traveler returned home.')]), restored)
    assert found and found[0]['intervals'] == [{'start': 0, 'end': 1.12}]
    restored.automation.target_duration = .25
    assert _raw_candidates(_index([(0, 1, 'The traveler returned home.')]), restored) == found


def test_explicit_range_and_unresolved_question_still_apply():
    cfg = config(min_duration=1.5)
    assert not _raw_candidates(_index([(0, 1, 'The traveler returned home.')]), cfg)
    assert not _raw_candidates(_index([(0, 1.7, 'Where did the traveler go?')]), cfg)


@pytest.mark.parametrize('kind', ['automatic', 'autocut', 'plan', 'film_index'])
def test_asr_is_validated_for_selection_even_with_subtitles_hidden(media, kind):
    _, _, ctx = media
    cfg = config()
    cfg.subtitles.source = 'asr'
    report = preflight(cfg, kind, ctx)
    assert not report['ok']
    assert any('ASR-модель отсутствует' in item for item in report['errors'])


def test_required_analysis_transcript_cannot_skip_asr_preflight(media):
    _, _, ctx = media
    cfg = config()
    cfg.automation.transcript_required = True
    report = preflight(cfg, 'automatic', ctx)
    assert not report['ok']
    assert any('ASR-модель отсутствует' in item for item in report['errors'])


@pytest.mark.parametrize('planner', ['local', 'local_model'])
def test_semantic_query_without_observations_fails_before_analysis(media, planner):
    _, _, ctx = media
    cfg = config(topic='Возвращение домой')
    cfg.automation.planner = planner
    cfg.automation.model = 'contract-model'
    report = preflight(cfg, 'autocut', ctx)
    assert not report['ok']
    assert any('нет расшифровки или визуальных наблюдений' in item for item in report['errors'])
    assert any('Источник текста' in item for item in report['errors'])


def test_visual_only_mode_remains_explicit_about_limits(media):
    _, _, ctx = media
    report = preflight(config(), 'autocut', ctx)
    assert report['ok'], report['errors']
    assert any('завершённость истории не подтверждены' in item for item in report['warnings'])


def test_source_shorter_than_minimum_has_actionable_preflight_error(media):
    _, _, ctx = media
    report = preflight(config(min_duration=3, max_duration=6), 'autocut', ctx)
    assert not report['ok']
    assert any('доступно 2 с' in item and 'Уменьшите минимум' in item for item in report['errors'])


def test_file_transcript_checks_selection_even_with_subtitles_hidden(media):
    _, _, ctx = media
    cfg = config()
    cfg.subtitles.source = 'file'
    report = preflight(cfg, 'autocut', ctx)
    assert not report['ok']
    assert any('выберите файл субтитров' in item for item in report['errors'])
    assert any('исходные таймкоды' in item for item in report['errors'])


def test_empty_visual_selection_explains_actual_scene_range_without_requiring_transcript(media, monkeypatch):
    _, _, ctx = media
    idx = _index([])
    # A single measured 80-second shot cannot fit the explicit 15–60 range.
    idx['scenes'] = [{'id': 's00000', 'start': 0, 'end': 80, 'text': ''}]
    monkeypatch.setattr('studio.film_index.ensure_film_index', lambda *args: idx)
    cfg = config(min_duration=15, max_duration=60)
    with pytest.raises(ValueError) as error:
        plans(cfg, ctx)
    message = str(error.value)
    assert '15–60 с' in message and 'длительность целой сцены: 80–80 с' in message
    assert 'порог смены кадров' in message and '0 подходящих' in message
    assert 'Для видео без речи расшифровка не нужна' in message
    assert 'SRT' not in message and 'распознавание' not in message
    assert len(message) < 600


def test_selection_shortfall_never_pads_or_duplicates(media, monkeypatch):
    _, _, ctx = media
    idx = _index([(0, 1.5, 'The traveler returned home.')])
    monkeypatch.setattr('studio.film_index.ensure_film_index', lambda *args: idx)
    selected = candidates(config(), ctx)
    assert selected['requested_count'] == 3 and len(selected['candidates']) == 1
    assert any('1 подходящих' in warning for warning in selected['warnings'])


def test_configured_asr_is_used_for_selection_when_subtitles_are_hidden(media, monkeypatch):
    root, _, ctx = media
    model = root / 'model'
    model.mkdir()
    for name in ('model.bin', 'config.json', 'tokenizer.json'):
        (model / name).write_text('contract fixture', encoding='utf-8')
    calls = []

    def transcribe(path, model_path, **kwargs):
        calls.append((path, model_path, kwargs['language']))
        return [{'start': 0, 'end': 1.5, 'text': 'The traveler returned home.'}]

    monkeypatch.setattr('studio.local_models.transcribe', transcribe)
    cfg = config()
    cfg.subtitles.source = 'asr'
    cfg.subtitles.model_path = str(model)
    assert preflight(cfg, 'autocut', ctx)['ok']
    selected = candidates(cfg, ctx)
    assert len(calls) == 1 and calls[0][1] == model
    assert selected['candidates'][0]['text'] == 'The traveler returned home.'
    assert selected['candidates'][0]['method'] == 'local-complete-utterance-rules'


def test_actual_srt_selection_renders_complete_clip_with_legacy_target_and_hidden_subtitles(media):
    root, assets, ctx = media
    transcript = root / 'исходные-титры.srt'
    transcript.write_text('1\n00:00:00,000 --> 00:00:01,500\nПутешественник вернулся домой.\n', encoding='utf-8')
    assets['transcript'] = {'id': 'transcript', 'name': transcript.name, 'path': str(transcript),
                            'hash': 'transcript', 'metadata': {'type': 'subtitle'}}
    saved = config().model_dump()
    saved['autocut'].update(target_duration=.1, duration_priority='strict')
    saved['subtitles'].update(source='file', asset_id='transcript', cue_timing='source')
    cfg = ProjectConfig.model_validate(saved)
    output = execute(cfg, 'autocut', root / 'rendered', ctx)
    assert len(output['outputs']) == 1 and not output['failures']
    folder = (root / 'rendered' / output['outputs'][0]['filename']).parent
    timeline = json.loads((folder / 'timeline.json').read_text(encoding='utf-8'))
    assert timeline['spans'][0]['src_in'] == 0
    assert timeline['spans'][0]['src_out'] >= 1.5
    report = json.loads((folder / 'verification.json').read_text(encoding='utf-8'))
    assert report['decoded'] and report['has_audio']


def test_actual_silent_video_renders_three_complete_scenes_without_target_or_transcript(media):
    root, assets, ctx = media
    source = root / 'три-сцены-без-речи.mp4'
    subprocess.run([
        ffmpeg(), '-hide_banner', '-loglevel', 'error', '-y',
        '-f', 'lavfi', '-i', 'color=black:s=320x180:r=24:d=4',
        '-f', 'lavfi', '-i', 'color=white:s=320x180:r=24:d=4',
        '-f', 'lavfi', '-i', 'color=black:s=320x180:r=24:d=4',
        '-filter_complex', '[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]',
        '-map', '[v]', '-c:v', 'libx264', '-threads', '2', '-pix_fmt', 'yuv420p', str(source),
    ], check=True)
    assets['silent'] = {'id': 'silent', 'name': source.name, 'path': str(source),
                       'hash': 'silent', 'metadata': probe(source)}
    assert not assets['silent']['metadata']['has_audio']
    saved = config(min_duration=3, max_duration=6).model_dump()
    saved['clips'] = [{'asset_id': 'silent'}]
    saved['autocut'].update(target_duration=5, duration_priority='strict')
    cfg = ProjectConfig.model_validate(saved)
    output = execute(cfg, 'autocut', root / 'silent-rendered', ctx)
    assert len(output['outputs']) == 3 and not output['failures']
    intervals = []
    for result in output['outputs']:
        folder = (root / 'silent-rendered' / result['filename']).parent
        timeline = json.loads((folder / 'timeline.json').read_text(encoding='utf-8'))
        span = timeline['spans'][0]
        intervals.append((span['src_in'], span['src_out']))
        assert span['src_out'] - span['src_in'] == pytest.approx(4, abs=.1)
        report = json.loads((folder / 'verification.json').read_text(encoding='utf-8'))
        assert report['decoded']
    assert sorted(intervals) == [(0, 4), (4, 8), (8, 12)]
    saved_plans = json.loads((root / 'silent-rendered' / 'plans.json').read_text(encoding='utf-8'))
    assert all(item['completion']['status'] == 'unknown' for item in saved_plans['plans'])
    assert all(item['method'] == 'local-measured-visual-boundaries' for item in saved_plans['plans'])
