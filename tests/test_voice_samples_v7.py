"""Exact quotes + genuine PCM decode through synthetic provider HTTP; no live calls."""
import base64
import io
import json
import wave
from datetime import datetime,timezone
import httpx
import pytest
from studio.cloud import set_model_tariff,UnknownOutcome,BudgetLedger
from studio.providers import ProviderError
from studio.voice_samples import VoiceSample,VoiceSampleApproval,quote_sample,execute_sample


def audio_bytes():
    import math,struct
    out=io.BytesIO()
    with wave.open(out,'wb') as handle:
        handle.setnchannels(1);handle.setsampwidth(2);handle.setframerate(48000)
        handle.writeframes(b''.join(struct.pack('<h',round(6000*math.sin(i/48000*2*math.pi*330))) for i in range(12000)))
    return out.getvalue()


def prepare(tmp_path,monkeypatch,provider,*,fail=False):
    monkeypatch.setattr('studio.cloud.get_key',lambda *_:'synthetic-key')
    model={'fal':'fal-ai/inworld-tts','openai':'tts-1','elevenlabs':'eleven_multilingual_v2'}[provider]
    registry=model if provider=='fal' else provider+'/'+model
    source={'fal':'https://fal.ai/models/fal-ai/inworld-tts','openai':'https://openai.com/api/pricing/','elevenlabs':'https://elevenlabs.io/pricing/api'}[provider]
    set_model_tariff(tmp_path,registry,usd=.2,unit='1000_characters',source=source,checked_at=datetime.now(timezone.utc).date().isoformat(),reviewed=True)
    payload=VoiceSample(provider=provider,model=model,language='en',voice={'fal':'Craig (en)','openai':'alloy','elevenlabs':'voice123'}[provider],text='Mara.',pronunciation={'id':'a','version':1,'entries':[{'id':'m','term':'Mara','value':'Mary'}]})
    posts=[];audio=audio_bytes()
    def handler(request):
        if request.method=='POST':
            body=json.loads(request.content);posts.append(body)
            assert 'pronunciation' not in body and 'dictionary' not in body
            assert body.get('text',body.get('input'))=='Mary.'
            if fail:raise httpx.ReadTimeout('acceptance unknown')
            if provider=='openai':return httpx.Response(200,content=audio)
            if provider=='elevenlabs':return httpx.Response(200,json={'audio_base64':base64.b64encode(audio).decode(),'alignment':{'characters':list('Mary.'),'character_start_times_seconds':[0,.04,.08,.12,.16],'character_end_times_seconds':[.04,.08,.12,.16,.2]}})
            return httpx.Response(200,json={'request_id':'voice-one'})
        if request.url.host=='fal.media':return httpx.Response(200,content=audio)
        if request.url.path.endswith('/status'):return httpx.Response(200,json={'status':'COMPLETED'})
        return httpx.Response(200,json={'audio':{'url':'https://fal.media/sample.wav'}})
    return payload,posts,httpx.MockTransport(handler)


