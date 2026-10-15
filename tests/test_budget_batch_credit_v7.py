"""Atomic local batch holds, real SQLite concurrency, synthetic HTTP contracts."""
from concurrent.futures import ThreadPoolExecutor
from types import SimpleNamespace

import httpx
import pytest

from studio.cloud import (BudgetExceeded, BudgetLedger, ProviderClient, UnknownOutcome,
                          _guarded_direct, set_budget, set_channel_limits)
from studio.providers import ProviderError


def hold(ledger, **updates):
    return ledger.reserve_batch(**({'request_hash':'batch-a','job_id':'job-a','amount_usd':.8,
                                   'budget_usd':1,'channel_id':'channel-a'} | updates))


def operation(ledger, **updates):
    return ledger.reserve(**({'request_hash':'request-a','job_id':'job-a','scene_id':'scene-a',
                             'stage':'image','provider':'openai','model':'model-test','endpoint':'test',
                             'amount_usd':.4,'budget_usd':1,'channel_id':'channel-a',
                             'batch_credit_hash':'batch-a'} | updates))


def test_hold_claim_release_persist_without_double_count(tmp_path):
    ledger=BudgetLedger(tmp_path);batch,created=hold(ledger)
    assert created and batch['status']=='batch_reserved' and batch['batch_total_micros']==800000
    assert not ledger.claim_submission(batch['operation_id'])
    assert ledger.summary('job-a')['total_accounted_usd']==.8
    assert ledger.summary('job-a')['operation_count']==0
    assert ledger.summary('job-a')['batch_hold_count']==1
    assert ledger.summary('job-a')['batch_reserved_usd']==.8
    actual,created=operation(ledger)
    assert created and actual['batch_credit_hash']=='batch-a'
    assert ledger.get('batch-a')['reservation_micros']==400000
    assert ledger.summary('job-a')['total_accounted_usd']==.8
    assert ledger.summary('job-a')['operation_count']==1
    assert ledger.summary('job-a')['batch_reserved_usd']==.4
    ledger=BudgetLedger(tmp_path)
    replay,created=operation(ledger)
    assert not created and replay['operation_id']==actual['operation_id']
    assert ledger.get('batch-a')['reservation_micros']==400000
    released=ledger.release_batch_credit('batch-a',job_id='job-a',channel_id='channel-a')
    assert released['status']=='batch_released' and released['reservation_micros']==0
    assert released['batch_total_micros']==800000
    assert ledger.summary('job-a')['total_accounted_usd']==.4
    assert ledger.release_batch_credit('batch-a')['reservation_micros']==0
    assert operation(ledger)[1] is False
    assert hold(ledger)[0]['status']=='batch_released'
    with pytest.raises(ProviderError,match='Активный резерв'):
        operation(ledger,request_hash='new-after-close')


@pytest.mark.parametrize('limits',[
    {'budget_usd':.7},
    {'monthly_limit_usd':.7},
    {'channel_daily_limit_usd':.7},
    {'channel_monthly_limit_usd':.7},
])
def test_entire_batch_must_fit_each_limit_before_any_request(tmp_path,limits):
    ledger=BudgetLedger(tmp_path)
    with pytest.raises(BudgetExceeded):hold(ledger,**limits)
    assert ledger.summary()['operation_count']==0


@pytest.mark.parametrize('limits',[
    {'budget_usd':.7},
    {'monthly_limit_usd':.7},
    {'channel_daily_limit_usd':.7},
    {'channel_monthly_limit_usd':.7},
])
def test_lowered_caps_roll_back_credit_deduction(tmp_path,limits):
    ledger=BudgetLedger(tmp_path);hold(ledger)
    with pytest.raises(BudgetExceeded):operation(ledger,**limits)
    assert ledger.get('batch-a')['reservation_micros']==800000
    assert ledger.get('request-a') is None
    assert ledger.summary('job-a')['total_accounted_usd']==.8


