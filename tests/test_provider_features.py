import base64
import io
import json
import math
import wave
from concurrent.futures import ThreadPoolExecutor
from datetime import date,datetime,timezone
from types import SimpleNamespace

import httpx
import pytest
from PIL import Image
from pydantic import ValidationError

from studio.budget import (AccountPlan,BudgetScenario,Schedule,calculate_budget,economical_alternatives,scheduled_dates)
from studio.cloud import (BudgetLedger,BudgetExceeded,ProviderClient,UnknownOutcome,local_llm_endpoint,local_llm_status,
                          semantic_json,set_channel_limits,set_model_tariff)
from studio.languages import language_catalog,validate_voice
from studio.providers import ProviderError,service_catalog,refresh_price_sources


def ctx(tmp_path):
    return SimpleNamespace(data_dir=tmp_path,job_id='semantic-test',check_cancel=lambda:None)


def test_local_llm_json_is_real_http_contract_cached_and_never_external(tmp_path):
    calls=[]
    def response(request):
        calls.append(request)
        assert request.url.host=='127.0.0.1' and request.url.path=='/v1/chat/completions'
        assert 'authorization' not in request.headers
        assert json.loads(request.content)['response_format']=={'type':'json_object'}
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'{"selected":["scene-1"]}'}}]})
    options=dict(model='local-qwen',ctx=ctx(tmp_path),transport=httpx.MockTransport(response))
    assert semantic_json('Choose evidence scene-1.',**options)=={'selected':['scene-1']}
    assert semantic_json('Choose evidence scene-1.',**options)=={'selected':['scene-1']}
    assert len(calls)==1
    assert BudgetLedger(tmp_path).summary()['operation_count']==0
    for address in ['https://remote.test/v1','http://10.0.0.1/v1','http://localhost.evil/v1','http://user@127.0.0.1/v1','http://127.0.0.1/v1?key=x','http://127.0.0.1/private']:
        with pytest.raises(ProviderError):local_llm_endpoint(address)


@pytest.mark.parametrize('content,reason',[('[]','stop'),('{"x":NaN}','stop'),('{"x":1}','length')])
def test_local_llm_rejects_nonobject_nonfinite_truncated(tmp_path,content,reason):
    transport=httpx.MockTransport(lambda request:httpx.Response(200,json={'choices':[{'finish_reason':reason,'message':{'content':content}}]}))
    with pytest.raises(ProviderError):semantic_json('plan',model='qwen',ctx=ctx(tmp_path),transport=transport)
    assert not list((tmp_path/'cache'/'local-llm').glob('*.json'))


def test_local_health_requires_exact_loaded_model():
    transport=httpx.MockTransport(lambda r:httpx.Response(200,json={'data':[{'id':'qwen'}]}))
    assert local_llm_status(model='qwen',transport=transport)['ready']
    assert not local_llm_status(model='other',transport=transport)['ready']


def test_channel_budget_is_atomic_persistent_and_does_not_reset_on_save(tmp_path):
    ledger=BudgetLedger(tmp_path)
    set_channel_limits(tmp_path,'channel-A',daily_limit_usd=1,monthly_limit_usd=2)
    def reserve(i):
        try:
            ledger.reserve(request_hash=str(i),job_id='job-'+str(i),scene_id=None,stage='tts',provider='test',model='test',endpoint='none',
                           amount_usd=.6,budget_usd=2,channel_id='channel-A')
            return True
        except BudgetExceeded:return False
    with ThreadPoolExecutor(max_workers=4) as pool:assert sum(pool.map(reserve,range(4)))==1
    set_channel_limits(tmp_path,'channel-A',daily_limit_usd=1,monthly_limit_usd=2)
    assert not reserve(100)
    ledger.reserve(request_hash='other',job_id='job-other',scene_id=None,stage='tts',provider='test',model='test',endpoint='none',
                   amount_usd=.6,budget_usd=2,channel_id='channel-B')
    assert ledger.summary()['total_accounted_usd']==1.2


