import hashlib
import json
from pathlib import Path
import wave

import numpy as np
import pytest
from pydantic import ValidationError

from autotube.models import StoryConfig
from autotube.story import run_story
from autotube.story_budget import estimate_story
from studio.runtime import JobContext
from studio.story_audio import StoryAudioConfig, mix_story_music


def pcm(path, values):
    with wave.open(str(path), 'wb') as handle:
        handle.setnchannels(1); handle.setsampwidth(2); handle.setframerate(48000)
        handle.writeframes(np.asarray(values, dtype='<i2').tobytes())


def test_commentary_budget_and_missing_anchor():
    base=StoryConfig(script_text='The harbor stayed calm.', generation_count=1)
    extra=base.model_copy(update={'audio':StoryAudioConfig(commentary=[{'id':'note','after_block_id':'scene-001','text':'Mara checked the measurements.'}])})
    before,after=estimate_story(base),estimate_story(extra)
    assert after['commentary_characters']==len(extra.audio.commentary[0].text)
    assert next(s['units'] for s in after['stages'] if s['stage']=='tts') > next(s['units'] for s in before['stages'] if s['stage']=='tts')
    with pytest.raises(ValidationError,match='существующий'):
        StoryConfig(script_text='Hello.',generation_count=1,audio={'commentary':[{'id':'note','after_block_id':'missing','text':'Comment.'}]})


def test_continuous_budget_accounts_for_translated_selected_block_and_commentary():
    cfg=StoryConfig(language='en',voice='en',script_text='A gate.\n\nCalm.',generation_count=2,
        story_blocks=[{'block_id':'gate','text':'A gate.'},{'block_id':'calm','text':'Calm.'}],
        animation_provider='demo',animation_mode='continuous',animation_block_ids=['gate'],clip_seconds=5,
        audio={'commentary':[{'id':'note','after_block_id':'gate','text':'A note.'}]},
        translations={'narration':{'segments':[
            {'source_id':'gate','source_text':'A gate.','text':'Mara watched the gate while the harbor workers checked every measurement.'},
            {'source_id':'commentary:note','source_text':'A note.','text':'She wrote the complete result in her notebook for the evening shift.'}]}})
    quote=estimate_story(cfg)
    characters=sum(len(row.text) for row in cfg.translations.narration.segments)
    import math
    assert quote['generated_animation_seconds']==math.ceil(characters/cfg.speech_chars_per_second/5)*5
    assert quote['estimated_duration_seconds']>=characters/cfg.speech_chars_per_second


def test_reserved_hook_id_and_missing_translation_stop_before_generation(tmp_path,monkeypatch):
    from autotube import story
    with pytest.raises(ValidationError,match='зарезервирован'):
        StoryConfig(script_text='Hello.',generation_count=1,story_blocks=[{'block_id':'hook','text':'Hello.'}],hook={'mode':'manual','text':'Look.'})
    cfg=StoryConfig(script_text='Привет.',generation_count=1,voice='en',
        language_profile={'voice_locale':'en'},story_blocks=[{'block_id':'intro','text':'Привет.'}])
    def forbidden(*_args,**_kwargs):raise AssertionError('Missing provided translation reached generation')
    monkeypatch.setattr(story,'_prepare_script',forbidden)
    assert any('отсутствует предоставленный перевод' in error for error in story.preflight_story(cfg)['errors'])
    ctx=JobContext(tmp_path,'missing-translation',lambda _:None,lambda:False,lambda *_:None)
    with pytest.raises(ValueError,match='предоставленный перевод'):
        run_story(cfg,tmp_path/'output',ctx)
    assert json.loads((tmp_path/'output/narration-inputs.json').read_text())['segments'][0]['id']=='intro'


