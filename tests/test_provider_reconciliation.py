"""Real SQLite reconciliation: operations, episode reserves and calendar slots."""
import json
import sqlite3
from datetime import datetime, timezone

import pytest

from studio.budget import calculate_budget
from studio.cloud import BudgetLedger


class FixedDatetime(datetime):
    @classmethod
    def now(cls, tz=None):
        value=cls(2026,10,14,12,tzinfo=timezone.utc)
        return value.astimezone(tz) if tz else value.replace(tzinfo=None)


@pytest.fixture
def history(tmp_path,monkeypatch):
    monkeypatch.setattr('studio.budget.datetime',FixedDatetime)
    monkeypatch.setattr('studio.budget.video_estimate',lambda *a,**kw:{
        'stages':[], 'total':1.15,'subtotal':1.,'prices_verified':True,
        'target_duration_seconds':60,'image_count':0,'generated_animation_seconds':0})
    path=tmp_path/'autotube'/'state.sqlite3';path.parent.mkdir()
    with sqlite3.connect(path) as db:
        db.executescript('''
            CREATE TABLE episodes(id TEXT PRIMARY KEY,channel TEXT,slot TEXT,format TEXT,state TEXT,job_id TEXT,config TEXT);
            CREATE TABLE budget(channel TEXT,month TEXT,amount REAL,label TEXT);
        ''')
    ledger=BudgetLedger(tmp_path)
    def add(ident,slot,state='ready',*,job=None,cost=None,reserve=None,channel='A',format='story',policy='scheduled',ledger_channel=True):
        with sqlite3.connect(path) as db:
            db.execute('INSERT INTO episodes VALUES (?,?,?,?,?,?,?)',(ident,channel,slot,format,state,job,json.dumps({'publish_policy':policy})))
            if reserve is not None:db.execute('INSERT INTO budget VALUES (?,?,?,?)',(channel,'2026-10',reserve,'episode:'+ident))
        if cost is not None:
            item,_=ledger.reserve(request_hash=ident,job_id=job or 'autotube:'+ident,scene_id=None,stage='test',provider='mock',model='mock',endpoint='none',amount_usd=cost,budget_usd=2,channel_id=channel if ledger_channel else None)
            if state=='ready':ledger.update(item['operation_id'],status='succeeded',confirmed_micros=round(cost*1e6))
            else:ledger.update(item['operation_id'],status='outcome_unknown')
            with ledger.connect() as db:db.execute("UPDATE operations SET month='2026-10' WHERE operation_id=?",(item['operation_id'],))
    return add,path


def scenario(**schedule):
    return {'month':'2026-10','channels':[{'channel_id':'A','formats':[{'schedule':{'start_date':'2026-10-15','stop_date':'2026-10-17',**schedule}}]}]}


def test_actual_completed_inflight_manual_and_future_are_counted_once(tmp_path,history):
    add,_=history
    add('finished','2026-10-15T15:00:00+00:00',job='render-finished',cost=.4,reserve=1.15)
    add('active','2026-10-16T15:00:00+00:00','running',job='render-active',cost=.2,reserve=1.15)
    add('unstarted','2026-10-17T15:00:00+00:00','queued')
    add('manual','manual:abc',job='manual-render',cost=.1,policy='never')
    result=calculate_budget(scenario(),data_dir=tmp_path)
    row=result['channels'][0]['reconciliation'];rec=result['reconciliation']
    assert result['total']['new_productions']==3 # unchanged what-if baseline
    assert row['matched_completed_productions']==1
    assert row['matched_inflight_productions']==1
    assert row['remaining_productions']==1
    assert row['actual']['total_accounted_usd']==.7
    assert row['remaining_episode_commitments_usd']==.95
    assert row['remaining_schedule_estimate_usd']==1.15
    assert rec['end_of_month_accounted_api_usd']==2.8
    assert rec['actual']['unknown_operations']
    assert not rec['billing_reconciled'] and not rec['cash_payment_reconciled']


