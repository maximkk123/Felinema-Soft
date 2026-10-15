"""Same-text explicit TTS versions use real WAV decode and synthetic API HTTP."""
import base64
from datetime import datetime, timezone
import io
import json
import wave

import httpx
import pytest

from studio.cloud import ProviderClient, UnknownOutcome, UnverifiedPricing, _voice_request_identity, set_model_tariff
from studio.providers import ProviderError


def wav_bytes():
    buffer=io.BytesIO()
    with wave.open(buffer,'wb') as stream:
        stream.setnchannels(1);stream.setsampwidth(2);stream.setframerate(48000)
        stream.writeframes(b'\x00\x00'*48000)
    return buffer.getvalue()


def configured_client(tmp_path,monkeypatch,provider,*,fail_revision=False):
    monkeypatch.setattr('studio.cloud.get_key',lambda *_:'synthetic-key')
    models={'fal':'fal-ai/inworld-tts','elevenlabs':'elevenlabs/eleven_multilingual_v2','openai':'openai/tts-1'}
    model=models[provider]
    sources={'fal':'https://fal.ai/models/fal-ai/inworld-tts','elevenlabs':'https://elevenlabs.io/pricing/api','openai':'https://openai.com/api/pricing/'}
    set_model_tariff(tmp_path,model,usd=.2,unit='1000_characters',source=sources[provider],
                    checked_at=datetime.now(timezone.utc).date().isoformat(),reviewed=True)
    audio=wav_bytes();posts=[]
    def handler(request):
        if request.method=='POST':
            payload=json.loads(request.content);posts.append(payload)
            assert '_felinema_voice_revision' not in payload
            assert 'request_revision' not in payload and 'scope' not in payload
            if fail_revision and len(posts)==2:
                raise httpx.ReadTimeout('synthetic acceptance unknown')
            if provider=='fal':
                assert set(payload)=={'text','voice','sample_rate_hertz'}
                return httpx.Response(200,json={'request_id':'tts-'+str(len(posts))})
            if provider=='openai':
                assert set(payload)=={'model','voice','input','response_format'}
                return httpx.Response(200,content=audio)
            assert set(payload)=={'text','model_id','language_code'}
            return httpx.Response(200,json={'audio_base64':base64.b64encode(audio).decode(),
                        'alignment':{'characters':['Д','а'],'character_start_times_seconds':[0,.3],'character_end_times_seconds':[.3,.6]}})
        assert provider=='fal'
        if request.url.host=='fal.media':
            assert 'authorization' not in request.headers
            return httpx.Response(200,content=audio)
        if request.url.path.endswith('/status'):return httpx.Response(200,json={'status':'COMPLETED'})
        return httpx.Response(200,json={'audio':{'url':'https://fal.media/'+request.url.path.rsplit('/',1)[-1]+'.wav'}})
    client=ProviderClient(tmp_path,'tts-revision-job',1,approved=True,transport=httpx.MockTransport(handler),poll_interval=0)
    kwargs={'provider':provider,'model':model,'language':'ru',
            'voice':{'fal':'Dmitry (ru)','elevenlabs':'voice123','openai':'alloy'}[provider]}
    return client,posts,kwargs


@pytest.mark.parametrize('provider',['fal','openai','elevenlabs'])
def test_zero_revision_keeps_old_cache_explicit_revision_posts_once_and_is_block_scoped(tmp_path,monkeypatch,provider):
    client,posts,kwargs=configured_client(tmp_path,monkeypatch,provider)
    revision={'block_id':'block-one','version':1,'scope':'saved-explicit-edit-one','channel_id':'channel-a','episode_id':'episode-a'}
    cases=[None,0,revision,dict(revision),None,revision|{'block_id':'block-two','scope':'saved-explicit-edit-two'},0]
    expected=[1,1,2,2,2,3,3]
    try:
        for index,(version,count) in enumerate(zip(cases,expected)):
            output=tmp_path/f'voice-{index}.wav'
            result=client.synthesize_voice('Да',output=output,request_revision=version,**kwargs)
            assert result['duration']>0 and output.is_file()
            with wave.open(str(output),'rb') as stream:
                assert stream.getframerate()==48000 and stream.getnframes()>0
            assert len(posts)==count
        assert posts[0]==posts[1]==posts[2]  # Version exists only in the durable identity.
        assert client.ledger.summary()['operation_count']==3
        assert client.ledger.summary()['total_accounted_usd']==.00138
    finally:client.close()