@pytest.mark.parametrize('adapt',[False,True])
def test_generated_writer_reserves_hook_and_comment_without_changing_source(tmp_path,monkeypatch,adapt):
    from autotube import story
    from autotube.story_budget import generation_duration_plan
    cfg=StoryConfig(input_mode='script' if adapt else 'idea',adapt_script=adapt,idea='A harbor keeper.',
        script_text='The original authored source.',language='en',voice='en',text_provider='fal',
        target_duration_seconds=60,speech_chars_per_second=10,generation_count=1,
        hook={'mode':'manual','text':'Look.','duration':5,'duration_mode':'extend'},
        audio={'commentary':[{'id':'note','after_block_id':'scene-001','text':'A preserved comment.'}]})
    original=cfg.model_dump();plan=generation_duration_plan(cfg)
    assert plan['source_narration_seconds']==60-5-len(cfg.audio.commentary[0].text)/10
    targets=[]
    def generate(*args,**kwargs):targets.append(kwargs['target_seconds']);return 'Mara repaired the harbor gate.'
    monkeypatch.setattr(story,'_generate_narration',generate)
    class Director:
        def generate_text(self,prompt,model,**kwargs):
            if kwargs['stage']=='outline':return json.dumps({'parts':[{'plot':'Repair the gate.'}]})
            return json.dumps({'scenes':[{'id':'scene-001','end_quote':'Mara repaired the harbor gate.','heading':'Gate','visual_prompt':'Gate','motion_prompt':'Waves'}]})
    ctx=JobContext(tmp_path,'writer-plan',lambda _:None,lambda:False,lambda *_:None)
    story._prepare_script(cfg,tmp_path/'output',ctx,Director())
    assert targets==[plan['source_narration_seconds']] and cfg.model_dump()==original
    assert estimate_story(cfg)['estimated_duration_seconds']==60
    assert estimate_story(cfg)['duration_plan']==plan
    music_only=cfg.model_copy(update={'audio':cfg.audio.model_copy(update={'music_volume':.03})})
    assert story._prepared_script_identity(music_only)==story._prepared_script_identity(cfg)
    too_short=cfg.model_copy(update={'target_duration_seconds':3})
    assert any('всю целевую длительность' in error for error in story.preflight_story(too_short)['errors'])
    impossible_quote=estimate_story(too_short)
    assert impossible_quote['configuration_errors'] and not impossible_quote['within_budget']
    assert 'generation_duration_plan' not in impossible_quote['unknown_components']
    class Forbidden:
        def generate_text(self,*args,**kwargs):raise AssertionError('Impossible timeline invoked writer')
    with pytest.raises(ValueError,match='не осталось времени'):
        story._prepare_script(too_short,tmp_path/'too-short',ctx,Forbidden())


@pytest.mark.integration
@pytest.mark.parametrize('seconds',[4,4.125,5.333])
def test_real_music_ducking_preserves_voice_and_suppresses_bed(tmp_path,seconds):
    from scipy.io import wavfile
    clock=np.arange(round(seconds*48000))/48000
    speech=np.sin(2*np.pi*880*clock)*11000*(clock<2)
    bed=np.sin(2*np.pi*440*clock)*9000
    narration,music=tmp_path/'voice.wav',tmp_path/'music.wav'
    pcm(narration,speech);pcm(music,bed)
    ctx=JobContext(tmp_path,'audio-test',lambda _:None,lambda:False,lambda *_:None)
    # The real regression was scheduling-dependent: finite key EOF sometimes
    # discarded later music packets. Exercise several sample endpoints twice.
    for iteration in range(2):
        output=tmp_path/f'mixed-{iteration}.wav'
        mix_story_music(StoryAudioConfig(music_volume=.4,ducking=True),{'path':str(music)},narration,output,seconds,ctx)
        rate,audio=wavfile.read(output);assert rate==48000 and len(audio)==len(speech)
        audio=audio.mean(axis=1)
        def amplitude(start,end,hz):
            lo,hi=round(start*rate),round(end*rate)
            return abs(np.mean(audio[lo:hi]*np.exp(-2j*np.pi*hz*clock[lo:hi])))*2
        music_tail=amplitude(seconds-1.2,seconds-.2,440)
        assert music_tail>.05  # A missing bed cannot pass a ducking-ratio check.
        assert amplitude(.8,1.8,440)<music_tail*.4
        assert amplitude(.8,1.8,880)>.30


