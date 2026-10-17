"""Actual SQLite/process/loopback HTTP admission; synthetic user-entered plans."""
from datetime import datetime,timezone
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from autotube.service import AutoTubeService
from autotube.story import demo_config
from studio import account_admission
from studio.budget import BudgetScenario,calculate_budget
from studio.cloud import BudgetExceeded,BudgetLedger,ProviderClient,UnknownOutcome,_guarded_direct
from studio.providers import ProviderDeferred,ProviderError
from studio.store import Store


def configured(path, *, limits=None, api_access=True, account='shared', channels=('main','second')):
    service=AutoTubeService(path,lambda _:pytest.fail('No render'),lambda:[],lambda _:None)
    cfg=service.config();cfg.budget.paid_operations_approved=True
    service.save_config(cfg.model_dump())
    for ident in channels:
        if ident!='main':service.save_channel({'id':ident,'name':ident})
    scenario=BudgetScenario.model_validate({'month':datetime.now(timezone.utc).strftime('%Y-%m'),
        'channels':[{'channel_id':ident,'billing_accounts':{'openai':account},'formats':[{
            'format':'story','config':demo_config().model_dump(),'schedule':{'weekdays':[0]},
            'production_minutes_per_video':0,'power_watts':0,'electricity_usd_per_kwh':0}]} for ident in channels],
        'accounts':[{'account_id':account,'provider':'openai','api_access':api_access,'request_limits':limits or {},
                     'source':'synthetic admission fixture; no official tariff claim','user_estimate':True}]}).model_dump(mode='json')
    Store(path).set_setting('budget_scenarios',[{'id':'fixture','scenario':scenario}])
    for ident in channels:service.apply_budget_scenario(ident,'fixture')
    return service,scenario


def reserve(path,ident,channel='main',amount=.1,basis=None):
    ledger=BudgetLedger(path)
    row,_=ledger.reserve(request_hash=ident,job_id='job-'+ident,scene_id=None,stage='image',provider='openai',
        model='synthetic',endpoint='local',amount_usd=amount,budget_usd=2,channel_id=channel,pricing_basis=basis)
    return ledger,row


def revise_scenario(path,service,scenario, *, channel='main', ident='revised'):
    records=Store(path).setting('budget_scenarios',[])
    Store(path).set_setting('budget_scenarios',records+[{'id':ident,'scenario':scenario}])
    service.apply_budget_scenario(channel,ident)


def graduated_policy(scenario,price='.1',unit='image',last=None):
    value=json.loads(json.dumps(scenario))
    value['accounts'][0]['graduated_rates']=[{'model_id':'synthetic','unit':unit,'quantity':'1',
        'bands':[{'up_to':last,'price_usd':price}]}]
    return value


def test_premium_runtime_guard_keeps_frozen_basis_and_prevents_actual_http(tmp_path,monkeypatch):
    from studio import cloud
    service,scenario=configured(tmp_path,channels=('main',))
    quoted=[.1]
    monkeypatch.setattr(cloud,'pricing_model',lambda *a:{'id':'synthetic','pricing_verified':True,'price':{'usd':quoted[0],'unit':'image'},'source':'synthetic test only'})
    revise_scenario(tmp_path,service,graduated_policy(scenario),ident='initial-rate')
    ledger,old=reserve(tmp_path,'old',basis=cloud.pricing_model())
    with ledger.connect() as db:
        frozen=db.execute('SELECT document FROM billing_reservation_tariffs WHERE operation_id=?',(old['operation_id'],)).fetchone()[0]
    revise_scenario(tmp_path,service,graduated_policy(scenario,'1'),ident='premium')
    with pytest.raises(ProviderError,match='дороже'):reserve(tmp_path,'too-cheap',basis=cloud.pricing_model())
    assert ledger.get('too-cheap') is None
    quoted[0]=1
    # Updating the model quote cannot retroactively inflate an old reservation.
    with pytest.raises(ProviderError,match='дороже'):ledger.claim_submission(old['operation_id'])
    assert ledger.get('old')['status']=='reserved' and ledger.get('old')['reservation_micros']==100000
    with ledger.connect() as db:
        assert db.execute('SELECT document FROM billing_reservation_tariffs WHERE operation_id=?',(old['operation_id'],)).fetchone()[0]==frozen
        assert db.execute('SELECT COUNT(*) FROM billing_submission_attempts').fetchone()[0]==0
    calls=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            calls.append(self.rfile.read(int(self.headers['Content-Length'])))
            body=b'{"receipt":"local tariff guard proof"}'
            self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
    client=ProviderClient(tmp_path,'new-job',2,approved=True,channel_id='main')
    try:
        result=_guarded_direct(client,provider='openai',model='synthetic',stage='image',identity={'new':True},cost=1,pricing_basis=cloud.pricing_model(),
            submit=lambda:client._post(f'http://127.0.0.1:{server.server_port}',json={'only':'new sufficiently priced operation'}))
        assert result['receipt']=='local tariff guard proof' and len(calls)==1
    finally:client.close();server.shutdown();server.server_close()
    with ledger.connect() as db:assert db.execute('SELECT COUNT(*) FROM billing_submission_attempts').fetchone()[0]==1


