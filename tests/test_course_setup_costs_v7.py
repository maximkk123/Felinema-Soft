"""Real persisted accounting, synthetic provider receipts; no live price/quality claim."""
import json
import socket

import httpx
import pytest

from autotube.course_costs import course_setup_costs, proposal_attempt
from autotube.service import AutoTubeService
from studio.cloud import BudgetLedger, ProviderClient


def configured(path):
    service=AutoTubeService(path,lambda _:pytest.fail('No render expected'),lambda:[],lambda _:None)
    candidate=service.courses.propose('main')['candidate']
    template=candidate['profile'] | {'niche':'Synthetic coastal concept','brief':'Synthetic response for an isolated accounting contract.'}
    service.courses.reject('main',candidate['id'],candidate['version'])
    config=service.config();config.budget.paid_operations_approved=True
    config.llm.model='synthetic-editor';config.llm.base_url='https://api.openai.com/v1';config.llm.api_key_env='FELINEMA_COURSE_TEST_KEY'
    service.save_config(config.model_dump())
    return service,template


def test_local_cost_view_is_read_only_and_does_not_create_provider_ledger(tmp_path):
    service=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    item=service.courses.propose('main')['candidate']
    before=service.courses.state('main')
    result=course_setup_costs(service,'main')
    assert result['local_rule_versions'][0]['id']==item['id']
    assert result['provider_receipt_absent'] and result['provider_confirmed_spend_usd'] is None
    assert result['workflow_reservation_usd']==0 and result['groups']==[]
    assert service.courses.state('main')==before
    assert not (tmp_path/'provider-ledger.sqlite3').exists()


def test_success_and_rejection_attribute_one_setup_cost_without_mutating_financial_rows(tmp_path,monkeypatch):
    service,template=configured(tmp_path);calls=[]
    monkeypatch.setenv('FELINEMA_COURSE_TEST_KEY','synthetic-not-a-provider-secret')
    monkeypatch.setattr('studio.cloud.socket.getaddrinfo',lambda *args,**kwargs:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',443))])
    def post(self,url,**kwargs):
        calls.append(url)
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(template)}}]})
    monkeypatch.setattr(ProviderClient,'_post',post)
    candidate=service.courses.propose('main',method='api')['candidate']
    ledger=BudgetLedger(tmp_path)
    with ledger.connect() as db:before=[dict(row) for row in db.execute('SELECT * FROM operations')]
    result=course_setup_costs(service,'main')
    assert result['provider_operation_count']==1 and len(calls)==1
    assert result['provider_confirmed_spend_usd'] is None
    assert result['provider_unconfirmed_estimate_usd']==pytest.approx(.05)
    assert result['workflow_reservation_usd']==pytest.approx(.05)
    group=result['groups'][0]
    assert group['versions'][0]['id']==candidate['id'] and group['status']=='candidate_saved'
    assert not group['known_local_only']
    summary=ledger.summary(channel_id='main')
    assert summary['categories']['setup']['total_accounted_usd']==pytest.approx(.05)
    assert summary['categories']['production']['total_accounted_usd']==0
    service.courses.reject('main',candidate['id'],candidate['version'])
    restarted=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    after=course_setup_costs(restarted,'main')
    assert after['provider_unconfirmed_estimate_usd']==result['provider_unconfirmed_estimate_usd']
    assert after['groups'][0]['versions'][0]['state']=='rejected'
    with ledger.connect() as db:assert [dict(row) for row in db.execute('SELECT * FROM operations')]==before


def test_unknown_outcome_survives_without_candidate_and_retry_sends_no_duplicate(tmp_path,monkeypatch):
    service,_=configured(tmp_path);calls=[]
    monkeypatch.setenv('FELINEMA_COURSE_TEST_KEY','synthetic-not-a-provider-secret')
    monkeypatch.setattr('studio.cloud.socket.getaddrinfo',lambda *args,**kwargs:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',443))])
    def post(self,url,**kwargs):
        calls.append(url);raise httpx.ReadTimeout('synthetic unknown acceptance')
    monkeypatch.setattr(ProviderClient,'_post',post)
    for _ in range(2):
        with pytest.raises(RuntimeError):service.courses.propose('main',method='api')
    result=course_setup_costs(service,'main')
    assert service.courses.state('main')['candidate'] is None
    assert len(calls)==1 and result['provider_operation_count']==1
    assert len(result['unknown_operation_ids'])==1
    assert result['groups'][0]['status']=='outcome_unknown' and result['groups'][0]['versions']==[]
    assert result['groups'][0]['attempt']['phase']=='failed'
    assert result['provider_confirmed_spend_usd'] is None
    assert result['workflow_reservation_usd']==pytest.approx(.05)
    assert course_setup_costs(AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None),'main')==result


