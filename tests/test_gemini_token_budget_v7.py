"""Synthetic tariff/loopback protocol evidence; no Google calls or invoice claims."""
from datetime import datetime,timezone
from decimal import Decimal
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from autotube.gemini import GeminiTextClient,GeminiTextConfig,gemini_estimate
from studio.cloud import BudgetLedger,BudgetExceeded
from studio.providers import ProviderDeferred,ProviderError


def config(**updates):
    now=datetime.now(timezone.utc).isoformat()
    return GeminiTextConfig(**({'project_id':'synthetic-token-project','model':'gemini-2.5-flash',
        'billing_tier':'paid','spend_policy':'paid_allowed','tier_confirmed_at':now,'price_confirmed_at':now,
        'data_use_accepted':True,'input_usd_per_million':1,'output_usd_per_million':2,
        'input_token_limit':1000,'thinking_budget':64,'max_output_tokens':128,
        'count_tokens_reservation_usd':.001,'count_tokens_price_confirmed_at':now,'requests_per_minute':100}|updates))


def context(path,**updates):
    return SimpleNamespace(**({'data_dir':path,'job_id':'token-test','check_cancel':lambda:None}|updates))


def response(request, *, count=17, usage=None):
    if request.url.path.endswith(':countTokens'):
        return httpx.Response(200,json={'totalTokens':count})
    return httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{"answer":"complete"}'}]}}],
        'usageMetadata':usage or {'promptTokenCount':17,'candidatesTokenCount':12,'thoughtsTokenCount':24}})


def client(path,monkeypatch,*,cfg=None,handler=response,**kw):
    monkeypatch.setenv('GEMINI_API_KEY','synthetic-test-key')
    return GeminiTextClient(cfg or config(),context(path),transport=httpx.MockTransport(handler),budget_usd=1,paid_approved=True,**kw)


def test_full_request_count_precedes_true_two_component_reserve_and_cached_restart(tmp_path,monkeypatch):
    calls=[]
    def handle(request):calls.append(request);return response(request)
    for _ in range(2):
        chosen=client(tmp_path,monkeypatch,handler=handle)
        assert json.loads(chosen.generate_text('Русский контекст\n日本語'))=={'answer':'complete'}
        chosen.close()
    assert len(calls)==2
    counted=json.loads(calls[0].content);generated=json.loads(calls[1].content)
    assert set(counted)=={'generateContentRequest'}
    assert counted['generateContentRequest']=={'model':'models/gemini-2.5-flash',**generated}
    assert generated['generationConfig']=={'maxOutputTokens':128,'responseMimeType':'application/json','thinkingConfig':{'thinkingBudget':64}}
    ledger=BudgetLedger(tmp_path)
    with ledger.connect() as db:
        rows=db.execute('SELECT * FROM operations ORDER BY created').fetchall()
        assert len(rows)==2 and [row['reservation_micros'] for row in rows]==[1000,401]
        assert all(row['status']=='succeeded' and row['confirmed_micros'] is None for row in rows)
        basis=json.loads(db.execute('SELECT document FROM billing_reservation_tariffs WHERE operation_id=?',(rows[1]['operation_id'],)).fetchone()[0])
        assert basis['components']==[{'unit':'input_token','quantity':17,'usd_per_unit':'0.000001'},
                                    {'unit':'output_token','quantity':192,'usd_per_unit':'0.000002'}]
        provenance=json.loads(rows[1]['response_json'])['provenance']
        assert provenance['usage']=={'promptTokenCount':17,'candidatesTokenCount':12,'thoughtsTokenCount':24}
        assert provenance['api_cost_usd'] is None and basis['count_operation']==rows[0]['request_hash']
    cfg=config();estimate=gemini_estimate(cfg,calls=2,input_characters=1)
    assert estimate['estimated_usd']==.004768
    assert [p['units'] for p in estimate['components']]==[2000,384,2]
    # Tiny text is not used as an invented upper bound on service framing.
    assert estimate==gemini_estimate(cfg,calls=2,input_characters=100000)