@pytest.mark.parametrize('month,days',[('2026-02',28),('2028-02',29),('2026-04',30),('2026-10',31)])
def test_calendar_actual_days_stock_and_tests(month,days):
    result=scheduled_dates(month,Schedule(videos_per_day=2,ready_stock=3,test_videos=2))
    assert result['publications']==days*2
    assert result['new_productions']==days*2-3+2
    assert result['ready_stock_used']==3


def test_schedule_respects_weekdays_and_partial_month():
    value=scheduled_dates('2026-10',Schedule(start_date=date(2026,10,5),stop_date=date(2026,10,12),weekdays=[0]))
    assert value['publications']==2
    assert [item.isoformat() for item in value['dates']]==['2026-10-05','2026-10-12']


def _known_video(config,format,*,data_dir):
    return {'stages':[{'stage':'images','model':'model-A','provider':'fal','units':10,'unit':'image','estimated_usd':1.,'price_verified':True}],
            'total':1.15,'subtotal':1.,'prices_verified':True,'target_duration_seconds':60,'image_count':10,'generated_animation_seconds':5}


def _scenario(channels=2):
    return {'month':'2026-10','channels':[{'channel_id':str(i),'billing_accounts':{'fal':'shared'},
              'formats':[{'schedule':{'start_date':'2026-10-01','stop_date':'2026-10-01'},'production_minutes_per_video':10,'power_watts':100,'electricity_usd_per_kwh':.1}]} for i in range(channels)],
            'accounts':[{'account_id':'shared','provider':'fal','monthly_fee_usd':5,'included_credit_usd':1.5,'minimum_topup_usd':5,'topup_increment_usd':5}]}


def test_shared_subscription_quota_once_and_cash_distinct_from_consumption(tmp_path,monkeypatch):
    monkeypatch.setattr('studio.budget.video_estimate',_known_video)
    result=calculate_budget(_scenario(),data_dir=tmp_path)
    account=result['accounts'][0]
    assert account['usage_equivalent_usd']==2
    assert account['included_used_usd']==1.5
    assert account['metered_consumption_usd']==.5
    assert account['cash_payment_usd']==10 # $5 monthly fee + $5 minimum recharge
    assert result['total']['api_usage_usd']==2
    assert result['total']['conservative_api_usd']==2.3
    assert sum(c['allocation']['subscription_usd'] for c in result['channels'])==5
    assert sum(c['allocation']['cash_payment_usd'] for c in result['channels'])==10
    assert result['total']['operational_usd']==pytest.approx(5.503334,abs=.000002)


def test_annual_payment_expiring_credit_and_no_api_subscription(tmp_path,monkeypatch):
    monkeypatch.setattr('studio.budget.video_estimate',_known_video)
    scenario=_scenario();plan=scenario['accounts'][0]
    plan.update(monthly_fee_usd=0,annual_upfront_usd=120,annual_payment_due=True,included_expires='2026-09-30',prepaid_balance_usd=50,prepaid_expires='2026-09-30')
    result=calculate_budget(scenario,data_dir=tmp_path)
    assert result['accounts'][0]['subscription_monthly_equivalent_usd']==10
    assert result['accounts'][0]['included_used_usd']==0
    assert result['accounts'][0]['prepaid_used_usd']==0
    assert result['accounts'][0]['cash_payment_usd']==125
    plan['api_access']=False
    result=calculate_budget(scenario,data_dir=tmp_path)
    assert result['total']['api_usage_usd'] is None and not result['prices_known']
    assert result['total']['cash_payment_usd'] is None


def test_shared_per_model_quota_and_no_double_count(tmp_path,monkeypatch):
    monkeypatch.setattr('studio.budget.video_estimate',_known_video)
    scenario=_scenario();scenario['accounts'][0].update(included_credit_usd=0,included_units={'model-A':15})
    result=calculate_budget(scenario,data_dir=tmp_path)
    assert result['accounts'][0]['included_used_usd']==1.5
    assert result['accounts'][0]['metered_consumption_usd']==.5
    with pytest.raises(ValidationError):AccountPlan(account_id='x',provider='fal',included_credit_usd=10,included_units={'a':100})