@pytest.mark.integration
def test_story_commentary_full_pcm_and_music_only_cache_rebuild(tmp_path,monkeypatch):
    from autotube import story
    music=tmp_path/'music.wav';clock=np.arange(3*48000)/48000;pcm(music,1200*np.sin(2*np.pi*220*clock))
    asset={'id':'bed','category':'audio','path':str(music),'hash':hashlib.sha256(music.read_bytes()).hexdigest()}
    ctx=JobContext(tmp_path/'data','music-comments',lambda ident:asset if ident=='bed' else None,lambda:False,lambda *_:None)
    config=StoryConfig(language='en',voice='en',script_text='Mara checked the gate.\n\nThe harbor stayed calm.',generation_count=2,
        story_blocks=[{'block_id':'gate','text':'Mara checked the gate.'},{'block_id':'calm','text':'The harbor stayed calm.'}],
        image_provider='demo',animation_provider='demo',output_resolution='480p',thumbnail=False,
        audio={'music_asset_id':'bed','commentary':[{'id':'record','after_block_id':'gate','text':'Her notebook recorded both measurements.'}]})
    first=run_story(config,tmp_path/'first',ctx)
    scenes=first['plan']['scenes'];segments=[part for scene in scenes for part in scene['speech_segments']]
    assert [part['kind'] for part in segments]==['narration','commentary','narration']
    assert segments[1]['end']==scenes[0]['end']==scenes[1]['start']==segments[2]['start']
    assert scenes[0]['source_narration']=='Mara checked the gate.'
    expected=b''
    for part in segments:
        with wave.open(part['voice']['source'],'rb') as handle:expected+=handle.readframes(handle.getnframes())
    with wave.open(str(tmp_path/'first/narration.wav'),'rb') as handle:assert handle.readframes(handle.getnframes())==expected
    cues=json.loads((tmp_path/'first/subtitle_cues.json').read_text())['cues']
    assert ' '.join(c['text'] for c in cues).split()==first['plan']['narration_script'].split()
    assert (tmp_path/'first/audio-mix.json').exists()
    def forbidden(*_args,**_kwargs):raise AssertionError('Music-only rebuild attempted new speech')
    monkeypatch.setattr(story,'_local_speech',forbidden)
    second=run_story(config.model_copy(update={'audio':config.audio.model_copy(update={'music_volume':.08}),'generation_policy':'cache_only'}),tmp_path/'second',ctx)
    assert second['cache_hits']=={'audio':2,'images':2,'motion':2}
    assert [scene['voice']['sha256'] for scene in second['plan']['scenes']]==[scene['voice']['sha256'] for scene in scenes]
    assert second['duration']==first['duration'] and second['paid_api_calls']==0


@pytest.mark.integration
def test_commentary_hook_music_and_display_edit_keep_full_spoken_timeline(tmp_path):
    music=tmp_path/'bed.wav';clock=np.arange(48000)/48000;pcm(music,1000*np.sin(2*np.pi*220*clock))
    asset={'id':'bed','category':'audio','path':str(music),'hash':hashlib.sha256(music.read_bytes()).hexdigest()}
    ctx=JobContext(tmp_path/'data','combined-audio',lambda _:asset,lambda:False,lambda *_:None)
    original=['Mara opened the gate.','The harbor stayed calm.']
    cfg=StoryConfig(language='en',voice='en',script_text='\n\n'.join(original),generation_count=2,
        story_blocks=[{'block_id':'gate','text':original[0]},{'block_id':'harbor','text':original[1]}],
        image_provider='demo',animation_provider='demo',output_resolution='480p',thumbnail=False,
        hook={'mode':'manual','text':'Look.','duration':2,'duration_mode':'extend','voice_provider':'local'},
        audio={'music_asset_id':'bed','commentary':[{'id':'note','after_block_id':'gate','text':'Her notebook preserved the result.'}]},
        translations={'subtitles':{'segments':[{'source_id':'cue-000001','source_text':original[0],'text':'Mara checked the entrance.'}]}})
    output=tmp_path/'output';result=run_story(cfg,output,ctx);scenes=result['plan']['scenes']
    assert scenes[0]['start']==2 and scenes[0]['speech_segments'][0]['start']==2
    assert scenes[0]['speech_segments'][1]['end']==scenes[1]['start']
    def samples(path):
        with wave.open(str(path),'rb') as handle:return handle.readframes(handle.getnframes())
    narration=samples(output/'narration.wav');complete=samples(output/'narration-with-hook.wav')
    assert complete[2*48000*2:]==narration
    expected=b''.join(samples(speech['voice']['source']) for scene in scenes for speech in scene['speech_segments'])
    assert narration==expected
    spoken=json.loads((output/'spoken-cues.json').read_text())
    assert spoken['content_offset_seconds']==2 and spoken['contains_hook_voice']
    assert ' '.join(cue['text'] for cue in spoken['cues']).split()==('Look. '+result['plan']['narration_script']).split()
    verification=json.loads((output/'verification.json').read_text())
    assert verification['decoded'] and verification['spoken_caption_words_match'] and not verification['caption_words_match']
    assert json.loads((output/'audio-mix.json').read_text())['narration_sha256']==hashlib.sha256((output/'narration-with-hook.wav').read_bytes()).hexdigest()