@pytest.mark.parametrize('unit,last,verified',[('second',None,True),('image',10,True),('image',None,False)])
def test_uncomparable_or_unverified_plan_cannot_authorize_reserve(tmp_path,monkeypatch,unit,last,verified):
    service,scenario=configured(tmp_path,channels=('main',))
    basis={'id':'synthetic','pricing_verified':verified,'price':{'usd':.1,'unit':'image'}}
    monkeypatch.setattr('studio.cloud.pricing_model',lambda *a:basis)
    revise_scenario(tmp_path,service,graduated_policy(scenario,unit=unit,last=last))
    with pytest.raises(ProviderError):reserve(tmp_path,'blocked',basis=basis)
    assert BudgetLedger(tmp_path).get('blocked') is None


def test_preexisting_reserve_without_price_basis_cannot_bypass_new_plan(tmp_path,monkeypatch):
    service,scenario=configured(tmp_path,channels=('main',))
    ledger,old=reserve(tmp_path,'old-no-basis')
    monkeypatch.setattr('studio.cloud.pricing_model',lambda *a:{'pricing_verified':True,'price':{'usd':.1,'unit':'image'}})
    revise_scenario(tmp_path,service,graduated_policy(scenario))
    with pytest.raises(ProviderError,match='основы резерва'):ledger.claim_submission(old['operation_id'])
    assert ledger.get('old-no-basis')['status']=='reserved'


def test_whole_call_basis_cannot_exceed_actual_reserved_money(tmp_path):
    service,scenario=configured(tmp_path,channels=('main',))
    revise_scenario(tmp_path,service,graduated_policy(scenario,unit='reserved_call'))
    basis=account_admission.explicit_reservation_basis('synthetic',1,'Synthetic allowance')
    with pytest.raises(ProviderError,match='превышает фактический'):reserve(tmp_path,'no-inflation',amount=.1,basis=basis)
    assert BudgetLedger(tmp_path).get('no-inflation') is None


@pytest.mark.parametrize('model,unit,size', [('fal-ai/flux/schnell','megapixel_rounded_up',512),('fal-ai/nano-banana-pro','image_4k',4096)])
def test_adapter_uses_original_cost_basis_when_quote_changes_before_reserve(tmp_path,monkeypatch,model,unit,size):
    from studio import cloud
    from studio.providers import get_model
    service,scenario=configured(tmp_path,channels=('main',))
    scenario['channels'][0]['billing_accounts']={'fal':'shared'};scenario['accounts'][0]['provider']='fal'
    scenario['accounts'][0]['graduated_rates']=[{'model_id':model,'unit':unit,'bands':[{'price_usd':'1'}]}]
    revise_scenario(tmp_path,service,scenario)
    amount=[.1]
    def quote(*args):
        info=get_model(model);info['pricing_verified']=True;info['price']['usd']=amount[0]
        if unit=='image_4k':info['price_4k_usd']=amount[0]
        return info
    monkeypatch.setattr(cloud,'pricing_model',quote)
    client=ProviderClient(tmp_path,'race',2,approved=True,channel_id='main')
    original=client.ledger.reserve
    def racing_reserve(**kwargs):
        amount[0]=1
        return original(**kwargs)
    monkeypatch.setattr(client.ledger,'reserve',racing_reserve)
    monkeypatch.setattr(client,'_preflight',lambda *a:quote())
    monkeypatch.setattr(client,'_post',lambda *a,**k:pytest.fail('Underpriced request must never reach HTTP'))
    try:
        with pytest.raises(ProviderError,match='дороже'):
            client.generate_image('synthetic TOCTOU proof',model,size,size,tmp_path/'never.png')
        with client.ledger.connect() as db:
            assert db.execute('SELECT COUNT(*) FROM operations').fetchone()[0]==0
            assert db.execute('SELECT COUNT(*) FROM billing_submission_attempts').fetchone()[0]==0
    finally:client.close()


