"""Real multilingual MP4, selectable tracks and cache-only delivery changes."""
import hashlib
import json
import subprocess
import copy
from pathlib import Path

import pytest

from autotube.models import StoryConfig
from autotube.story import run_story, _completed_story_identity
from scripts.verify_content_languages import settings, SPOKEN, CAPTIONS, variant
from studio.runtime import JobContext, ffmpeg, ffprobe
from studio.story_subtitle_delivery import StorySubtitleDelivery, delivery_cues, mp4_language, _track_enabled_flags, _verify_tracks
from studio.subtitles import parse_subtitles


def read(path):
    return json.loads(path.read_text(encoding='utf-8'))


def streams(path):
    return json.loads(subprocess.check_output([ffprobe(), '-v', 'error', '-show_streams', '-of', 'json', str(path)]))['streams']


def extract(video, index, output):
    subprocess.run([ffmpeg(), '-v', 'error', '-y', '-i', str(video), '-map', f'0:s:{index}', str(output)], check=True)
    return parse_subtitles(output)


def hashes(result):
    return [(row['voice']['sha256'], row['image']['sha256'], [clip['sha256'] for clip in row['clips']]) for row in result['plan']['scenes']]


def test_delivery_validation_and_complete_overlap():
    with pytest.raises(ValueError, match='по умолчанию'):
        StorySubtitleDelivery(default_track='spoken')
    with pytest.raises(ValueError, match='повтор'):
        StorySubtitleDelivery(spoken={'files': ['srt', 'srt']})
    cues = delivery_cues([{'start':0, 'end':4, 'text':'Full narration.'}, {'start':1, 'end':2, 'text':'Audible hook.'}], 4)
    assert [(cue.start, cue.end, cue.text) for cue in cues] == [(0,1,'Full narration.'),(1,2,'Full narration.\nAudible hook.'),(2,4,'Full narration.')]
    assert all(not cue.words for cue in cues)
    with pytest.raises(ValueError, match='обрезание'):
        delivery_cues([{'start':0,'end':4.1,'text':'Never clip.'}], 4)
    assert mp4_language('en-US') == 'eng' and mp4_language('ar') == 'ara'
    assert mp4_language('xy-ZZ') == 'und'
    assert mp4_language('xyz') == 'und'


def test_unset_delivery_preserves_legacy_completion_identity():
    cfg = settings()
    # This fixture predates both opt-in fields. Disabled world extraction was
    # independently added after this test's branch; it is absent in old receipts.
    assert cfg.world_extraction.mode == 'off'
    value = cfg.model_dump(exclude={'generation_policy','paid_generation_approved','budget_override_approved','max_video_budget_usd','llm_reserve_usd','safety_margin','subtitle_delivery','world_extraction'})
    value['gemini'] = {key:value['gemini'][key] for key in ('model','max_output_tokens')}
    value['openai_text'] = {key:value['openai_text'][key] for key in ('model','max_output_tokens')}
    value['openai_image'] = {key:value['openai_image'][key] for key in ('model','quality','background','output_format')}
    for key in ('approved','budget_usd','request_estimate'): value['hook'].pop(key,None)
    from autotube.story import _hash
    from studio.story_completion import legacy_identity
    assert legacy_identity(cfg) == _hash({'completion_version':'verified-story-v7-3-hook-sample-clock','config':value})
    assert _completed_story_identity(cfg)==_completed_story_identity(StoryConfig.model_validate_json(cfg.model_dump_json()))