@pytest.mark.parametrize('provider',['fal','openai','elevenlabs'])
def test_paid_samples_quote_exact_input_approval_cache_keyless_and_no_native_dictionary_claim(tmp_path,monkeypatch,provider):
    payload,posts,transport=prepare(tmp_path,monkeypatch,provider)
    quote=quote_sample(tmp_path,payload)
    assert not posts and quote['price']['reserved_usd']==.00115 and quote['pronunciation']['synthesis_text']=='Mary.'
    with pytest.raises(ProviderError,match='подтверждения'):execute_sample(tmp_path,VoiceSampleApproval(quote_id=quote['quote_id']),transport=transport)
    with pytest.raises(ProviderError,match='подтверждения'):execute_sample(tmp_path,VoiceSampleApproval(quote_id=quote['quote_id'],approved=True,max_cost_usd=.0001),transport=transport)
    approval=VoiceSampleApproval(quote_id=quote['quote_id'],approved=True,max_cost_usd=quote['price']['reserved_usd'])
    result=execute_sample(tmp_path,approval,transport=transport)
    assert len(posts)==1 and result['duration']>0 and result['text']=='Mara.'
    assert result['pronunciation']['dictionary']=={'id':'a','version':1}
    monkeypatch.setattr('studio.cloud.get_key',lambda *_:None)
    monkeypatch.setattr('studio.cloud.pricing_model',lambda *_:pytest.fail('cached sample must not check current tariff'))
    cached_quote=quote_sample(tmp_path,payload)
    cached=execute_sample(tmp_path,VoiceSampleApproval(quote_id=cached_quote['quote_id']),transport=transport)
    assert cached_quote['cached'] and cached['cached'] and cached['new_reserved_usd']==0 and len(posts)==1
    assert BudgetLedger(tmp_path).summary()['operation_count']==1
    (tmp_path/'voice-samples'/(result['sample_id']+'.wav')).write_bytes(b'corrupt')
    with pytest.raises(ProviderError,match='повреждён'):execute_sample(tmp_path,approval,transport=transport)
    assert len(posts)==1


@pytest.mark.parametrize('provider',['fal','openai','elevenlabs'])
def test_sample_unknown_submission_never_repeated(tmp_path,monkeypatch,provider):
    payload,posts,transport=prepare(tmp_path,monkeypatch,provider,fail=True)
    quote=quote_sample(tmp_path,payload);approval=VoiceSampleApproval(quote_id=quote['quote_id'],approved=True,max_cost_usd=quote['price']['reserved_usd'])
    for _ in range(2):
        with pytest.raises(UnknownOutcome):execute_sample(tmp_path,approval,transport=transport)
    assert len(posts)==1 and len(BudgetLedger(tmp_path).summary()['unknown_operations'])==1


def test_real_local_sample_alias_and_cached_replay(tmp_path):
    payload=VoiceSample(provider='local',model='system',voice='en',language='en',text='Mara brought the map home.',pronunciation={'id':'a','version':2,'entries':[{'id':'m','version':2,'term':'Mara','value':'Mah rah'}]})
    quote=quote_sample(tmp_path,payload);approval=VoiceSampleApproval(quote_id=quote['quote_id'])
    sample=execute_sample(tmp_path,approval)
    assert sample['new_reserved_usd']==0 and sample['duration']>1 and not sample['cached']
    assert sample['pronunciation']['source_text']==payload.text
    assert sample['pronunciation']['synthesis_text']=='Mah rah brought the map home.'
    assert execute_sample(tmp_path,approval)['cached']


def test_unknown_tariff_and_changed_tariff_stop_before_http(tmp_path,monkeypatch):
    payload=VoiceSample(provider='openai',model='tts-1',voice='alloy',language='en',text='Mara.')
    with pytest.raises(ProviderError,match='тариф'):quote_sample(tmp_path,payload)
    payload,posts,transport=prepare(tmp_path,monkeypatch,'openai')
    quote=quote_sample(tmp_path,payload)
    set_model_tariff(tmp_path,'openai/tts-1',usd=.4,unit='1000_characters',source='https://openai.com/api/pricing/',checked_at=datetime.now(timezone.utc).date().isoformat(),reviewed=True)
    with pytest.raises(ValueError,match='Тариф изменился'):
        execute_sample(tmp_path,VoiceSampleApproval(quote_id=quote['quote_id'],approved=True,max_cost_usd=quote['price']['reserved_usd']),transport=transport)
    assert not posts