@pytest.mark.parametrize('patch',[{'thinking_budget':None},{'model':'gemini-unknown'},{'input_token_limit':None},
    {'count_tokens_reservation_usd':None},{'count_tokens_price_confirmed_at':''},
    {'model':'gemini-2.5-pro','thinking_budget':0}])
def test_unknown_bounds_or_count_price_never_send_paid_request(tmp_path,monkeypatch,patch):
    chosen=client(tmp_path,monkeypatch,cfg=config(**patch),handler=lambda _:pytest.fail('Unreviewed POST'))
    assert gemini_estimate(chosen.config,calls=1,input_characters=100)['estimated_usd'] is None
    with pytest.raises(ProviderError):chosen.generate_text('A complete prompt')
    chosen.close()
    assert not (tmp_path/'provider-ledger.sqlite3').exists()


def test_counted_over_limit_never_generates_and_does_not_rebuy_preflight(tmp_path,monkeypatch):
    calls=[]
    def handle(request):calls.append(request);return response(request,count=1001)
    chosen=client(tmp_path,monkeypatch,handler=handle)
    for _ in range(2):
        with pytest.raises(ProviderError,match='token limit'):chosen.generate_text('Some context')
    chosen.close()
    assert len(calls)==1 and calls[0].url.path.endswith(':countTokens')
    assert BudgetLedger(tmp_path).summary()['total_accounted_usd']==.001


def test_failed_count_response_keeps_reserve_and_blocks_auto_retry(tmp_path,monkeypatch):
    calls=[]
    def handle(request):calls.append(request);return httpx.Response(200,json={'totalTokens':True})
    chosen=client(tmp_path,monkeypatch,handler=handle)
    for _ in range(2):
        with pytest.raises(ProviderError):chosen.generate_text('Some context')
    chosen.close()
    assert len(calls)==1 and BudgetLedger(tmp_path).summary()['total_accounted_usd']==.001


def test_count_transport_unknown_holds_shared_project_parallel_slot(tmp_path,monkeypatch):
    calls=[]
    def handle(request):calls.append(request);raise httpx.ReadTimeout('local simulated lost response')
    chosen=client(tmp_path,monkeypatch,handler=handle)
    with pytest.raises(ProviderError,match='неизвестен'):chosen.generate_text('First')
    with pytest.raises(ProviderDeferred):chosen.generate_text('Different prompt')
    chosen.close()
    assert len(calls)==1
    with BudgetLedger(tmp_path).connect() as db:assert db.execute('SELECT status FROM operations').fetchone()[0]=='outcome_unknown'


def test_count_cache_covers_mime_output_thinking_and_model_not_prompt_only(tmp_path,monkeypatch):
    calls=[]
    def handle(request):calls.append(request);return response(request)
    chosen=client(tmp_path,monkeypatch,handler=handle)
    chosen.generate_text('Same',max_output_tokens=128)
    chosen.generate_text('Same',max_output_tokens=100)
    chosen.generate_text('Same',json_mode=False)
    chosen.close()
    assert len(calls)==6 and len({r.content for r in calls if r.url.path.endswith(':countTokens')})==3


def test_count_allowance_and_generation_each_obey_remaining_job_money(tmp_path,monkeypatch):
    calls=[]
    def handle(request):calls.append(request);return response(request)
    chosen=client(tmp_path,monkeypatch,handler=handle);chosen.budget_usd=.0012
    with pytest.raises(BudgetExceeded):chosen.generate_text('Cannot afford generation')
    chosen.close()
    assert len(calls)==1
    with BudgetLedger(tmp_path).connect() as db:assert db.execute('SELECT COUNT(*) FROM operations').fetchone()[0]==1


