import io
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from PIL import Image

from studio import providers
from studio.cloud import (BudgetLedger,BudgetExceeded,ProviderClient,UnknownOutcome,UnverifiedPricing,
                          _money,_queue_url,_media_url,split_text,set_budget)
from studio.local_models import validate_model_path,model_status,start_install


@pytest.fixture
def configured(monkeypatch):
    monkeypatch.setenv('FELINEMA_AUTOTUBE_FAL_KEY','secret-test-only')
    monkeypatch.setattr(providers,'_secure_keyring',lambda:None)


def client(tmp_path, handler, **kwargs):
    return ProviderClient(tmp_path,'job-1',2,approved=True,allow_unverified_pricing=True,
                          transport=httpx.MockTransport(handler),poll_interval=0,timeout_seconds=1,**kwargs)


def queue_handler(payload, calls, media=None):
    def handle(request):
        calls.append(request)
        if request.method=='POST':
            assert request.headers['authorization']=='Key secret-test-only'
            assert request.headers['x-fal-no-retry']=='1'
            return httpx.Response(200,json={'request_id':'req-1',
                'status_url':'https://queue.fal.run/fal-ai/test/requests/req-1/status',
                'response_url':'https://queue.fal.run/fal-ai/test/requests/req-1',
                'cancel_url':'https://queue.fal.run/fal-ai/test/requests/req-1/cancel'})
        if request.url.host=='fal.media':
            assert 'authorization' not in request.headers
            return httpx.Response(200,content=media)
        if request.url.path.endswith('/status'):
            return httpx.Response(200,json={'status':'COMPLETED'})
        return httpx.Response(200,json=payload)
    return handle


def test_keys_prefer_environment_and_never_return_values(configured):
    assert providers.get_key('fal')=='secret-test-only'
    result=providers.connections()
    assert next(x for x in result if x['provider']=='fal')['configured']
    assert 'secret-test-only' not in json.dumps(result)
    assert providers.delete_key('fal')['environment_still_configured']
    with pytest.raises(providers.ProviderError,match='защищённое'):
        providers.set_key('fal','new-secret')


def test_blank_save_does_not_clear_existing_environment(configured):
    assert providers.set_key('fal','')['configured']
    assert providers.get_key('fal')=='secret-test-only'


def test_redaction(configured):
    value=providers.redact({'authorization':'secret-test-only','nested':['leaked secret-test-only'],'api_key':'another'})
    assert 'secret-test-only' not in str(value)
    assert 'another' not in str(value)


def test_unverified_models_and_unapproved_requests_never_post(tmp_path,configured):
    def forbidden(_):
        pytest.fail('network called')
    c=ProviderClient(tmp_path,'a',2,approved=True,transport=httpx.MockTransport(forbidden))
    with pytest.raises(UnverifiedPricing):
        c.generate_text('text')
    c.approved=False
    with pytest.raises(providers.ProviderError,match='не разрешены'):
        c.generate_text('text')
    assert not c.ledger.get('anything')


def test_unknown_submission_survives_restart_and_blocks_second_post(tmp_path,configured):
    calls=[]
    def broken(request):
        calls.append(request)
        raise httpx.ReadTimeout('transport leaked secret-test-only',request=request)
    c=client(tmp_path,broken)
    with pytest.raises(UnknownOutcome):
        c.generate_text('same input')
    c=client(tmp_path,broken)
    with pytest.raises(UnknownOutcome):
        c.generate_text('same input')
    assert len(calls)==1
    summary=c.ledger.summary('job-1')
    assert summary['total_accounted_usd']==.069
    assert summary['unknown_operations']
    with c.ledger.connect() as db:
        assert 'secret-test-only' not in str([tuple(x) for x in db.execute('SELECT * FROM operations')])


