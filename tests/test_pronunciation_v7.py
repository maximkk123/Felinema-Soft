"""Real local PCM/render tests and explicit pronunciation fallback contracts."""
import json
from pathlib import Path
import wave
import pytest
from autotube.models import StoryConfig
from studio.pronunciation import PronunciationDictionary,apply_pronunciation,pronunciation_identity,protect_phrase_terms
from studio.runtime import JobContext


def dictionary(value='Mah rah',version=1):
    return PronunciationDictionary.model_validate({'id':'channel-a','version':version,'entries':[{'id':'mara','version':version,'term':'Mara','value':value,'locale':'en'}]})


def config(**kwargs):
    return StoryConfig(language='en',voice='en',pronunciation=dictionary(),**kwargs)


def test_exact_non_cascading_terms_locale_versions_and_unmatched_cache_identity():
    c=config();report=apply_pronunciation('Mara met Marat and Mara.',c.pronunciation,locale='en-US',provider='local',model='system')
    assert report['source_text']=='Mara met Marat and Mara.'
    assert report['synthesis_text']=='Mah rah met Marat and Mah rah.'
    assert len(report['matches'])==2 and not report['capabilities']['native_ipa']
    assert pronunciation_identity(c,'Other names stay unchanged.')=={}
    assert pronunciation_identity(c,'Mara.')!=pronunciation_identity(c.model_copy(update={'pronunciation':dictionary('Mary',2)}),'Mara.')
    assert pronunciation_identity(c,'Other names.')==pronunciation_identity(c.model_copy(update={'pronunciation':dictionary('Mary',2)}),'Other names.')
    assert pronunciation_identity(c,'Mara.')==pronunciation_identity(c.model_copy(update={'pronunciation':c.pronunciation.model_copy(update={'version':99})}),'Mara.')
    assert apply_pronunciation('Mara',c.pronunciation,locale='de',provider='openai',model='tts-1')['synthesis_text']=='Mara'


def test_native_phonemes_never_silently_fall_back_or_become_commands():
    raw=dictionary().model_dump();raw['entries'][0].update(kind='ipa',value='mɑːrə')
    d=PronunciationDictionary.model_validate(raw)
    with pytest.raises(ValueError,match='IPA'):apply_pronunciation('Mara',d,locale='en',provider='local',model='system')
    d.entries[0].unsupported='unchanged'
    report=apply_pronunciation('Mara',d,locale='en',provider='local',model='system')
    assert report['synthesis_text']=='Mara' and report['warnings']
    raw['entries'][0].update(unsupported='alias',fallback_alias='Mah rah')
    report=apply_pronunciation('Mara',raw,locale='en',provider='openai',model='tts-1')
    assert report['synthesis_text']=='Mah rah' and report['matches'][0]['method']=='explicit_alias'
    for value in ('<phoneme>hello</phoneme>','[[foo]]','hello\nworld'):
        raw['entries'][0]['value']=value
        with pytest.raises(ValueError):PronunciationDictionary.model_validate(raw)


def test_multiword_term_stays_inside_measured_phrase_and_no_cascade():
    from autotube.story import _phrases
    d={'id':'terms','entries':[{'id':'m','term':'Mara Bell','value':'Mary'},{'id':'n','term':'Mary','value':'NOT_CASCADED'}]}
    text='Before the tide came Mara Bell carried the book home.'
    report=apply_pronunciation(text,d,locale='en',provider='local',model='system')
    assert report['synthesis_text']=='Before the tide came Mary carried the book home.'
    phrases=protect_phrase_terms(text,_phrases(text,25),report)
    assert any('Mara Bell' in phrase for phrase in phrases)
    assert ' '.join(phrases)==text


def test_story_channel_dictionary_inheritance_freezes_and_empty_overrides(tmp_path):
    from autotube.service import AutoTubeService
    from autotube.config import Channel,Production
    service=object.__new__(AutoTubeService)
    channel=Channel(id='a',language='en',pronunciation=dictionary())
    production=Production(format='story',story=StoryConfig(language='en',voice='en').model_dump())
    frozen=service._language_production(channel,production)
    assert frozen.story['pronunciation']['id']=='channel-a'
    channel.pronunciation.entries[0].value='Changed later'
    assert frozen.story['pronunciation']['entries'][0]['value']=='Mah rah'
    production.story['pronunciation']={'id':'disabled','version':1,'entries':[]}
    assert service._language_production(channel,production).story['pronunciation']['entries']==[]
    assert service._language_production(Channel(id='b',language='en'),Production(format='story',story=StoryConfig(language='en',voice='en').model_dump())).story['pronunciation'] is None