def test_100_channels_forecast_and_unknown_local_capacity(tmp_path,monkeypatch):
    monkeypatch.setattr('studio.budget.video_estimate',_known_video)
    result=calculate_budget(_scenario(100),data_dir=tmp_path)
    assert result['total']['new_productions']==100
    assert result['total']['new_images']==1000
    assert not result['workspace_within_limit']
    assert result['resources']['production_hours']==pytest.approx(100/6)
    data=_scenario(1);data['channels'][0]['formats'][0].update(config={'animation_provider':'local'},production_minutes_per_video=None)
    result=calculate_budget(data,data_dir=tmp_path)
    assert result['resources']['production_hours'] is None and result['resources']['gpu_hours'] is None


def test_alternatives_preserve_scene_duration_output_and_language(tmp_path):
    config={'input_mode':'script','script_text':'One two three four.','generation_count':4,'target_duration_seconds':60,'language':'en','quality':'2160p'}
    # Use actual schema-supported output field from StoryConfig.
    from autotube.models import StoryConfig
    config.pop('quality');config['export_resolution']='2160p' if 'export_resolution' in StoryConfig.model_fields else '1080p'
    if 'export_resolution' not in StoryConfig.model_fields:config.pop('export_resolution')
    data={'month':'2026-10','channels':[{'channel_id':'a','formats':[{'config':config}]}]}
    result=economical_alternatives(data,data_dir=tmp_path)
    for variant in result['variants']:
        value=variant['scenario']['channels'][0]['formats'][0]['config']
        assert all(value[key]==config[key] for key in config)
    assert not result['automatic_apply']


def test_language_matrix_prevents_silent_cross_language(monkeypatch):
    monkeypatch.setattr('studio.languages.local_voices',lambda:[{'id':'en-us','locale':'en-US'},{'id':'ru','locale':'ru'}])
    with pytest.raises(ProviderError):validate_voice('local','system','ar','ru')
    assert validate_voice('local','system','en','en')['voice']=='en-us'
    assert validate_voice('fal','fal-ai/inworld-tts','ar','Nour (ar)')['compatible']
    with pytest.raises(ProviderError):validate_voice('fal','fal-ai/inworld-tts','be','Dmitry (ru)')
    with pytest.raises(ProviderError):validate_voice('elevenlabs','eleven_multilingual_v2','be','valid_voice')


def test_provider_catalog_distinguishes_unknown_price_and_refresh_evidence(tmp_path):
    cards=service_catalog(tmp_path)
    assert cards and 'api' in json.dumps(cards).lower()
    result=refresh_price_sources(tmp_path,provider='fal',transport=httpx.MockTransport(lambda request:httpx.Response(403)))
    assert '403' in json.dumps(result)
    from studio.cloud import pricing_model
    assert not pricing_model(tmp_path,'elevenlabs/eleven_multilingual_v2')['pricing_verified']
    assert pricing_model(tmp_path,'fal-ai/flux/schnell')['pricing_status']=='verified_public_quote'


def test_vision_uses_all_frames_one_guarded_request_and_cached_response(tmp_path,monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','test-secret')
    monkeypatch.setattr('studio.cloud.validate_public_api_url',lambda url:url)
    images=[]
    for i in range(3):
        path=tmp_path/f'frame-{i}.png';Image.new('RGB',(16,16),(i*80,0,0)).save(path);images.append(path)
    calls=[]
    def handler(request):
        calls.append(request)
        payload=json.loads(request.content)
        assert len(payload['messages'][0]['content'])==4
        assert all(item['image_url']['url'].startswith('data:image/png;base64,') for item in payload['messages'][0]['content'][1:])
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'{"count":3}'}}]})
    client=ProviderClient(tmp_path,'vision',2,approved=True,transport=httpx.MockTransport(handler))
    kwargs=dict(base_url='https://api.openai.com/v1',api_key_env='OPENAI_API_KEY',reservation_usd_per_call=.1)
    for _ in range(2):assert client.generate_compatible_vision('compare',images,'vision-model',**kwargs)=='{"count":3}'
    assert len(calls)==1
    assert client.ledger.summary()['total_accounted_usd']==.1