@pytest.mark.integration
def test_actual_spoken_and_arabic_soft_tracks_cache_only_and_independent_files(tmp_path, monkeypatch):
    from autotube import story, illustrations, local_animation
    config = settings()
    ctx = JobContext(tmp_path/'data', 'subtitle-delivery', lambda _:None, lambda:False, lambda *_:None)
    initial = run_story(config, tmp_path/'initial', ctx)
    assert not [s for s in streams(tmp_path/'initial/output.mp4') if s['codec_type']=='subtitle']
    before_hashes = hashes(initial)
    def forbidden(*a, **kw):
        pytest.fail('Delivery changes cannot request new speech, images or motion')
    monkeypatch.setattr(story,'_local_speech',forbidden)
    monkeypatch.setattr(illustrations,'render_illustration',forbidden)
    monkeypatch.setattr(local_animation,'procedural_animation',forbidden)
    raw = config.model_dump()
    raw.update(generation_policy='cache_only',subtitles=False,subtitle_delivery={
        'spoken':{'files':['srt','vtt','ass'],'embed':True},
        'display':{'files':['srt','vtt','ass'],'embed':True},'default_track':'display'})
    updated = StoryConfig.model_validate(raw)
    output = tmp_path/'delivery'
    result = run_story(updated, output, ctx)
    assert result['paid_api_calls']==0 and result['cache_hits']=={'audio':2,'images':2,'motion':2}
    assert hashes(result)==before_hashes
    manifest = read(output/'subtitle-delivery.json')
    tracks = [s for s in streams(output/'output.mp4') if s['codec_type']=='subtitle']
    assert [s['codec_name'] for s in tracks]==['mov_text','mov_text']
    assert [s['tags']['language'] for s in tracks]==['eng','ara']
    assert [s['disposition']['default'] for s in tracks]==[0,1]
    assert [s['tags']['handler_name'] for s in tracks]==[t['title'] for t in manifest['tracks']]
    for index, words in enumerate((SPOKEN,CAPTIONS)):
        track=manifest['tracks'][index]
        extracted=extract(output/'output.mp4', index, tmp_path/f'extracted-{index}.srt')
        assert [cue.text for cue in extracted]==words
        assert len(extracted)==len(track['export_cues'])
        for actual, expected in zip(extracted, track['export_cues']):
            assert abs(actual.start-expected['start'])<=.0011 and abs(actual.end-expected['end'])<=.0011
        for extension in ('srt','vtt','ass'):
            filename=f'captions-{track["id"]}.{extension}'
            assert filename in result['files']
            if extension!='ass':
                assert [cue.text for cue in parse_subtitles(output/filename)]==words
        assert all(not row['words'] for row in track['export_cues'])
    assert 'captions.srt' not in result['files'] and 'scene-001.ass' not in result['files']
    assert read(output/'verification.json')['decoded'] is True
    changed=copy.deepcopy(manifest['tracks'])
    changed[0]['export_cues'][0]['text']='A different unapproved claim.'
    with pytest.raises(ValueError,match='изменил текст'):
        _verify_tracks(output/'output.mp4',[(row,None) for row in changed],ctx)
    damaged=tmp_path/'damaged.mp4';damaged.write_bytes((output/'output.mp4').read_bytes())
    before=damaged.read_bytes()
    with pytest.raises(ValueError,match='track count'):
        _track_enabled_flags(damaged,[False])
    assert damaged.read_bytes()==before  # validate every target before any write
    packets=json.loads(subprocess.check_output([ffprobe(),'-v','error','-select_streams','s:0','-show_packets','-of','json',str(damaged)]))['packets']
    first=next(packet for packet in packets if int(packet['size'])>2)
    with damaged.open('r+b') as handle:
        handle.seek(int(first['pos'])+2);handle.write(b'XX')
    with pytest.raises(ValueError,match='изменил текст'):
        _verify_tracks(damaged,[(row,None) for row in manifest['tracks']],ctx)
    replay=run_story(updated,output,ctx)
    assert replay['completed_result_reused'] and replay['paid_api_calls']==0
    # Removing a track/export and default flag does not pay for translation or TTS.
    raw['subtitle_delivery']={'spoken':{'files':['vtt'],'embed':True},'display':{'files':[],'embed':False},'default_track':'none'}
    second=run_story(StoryConfig.model_validate(raw),tmp_path/'spoken-only',ctx)
    assert hashes(second)==before_hashes and second['cache_hits']==result['cache_hits']
    assert [name for name in second['files'] if Path(name).suffix in {'.srt','.vtt','.ass'}]==['captions-spoken.vtt']
    only=streams(tmp_path/'spoken-only/output.mp4')
    assert len([s for s in only if s['codec_type']=='subtitle'])==1
    assert next(s for s in only if s['codec_type']=='subtitle')['disposition']['default']==0
    receipt={'scope':'Real local eSpeak, procedural animation, libass and FFmpeg; author supplied translations, no semantic/native-language quality certification',
             'duration':result['duration'],'cache_hits':result['cache_hits'],'original_media_hashes':before_hashes,
             'output_sha256':hashlib.sha256((output/'output.mp4').read_bytes()).hexdigest(),
             'tracks':tracks,'decoded':True,'all_cue_text_and_timing_equal':True,'completed_replay':True,
             'new_media_calls_on_delivery_change':0,'paid_provider_calls':0,'published':False}
    (tmp_path/'verification.json').write_text(json.dumps(receipt,ensure_ascii=False,indent=2),encoding='utf-8')