def test_original_token_basis_cannot_outgrow_actual_reserve_without_applied_plan(tmp_path,monkeypatch):
    chosen=client(tmp_path,monkeypatch)
    chosen.generate_text('Durable original basis');chosen.close()
    ledger=BudgetLedger(tmp_path)
    with ledger.connect() as db:
        basis=json.loads(db.execute('SELECT document FROM billing_reservation_tariffs').fetchone()[0])
    with pytest.raises(ProviderError,match='денежный резерв'):
        ledger.reserve(request_hash='short',job_id='short',scene_id=None,stage='writer',provider='gemini',model='gemini-2.5-flash',
            endpoint='synthetic',amount_usd=.0001,budget_usd=1,pricing_basis=basis)
    assert ledger.get('short') is None


def test_usage_exceeding_counted_bound_preserved_unknown_not_fake_settlement(tmp_path,monkeypatch):
    calls=[]
    def handle(request):calls.append(request);return response(request,usage={'promptTokenCount':18,'candidatesTokenCount':2})
    chosen=client(tmp_path,monkeypatch,handler=handle)
    for _ in range(2):
        with pytest.raises(ProviderError):chosen.generate_text('Contradictory server counters')
    chosen.close()
    assert len(calls)==2
    with BudgetLedger(tmp_path).connect() as db:
        row=db.execute("SELECT * FROM operations WHERE stage='script'").fetchone()
        assert row['status']=='outcome_unknown' and row['confirmed_micros'] is None
        assert json.loads(row['response_json'])['usage']['promptTokenCount']==18


def test_applied_two_unit_tariff_and_revision_checked_before_generation(tmp_path,monkeypatch):
    from test_account_admission_v7 import configured,revise_scenario
    service,scenario=configured(tmp_path,channels=('main',))
    scenario['channels'][0]['billing_accounts']={'gemini':'shared'};plan=scenario['accounts'][0];plan['provider']='gemini'
    plan['graduated_rates']=[{'model_id':'gemini-2.5-flash','unit':unit,'quantity':'1000000','bands':[{'price_usd':rate}]} for unit,rate in [('input_token','1'),('output_token','2')]]
    revise_scenario(tmp_path,service,scenario)
    calls=[]
    def handle(request):
        calls.append(request)
        if request.url.path.endswith(':countTokens'):
            # Real persisted plan revision after original captured rates, before reserve.
            plan['graduated_rates'][1]['bands'][0]['price_usd']='3'
            revise_scenario(tmp_path,service,scenario,ident='premium-after-count')
        return response(request)
    chosen=client(tmp_path,monkeypatch,handler=handle);chosen.ctx.channel_id='main'
    with pytest.raises(ProviderError,match='исходную'):chosen.generate_text('Paid shared account')
    chosen.close();assert len(calls)==1
    with BudgetLedger(tmp_path).connect() as db:
        assert db.execute('SELECT COUNT(*) FROM operations').fetchone()[0]==1
        assert db.execute('SELECT COUNT(*) FROM billing_submission_attempts').fetchone()[0]==1