def test_elevenlabs_timestamps_real_audio_decode_and_cache(tmp_path,monkeypatch):
    monkeypatch.setenv('ELEVENLABS_API_KEY','test-secret')
    set_model_tariff(tmp_path,'elevenlabs/eleven_multilingual_v2',usd=.2,unit='1000_characters',source='https://elevenlabs.io/pricing/api',checked_at=datetime.now(timezone.utc).date().isoformat(),reviewed=True)
    buffer=io.BytesIO()
    with wave.open(buffer,'wb') as audio:
        audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(48000);audio.writeframes(b'\0\0'*48000)
    calls=[]
    def handler(request):
        calls.append(request)
        assert request.url.path=='/v1/text-to-speech/voice123/with-timestamps'
        payload=json.loads(request.content);assert payload['language_code']=='ru'
        return httpx.Response(200,json={'audio_base64':base64.b64encode(buffer.getvalue()).decode(),
               'alignment':{'characters':['Д','а'],'character_start_times_seconds':[0,.3],'character_end_times_seconds':[.3,.6]}})
    client=ProviderClient(tmp_path,'voice',2,approved=True,transport=httpx.MockTransport(handler))
    for i in range(2):
        result=client.synthesize_voice('Да','voice123',tmp_path/f'voice{i}.wav',provider='elevenlabs',model='eleven_multilingual_v2',language='ru')
        assert ''.join(item['character'] for item in result['character_alignment'])=='Да'
        assert result['timing_source']=='provider_characters' and result['duration']>0
    assert len(calls)==1
    assert client.ledger.summary()['total_accounted_usd']==.00046


def test_provider_post_concurrency_obeys_workspace_setting(tmp_path,monkeypatch):
    import threading,time
    from studio.store import Store
    monkeypatch.setenv('OPENAI_API_KEY','test-secret')
    monkeypatch.setattr('studio.cloud.validate_public_api_url',lambda url:url)
    Store(tmp_path).set_setting('provider_concurrency',1)
    guard=threading.Lock();active=0;peak=0
    def handler(request):
        nonlocal active,peak
        with guard:active+=1;peak=max(peak,active)
        time.sleep(.04)
        with guard:active-=1
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':'{"ok":true}'}}]})
    def call(index):
        client=ProviderClient(tmp_path,'job-'+str(index),2,approved=True,transport=httpx.MockTransport(handler))
        try:
            return client.generate_compatible_text('prompt-'+str(index),'model',base_url='https://api.openai.com/v1',api_key_env='OPENAI_API_KEY',reservation_usd_per_call=.1)
        finally:client.close()
    with ThreadPoolExecutor(max_workers=4) as pool:assert len(list(pool.map(call,range(4))))==4
    assert peak==1
    assert BudgetLedger(tmp_path).summary()['total_accounted_usd']==.4


def test_local_vision_sends_actual_pixels_and_cache_depends_on_content(tmp_path):
    path=tmp_path/'frame.png';Image.new('RGB',(32,32),'red').save(path)
    calls=[]
    def handler(request):
        calls.append(request)
        payload=json.loads(request.content)
        content=payload['messages'][1]['content']
        assert content[0]['text']=='Describe frame f1.'
        encoded=content[1]['image_url']['url'].split(',',1)[1]
        with Image.open(io.BytesIO(base64.b64decode(encoded))) as pixels:
            color=pixels.getpixel((0,0))
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps({'rgb':list(color)})}}]})
    options=dict(model='local-vlm',local_endpoint='http://127.0.0.1:11435/v1',ctx=ctx(tmp_path),image_paths=[path],transport=httpx.MockTransport(handler))
    assert semantic_json('Describe frame f1.',**options)['rgb']==[255,0,0]
    assert semantic_json('Describe frame f1.',**options)['rgb']==[255,0,0]
    Image.new('RGB',(32,32),'blue').save(path)
    assert semantic_json('Describe frame f1.',**options)['rgb']==[0,0,255]
    assert len(calls)==2
    assert BudgetLedger(tmp_path).summary()['operation_count']==0