def test_rpm_is_shared_durable_and_counts_submission_not_reservation_or_cached_replay(tmp_path,monkeypatch):
    configured(tmp_path,limits={'requests_per_minute':1})
    clock=[1000.]
    monkeypatch.setattr(account_admission.time,'time',lambda:clock[0])
    ledger,first=reserve(tmp_path,'first');_,second=reserve(tmp_path,'second','second')
    assert first['billing_account_id']==second['billing_account_id']=='shared'
    assert ledger.claim_submission(first['operation_id'])
    ledger.update(first['operation_id'],status='succeeded',response_json='{"text":"cached"}')
    before=ledger.summary()['total_accounted_usd']
    with pytest.raises(ProviderDeferred) as waiting:BudgetLedger(tmp_path).claim_submission(second['operation_id'])
    assert waiting.value.retry_at==1060
    assert ledger.get('second')['status']=='reserved'
    assert ledger.summary()['total_accounted_usd']==before
    assert not ledger.claim_submission(first['operation_id'])
    clock[0]=1060.1
    assert BudgetLedger(tmp_path).claim_submission(second['operation_id'])
    with ledger.connect() as db:assert db.execute('SELECT COUNT(*) FROM billing_submission_attempts').fetchone()[0]==2


def test_real_processes_share_account_limit_before_actual_loopback_posts(tmp_path):
    service,scenario=configured(tmp_path,limits={'max_parallel':1})
    revise_scenario(tmp_path,service,graduated_policy(scenario,unit='reserved_call'),ident='process-tariff')
    service.apply_budget_scenario('second','process-tariff')
    entered=threading.Event();release=threading.Event();requests=[]
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            requests.append(json.loads(self.rfile.read(int(self.headers['Content-Length']))))
            entered.set()
            assert release.wait(15)
            body=b'{"result":"actual local HTTP receipt"}'
            self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    script=tmp_path/'submit.py';gate=tmp_path/'go'
    script.write_text('''
import json,sys,time
from pathlib import Path
from studio.cloud import ProviderClient,_guarded_direct
from studio.providers import ProviderDeferred,ProviderError
from studio.account_admission import explicit_reservation_basis
data,gate,url,ident,channel=sys.argv[1:]
end=time.monotonic()+15
while not Path(gate).exists():
    if time.monotonic()>end:raise RuntimeError('Test gate timed out')
    time.sleep(.01)
client=ProviderClient(Path(data),'job-'+ident,2,approved=True,channel_id=channel)
try:
    result=_guarded_direct(client,provider='openai',model='synthetic',stage='image',identity={'id':ident},cost=.1,
        submit=lambda:client._post(url,json={'id':ident}),pricing_basis=explicit_reservation_basis('synthetic',.1,'Synthetic loopback allowance'))
    print(json.dumps({'status':'complete','result':result}))
except ProviderDeferred as exc:print(json.dumps({'status':'waiting','retry_at':exc.retry_at}))
except ProviderError as exc:print(json.dumps({'status':'blocked','reason':str(exc)}))
finally:client.close()
''')
    env=os.environ.copy();env['PYTHONPATH']=str(Path(__file__).resolve().parents[1])
    url=f'http://127.0.0.1:{server.server_port}/fixture'
    commands=[[sys.executable,str(script),str(tmp_path),str(gate),url,str(i),'main' if i%2==0 else 'second'] for i in range(4)]
    processes=[subprocess.Popen(command,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True) for command in commands]
    try:
        gate.touch();assert entered.wait(10)
        end=time.monotonic()+10
        while sum(process.poll() is not None for process in processes)<3:
            assert time.monotonic()<end
            time.sleep(.02)
        assert len(requests)==1
        release.set()
        results=[]
        for process in processes:
            out,error=process.communicate(timeout=10)
            assert process.returncode==0,error
            results.append(json.loads(out))
        assert [r['status'] for r in results].count('complete')==1
        assert [r['status'] for r in results].count('waiting')==3
        index=next(i for i,r in enumerate(results) if r['status']=='waiting')
        resumed=subprocess.run(commands[index],env=env,capture_output=True,text=True,check=True,timeout=10)
        assert json.loads(resumed.stdout)['status']=='complete' and len(requests)==2
        revise_scenario(tmp_path,service,graduated_policy(scenario,'.2',unit='reserved_call'),ident='process-premium')
        service.apply_budget_scenario('second','process-premium')
        blocked_index=next(i for i,r in enumerate(results) if r['status']=='waiting' and i!=index)
        blocked=subprocess.run(commands[blocked_index],env=env,capture_output=True,text=True,check=True,timeout=10)
        assert json.loads(blocked.stdout)['status']=='blocked' and len(requests)==2
        # A completed response is usable after the HTTP fixture is unavailable.
        server.shutdown();server.server_close()
        cached=subprocess.run(commands[index],env=env,capture_output=True,text=True,check=True,timeout=10)
        assert json.loads(cached.stdout)['status']=='complete' and len(requests)==2
        ledger=BudgetLedger(tmp_path)
        with ledger.connect() as db:
            assert db.execute('SELECT COUNT(*) FROM billing_submission_attempts').fetchone()[0]==2
            assert db.execute("SELECT COUNT(*) FROM operations WHERE status='reserved'").fetchone()[0]==2
    finally:
        release.set()
        for process in processes:
            if process.poll() is None:process.kill()
            process.wait(timeout=5)
        server.shutdown();server.server_close()