def test_successful_text_cache_retains_estimate_and_is_cross_job(tmp_path,configured):
    calls=[]
    c=client(tmp_path,queue_handler({'output':'{"ok":true}'},calls))
    assert c.generate_text('hello')=='{"ok":true}'
    c.job_id='second-export-at-4k'
    assert c.generate_text('hello')=='{"ok":true}'
    assert sum(r.method=='POST' for r in calls)==1
    assert c.ledger.summary()['committed_estimates_usd']==.069
    assert c.ledger.summary()['confirmed_spend_usd']==0


def test_download_is_unauthenticated_and_image_validated(tmp_path,configured):
    image=io.BytesIO()
    Image.new('RGB',(64,64),'red').save(image,format='PNG')
    calls=[]
    c=client(tmp_path,queue_handler({'images':[{'url':'https://fal.media/result.png'}]},calls,image.getvalue()))
    result=c.generate_image('cat','fal-ai/flux/schnell',64,64,tmp_path/'image.png')
    assert result['width']==64
    assert result['cached'] is False
    result=c.generate_image('cat','fal-ai/flux/schnell',64,64,tmp_path/'other.png')
    assert result['cached'] is True
    assert (tmp_path/'other.png').read_bytes()==image.getvalue()
    assert sum(r.method=='POST' for r in calls)==1
    assert sum(r.url.host=='fal.media' for r in calls)==1


def test_download_failure_retries_same_result_without_inference(tmp_path,configured):
    calls=[]
    image=io.BytesIO()
    Image.new('RGB',(64,64)).save(image,format='PNG')
    base=queue_handler({'images':[{'url':'https://fal.media/result.png'}]},calls,image.getvalue())
    fail=[True]
    def handler(request):
        if request.url.host=='fal.media' and fail[0]:
            fail[0]=False
            return httpx.Response(503)
        return base(request)
    c=client(tmp_path,handler)
    with pytest.raises(providers.ProviderError,match='503'):
        c.generate_image('cat','fal-ai/flux/schnell',64,64,tmp_path/'image.png')
    c=client(tmp_path,handler)
    c.generate_image('cat','fal-ai/flux/schnell',64,64,tmp_path/'image.png')
    assert sum(r.method=='POST' for r in calls)==1


def test_queue_cannot_exfiltrate_key(tmp_path,configured):
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(200,json={'request_id':'req-1','status_url':'https://evil.example/requests/req-1/status'})
    c=client(tmp_path,handler)
    with pytest.raises(UnknownOutcome):
        c.generate_text('hello')
    assert len(calls)==1
    row=None
    with c.ledger.connect() as db:
        row=dict(db.execute('SELECT * FROM operations').fetchone())
    assert row['request_id']=='req-1'
    assert row['status']=='outcome_unknown'


@pytest.mark.parametrize('url',['http://queue.fal.run/a/requests/id','https://evil.example/a/requests/id',
                               'https://queue.fal.run/a/requests/id2','https://u:p@queue.fal.run/a/requests/id',
                               'https://queue.fal.run/a/requests/id?key=x'])
def test_invalid_queue_addresses(url):
    with pytest.raises(providers.ProviderError):
        _queue_url(url,'id')


@pytest.mark.parametrize('url',['http://fal.media/a','https://fal.media.evil.test/a','https://127.0.0.1/a','https://localhost/a','https://x:y@fal.media/a'])
def test_invalid_download_addresses(url):
    with pytest.raises(providers.ProviderError):
        _media_url(url)


def test_integer_money_and_concurrent_budget_reservations(tmp_path):
    assert _money(Decimal('0.0000001'))==1
    ledger=BudgetLedger(tmp_path)
    def reserve(index):
        try:
            ledger.reserve(request_hash=str(index),job_id='a',scene_id=None,stage='image',provider='fal',model='test',endpoint='test',amount_usd='.6',budget_usd='1')
            return True
        except BudgetExceeded:
            return False
    with ThreadPoolExecutor(max_workers=4) as pool:
        result=list(pool.map(reserve,range(4)))
    assert sum(result)==1
    assert ledger.summary('a')['total_accounted_usd']==.6