def test_local_streamed_json_collects_only_complete_sse_and_bounds_tokens(tmp_path):
    def handler(request):
        payload=json.loads(request.content)
        assert payload['stream'] is True and payload['max_tokens']==512
        data='data: '+json.dumps({'choices':[{'delta':{'content':'{"selected":'},'finish_reason':None}]})+'\n\n'
        data+='data: '+json.dumps({'choices':[{'delta':{'content':'["s1"]}'},'finish_reason':'stop'}]})+'\n\n'
        data+='data: [DONE]\n\n'
        return httpx.Response(200,content=data,headers={'Content-Type':'text/event-stream'})
    value=semantic_json('select',model='local',ctx=ctx(tmp_path),max_output_tokens=512,transport=httpx.MockTransport(handler))
    assert value=={'selected':['s1']}


def test_local_stream_cancels_during_prefill_without_waiting_for_token(tmp_path):
    import threading,time
    from studio.runtime import Cancelled
    closed=threading.Event();prefill_started=threading.Event();started=[]
    class SlowStream(httpx.SyncByteStream):
        def __iter__(self):
            # Start cancellation only once the provider is actually waiting for
            # its first token. Slow preflight is a different cancellation path.
            started.append(time.monotonic());prefill_started.set()
            closed.wait(10)
            if False:yield b''
        def close(self):closed.set()
    def cancel():
        if prefill_started.is_set() and time.monotonic()-started[0]>.05:
            raise Cancelled('Cancelled local model')
    context=ctx(tmp_path);context.check_cancel=cancel
    transport=httpx.MockTransport(lambda request:httpx.Response(200,stream=SlowStream(),headers={'Content-Type':'text/event-stream'}))
    with pytest.raises(Cancelled):semantic_json('wait',model='local',ctx=context,transport=transport,timeout_seconds=30)
    assert prefill_started.is_set() and time.monotonic()-started[0]<2
    assert closed.is_set() and not list((tmp_path/'cache'/'local-llm').glob('*.json'))


def test_local_stream_has_absolute_deadline_even_with_heartbeats(tmp_path):
    import threading,time
    closed=threading.Event();started=time.monotonic()
    class Heartbeats(httpx.SyncByteStream):
        def __iter__(self):
            while not closed.wait(.03):yield b': keepalive\n\n'
        def close(self):closed.set()
    transport=httpx.MockTransport(lambda request:httpx.Response(200,stream=Heartbeats(),headers={'Content-Type':'text/event-stream'}))
    with pytest.raises(ProviderError,match='общий таймаут'):
        semantic_json('wait',model='local',ctx=ctx(tmp_path),transport=transport,timeout_seconds=1)
    assert 1<=time.monotonic()-started<2
    assert closed.is_set()


def test_auto_workspace_context_can_only_tighten_provider_limit(tmp_path):
    context=ctx(tmp_path);context.execution_context={'workspace_monthly_limit_usd':.2}
    client=ProviderClient(tmp_path,'job',2,monthly_limit_usd=100,ctx=context)
    assert client.monthly_limit_usd==.2
    client.close()
    client=ProviderClient(tmp_path,'job',2,monthly_limit_usd=.1,ctx=context)
    assert client.monthly_limit_usd==.1
    client.close()


@pytest.mark.parametrize('stdout,expected',[(None,[]),('Pty Language Age/Gender VoiceName File Other Languages\n 5 zh M 中文 zlw/cmn\n',['中文'])])
def test_voice_catalog_uses_utf8_on_windows_and_handles_missing_stdout(monkeypatch,stdout,expected):
    from studio.languages import local_voices
    monkeypatch.setattr('studio.languages.espeak_executable',lambda:'espeak-ng.exe')
    def run(command,**options):
        assert options['encoding']=='utf-8' and options['errors']=='replace'
        return SimpleNamespace(stdout=stdout)
    monkeypatch.setattr('studio.languages.subprocess.run',run)
    assert [voice['name'] for voice in local_voices()]==expected