def test_unknown_http_outcome_keeps_slot_until_explicit_terminal_reconciliation(tmp_path):
    configured(tmp_path,limits={'max_parallel':1})
    calls=[]
    def unknown(request):calls.append(request);raise httpx.ReadTimeout('Unknown synthetic acceptance',request=request)
    first=ProviderClient(tmp_path,'unknown-job',2,approved=True,channel_id='main',transport=httpx.MockTransport(unknown))
    try:
        with pytest.raises(UnknownOutcome):
            _guarded_direct(first,provider='openai',model='synthetic',stage='image',identity={'id':'unknown'},cost=.1,
                submit=lambda:first._post('https://example.invalid/fixture',json={}))
    finally:first.close()
    ledger,second=reserve(tmp_path,'next','second')
    with ledger.connect() as db:prior=dict(db.execute("SELECT * FROM operations WHERE status='outcome_unknown'").fetchone())
    with pytest.raises(ProviderDeferred):ledger.claim_submission(second['operation_id'])
    assert len(calls)==1 and ledger.get('next')['status']=='reserved'
    ledger.update(prior['operation_id'],status='failed_confirmed',diagnostic='Explicit synthetic provider terminal receipt')
    ledger.update(prior['operation_id'],status='failed_confirmed',diagnostic='Same terminal receipt replay')
    assert ledger.claim_submission(second['operation_id'])
    _,third=reserve(tmp_path,'third')
    with pytest.raises(ProviderDeferred):ledger.claim_submission(third['operation_id'])
    assert ledger.summary()['total_accounted_usd']==.3  # No refund inferred from terminal state.


def test_reserved_identity_keeps_old_account_and_revision_after_channel_rebinding(tmp_path):
    service,scenario=configured(tmp_path,limits={'max_parallel':1},channels=('main',))
    ledger,original=reserve(tmp_path,'old-reservation')
    changed=json.loads(json.dumps(scenario));changed['accounts'][0]['account_id']='new-account'
    changed['channels'][0]['billing_accounts']['openai']='new-account'
    revise_scenario(tmp_path,service,changed)
    _,new=reserve(tmp_path,'new-reservation')
    assert new['billing_account_id']=='new-account'
    assert ledger.get('old-reservation')['billing_account_id']=='shared'
    assert ledger.claim_submission(original['operation_id'])
    assert ledger.claim_submission(new['operation_id'])
    assert ledger.get('old-reservation')['billing_policy_revision']==original['billing_policy_revision']


def test_stricter_current_revision_applies_without_rewriting_reserved_identity(tmp_path):
    service,scenario=configured(tmp_path,limits={'max_parallel':2},channels=('main',))
    ledger,first=reserve(tmp_path,'first');_,second=reserve(tmp_path,'second')
    original=second['billing_policy_revision']
    assert ledger.claim_submission(first['operation_id'])
    changed=json.loads(json.dumps(scenario));changed['accounts'][0]['request_limits']['max_parallel']=1
    revise_scenario(tmp_path,service,changed)
    with pytest.raises(ProviderDeferred):ledger.claim_submission(second['operation_id'])
    assert ledger.get('second')['billing_policy_revision']==original
    ledger.update(first['operation_id'],status='succeeded',response_json='{}')
    assert ledger.claim_submission(second['operation_id'])
    with ledger.connect() as db:
        documents=[json.loads(row[0]) for row in db.execute('SELECT document FROM billing_account_revisions ORDER BY revision')]
    assert [row['request_limits']['max_parallel'] for row in documents]==[2,1]