def test_monthly_budget_and_duplicate_atomic_reservation(tmp_path):
    ledger=BudgetLedger(tmp_path)
    set_budget(tmp_path,.5)
    args=dict(request_hash='x',job_id='a',scene_id=None,stage='tts',provider='fal',model='test',endpoint='test',amount_usd=.4,budget_usd=2)
    first,_=ledger.reserve(**args)
    duplicate,created=ledger.reserve(**args)
    assert first['operation_id']==duplicate['operation_id'] and not created
    with pytest.raises(BudgetExceeded,match='Месячного'):
        ledger.reserve(**{**args,'request_hash':'y','job_id':'b','amount_usd':.11})
    # A final invoice replaces, rather than doubles, the estimate.
    ledger.update(first['operation_id'],status='succeeded',confirmed_micros=300000)
    assert ledger.summary()['total_accounted_usd']==.3


def test_cancel_is_not_a_refund(tmp_path,configured):
    calls=[]
    c=client(tmp_path,queue_handler({'output':'yes'},calls))
    c.generate_text('hello')
    with c.ledger.connect() as db:
        row=dict(db.execute('SELECT * FROM operations').fetchone())
    c.cancel(row)
    assert c.ledger.summary()['total_accounted_usd']==.069


def test_split_long_text_loses_no_characters():
    text=('Первое предложение. Второе предложение!\n'*150)+'конец'
    parts=split_text(text)
    assert ''.join(parts)==text
    assert all(len(x)<=2000 for x in parts)


def test_local_model_status_does_not_download(tmp_path):
    status=model_status(tmp_path,'tiny')
    assert status['installed'] is False
    with pytest.raises(providers.ProviderError,match='отдельного'):
        start_install(tmp_path,'tiny')
    assert not (tmp_path/'models').exists()


def test_local_model_files_and_links(tmp_path):
    model=tmp_path/'model'
    model.mkdir()
    for name in ('config.json','tokenizer.json'):
        (model/name).write_text('{}',encoding='utf-8')
    (model/'model.bin').write_bytes(b'model')
    assert validate_model_path(model)==model
    (model/'bad').symlink_to(tmp_path)
    with pytest.raises(providers.ProviderError,match='ссылка'):
        validate_model_path(model)


def test_interrupted_model_not_installed(tmp_path):
    root=tmp_path/'models'/'asr'
    root.mkdir(parents=True)
    (root/'tiny.status.json').write_text('{"state":"downloading"}',encoding='utf-8')
    status=model_status(tmp_path,'tiny')
    assert status['state']=='interrupted' and not status['installed']


def test_reviewed_tariff_unlocks_only_exact_model_and_changes_reserve(tmp_path,configured):
    from datetime import datetime,timezone
    from studio.cloud import set_model_tariff,pricing_model
    today=datetime.now(timezone.utc).date().isoformat()
    result=set_model_tariff(tmp_path,'openai/gpt-4.1-mini',usd=.10,unit='reserved_call',
                           source='https://fal.ai/models/openrouter/router',checked_at=today,reviewed=True)
    assert result['pricing_verified'] and result['verification_basis']=='user_reviewed_official_source'
    assert not pricing_model(tmp_path,'elevenlabs/eleven_multilingual_v2')['pricing_verified']
    calls=[]
    c=ProviderClient(tmp_path,'job',2,approved=True,transport=httpx.MockTransport(queue_handler({'output':'ok'},calls)),poll_interval=0)
    assert c.generate_text('reviewed')=='ok'
    assert c.ledger.summary()['total_accounted_usd']==.115
    assert calls[0].url.path=='/openrouter/router'
    c.close()