@pytest.mark.integration
@pytest.mark.parametrize('mode',['within','extend'])
def test_actual_hook_is_retained_in_appropriate_tracks(tmp_path, mode):
    raw=settings().model_dump()
    raw['hook']={'mode':'manual','text':'Слушай сейчас.','type':'question','duration':3,
                 'duration_mode':mode,'voice_provider':'local' if mode=='extend' else 'none',
                 'voice_id':'en-us','format':'voice_scene' if mode=='extend' else 'text_overlay'}
    raw['translations']['narration']['segments'].append(variant('hook','Слушай сейчас.','Listen now.'))
    raw['translations']['subtitles']['segments'].append(variant('hook','Listen now.','استمع الآن.'))
    raw['subtitle_delivery']={'spoken':{'files':['srt'],'embed':True},'display':{'files':['srt'],'embed':True},'default_track':'none'}
    result=run_story(StoryConfig.model_validate(raw), tmp_path/'output', JobContext(tmp_path/'data','hook-tracks',lambda _:None,lambda:False,lambda *_:None))
    manifest=read(tmp_path/'output/subtitle-delivery.json')
    for i, (words, hook) in enumerate(((SPOKEN,'Listen now.'),(CAPTIONS,'استمع الآن.'))):
        track=manifest['tracks'][i]
        included=[*words,hook] if mode=='extend' or i==1 else words
        assert {row['text'] for row in track['source_cues']}==set(included)
        extracted=extract(tmp_path/'output/output.mp4',i,tmp_path/f'hook-{i}.srt')
        assert [cue.text for cue in extracted]==[row['text'] for row in track['export_cues']]
        assert all(any(phrase in cue.text for cue in extracted) for phrase in included)
        assert max(cue.end for cue in extracted)<=result['duration']+.001
        assert manifest['embedded_verification'][i]['literal_utf8_text_match']
        if mode=='within' and i==1: assert any('\n' in cue.text for cue in extracted)
        elif mode=='extend': assert track['source_cues'][1]['start']>=3


@pytest.mark.integration
def test_factual_review_and_pronunciation_proof_are_not_repaid_for_track_delivery(tmp_path,monkeypatch):
    from test_factual_spoken_v7 import prepare, context
    from studio.creative_policies import resolve_creative
    _,_,_,payload,calls=prepare(tmp_path,monkeypatch)
    raw=payload['config']
    raw['subtitle_delivery']={'spoken':{'files':['srt'],'embed':True},'display':{'files':['vtt'],'embed':True},'default_track':'spoken'}
    config=resolve_creative(StoryConfig.model_validate(raw))
    output=tmp_path/'jobs'/'factual-tracks'
    initial=run_story(config,output,context(tmp_path,payload,'factual-tracks'))
    assert len(calls)==5
    manifest=read(output/'subtitle-delivery.json')
    proof=read(output/'spoken-review.json')
    assert 'Kasten' in proof['spoken_text']
    assert any('Box' in cue['text'] for cue in manifest['tracks'][0]['source_cues'])
    assert not any('Kasten' in cue['text'] for cue in manifest['tracks'][0]['source_cues'])
    assert manifest['provenance']['synthesis_text_kind']=='provider_input_after_pronunciation_not_asr_transcript'
    proof_before=(output/'spoken-review.json').read_bytes()
    config.generation_policy='cache_only'
    config.subtitle_delivery.default_track='none'
    config=resolve_creative(config)
    second=run_story(config,tmp_path/'jobs'/'factual-tracks-v2',context(tmp_path,payload,'factual-tracks-v2'))
    assert len(calls)==5 and hashes(initial)==hashes(second)
    assert (tmp_path/'jobs'/'factual-tracks-v2/spoken-review.json').read_bytes()==proof_before