def test_four_processes_count_once_then_generate_once_and_restart_offline(tmp_path,monkeypatch):
    calls=[];seen=threading.Event();release=threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def do_POST(self):
            payload=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            calls.append((self.path,payload))
            if self.path.endswith(':countTokens'):
                seen.set();assert release.wait(20)
                result={'totalTokens':17}
            else:result={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{"complete":true}'}]}}]}
            body=json.dumps(result).encode();self.send_response(200);self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);threading.Thread(target=server.serve_forever,daemon=True).start()
    (tmp_path/'config.json').write_text(config().model_dump_json())
    code='''import json,sys
from pathlib import Path
from types import SimpleNamespace
import autotube.gemini as g
from studio.providers import ProviderDeferred
path=Path(sys.argv[1]);g.ENDPOINT=sys.argv[2]
c=g.GeminiTextClient(g.GeminiTextConfig.model_validate_json((path/'config.json').read_text()),SimpleNamespace(data_dir=path,job_id='process',check_cancel=lambda:None),budget_usd=1,paid_approved=True)
try:
 print(json.dumps({'result':c.generate_text('Exact same full request')}))
except ProviderDeferred:print(json.dumps({'waiting':True}))
finally:c.close()
'''
    env=dict(os.environ,GEMINI_API_KEY='synthetic-loopback-key')
    command=[sys.executable,'-c',code,str(tmp_path),f'http://127.0.0.1:{server.server_port}/models/']
    workers=[]
    try:
        first=subprocess.Popen(command,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True);workers.append(first)
        assert seen.wait(10)
        for _ in range(3):workers.append(subprocess.Popen(command,env=env,stdout=subprocess.PIPE,stderr=subprocess.PIPE,text=True))
        for proc in workers[1:]:
            out,err=proc.communicate(timeout=10);assert proc.returncode==0,err
            assert json.loads(out)=={'waiting':True}
        release.set();out,err=first.communicate(timeout=10);assert first.returncode==0,err
        assert json.loads(json.loads(out)['result'])=={'complete':True}
    finally:
        release.set()
        for proc in workers:
            if proc.poll() is None:proc.kill();proc.wait()
        server.shutdown();server.server_close()
    assert len(calls)==2
    replay=subprocess.run(command,env=env,capture_output=True,text=True,timeout=10)
    assert replay.returncode==0,replay.stderr
    assert json.loads(json.loads(replay.stdout)['result'])=={'complete':True}
    with sqlite3.connect(tmp_path/'gemini-text.sqlite3') as db:assert db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0]==2


@pytest.mark.parametrize('state',['complete','outcome_unknown'])
def test_legacy_no_thinking_identity_never_buys_new_preflight(tmp_path,monkeypatch,state):
    chosen=client(tmp_path,monkeypatch,handler=lambda _:pytest.fail('Legacy identity must not call HTTP'))
    prompt='Legacy unchanged prompt';payload={'contents':[{'role':'user','parts':[{'text':prompt}]}],
        'generationConfig':{'maxOutputTokens':128,'responseMimeType':'application/json'}}
    digest=hashlib.sha256(json.dumps({'project':chosen.config.project_id,'model':chosen.config.model,'payload':payload,'stage':'script'},sort_keys=True).encode()).hexdigest()
    chosen._claim(digest,'script');chosen._update(digest,state,text='{"cached":true}' if state=='complete' else None)
    if state=='complete':assert json.loads(chosen.generate_text(prompt))=={'cached':True}
    else:
        with pytest.raises(ProviderError,match='прежней операции'):chosen.generate_text(prompt)
    chosen.close();assert not (tmp_path/'provider-ledger.sqlite3').exists()


def test_real_story_forecast_exact_input_quota_never_pays_output_from_same_bucket(tmp_path):
    from autotube.story import demo_config
    from studio.budget import calculate_budget
    cfg=demo_config().model_dump()|{'text_provider':'gemini','gemini':config().model_dump(),'generation_count':1}
    scenario={'month':'2026-10','channels':[{'channel_id':'main','billing_accounts':{'gemini':'shared'},'formats':[{
        'config':cfg,'schedule':{'start_date':'2026-10-01','stop_date':'2026-10-01'},
        'production_minutes_per_video':0,'power_watts':0,'electricity_usd_per_kwh':0}]}],
        'accounts':[{'account_id':'shared','provider':'gemini','included_model_units':[{'model_id':'gemini-2.5-flash','unit':'input_token','units':'1000000'}],
            'graduated_rates':[{'model_id':'gemini-2.5-flash','unit':unit,'quantity':'1000000','bands':[{'price_usd':rate}]} for unit,rate in [('input_token','1'),('output_token','2')]]}]}
    result=calculate_budget(scenario,data_dir=tmp_path);assert result['prices_known']
    stages=result['channels'][0]['formats'][0]['per_video']['stages']
    expected=sum(Decimal(str(stage['estimated_usd'])) for stage in stages if stage.get('provider')=='gemini' and stage['unit']!='input_token')
    assert result['accounts'][0]['cash_payment_usd']==float(expected)
    assert result['accounts'][0]['plan_pricing']['unit_quota_flow'][0]['used_units']=='2000.0'
    assert result['total']['conservative_api_usd']>float(expected)