@pytest.mark.parametrize('change', ['permission','workspace','channel','video'])
def test_current_permission_and_monetary_caps_can_block_previously_reserved_submission(tmp_path,change):
    service,_=configured(tmp_path,channels=('main',))
    ledger,row=reserve(tmp_path,'reserved',amount=.2)
    config=service.config()
    if change=='permission':config.budget.paid_operations_approved=False
    if change=='workspace':config.budget.monthly_limit_usd=.1
    if change=='channel':config.channels[0].budget.daily_limit_usd=.1
    if change=='video':
        config.channels[0].budget.target_per_video_usd=.1
        config.channels[0].budget.hard_per_video_usd=.1
    service.save_config(config.model_dump())
    with pytest.raises(ProviderError):ledger.claim_submission(row['operation_id'])
    assert ledger.get('reserved')['status']=='reserved'
    with ledger.connect() as db:assert db.execute('SELECT COUNT(*) FROM billing_submission_attempts').fetchone()[0]==0


@pytest.mark.parametrize('job_id,is_setup',[
    ('autotube:course-'+'a'*64,True),('reference-vision:'+'a'*64,True),('autotube:course-not-a-sha',False)])
def test_course_setup_retains_its_own_job_cap_instead_of_video_cap(tmp_path,job_id,is_setup):
    service,_=configured(tmp_path,channels=('main',))
    config=service.config();config.channels[0].budget.target_per_video_usd=.1;config.channels[0].budget.hard_per_video_usd=.1
    service.save_config(config.model_dump())
    ledger=BudgetLedger(tmp_path)
    operation,_=ledger.reserve(request_hash='setup',job_id=job_id,scene_id=None,stage='autotube_editor',provider='openai',
        model='synthetic',endpoint='local',amount_usd=.2,budget_usd=2,channel_id='main')
    if is_setup:assert ledger.claim_submission(operation['operation_id'])
    else:
        with pytest.raises(BudgetExceeded,match='Лимит выпуска'):ledger.claim_submission(operation['operation_id'])


@pytest.mark.parametrize('api_access', [False,None])
def test_explicit_no_api_blocks_while_unknown_remains_distinct_and_does_not_claim_free_tariff(tmp_path,api_access):
    configured(tmp_path,api_access=api_access,channels=('main',))
    if api_access is False:
        with pytest.raises(ProviderError,match='не включает API'):reserve(tmp_path,'request')
        assert BudgetLedger(tmp_path).summary()['operation_count']==0
    else:
        ledger,row=reserve(tmp_path,'request')
        assert ledger.claim_submission(row['operation_id'])
        assert ledger.summary()['total_accounted_usd']==.1


def test_no_applied_account_preserves_legacy_reservation_and_claim(tmp_path):
    ledger,row=reserve(tmp_path,'legacy')
    assert row['billing_account_id'] is None and ledger.claim_submission(row['operation_id'])
    with ledger.connect() as db:assert db.execute('SELECT COUNT(*) FROM billing_submission_attempts').fetchone()[0]==0


def test_paid_reservation_cannot_silently_cross_money_period_but_free_wait_can(tmp_path):
    configured(tmp_path,limits={'max_parallel':1},channels=('main',))
    ledger,paid=reserve(tmp_path,'old-paid');_,free=reserve(tmp_path,'old-free',amount=0)
    with ledger.connect() as db:
        db.execute("UPDATE operations SET month='2000-01',created='2000-01-01T00:00:00+00:00'")
    with pytest.raises(BudgetExceeded,match='предыдущему'):ledger.claim_submission(paid['operation_id'])
    assert ledger.get('old-paid')['status']=='reserved' and ledger.get('old-paid')['month']=='2000-01'
    assert ledger.claim_submission(free['operation_id'])


def test_old_batch_cannot_create_fresh_child_to_bypass_applied_account_money_period(tmp_path):
    configured(tmp_path,channels=('main',))
    ledger=BudgetLedger(tmp_path)
    ledger.reserve_batch(request_hash='batch',job_id='batch-job',amount_usd=.3,budget_usd=2,channel_id='main')
    with ledger.connect() as db:db.execute("UPDATE operations SET month='2000-01',created='2000-01-01T00:00:00+00:00'")
    with pytest.raises(BudgetExceeded,match='предыдущему'):
        ledger.reserve(request_hash='child',job_id='batch-job',scene_id=None,stage='image',provider='openai',model='synthetic',
            endpoint='local',amount_usd=.1,budget_usd=2,channel_id='main',batch_credit_hash='batch')
    assert ledger.get('child') is None and ledger.get('batch')['reservation_micros']==300000