@pytest.mark.parametrize('binding',[{'job_id':'another-job'},{'channel_id':'another-channel'},{'channel_id':None}])
def test_credit_is_bound_to_exact_job_and_channel(tmp_path,binding):
    ledger=BudgetLedger(tmp_path);hold(ledger)
    with pytest.raises(ProviderError,match='другому заданию или каналу'):
        operation(ledger,**binding)
    assert ledger.get('batch-a')['reservation_micros']==800000
    with pytest.raises(ProviderError):
        ledger.release_batch_credit('batch-a',**({'job_id':'job-a','channel_id':'channel-a'}|binding))


def test_insufficient_credit_never_tops_up_or_partially_debits(tmp_path):
    ledger=BudgetLedger(tmp_path);hold(ledger,amount_usd=.3)
    with pytest.raises(BudgetExceeded,match='оставшийся резерв'):operation(ledger)
    assert ledger.get('batch-a')['reservation_micros']==300000 and ledger.get('request-a') is None


def test_hold_cannot_be_repurposed_resized_or_marked_provider_billing(tmp_path):
    ledger=BudgetLedger(tmp_path);batch,_=hold(ledger)
    for patch in ({'amount_usd':.9},{'job_id':'other'},{'model':'other'},{'scene_id':'another-scene'}):
        with pytest.raises(ProviderError,match='другими параметрами'):hold(ledger,**patch)
    with pytest.raises(ProviderError,match='ID резерва партии'):
        operation(ledger,request_hash='batch-a',batch_credit_hash=None)
    for fields in ({'status':'reserved'},{'confirmed_micros':0}):
        with pytest.raises(ProviderError,match='атомарным'):ledger.update(batch['operation_id'],**fields)
    assert ledger.get('batch-a')['reservation_micros']==800000


def test_parallel_claims_cannot_overspend_batch(tmp_path):
    ledger=BudgetLedger(tmp_path);hold(ledger,amount_usd=1)
    def claim(index):
        try:
            operation(ledger,request_hash=str(index),amount_usd=.3)
            return True
        except BudgetExceeded:return False
    with ThreadPoolExecutor(max_workers=8) as pool:
        assert sum(pool.map(claim,range(8)))==3
    assert ledger.get('batch-a')['reservation_micros']==100000
    assert ledger.summary('job-a')['total_accounted_usd']==1
    ledger.release_batch_credit('batch-a')
    assert ledger.summary('job-a')['total_accounted_usd']==.9


def test_parallel_duplicate_claims_consume_credit_once(tmp_path):
    ledger=BudgetLedger(tmp_path);hold(ledger)
    with ThreadPoolExecutor(max_workers=8) as pool:
        outcomes=list(pool.map(lambda _:operation(ledger),range(8)))
    assert sum(created for _,created in outcomes)==1
    assert len({row['operation_id'] for row,_ in outcomes})==1
    assert ledger.get('batch-a')['reservation_micros']==400000


def test_other_jobs_cannot_take_credit_during_atomic_transfer(tmp_path):
    ledger=BudgetLedger(tmp_path);set_budget(tmp_path,1)
    set_channel_limits(tmp_path,'channel-a',daily_limit_usd=1,monthly_limit_usd=1)
    hold(ledger)
    def claim(index):
        try:
            if index==2:
                operation(ledger,request_hash='other-job',job_id='other-job',batch_credit_hash=None,amount_usd=.3)
            else:operation(ledger,request_hash='child-'+str(index))
            return True
        except BudgetExceeded:return False
    with ThreadPoolExecutor(max_workers=3) as pool:
        assert list(pool.map(claim,range(3)))==[True,True,False]
    assert ledger.summary()['total_accounted_usd']==.8
    assert ledger.get('batch-a')['reservation_micros']==0


def test_previous_month_credit_cannot_bypass_current_month_cap(tmp_path):
    ledger=BudgetLedger(tmp_path);set_budget(tmp_path,1);hold(ledger)
    with ledger.connect() as db:
        db.execute("UPDATE operations SET month='2000-01',created='2000-01-01T00:00:00+00:00' WHERE request_hash='batch-a'")
    operation(ledger,request_hash='current-job',job_id='current-job',batch_credit_hash=None,amount_usd=.8)
    with pytest.raises(BudgetExceeded,match='Месячного лимита'):operation(ledger)
    assert ledger.get('batch-a')['reservation_micros']==800000
    assert ledger.get('request-a') is None