@pytest.mark.parametrize('method',['generateContent','countTokens'])
def test_deferred_request_cannot_attach_higher_current_price_to_old_money(tmp_path,monkeypatch,method):
    calls=[]
    def handle(request):calls.append(request);return response(request)
    original=BudgetLedger.claim_submission
    def waiting(ledger,ident):
        with ledger.connect() as db:row=db.execute('SELECT endpoint FROM operations WHERE operation_id=?',(ident,)).fetchone()
        if row[0].endswith(':'+method):raise ProviderDeferred('Synthetic queue wait before HTTP',0)
        return original(ledger,ident)
    monkeypatch.setattr(BudgetLedger,'claim_submission',waiting)
    chosen=client(tmp_path,monkeypatch,handler=handle)
    with pytest.raises(ProviderDeferred):chosen.generate_text('Unchanged queued request')
    chosen.close();before=BudgetLedger(tmp_path).summary()['total_accounted_usd']
    monkeypatch.setattr(BudgetLedger,'claim_submission',original)
    changed=config(output_usd_per_million=3) if method=='generateContent' else config(count_tokens_reservation_usd=.002)
    resumed=client(tmp_path,monkeypatch,cfg=changed,handler=handle)
    with pytest.raises(ProviderError,match='сохранённый денежный резерв'):resumed.generate_text('Unchanged queued request')
    resumed.close()
    assert len(calls)==(1 if method=='generateContent' else 0)
    assert BudgetLedger(tmp_path).summary()['total_accounted_usd']==before
    with BudgetLedger(tmp_path).connect() as db:
        assert db.execute('SELECT status FROM operations WHERE endpoint LIKE ?',('%:'+method,)).fetchone()[0]=='reserved'


@pytest.mark.parametrize('usage',[{'totalTokenCount':1000000},{'promptTokenCount':True},{'thoughtsTokenCount':-1},'invalid'])
def test_contradictory_total_or_malformed_paid_counter_preserves_unknown(tmp_path,monkeypatch,usage):
    calls=[]
    def handle(request):calls.append(request);return response(request,usage=usage)
    chosen=client(tmp_path,monkeypatch,handler=handle)
    for _ in range(2):
        with pytest.raises(ProviderError):chosen.generate_text('Contradictory or malformed usage')
    chosen.close();assert len(calls)==2
    with BudgetLedger(tmp_path).connect() as db:
        row=db.execute("SELECT * FROM operations WHERE stage='script'").fetchone()
        assert row['status']=='outcome_unknown' and row['confirmed_micros'] is None
        proof=json.loads(row['response_json'])
        assert proof['usage'] or proof['invalid_usage_fields'] or proof['malformed_usage']


def test_python_optimization_cannot_disable_token_money_contract(tmp_path):
    from autotube.gemini_tokens import pricing_basis
    basis=pricing_basis(config(),input_tokens=17,output_tokens=128,request_sha256='a'*64,count_operation='gemini:'+'b'*64)
    (tmp_path/'basis.json').write_text(json.dumps(basis))
    code='''import json,sys
from studio.account_admission import component_tariff
from studio.providers import ProviderError
try:component_tariff(json.load(open(sys.argv[1])),'gemini-2.5-flash',100)
except ProviderError:print('blocked')
else:raise RuntimeError('Optimized Python bypassed amount guard')
'''
    run=subprocess.run([sys.executable,'-O','-c',code,str(tmp_path/'basis.json')],capture_output=True,text=True,timeout=10)
    assert run.returncode==0,run.stderr
    assert run.stdout.strip()=='blocked'
