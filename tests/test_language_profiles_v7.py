"""Separate language contracts, immutable sources and no invented alignment."""
from copy import deepcopy
import json
from types import SimpleNamespace

import pytest

from studio.language_profiles import (LanguageProfile,TranslationSettings,resolve_languages,merge_language_profiles,
    localize_narration,localize_subtitles,localize_packaging,translation_estimate,text_sha256)


def config(**overrides):
    values=dict(language='ru',language_profile=LanguageProfile(script_language='ru',voice_locale='en-US',subtitle_language='ar',packaging_language='de'),
        translations=TranslationSettings(),script_text='Маяк светит.',generation_count=1,target_duration_seconds=5,speech_chars_per_second=13,
        text_model='fixture-model',local_text_endpoint='http://127.0.0.1:11434/v1',local_text_model='fixture-local',
        gemini=SimpleNamespace(model='fixture-gemini'),openai_text=SimpleNamespace(model='fixture-openai'),resolved_text_provider=lambda:'local_model')
    values.update(overrides);return SimpleNamespace(**values)


def cache():
    saved={};calls=[]
    def run(stage,identity,generate):
        key=stage+json.dumps(identity,sort_keys=True)
        if key not in saved:saved[key]=deepcopy(generate());calls.append((stage,deepcopy(identity)))
        return deepcopy(saved[key])
    return run,calls


def test_legacy_inheritance_and_explicit_episode_channel_overrides():
    assert resolve_languages({},'ru')['subtitle_language']=='ru'
    channel=LanguageProfile(script_language='ru',voice_locale='en-US',subtitle_language='ar')
    episode=LanguageProfile(subtitle_language='fr',packaging_language='de')
    merged=merge_language_profiles(channel,episode)
    assert resolve_languages(merged)=={'script_language':'ru','voice_locale':'en-US','voice_language':'en','subtitle_language':'fr','packaging_language':'de'}
    assert channel.subtitle_language=='ar'


def test_provided_narration_preserves_source_and_commentary_metadata():
    source=[{'id':'block-1','text':'Маяк светит.','kind':'narration','block_id':'block-1'},
        {'id':'commentary:aside','text':'Он помог 2 лодкам.','kind':'commentary','block_id':'block-1'}]
    settings=TranslationSettings(narration={'segments':[{'source_id':item['id'],'source_text':item['text'],'text':translated} for item,translated in zip(source,['The lighthouse shines.','It helped 2 boats.'])]})
    before=deepcopy(source)
    result,report=localize_narration(config(translations=settings),source,cache_stage=lambda *_:pytest.fail('No model/cache needed'),client=None)
    assert source==before
    assert result[1]['kind']=='commentary' and result[1]['block_id']=='block-1'
    assert report['original_text']=='Маяк светит.\n\nОн помог 2 лодкам.'
    assert report['segments'][0]['source_sha256']==text_sha256(source[0]['text'])
    assert report['spoken_text']=='The lighthouse shines.\n\nIt helped 2 boats.'
    assert report['semantic_fidelity_verified'] is False


def test_translated_cues_keep_real_phrase_bounds_and_never_copy_word_times():
    source=[{'start':.4,'end':2.8,'text':'The light shines.','block_id':'b','words':[{'start':.4,'end':.8,'text':'The'},{'start':1,'end':1.5,'text':'light'},{'start':2,'end':2.8,'text':'shines.'}]}]
    settings=TranslationSettings(subtitles={'segments':[{'source_id':'cue-000001','source_text':source[0]['text'],'text':'الضوء يلمع.'}]})
    result,report=localize_subtitles(config(translations=settings),source,cache_stage=lambda *_:pytest.fail('No model needed'),client=None)
    assert result[0]['start']==.4 and result[0]['end']==2.8 and result[0]['words']==[]
    assert report['source_cues']==source and source[0]['words']
    assert report['word_alignment']=='unavailable_translated_phrase_fallback'