def test_tariff_requires_explicit_official_review_and_correct_units(tmp_path):
    from datetime import datetime,timezone
    from studio.cloud import set_model_tariff
    args={'usd':.003,'unit':'megapixel_rounded_up','source':'https://fal.ai/models/fal-ai/flux/schnell',
          'checked_at':datetime.now(timezone.utc).date().isoformat(),'reviewed':True}
    for update in ({'reviewed':False},{'source':'https://fake.test/prices'},{'unit':'image'}, {'checked_at':'2000-01-01'}, {'usd':0}):
        with pytest.raises(providers.ProviderError):
            set_model_tariff(tmp_path,'fal-ai/flux/schnell',**{**args,**update})


def test_nano_banana_official_payload_is_distinct(tmp_path,configured):
    image=io.BytesIO();Image.new('RGB',(128,128)).save(image,format='PNG')
    calls=[]
    c=client(tmp_path,queue_handler({'images':[{'url':'https://fal.media/result.png'}]},calls,image.getvalue()))
    c.generate_image('cat','fal-ai/nano-banana-pro',3840,2160,tmp_path/'nano.png',seed=44)
    payload=json.loads(calls[0].content)
    assert calls[0].url.path=='/fal-ai/nano-banana-pro'
    assert payload['resolution']=='4K' and payload['aspect_ratio']=='16:9'
    assert payload['seed']==44 and payload['enable_web_search'] is False
    assert 'num_inference_steps' not in payload
    assert c.ledger.summary()['total_accounted_usd']==.345


def test_local_asr_offline_runtime_uses_only_model_directory(tmp_path,monkeypatch):
    from types import SimpleNamespace
    import sys
    from studio.local_models import transcribe
    for name in ('config.json','tokenizer.json'):
        (tmp_path/name).write_text('{}',encoding='utf-8')
    (tmp_path/'model.bin').write_bytes(b'model')
    calls=[]
    class FakeWhisper:
        def __init__(self,path,**kwargs):
            calls.append((path,kwargs))
        def transcribe(self,path,**kwargs):
            return iter([SimpleNamespace(start=0,end=1,text=' Привет ',words=[])]),None
    monkeypatch.setitem(sys.modules,'faster_whisper',SimpleNamespace(WhisperModel=FakeWhisper))
    result=transcribe(tmp_path/'audio.wav',tmp_path)
    assert result==[{'start':0.,'end':1.,'text':'Привет','words':[]}]
    assert calls[0][0]==str(tmp_path)
    assert calls[0][1]['local_files_only'] is True


def test_asr_artifact_checksum_rejects_corruption(tmp_path):
    import hashlib
    from types import SimpleNamespace
    from studio.local_models import _verify_download
    file=tmp_path/'model.bin';file.write_bytes(b'original')
    metadata=SimpleNamespace(lfs={'sha256':hashlib.sha256(b'original').hexdigest()})
    _verify_download(file,metadata)
    file.write_bytes(b'changed')
    with pytest.raises(providers.ProviderError,match='Контрольная сумма'):
        _verify_download(file,metadata)