def context(path):
    return SimpleNamespace(data_dir=path,job_id='job-a',channel_id='channel-a',
                           execution_context={'budget_batch_credit_hash':'batch-a'},check_cancel=lambda:None)


def test_direct_http_claims_credit_cache_replay_needs_no_new_hold(tmp_path,monkeypatch):
    monkeypatch.setattr('studio.cloud.get_key',lambda *_:None)
    ledger=BudgetLedger(tmp_path);hold(ledger);posts=[]
    client=ProviderClient(tmp_path,'job-a',1,approved=True,ctx=context(tmp_path))
    def submit():
        posts.append(True)
        assert ledger.get('batch-a')['reservation_micros']==400000
        assert ledger.summary()['total_accounted_usd']==.8
        return httpx.Response(200,json={'result':'image-result'})
    options={'provider':'openai','model':'model-test','stage':'image','identity':{'prompt':'a'},'cost':.4,'submit':submit}
    try:
        assert _guarded_direct(client,**options)=={'result':'image-result'}
        ledger.release_batch_credit('batch-a')
        client.approved=False
        assert _guarded_direct(client,**options)=={'result':'image-result'}
        assert len(posts)==1 and ledger.summary()['total_accounted_usd']==.4
    finally:client.close()


def test_unknown_direct_outcome_retains_child_after_unused_credit_release(tmp_path,monkeypatch):
    monkeypatch.setattr('studio.cloud.get_key',lambda *_:None)
    ledger=BudgetLedger(tmp_path);hold(ledger);posts=[]
    client=ProviderClient(tmp_path,'job-a',1,approved=True,ctx=context(tmp_path))
    def submit():
        posts.append(True)
        raise httpx.ReadTimeout('synthetic unknown provider acceptance')
    options={'provider':'openai','model':'model-test','stage':'image','identity':{'prompt':'a'},'cost':.4,'submit':submit}
    try:
        with pytest.raises(UnknownOutcome):_guarded_direct(client,**options)
        ledger.release_batch_credit('batch-a')
        with pytest.raises(UnknownOutcome):_guarded_direct(client,**options)
        assert len(posts)==1
        assert ledger.summary()['total_accounted_usd']==.4
        assert len(ledger.summary()['unknown_operations'])==1
        with pytest.raises(ProviderError,match='Активный резерв'):
            _guarded_direct(client,**(options|{'identity':{'prompt':'b'}}))
        assert len(posts)==1
    finally:client.close()


def test_fal_queue_claims_context_credit_before_post(tmp_path,monkeypatch):
    monkeypatch.setattr('studio.cloud.get_key',lambda *_:'test-key')
    ledger=BudgetLedger(tmp_path);hold(ledger);calls=[]
    def handler(request):
        calls.append(request.method)
        if request.method=='POST':
            assert ledger.get('batch-a')['reservation_micros']==400000
            assert ledger.summary()['total_accounted_usd']==.8
            return httpx.Response(200,json={'request_id':'synthetic-queue-id'})
        return httpx.Response(200,json={'status':'COMPLETED'} if request.url.path.endswith('/status') else {'images':[{'url':'https://fal.media/test.png'}]})
    client=ProviderClient(tmp_path,'job-a',1,approved=True,ctx=context(tmp_path),transport=httpx.MockTransport(handler),poll_interval=0)
    try:
        value,op,cached=client._queue({'prompt':'a'},'fal-ai/flux/schnell',stage='image',cost=.4)
        assert not cached and op['batch_credit_hash']=='batch-a'
        assert calls==['POST','GET','GET']
        ledger.release_batch_credit('batch-a')
        assert ledger.summary()['total_accounted_usd']==.4
    finally:client.close()