@pytest.mark.integration
def test_real_story_alias_changes_only_affected_audio_preserves_all_source_cues_comments_hook(tmp_path):
    from autotube.story import run_story,_prepared_script_identity
    from studio.models import HookConfig
    from studio.story_audio import StoryAudioConfig
    blocks=[{'block_id':'one','text':'Mara brought the old map home.'},{'block_id':'two','text':'The harbor was quiet at dawn.'}]
    c=config(script_text='\n\n'.join(row['text'] for row in blocks),story_blocks=blocks,generation_count=2,
             animation_provider='camera',output_resolution='480p',thumbnail=False,
             audio=StoryAudioConfig(commentary=[{'id':'note','after_block_id':'one','text':'Mara remembered every name.'}]),
             hook=HookConfig(mode='manual',text='Mara.',duration=3,duration_mode='extend',voice_provider='local',voice_id='en'))
    ctx=JobContext(tmp_path,'pronunciation-story',lambda _:None,lambda:False,lambda *_:None)
    first=run_story(c,tmp_path/'first',ctx)
    updated=c.model_copy(update={'pronunciation':dictionary('Mary',2)})
    assert _prepared_script_identity(c)==_prepared_script_identity(updated)
    second=run_story(updated,tmp_path/'second',ctx)
    a,b=first['plan']['scenes'],second['plan']['scenes']
    assert a[0]['narration']==b[0]['narration'] and 'Mara' in b[0]['narration']
    assert [row['image']['sha256'] for row in a]==[row['image']['sha256'] for row in b]
    speech_a=a[0]['speech_segments'];speech_b=b[0]['speech_segments']
    assert all(x['voice']['sha256']!=y['voice']['sha256'] for x,y in zip(speech_a,speech_b))
    assert a[1]['speech_segments'][0]['voice']==b[1]['speech_segments'][0]['voice'] or a[1]['speech_segments'][0]['voice']['cache_key']==b[1]['speech_segments'][0]['voice']['cache_key']
    cues=json.loads((tmp_path/'second'/'spoken-cues.json').read_text())['cues']
    assert 'Mara' in ' '.join(row['text'] for row in cues) and 'Mary' not in ' '.join(row['text'] for row in cues)
    assert all(not row.get('words') for row in cues)
    hook=json.loads((tmp_path/'second'/'hook.json').read_text())
    assert hook['pronunciation']['source_text']=='Mara.' and hook['pronunciation']['synthesis_text']=='Mary.'
    for folder in ('first','second'):
        with wave.open(str(tmp_path/folder/'narration.wav'),'rb') as audio:
            assert audio.getnframes()>48000 and audio.getframerate()==48000
    (tmp_path/'verification.json').write_text(json.dumps({'first':json.loads((tmp_path/'first'/'verification.json').read_text()),'second':json.loads((tmp_path/'second'/'verification.json').read_text()),
       'original_script':c.script_text,'speech':speech_b,'dictionary_only_reused_images':True,'unaffected_block_audio_reused':True},default=str,indent=2))


def test_budget_reserves_alias_expansion_including_comments_hook():
    from autotube.story_budget import estimate_story
    c=StoryConfig(language='en',voice='alloy',tts_provider='openai',tts_model='tts-1',script_text='Mara.',generation_count=1,pronunciation=dictionary('Mah rah the careful cartographer'))
    result=estimate_story(c)
    assert result['tts_characters']>=len('Mah rah the careful cartographer.')
    actual=estimate_story(c,actual_characters=32,actual_seconds=4,actual_scenes=1)
    assert actual['tts_characters']==32


def test_cjk_explicit_substring_and_specific_locale_override():
    d={'id':'terms','entries':[{'id':'global','term':'Mara','value':'General'},
        {'id':'local','term':'Mara','value':'Regional','locale':'en-US'},
        {'id':'cjk','term':'小林','value':'シャオリン','locale':'ja','match_mode':'substring'}]}
    assert apply_pronunciation('Mara',d,locale='en-US',provider='local',model='system')['synthesis_text']=='Regional'
    assert apply_pronunciation('小林は本を読む。',d,locale='ja',provider='local',model='system')['synthesis_text']=='シャオリンは本を読む。'


def test_unsupported_matching_phonemes_fail_preflight_before_any_generation(tmp_path):
    from autotube.story import preflight_story
    d=dictionary().model_dump();d['entries'][0]['kind']='ipa'
    c=config(script_text='Mara brought the map home.',generation_count=1).model_copy(update={'pronunciation':PronunciationDictionary.model_validate(d)})
    result=preflight_story(c,data_dir=tmp_path)
    assert any('IPA' in item for item in result['errors'])