def test_changed_spelling_never_fabricates_original_word_alignment(tmp_path,monkeypatch):
    from studio.cloud import ProviderClient
    from studio.runtime import JobContext
    from autotube.models import StoryConfig
    from autotube.story import _voice
    payload,posts,transport=prepare(tmp_path,monkeypatch,'elevenlabs')
    client=ProviderClient(tmp_path,'phrase-timing',1,approved=True,transport=transport)
    ctx=JobContext(tmp_path,'phrase-timing',lambda _:None,lambda:False,lambda *_:None)
    config=StoryConfig(language='en',voice='voice123',tts_provider='elevenlabs',tts_model='eleven_multilingual_v2',pronunciation=payload.pronunciation)
    try:
        changed=_voice('Mara.',config,tmp_path/'changed',ctx,client)
        assert changed['cues'][0]['text']=='Mara.' and not changed['cues'][0].get('words')
        unchanged=_voice('Mary.',config,tmp_path/'unchanged',ctx,client)
        assert unchanged['cues'][0]['words']==[{'text':'Mary.','start':0.0,'end':.2}]
        assert len(posts)==1  # Same actual TTS input can reuse the durable provider response.
        assert changed['duration']==unchanged['duration'] and changed['duration']>0
    finally:client.close()


def test_channel_inherited_dictionary_and_current_budget_limit_are_enforced_before_paid_sample(tmp_path,monkeypatch):
    import sqlite3
    from autotube.config import AutoTubeConfig,Channel
    payload,posts,transport=prepare(tmp_path,monkeypatch,'openai')
    path=tmp_path/'autotube'/'state.sqlite3';path.parent.mkdir()
    channel=Channel(id='a',language='en',pronunciation=payload.pronunciation)
    channel.budget.daily_limit_usd=0
    config=AutoTubeConfig(channels=[channel])
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT)')
        db.execute('INSERT INTO settings VALUES(?,?)',('config',config.model_dump_json()))
    payload=payload.model_copy(update={'channel_id':'a','pronunciation':None})
    quote=quote_sample(tmp_path,payload)
    assert quote['request']['pronunciation']['id']=='a' and quote['pronunciation']['synthesis_text']=='Mary.'
    with pytest.raises(ProviderError,match='канал|Channel|channel'):
        execute_sample(tmp_path,VoiceSampleApproval(quote_id=quote['quote_id'],approved=True,max_cost_usd=quote['price']['reserved_usd']),transport=transport)
    assert not posts


def test_preview_rejects_unsupported_speed_and_unbounded_alias_expansion(tmp_path):
    with pytest.raises(ValueError,match='темп'):
        VoiceSample(provider='openai',model='tts-1',voice='alloy',text='Hello.',speech_speed=100)
    payload=VoiceSample(voice='en',language='en',text='M '*100,pronunciation={'id':'a','entries':[{'id':'m','term':'M','value':'Mary the careful cartographer'}]})
    with pytest.raises(ValueError,match='1000'):quote_sample(tmp_path,payload)


@pytest.mark.parametrize('provider',['fal','openai','elevenlabs'])
def test_provider_response_reuse_does_not_report_a_second_reservation(tmp_path,monkeypatch,provider):
    payload,posts,transport=prepare(tmp_path,monkeypatch,provider)
    def run(request):
        quote=quote_sample(tmp_path,request)
        return execute_sample(tmp_path,VoiceSampleApproval(quote_id=quote['quote_id'],approved=True,max_cost_usd=quote['price']['reserved_usd']),transport=transport)
    first=run(payload)
    # Different source/display spelling and therefore sample ID, identical
    # concrete provider input Mary. The shared durable operation already exists.
    second=run(payload.model_copy(update={'text':'Mary.'}))
    assert first['sample_id']!=second['sample_id']
    assert first['sha256']==second['sha256'] and len(posts)==1
    assert first['new_reserved_usd']==.00115
    assert second['new_reserved_usd']==0
    assert second['actual']['accounting']['total_accounted_usd']==0
    assert BudgetLedger(tmp_path).summary()['total_accounted_usd']==.00115


def test_local_sample_does_not_accept_a_silent_model_substitution():
    with pytest.raises(ValueError,match='модель'):
        VoiceSample(provider='local',model='a-model-that-is-not-installed',voice='en',language='en',text='Mara.')