def test_explicit_hook_id_and_main_cues_share_one_complete_provided_track():
    source=[{'start':0,'end':1,'text':'Listen.'},{'start':1,'end':3,'text':'The light shines.'}]
    settings=TranslationSettings(subtitles={'segments':[{'source_id':ident,'source_text':item['text'],'text':target} for ident,item,target in zip(['hook','cue-000001'],source,['استمع.','الضوء يلمع.'])]})
    result,report=localize_subtitles(config(translations=settings),source,source_ids=['hook','cue-000001'],cache_stage=lambda *_:None,client=None)
    assert report['source_cue_ids']==['hook','cue-000001'] and len(result)==2


@pytest.mark.parametrize('translation',[
    {'source_id':'b','source_text':'Другой исходник','text':'The light shines.'},
    {'source_id':'wrong','source_text':'Маяк светит.','text':'The light shines.'},
    {'source_id':'b','source_text':'Маяк светит.','text':'There are 5 lights.'},
])
def test_stale_unknown_and_number_inventing_variants_are_rejected(translation):
    settings=TranslationSettings(narration={'mode':'auto','segments':[translation]})
    with pytest.raises(ValueError):localize_narration(config(translations=settings),[{'id':'b','text':'Маяк светит.'}],cache_stage=lambda *_:pytest.fail('No replacement of invalid manual edits'),client=None)


def test_glossary_is_enforced_for_provided_translations():
    settings=TranslationSettings(narration={'segments':[{'source_id':'b','source_text':'Алиса видит свет.','text':'She sees light.'}]},glossary=[{'source':'Алиса','targets':{'en':'Alice'}}])
    with pytest.raises(ValueError,match='термин'):localize_narration(config(translations=settings),[{'id':'b','text':'Алиса видит свет.'}],cache_stage=lambda *_:None,client=None)


def test_automatic_provider_runs_only_inside_cache_and_font_changes_do_not_invalidate():
    class Client:
        def __init__(self):self.calls=[]
        def generate_text(self,prompt,model,stage):
            self.calls.append((prompt,model,stage))
            return json.dumps({'segments':[{'source_id':'b','text':'The lighthouse shines.'}]})
    client=Client();run,calls=cache();settings=TranslationSettings(narration={'mode':'auto'})
    cfg=config(translations=settings);source=[{'id':'b','text':'Маяк светит.'}]
    first,report=localize_narration(cfg,source,cache_stage=run,client=client)
    cfg.subtitle_font_size=99;cfg.output_resolution='2160p'
    second,_=localize_narration(cfg,source,cache_stage=run,client=None)
    assert first==second and len(client.calls)==1 and len(calls)==1
    assert client.calls[0][2]=='narration_translation'
    assert report['segments'][0]['method']=='model'
    assert 'permissions' in client.calls[0][0]


def test_missing_cached_auto_translation_never_bypasses_caller_generation_gate():
    settings=TranslationSettings(narration={'mode':'auto'})
    def offline(stage,identity,generate):raise ValueError('cache_only missing translation')
    with pytest.raises(ValueError,match='cache_only'):
        localize_narration(config(translations=settings),[{'id':'b','text':'Маяк светит.'}],cache_stage=offline,client=object())


def test_packaging_records_mixed_input_languages_and_real_voice_locale():
    metadata={'title':'Маяк','description':'The light shines.','tags':[],'chapters':[{'start':0,'title':'Домой'}]}
    settings=TranslationSettings(packaging={'segments':[{'source_id':ident,'source_text':original,'text':target} for ident,original,target in [('title','Маяк','Der Leuchtturm'),('description','The light shines.','Das Licht scheint.'),('chapter-001','Домой','Nach Hause')]]})
    result,report=localize_packaging(config(translations=settings),metadata,source_languages={'title':'ru','chapter-001':'ru','description':'en-US'},cache_stage=lambda *_:None,client=None)
    assert result['language']=='de' and result['audio_language']=='en-US'
    assert [row['source_language'] for row in report['segments']]==['ru','en-US','ru']
    assert metadata['title']=='Маяк' and result['chapters'][0]['start']==0