def test_applying_explicit_no_api_blocks_preexisting_unbound_unsent_operation(tmp_path):
    ledger,old=reserve(tmp_path,'before-plan')
    assert old['billing_account_id'] is None
    configured(tmp_path,api_access=False,channels=('main',))
    with pytest.raises(ProviderError,match='не включает API'):ledger.claim_submission(old['operation_id'])
    assert ledger.get('before-plan')['status']=='reserved'


def test_legacy_active_association_and_first_unsent_binding_survive_channel_rebind(tmp_path):
    ledger,active=reserve(tmp_path,'legacy-active');_,pending=reserve(tmp_path,'legacy-unsent')
    assert ledger.claim_submission(active['operation_id'])
    service,scenario=configured(tmp_path,limits={'max_parallel':1},channels=('main',))
    with pytest.raises(ProviderDeferred):ledger.claim_submission(pending['operation_id'])
    frozen=ledger.get('legacy-unsent')
    assert frozen['billing_account_id']=='shared' and frozen['status']=='reserved'
    assert ledger.get('legacy-active')['billing_account_id'] is None
    changed=json.loads(json.dumps(scenario));changed['accounts'][0]['account_id']='new-account'
    changed['channels'][0]['billing_accounts']['openai']='new-account'
    revise_scenario(tmp_path,service,changed)
    with pytest.raises(ProviderDeferred):BudgetLedger(tmp_path).claim_submission(pending['operation_id'])
    assert ledger.get('legacy-unsent')['billing_account_id']=='shared'
    ledger.update(active['operation_id'],status='failed_confirmed')
    assert ledger.claim_submission(pending['operation_id'])
    with ledger.connect() as db:assert db.execute('SELECT COUNT(*) FROM billing_submission_attempts').fetchone()[0]==1


def test_late_gemini_pre_submit_cleanup_cannot_release_another_claim(tmp_path,monkeypatch):
    from autotube.gemini import GeminiTextClient,GeminiTextConfig
    config=GeminiTextConfig(project_id='same-project',model='gemini-synthetic',billing_tier='free',timeout_seconds=5,max_parallel=2)
    context=SimpleNamespace(data_dir=tmp_path,job_id='fixture',check_cancel=lambda:None)
    first=GeminiTextClient(config,context);second=GeminiTextClient(config,context)
    clock=[1000.];monkeypatch.setattr('autotube.gemini.time.time',lambda:clock[0])
    try:
        _,lease_a=first._claim('same-digest','writer',with_lease=True)
        clock[0]=1100.
        _,lease_b=second._claim('same-digest','writer',with_lease=True)
        first._unsubmitted('same-digest','waiting',lease_a,retry_at=1200)
        with second.db() as db:
            row=db.execute('SELECT * FROM requests').fetchone()
            assert row['state']=='running' and (row['attempt_id'],row['started'])==lease_b
            assert db.execute('SELECT rowid FROM attempts').fetchall()[0][0]==lease_b[0]
            assert db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0]==1
    finally:first.close();second.close()


def test_known_unsubmitted_gemini_stage_can_resume_after_permission_fixed(tmp_path,monkeypatch):
    from autotube.gemini import GeminiTextClient,GeminiTextConfig
    service,scenario=configured(tmp_path,channels=('main',))
    scenario['accounts'][0].update(provider='gemini',api_access=False)
    scenario['channels'][0]['billing_accounts']={'gemini':'shared'}
    revise_scenario(tmp_path,service,scenario)
    now=datetime.now(timezone.utc).isoformat();calls=[]
    config=GeminiTextConfig(project_id='fixture',model='gemini-synthetic',billing_tier='free',tier_confirmed_at=now,
        price_confirmed_at=now,model_free_tier_confirmed=True,data_use_accepted=True)
    monkeypatch.setenv('GEMINI_API_KEY','synthetic-test-only-key')
    def response(request):
        calls.append(request)
        return httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{"done":true}'}]}}]})
    ctx=SimpleNamespace(data_dir=tmp_path,job_id='new-job',channel_id='main',check_cancel=lambda:None)
    client=GeminiTextClient(config,ctx,transport=httpx.MockTransport(response))
    try:
        with pytest.raises(ProviderError,match='не включает API'):client.generate_text('Known unsent retry')
        with client.db() as db:
            assert db.execute('SELECT state FROM requests').fetchone()[0]=='unsubmitted'
            assert db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0]==0
        scenario['accounts'][0]['api_access']=True
        revise_scenario(tmp_path,service,scenario,ident='fixed')
        assert client.generate_text('Known unsent retry')=='{"done":true}' and len(calls)==1
    finally:client.close()