@pytest.mark.parametrize('provider',['fal','openai','elevenlabs'])
def test_unknown_revision_is_not_resubmitted_or_silently_replaced(tmp_path,monkeypatch,provider):
    client,posts,kwargs=configured_client(tmp_path,monkeypatch,provider,fail_revision=True)
    revision={'block_id':'block-one','version':1,'scope':'saved-intent'}
    try:
        client.synthesize_voice('Да',output=tmp_path/'original.wav',**kwargs)
        for index in range(2):
            with pytest.raises(UnknownOutcome):
                client.synthesize_voice('Да',output=tmp_path/f'revision-{index}.wav',request_revision=revision,**kwargs)
        assert len(posts)==2 and client.ledger.summary()['operation_count']==2
        assert len(client.ledger.summary()['unknown_operations'])==1
        assert client.ledger.summary()['total_accounted_usd']==.00092
        assert not (tmp_path/'revision-0.wav').exists() and not (tmp_path/'revision-1.wav').exists()
        client.synthesize_voice('Да',output=tmp_path/'unchanged-block.wav',**kwargs)
        assert len(posts)==2
    finally:client.close()


@pytest.mark.parametrize('revision',[-1,True,'1',{}, {'block_id':'b','version':0},
                                     {'block_id':'b','version':True}, {'block_id':'b','version':1,'scope':''},
                                     {'block_id':'b','version':1,'scope':{}}, {'block_id':'b','version':1,'extra':'x'}])
def test_invalid_revision_never_changes_provider_request_identity(revision):
    payload={'text':'Да','voice':'voice'}
    with pytest.raises(ProviderError,match='Версия озвучки'):_voice_request_identity(payload,revision)
    assert payload=={'text':'Да','voice':'voice'}


def test_integer_revision_supported_and_old_identity_unchanged():
    payload={'text':'Да','voice':'voice'}
    assert _voice_request_identity(payload,None)==payload
    assert _voice_request_identity(payload,0)==payload
    assert _voice_request_identity(payload,1)==payload|{'_felinema_voice_revision':1}


@pytest.mark.parametrize('provider',['openai','elevenlabs'])
def test_direct_cached_revision_restores_without_key_permission_or_current_price(tmp_path,monkeypatch,provider):
    client,posts,kwargs=configured_client(tmp_path,monkeypatch,provider)
    revision={'block_id':'b','version':1,'scope':'saved-scope'}
    price_reads=[]
    try:
        client.synthesize_voice('Да',output=tmp_path/'before.wav',request_revision=revision,**kwargs)
        before=client.ledger.summary()['total_accounted_usd']
        (tmp_path/'before.wav').unlink()
        client.approved=False
        monkeypatch.setattr('studio.cloud.get_key',lambda *_:None)
        def unknown_price(*_):
            price_reads.append(True)
            return {'pricing_verified':False}
        monkeypatch.setattr('studio.cloud.pricing_model',unknown_price)
        result=client.synthesize_voice('Да',output=tmp_path/'restored.wav',request_revision=revision,**kwargs)
        assert result['duration']>0 and not price_reads and len(posts)==1
        assert client.ledger.summary()['total_accounted_usd']==before
        with pytest.raises(UnverifiedPricing):
            client.synthesize_voice('Да',output=tmp_path/'new.wav',request_revision=revision|{'version':2},**kwargs)
        assert price_reads==[True] and len(posts)==1 and not (tmp_path/'new.wav').exists()
    finally:client.close()


@pytest.mark.parametrize('provider',['openai','elevenlabs'])
def test_corrupted_direct_response_is_not_regenerated_when_restoring_cache(tmp_path,monkeypatch,provider):
    client,posts,kwargs=configured_client(tmp_path,monkeypatch,provider)
    try:
        client.synthesize_voice('Да',output=tmp_path/'before.wav',**kwargs)
        with client.ledger.connect() as db:
            db.execute('UPDATE operations SET response_json=?',(json.dumps({'audio_base64':'invalid-base64!'}),))
        client.approved=False
        monkeypatch.setattr('studio.cloud.get_key',lambda *_:None)
        with pytest.raises(ProviderError,match='аудиофайл'):
            client.synthesize_voice('Да',output=tmp_path/'corrupted.wav',**kwargs)
        assert len(posts)==1 and not (tmp_path/'corrupted.wav').exists()
    finally:client.close()