def test_budget_partial_variants_include_all_remaining_speech_and_mixed_packaging():
    settings=TranslationSettings(narration={'segments':[{'source_id':'first','source_text':'12345','text':'abcdefghij'}]},packaging={'mode':'auto'})
    cfg=config(translations=settings,language_profile=LanguageProfile(script_language='ru',voice_locale='en-US',packaging_language='en-US'))
    estimate=translation_estimate(cfg,source_characters=100,segment_count=2)
    assert estimate['conservative_voice_characters']==105
    assert estimate['roles']['packaging']['auto_calls']>0


def test_budget_hook_translation_is_reserved_separately_from_main_narration():
    cfg=config(translations=TranslationSettings(narration={'mode':'auto'}),hook=SimpleNamespace(mode='manual',text='Слушай.'))
    estimate=translation_estimate(cfg,source_characters=100,segment_count=2)
    assert estimate['conservative_voice_characters']==100*6+2*200
    assert estimate['conservative_hook_characters']==len('Слушай.')*6+200
    assert estimate['roles']['narration']['estimated_segments']==3
    cfg.translations=TranslationSettings(narration={'segments':[{'source_id':'hook','source_text':'Слушай.','text':'Listen.'}]})
    estimate=translation_estimate(cfg,source_characters=100,segment_count=2)
    assert estimate['conservative_voice_characters']==100
    assert estimate['conservative_hook_characters']==len('Listen.')


def test_automatic_translation_uses_real_guarded_openai_adapter_ledger(tmp_path,monkeypatch):
    import httpx
    import socket
    from autotube.openai_text import OpenAITextClient,OpenAITextConfig
    from studio.cloud import ProviderClient,BudgetLedger
    from studio.runtime import JobContext
    from studio.providers import ProviderError
    monkeypatch.setenv('FELINEMA_LANGUAGE_TEST_KEY','offline-fixture-only')
    # Deterministic public DNS fixture; HTTPS URL validation still runs and
    # MockTransport below is the only HTTP boundary (no external request).
    monkeypatch.setattr(socket,'getaddrinfo',lambda host,port,**kwargs:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('1.1.1.1',port))] if host=='api.openai.com' else [])
    requests=[]
    def transport(request):
        requests.append(request)
        assert request.url.host=='api.openai.com'
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps({'segments':[{'source_id':'b','text':'The lighthouse shines.'}]})}}],
            'usage':{'prompt_tokens':50,'completion_tokens':20}})
    ctx=JobContext(tmp_path,'guarded-translation',lambda _:None,lambda:False,lambda *_:None)
    settings=TranslationSettings(narration={'mode':'auto'})
    cfg=config(translations=settings,resolved_text_provider=lambda:'openai',openai_text=OpenAITextConfig(model='fixture-openai',key_env='FELINEMA_LANGUAGE_TEST_KEY',reservation_usd_per_call=.2))
    source=[{'id':'b','text':'Маяк светит.'}]
    guarded=ProviderClient(tmp_path,ctx.job_id,1,approved=False,ctx=ctx,transport=httpx.MockTransport(transport))
    client=OpenAITextClient(cfg.openai_text,ctx,budget_usd=1,paid_approved=False,provider_client=guarded)
    with pytest.raises(ProviderError,match='не разрешены'):
        localize_narration(cfg,source,cache_stage=lambda stage,identity,generate:generate(),client=client)
    assert requests==[]
    guarded.approved=True;guarded.budget_usd=.1
    with pytest.raises(ProviderError):localize_narration(cfg,source,cache_stage=lambda stage,identity,generate:generate(),client=client)
    assert requests==[]
    guarded.budget_usd=1
    run,stored=cache();result,report=localize_narration(cfg,source,cache_stage=run,client=client)
    assert result[0]['text']=='The lighthouse shines.' and len(requests)==1
    guarded.approved=False
    again,_=localize_narration(cfg,source,cache_stage=run,client=None)
    assert again==result and len(requests)==1 and len(stored)==1
    summary=BudgetLedger(tmp_path).summary()
    assert summary['operation_count']==1
    guarded.close()