def test_ready_stock_and_scenario_tests_use_exact_episode_links(tmp_path,history):
    add,_=history
    add('stock','2026-10-15T15:00:00+00:00',job='render-stock',cost=.4,reserve=1.15)
    add('planned-test','test:scenario:saved-1:0',job='render-test',cost=.3,reserve=1.15,policy='never')
    add('unrelated-test','test:other',cost=.1,policy='never')
    value=scenario(ready_stock=1,test_videos=2)
    value['channels'][0].update(scenario_id='saved-1',ready_episode_ids=['stock'])
    result=calculate_budget(value,data_dir=tmp_path)
    row=result['channels'][0]['reconciliation']
    assert result['total']['new_productions']==4
    assert row['linked_ready_stock_productions']==1
    assert row['matched_completed_productions']==1 # saved test, stock already removed once
    assert row['remaining_productions']==3 # two ordinary + one saved scenario test
    assert row['end_of_month_accounted_api_usd']==4.25 # .8 fact + 3*1.15


def test_elapsed_days_and_channel_local_dates_are_respected(tmp_path,history):
    add,_=history
    add('local-slot','2026-10-16T01:00:00+00:00',job='render-local',cost=.4)
    value=scenario(start_date='2026-10-12',stop_date='2026-10-16')
    value['channels'][0]['timezone']='America/Los_Angeles'
    row=calculate_budget(value,data_dir=tmp_path)['channels'][0]['reconciliation']
    assert row['elapsed_unoccupied_productions']==2
    assert row['matched_completed_productions']==1
    assert row['remaining_productions']==2 # today Oct14 and Oct16; local Oct15 consumed
    assert row['end_of_month_accounted_api_usd']==2.7


def test_legacy_unassigned_operations_and_confirmed_zero_not_double_reserved(tmp_path,history):
    add,_=history
    add('legacy','2026-10-15T12:00:00+00:00',job='old-job',cost=.4,reserve=1.15,ledger_channel=False)
    add('zero','2026-10-16T12:00:00+00:00',job='free-job',cost=0,reserve=1.15)
    row=calculate_budget(scenario(),data_dir=tmp_path)['channels'][0]['reconciliation']
    assert row['actual']['legacy_linked_unassigned_usd']==.4
    assert row['actual']['total_accounted_usd']==.4
    assert row['legacy_unreconciled_commitments_usd']==0
    assert row['remaining_productions']==1
    assert row['end_of_month_accounted_api_usd']==1.55


def test_two_format_plans_cannot_consume_same_episode_twice(tmp_path,history):
    add,_=history
    add('first','2026-10-15T12:00:00+00:00',job='render',cost=.4)
    value=scenario(stop_date='2026-10-15')
    value['channels'][0]['formats'] += [{'id':'second','schedule':{'start_date':'2026-10-15','stop_date':'2026-10-15'}}]
    row=calculate_budget(value,data_dir=tmp_path)['channels'][0]['reconciliation']
    assert row['matched_completed_productions']==1
    assert row['remaining_productions']==1
    assert row['end_of_month_accounted_api_usd']==1.55


def test_unlinked_stock_with_completed_history_does_not_claim_exact_total(tmp_path,history):
    add,_=history
    add('ready','2026-10-15T12:00:00+00:00',job='render',cost=.4)
    result=calculate_budget(scenario(ready_stock=1),data_dir=tmp_path)
    assert result['total']['new_productions']==2
    assert result['reconciliation']['end_of_month_accounted_api_usd'] is None


def test_history_schema_error_is_explicit_not_zero_actual(tmp_path,history):
    _,path=history
    with sqlite3.connect(path) as db:db.execute('DROP TABLE budget')
    result=calculate_budget(scenario(),data_dir=tmp_path)
    assert result['reconciliation']['available'] is False
    assert 'reason' in result['reconciliation']


def test_expired_scenario_does_not_forecast_catchup_or_new_tests(tmp_path,history):
    result=calculate_budget(scenario(start_date='2026-10-01',stop_date='2026-10-02',test_videos=2),data_dir=tmp_path)
    row=result['channels'][0]['reconciliation']
    assert result['total']['new_productions']==4
    assert row['elapsed_unoccupied_productions']==4
    assert row['remaining_productions']==0
    assert row['end_of_month_accounted_api_usd']==0