def test_editor_cloud_plan_accepts_only_server_side_candidates(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from studio.cloud import cloud_editor_plan
    from studio.models import ProjectConfig,Clip
    config=ProjectConfig(clips=[Clip(asset_id='asset',start=2,end=8)])
    config.automation.planner='cloud';config.automation.provider='openai';config.automation.model='gpt-4.1-mini'
    config.automation.approved=True;config.automation.budget_usd=1;config.automation.request_estimate=.1
    ctx=SimpleNamespace(data_dir=tmp_path,job_id='editor',asset=lambda asset_id:{'id':asset_id,'metadata':{'duration':10}})
    monkeypatch.setattr(ProviderClient,'generate_compatible_text',lambda *a,**k:'{"candidate_ids":["c0"]}')
    plan=cloud_editor_plan(config,[{'asset_id':'asset','shots':[{'start':2,'end':5}]}],ctx)
    assert plan['clips'][0]['start']==2 and plan['clips'][0]['end']==5
    monkeypatch.setattr(ProviderClient,'generate_compatible_text',lambda *a,**k:'{"candidate_ids":["invented"]}')
    with pytest.raises(providers.ProviderError,match='неизвестные'):
        cloud_editor_plan(config,[{'asset_id':'asset','shots':[{'start':2,'end':5}]}],ctx)


def test_guarded_direct_never_repeats_lost_asr_response(tmp_path,configured):
    from studio.cloud import _guarded_direct
    calls=[]
    c=client(tmp_path,lambda r:httpx.Response(200))
    def submit():
        calls.append(1)
        raise httpx.ReadTimeout('lost')
    args=dict(provider='openai',model='whisper-1',stage='asr',identity={'hash':'abc','seconds':20},cost=.003,submit=submit)
    with pytest.raises(UnknownOutcome): _guarded_direct(c,**args)
    with pytest.raises(UnknownOutcome): _guarded_direct(c,**args)
    assert len(calls)==1


@pytest.mark.integration
def test_cloud_asr_uses_real_audio_extraction_and_mock_api_cached(tmp_path,monkeypatch):
    import wave,subprocess
    from datetime import datetime,timezone
    from types import SimpleNamespace
    from studio import cloud
    from studio.models import Subtitles
    from studio.cloud import set_model_tariff
    audio=tmp_path/'input.wav'
    with wave.open(str(audio),'wb') as stream:
        stream.setnchannels(1);stream.setsampwidth(2);stream.setframerate(16000);stream.writeframes(b'\0\0'*16000)
    monkeypatch.setenv('OPENAI_API_KEY','asr-test-secret')
    set_model_tariff(tmp_path,'openai/whisper-1',usd=.006,unit='minute',source='https://platform.openai.com/docs/pricing',
                     checked_at=datetime.now(timezone.utc).date().isoformat(),reviewed=True)
    calls=[]
    def handler(request):
        calls.append(request)
        assert request.url.path=='/v1/audio/transcriptions'
        assert request.headers['authorization']=='Bearer asr-test-secret'
        return httpx.Response(200,json={'segments':[{'start':0.,'end':.9,'text':'Привет мир'}],
                                         'words':[{'start':.1,'end':.4,'word':'Привет'},{'start':.5,'end':.9,'word':'мир'}]})
    original=cloud.ProviderClient
    monkeypatch.setattr(cloud,'ProviderClient',lambda *a,**kw:original(*a,**kw,transport=httpx.MockTransport(handler)))
    ctx=SimpleNamespace(data_dir=tmp_path,job_id='asr-job',asset=lambda _: {'path':str(audio),'metadata':{'has_audio':True,'duration':1}},
                        check_cancel=lambda:None,progress=lambda *a:None,run=lambda cmd:subprocess.run(cmd,check=True,capture_output=True))
    config=Subtitles(provider='openai',cloud_model='whisper-1',approved=True,budget_usd=1,source='asr')
    first=cloud.transcribe_cloud(config,ctx,'asset')
    assert first[0].words[1].text=='мир'
    second=cloud.transcribe_cloud(config,ctx,'asset')
    assert first==second and len(calls)==1


def test_known_fal_request_can_finish_after_tariff_expired_without_new_post(tmp_path,configured):
    calls=[]
    first=[True]
    handler=queue_handler({'output':'completed later'},calls)
    def flaky(request):
        if request.method=='GET' and request.url.path.endswith('/status') and first[0]:
            first[0]=False
            return httpx.Response(403)
        return handler(request)
    c=client(tmp_path,flaky)
    with pytest.raises(providers.ProviderError,match='403'):
        c.generate_text('pending')
    c.close()
    # Tariff defaults remain unverified; no permission for another paid call.
    c=ProviderClient(tmp_path,'job-1',2,approved=False,transport=httpx.MockTransport(flaky),poll_interval=0)
    assert c.generate_text('pending')=='completed later'
    assert sum(r.method=='POST' for r in calls)==1
    c.close()