def test_cached_response_survives_revoked_permission_and_corrupt_selected_policy(tmp_path):
    service,_=configured(tmp_path,limits={'requests_per_minute':1},channels=('main',))
    client=ProviderClient(tmp_path,'cached-job',2,approved=True,channel_id='main')
    options=dict(provider='openai',model='synthetic',stage='image',identity={'id':'cached'},cost=.1,
                 submit=lambda:httpx.Response(200,json={'receipt':'already completed'}))
    try:
        result=_guarded_direct(client,**options)
        cfg=service.config();cfg.budget.paid_operations_approved=False;service.save_config(cfg.model_dump())
        Store(tmp_path).set_setting('budget_scenarios',{'corrupt':'not a saved scenario list'})
        client.approved=False
        assert _guarded_direct(client,**(options|{'submit':lambda:pytest.fail('Cached response must not submit')}))==result
        with pytest.raises(ProviderError,match='Не удалось проверить'):reserve(tmp_path,'new')
        with client.ledger.connect() as db:assert db.execute('SELECT COUNT(*) FROM billing_submission_attempts').fetchone()[0]==1
    finally:client.close()


def test_two_channels_cannot_loosen_shared_ceiling_or_lose_unknown_api_status(tmp_path):
    service,scenario=configured(tmp_path,limits={'max_parallel':1},api_access=None)
    changed=json.loads(json.dumps(scenario));changed['accounts'][0].update(request_limits={'max_parallel':3},api_access=True)
    revise_scenario(tmp_path,service,changed,channel='second')
    ledger,first=reserve(tmp_path,'first');_,second=reserve(tmp_path,'second','second')
    assert ledger.claim_submission(first['operation_id'])
    with pytest.raises(ProviderDeferred):ledger.claim_submission(second['operation_id'])
    with ledger.connect() as db:policy=json.loads(db.execute('SELECT document FROM billing_account_revisions').fetchone()[0])
    assert policy['request_limits']['max_parallel']==1 and policy['api_access'] is None


@pytest.mark.parametrize('value',[0,-1,1.5,True,'1'])
def test_request_limit_rejects_ambiguous_or_invalid_units(value):
    with pytest.raises(ValueError):account_admission.AccountRequestLimits(max_parallel=value)


def test_unknown_api_entitlement_and_request_limits_are_unknown_not_free_forecast(tmp_path,monkeypatch):
    _,scenario=configured(tmp_path,api_access=None,channels=('main',))
    monkeypatch.setattr('studio.budget.video_estimate',lambda *args,**kwargs:{
        'stages':[{'stage':'images','provider':'openai','model':'synthetic','units':1,'unit':'image',
                   'estimated_usd':1,'price_verified':True}],
        'total':1,'subtotal':1,'prices_verified':True,'target_duration_seconds':10})
    result=calculate_budget(scenario,data_dir=tmp_path)
    account=result['accounts'][0]
    assert not account['known'] and account['cash_payment_usd'] is None
    assert account['request_limits']=={'requests_per_minute':None,'max_parallel':None}
    assert any('неизвестен' in warning for warning in result['warnings'])


def test_gemini_project_and_shared_account_gates_resume_without_charging_unsent_attempt(tmp_path,monkeypatch):
    from autotube.gemini import GeminiTextClient,GeminiTextConfig
    service,scenario=configured(tmp_path,channels=('main',))
    scenario['accounts'][0].update(provider='gemini',request_limits={'max_parallel':1})
    scenario['channels'][0]['billing_accounts']={'gemini':'shared'}
    revise_scenario(tmp_path,service,scenario)
    ledger=BudgetLedger(tmp_path)
    first,_=ledger.reserve(request_hash='active',job_id='active-job',scene_id=None,stage='writer',provider='gemini',
        model='gemini-synthetic',endpoint='synthetic',amount_usd=0,budget_usd=0,channel_id='main')
    assert ledger.claim_submission(first['operation_id'])
    now=datetime.now(timezone.utc).isoformat();calls=[]
    config=GeminiTextConfig(project_id='fixture',model='gemini-synthetic',billing_tier='free',tier_confirmed_at=now,
        price_confirmed_at=now,model_free_tier_confirmed=True,data_use_accepted=True,requests_per_minute=5)
    monkeypatch.setenv('GEMINI_API_KEY','synthetic-test-only-key')
    def response(request):
        calls.append(request)
        return httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{"done":true}'}]}}]})
    ctx=SimpleNamespace(data_dir=tmp_path,job_id='new-job',channel_id='main',check_cancel=lambda:None)
    client=GeminiTextClient(config,ctx,transport=httpx.MockTransport(response))
    try:
        with pytest.raises(ProviderDeferred):client.generate_text('Shared gate test')
        with client.db() as db:
            state=dict(db.execute('SELECT * FROM requests').fetchone())
            assert state['state']=='waiting' and state['deadline']==0
            assert db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0]==0
        assert not calls
        assert ledger.summary()['total_accounted_usd']==0
        ledger.update(first['operation_id'],status='succeeded',confirmed_micros=0)
        client.close()
        client=GeminiTextClient(config,ctx,transport=httpx.MockTransport(response))
        with client.db() as db:db.execute('UPDATE requests SET retry_at=0')
        assert client.generate_text('Shared gate test')=='{"done":true}'
        assert client.generate_text('Shared gate test')=='{"done":true}'
        assert len(calls)==1
        with client.db() as db:assert db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0]==1
        with ledger.connect() as db:assert db.execute('SELECT COUNT(*) FROM billing_submission_attempts').fetchone()[0]==2
    finally:client.close()