def test_missing_receipt_after_failed_setup_is_unknown_not_claimed_zero(tmp_path):
    service,_=configured(tmp_path)
    with pytest.raises(ValueError):
        with proposal_attempt(service,'main','a'*64,'openai_compatible','unavailable'):
            raise ValueError('Known local preflight rejection, no receipt')
    result=course_setup_costs(service,'main')
    assert result['provider_receipt_absent'] and result['provider_confirmed_spend_usd'] is None
    assert result['groups'][0]['status']=='failed' and not result['groups'][0]['known_local_only']


def test_completed_local_model_is_distinct_from_absent_external_receipt(tmp_path):
    service,_=configured(tmp_path)
    with proposal_attempt(service,'main','a'*64,'local_model','synthetic-local-contract'):pass
    result=course_setup_costs(service,'main')
    assert result['groups'][0]['known_local_only']
    assert result['provider_confirmed_spend_usd'] is None


def test_rejection_does_not_approve_paid_alternative_and_attempt_is_visible(tmp_path,monkeypatch):
    from autotube.workflows import WorkflowError
    service,_=configured(tmp_path)
    config=service.config();config.budget.paid_operations_approved=False
    service.save_config(config.model_dump())
    monkeypatch.setattr(ProviderClient,'_post',lambda *a,**k:pytest.fail('No paid HTTP request authorized'))
    with pytest.raises(WorkflowError,match='not approved'):
        service.courses.propose('main',method='api')
    result=course_setup_costs(service,'main')
    assert result['groups'][0]['status']=='failed'
    assert result['groups'][0]['versions']==[]
    assert result['provider_receipt_absent'] and result['provider_confirmed_spend_usd'] is None
    assert result['workflow_reservation_usd']==0


def test_attempt_identity_cannot_relabel_old_operation_executor(tmp_path):
    service,_=configured(tmp_path)
    with proposal_attempt(service,'main','a'*64,'openai_compatible','original'):pass
    before=course_setup_costs(service,'main')
    with pytest.raises(ValueError,match='another executor'):
        with proposal_attempt(service,'main','a'*64,'local_model','replacement'):pass
    assert course_setup_costs(service,'main')==before


def test_legacy_reference_analysis_counted_once_by_owner_and_separate_from_production(tmp_path):
    service,_=configured(tmp_path);service.save_channel({'id':'second','name':'Second'})
    ledger=BudgetLedger(tmp_path)
    def add(digest,job,channel):
        row,_=ledger.reserve(request_hash=digest,job_id=job,scene_id=None,stage='reference_vision',provider='openai_compatible',model='synthetic',endpoint='fixture',amount_usd=.1,budget_usd=2,channel_id=channel)
        return row
    ref=add('vision','reference-vision:'+'a'*64,'main')
    add('render','render-job','main')
    add('second','autotube:course-'+'b'*64,'second')
    ledger.update(ref['operation_id'],status='succeeded',confirmed_micros=80000)
    with proposal_attempt(service,'main','c'*64,'openai_compatible','synthetic',ref['job_id']):pass
    with proposal_attempt(service,'main','d'*64,'openai_compatible','synthetic',ref['job_id']):pass
    result=course_setup_costs(service,'main')
    assert result['provider_operation_count']==1 and result['provider_confirmed_spend_usd']==.08
    assert len([row for row in result['groups'] if row['operations']])==1
    assert course_setup_costs(service,'second')['provider_operation_count']==1
    totals=ledger.summary(channel_id='main')
    assert totals['categories']['setup']['total_accounted_usd']==.08
    assert totals['categories']['production']['total_accounted_usd']==.1