def test_worker_persists_actual_account_deferral_and_resumes_same_reservation_after_restart(tmp_path,monkeypatch):
    from studio.worker import Worker
    configured(tmp_path,limits={'max_parallel':1},channels=('main',))
    ledger,active=reserve(tmp_path,'active');assert ledger.claim_submission(active['operation_id'])
    store=Store(tmp_path);job=store.enqueue({'mode':'general','config':{},'execution_context':{'channel_id':'main'}})
    calls=[]
    def stage(config,kind,directory,context,plan=None):
        client=ProviderClient(tmp_path,context.job_id,2,approved=True,ctx=context)
        try:
            def receipt():calls.append(context.job_id);return httpx.Response(200,json={'fixture_receipt':True})
            return _guarded_direct(client,provider='openai',model='synthetic',stage='image',identity={'job':context.job_id},cost=.1,submit=receipt)
        finally:client.close()
    monkeypatch.setattr('studio.render.execute',stage)  # No media/render claim: real worker/admission lifecycle only.
    Worker(tmp_path).run(once=True)
    waiting=store.job(job['id'])
    assert waiting['status']=='queued' and waiting['stage']=='waiting_quota' and waiting['next_attempt_at']>time.time()
    assert not calls and ledger.summary()['operation_count']==2 and ledger.summary()['total_accounted_usd']==.2
    assert store.claim_job() is None
    ledger.update(active['operation_id'],status='succeeded',response_json='{}')
    with store.connection(write=True) as db:db.execute('UPDATE jobs SET next_attempt_at=0 WHERE id=?',(job['id'],))
    Worker(tmp_path).run(once=True)
    assert store.job(job['id'])['status']=='completed' and calls==[job['id']]
    assert ledger.summary()['operation_count']==2 and ledger.summary()['total_accounted_usd']==.2


def test_scheduler_persists_actual_account_wait_without_spending_episode_attempt(tmp_path,monkeypatch):
    configured(tmp_path,limits={'max_parallel':1},channels=('main',))
    jobs=[]
    def enqueue(payload):
        result=payload|{'id':'resumed','status':'queued'};jobs.append(result);return result
    service=AutoTubeService(tmp_path,enqueue,lambda:jobs,lambda ident:next((j for j in jobs if j['id']==ident),None))
    config=service.config();episode=service._insert_episode('main','manual:account-wait','custom',config,config.production)
    ledger,active=reserve(tmp_path,'active');assert ledger.claim_submission(active['operation_id'])
    _,pending=reserve(tmp_path,'pending')
    def payload(_):
        assert ledger.claim_submission(pending['operation_id'])
        ledger.update(pending['operation_id'],status='succeeded',response_json='{}')
        return {'mode':'story','kind':'automatic','config':{}}
    monkeypatch.setattr(service,'_payload',payload)
    assert service._dispatch(episode)['status']=='waiting_quota'
    waiting=service.episode(episode['id']);assert waiting['attempts']==0 and not jobs
    ledger.update(active['operation_id'],status='succeeded',response_json='{}')
    restarted=AutoTubeService(tmp_path,enqueue,lambda:jobs,lambda _:None)
    monkeypatch.setattr(restarted,'_payload',payload)
    restarted.tick(datetime.fromtimestamp(waiting['next_attempt_at']+1,timezone.utc))
    assert len(jobs)==1 and restarted.episode(episode['id'])['attempts']==1
    assert ledger.summary()['operation_count']==2
