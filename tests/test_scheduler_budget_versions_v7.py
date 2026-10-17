"""Real API/SQLite scheduler forecast and consent; synthetic prices, no network."""
from copy import deepcopy
from datetime import datetime,timezone
from decimal import Decimal
import json
import socket

from fastapi.testclient import TestClient
import pytest

from autotube.config import LLMConfig,Production
from autotube.factual import FactualPolicy
from autotube.service import AutoTubeService
from autotube.story import demo_config
from autotube.budget_versions import project_saved,config_revision
from studio.api import create_app
from studio.budget import project_budget,load_scenario
from studio.cloud import BudgetLedger
from studio.providers import ProviderError
from test_factual_claims_v7 import source


def setup(tmp_path,monkeypatch,*,scope='payments',second=False,opening=False,month='2026-10',start='2026-10-31'):
    monkeypatch.setattr(socket,'create_connection',lambda *a,**kw:pytest.fail('Budget must never call a provider'))
    service=AutoTubeService(tmp_path,lambda _:pytest.fail('No job expected'),lambda:[],lambda _:None)
    config=service.config();config.editorial_review.enabled=True
    config.llm=LLMConfig(provider='openai_compatible',model='editorial-contract',base_url='https://openrouter.ai/api/v1')
    config.budget.paid_operations_approved=True;config.budget.monthly_limit_usd=100
    production=Production(story=demo_config().model_dump(),factual=FactualPolicy(source_mode='provided',sources=(source(),)))
    config.production=production;config.channels[0].production=production
    config.channels[0].timezone='UTC';config.channels[0].budget.limit_scope=scope
    config.channels[0].budget.monthly_limit_usd=100
    service.save_config(config.model_dump())
    if second:service.save_channel({'id':'second','name':'Second','timezone':'UTC','production':production.model_dump()})
    ids=['main','second'] if second else ['main']
    value={'month':month,'workspace_monthly_limit_usd':100,'channels':[{'channel_id':ident,'timezone':'UTC',
        'monthly_budget_usd':100,'budget_scope':{'payments':'cash_payment','operating':'operational','api':'api'}[scope],
        'billing_accounts':{'openai_compatible':'shared'},'formats':[{'format':'story','config':demo_config().model_dump(),
            'schedule':{'start_date':start,'weekdays':list(range(7))},'production_minutes_per_video':0,'power_watts':0,'electricity_usd_per_kwh':0}]} for ident in ids],
        'accounts':[{'account_id':'shared','provider':'openai_compatible','included_credit_usd':1,
            'monthly_credit_rollover':{'expires_after_months':1,'no_carry_cap':True,
                'effective_from':'2026-10-01','ongoing':True,'source':'Synthetic one-month allowance'},
            'api_access':True,'user_estimate':True}]}
    if opening:value['accounts'][0]['carryover_credits']=[{'id':'opening','amount_usd':'.1','opening_month':month,
        'available_on':start,'expires_on':'2026-12-31','source':'Synthetic dated opening'}]
    client=TestClient(create_app(tmp_path),headers={'X-Felinema':'1'})
    prepared=client.post('/api/autotube/budget/prepare-scenario',json=value)
    assert prepared.status_code==200,prepared.text
    response=client.post('/api/budget/scenarios',json={'name':'Scheduler version','scenario':prepared.json()['scenario']})
    assert response.status_code==200,response.text
    saved=response.json()
    for ident in ids:
        applied=client.post('/api/autotube/channels/'+ident+'/budget/apply-scenario',json={'scenario_id':saved['id']})
        assert applied.status_code==200,applied.text
    return service,client,saved


def frozen_now(monkeypatch,month='2026-11'):
    class Clock(datetime):
        @classmethod
        def now(cls,tz=None):return cls.fromisoformat(month+'-01T00:00:00+00:00').astimezone(tz or timezone.utc)
    monkeypatch.setattr('autotube.service.datetime',Clock)
    monkeypatch.setattr('autotube.budget_versions.datetime',Clock)


@pytest.mark.parametrize('opening',[False,True])
def test_real_api_next_month_matches_whole_chain_and_preserves_immutable_origin(tmp_path,monkeypatch,opening):
    service,client,saved=setup(tmp_path,monkeypatch,opening=opening)
    before=deepcopy(load_scenario(tmp_path,saved['id']))
    chain=project_budget(saved['scenario'],data_dir=tmp_path,months=2)
    response=client.get('/api/autotube/channels/main/budget?month=2026-11')
    assert response.status_code==200,response.text
    current=response.json();expected=chain['months'][1]['total']['cash_payment_usd']
    assert current['baseline']['prices_known'] and current['baseline']['cash_payment_monthly_usd']==expected==pytest.approx(2.55 if opening else 2.65)
    assert current['budget_projection']['origin_month']=='2026-10'
    assert current['budget_projection']['provider_balance_confirmed'] is False
    assert current['scenario']['accounts'][0]['carryover_credits'][0]['basis']=='forecast_projection'
    restarted=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    assert restarted.channel_forecast('main','2026-11')['forecast_hash']==current['forecast_hash']
    assert load_scenario(tmp_path,saved['id'])==before
    assert BudgetLedger(tmp_path).summary()['operation_count']==0


def test_shared_account_uses_both_actual_calendars_once(tmp_path,monkeypatch):
    service,client,saved=setup(tmp_path,monkeypatch,second=True)
    service.save_channel({'schedule':[{'weekday':0,'time':'12:00','kind':'custom'}]},'second')
    report=service.channel_forecast('main','2026-11')
    assert len(report['forecast']['accounts'])==1
    counts={row['channel_id']:row['new_productions'] for row in report['forecast']['channels']}
    assert counts=={'main':30,'second':5}
    # Origin consumed $.30, carried $.70; current two-channel total uses $5.25.
    assert report['forecast']['total']['cash_payment_usd']==pytest.approx(3.55)
    assert sum(Decimal(str(row['cash_payment_usd'])) for row in report['forecast']['channels'])==Decimal(str(report['forecast']['total']['cash_payment_usd']))
    assert service.channel_forecast('second','2026-11')['forecast']['total']==report['forecast']['total']


def test_unknown_rollover_and_out_of_horizon_never_reset_opening(tmp_path,monkeypatch):
    service,client,saved=setup(tmp_path,monkeypatch)
    unknown=deepcopy(saved);unknown['scenario']['accounts'][0]['monthly_credit_rollover']['source']=''
    with pytest.raises(ValueError,match='неизвестен'):project_saved(unknown,'2026-11',data_dir=tmp_path)
    for month in ['2026-09','2028-10']:
        with pytest.raises(ValueError,match='24'):service.channel_forecast('main',month)
    unknown=deepcopy(saved);unknown['scenario']['accounts'][0].update(annual_upfront_usd=12,annual_payment_due=False)
    with pytest.raises(ValueError,match='годовой'):project_saved(unknown,'2026-11',data_dir=tmp_path)


def test_same_scope_allowance_pauses_larger_month_without_rewriting_baseline(tmp_path,monkeypatch):
    service,client,saved=setup(tmp_path,monkeypatch,scope='api')
    october=service.channel_forecast('main','2026-10');accepted=service.accept_forecast('main',october['forecast_hash'],'2026-10')
    frozen_now(monkeypatch)
    config,channel=service.channel_config('main')
    assert accepted['accepted_scope']=='api' and accepted['accepted_amount_usd']==.15
    november=service.channel_forecast('main','2026-11')
    assert not november['consent']['within_allowed_range']
    assert november['consent']['permitted_usd']==pytest.approx(.1725)
    with pytest.raises(ValueError):service._economy_preflight(channel,config.production,scheduled=True,kind='custom')
    assert service.config().channels[0].budget.baseline==accepted
    assert BudgetLedger(tmp_path).summary()['operation_count']==0


def test_current_payment_growth_blocks_even_if_api_and_old_api_allowance_fit(tmp_path,monkeypatch):
    service,client,saved=setup(tmp_path,monkeypatch)
    report=service.channel_forecast('main','2026-11');accepted=service.accept_forecast('main',report['forecast_hash'],'2026-11')
    frozen_now(monkeypatch)
    # Fixed expense is changed only in a separately saved immutable version.
    changed=deepcopy(saved['scenario']);changed['channels'][0]['fixed_monthly_usd']=2
    new=client.post('/api/budget/scenarios',json={'name':'More expensive operation','scenario':changed}).json()
    service.apply_budget_scenario('main',new['id'])
    after=service.channel_forecast('main','2026-11')
    assert after['baseline']['monthly_usd']==report['baseline']['monthly_usd']
    assert after['baseline']['cash_payment_monthly_usd']>accepted['accepted_amount_usd']*1.15
    config,channel=service.channel_config('main')
    with pytest.raises(ValueError,match='Scheduled budget paused'):service._economy_preflight(channel,config.production,scheduled=True,kind='custom')
    assert BudgetLedger(tmp_path).summary()['operation_count']==0


def test_accepted_payment_forecast_continues_without_monthly_reacceptance(tmp_path,monkeypatch):
    service,client,saved=setup(tmp_path,monkeypatch)
    report=service.channel_forecast('main','2026-11');accepted=service.accept_forecast('main',report['forecast_hash'],'2026-11')
    frozen_now(monkeypatch)
    config,channel=service.channel_config('main')
    production,estimate,_=service._economy_preflight(channel,config.production,scheduled=True,kind='custom')
    assert estimate['budget_version']['consent']['within_allowed_range']
    assert estimate['budget_version']['scenario_id']==saved['id']
    assert service.config().channels[0].budget.baseline==accepted


def test_accept_cas_rejects_edit_after_actual_quote(tmp_path,monkeypatch):
    service,client,saved=setup(tmp_path,monkeypatch)
    report=service.channel_forecast('main','2026-11');original=service.channel_forecast
    def edited(*args,**kwargs):
        result=original(*args,**kwargs)
        service.save_channel({'name':'Concurrent edit'},'main')
        return result
    monkeypatch.setattr(service,'channel_forecast',edited)
    with pytest.raises(ValueError,match='Configuration changed'):service.accept_forecast('main',report['forecast_hash'],'2026-11')
    assert service.config().channels[0].budget.baseline is None


def reserve(ledger,episode,request='fixture'):
    return ledger.reserve(request_hash=request,job_id='autotube:'+episode['id'],scene_id=None,stage='fixture',provider='openai_compatible',
        model='fixture',endpoint='https://openrouter.ai',amount_usd=.01,budget_usd=1,channel_id='main')


def episode_with_proof(service,monkeypatch):
    frozen_now(monkeypatch)
    forecast=service.channel_forecast('main','2026-11');service.accept_forecast('main',forecast['forecast_hash'],'2026-11')
    config,channel=service.channel_config('main')
    _,estimate,_=service._economy_preflight(channel,config.production,scheduled=True,kind='custom')
    episode=service._insert_episode('main','2026-11-01T12:00:00+00:00','custom',config,config.production)
    frozen=json.loads(episode['config']);frozen['publish_policy']='scheduled';frozen['budget_version']=estimate['budget_version']
    with service.db() as db:db.execute('UPDATE episodes SET config=? WHERE id=?',(json.dumps(frozen),episode['id']))
    return service.episode(episode['id'])


def test_real_ledger_rechecks_changed_quote_before_first_reserve_and_submit(tmp_path,monkeypatch):
    service,client,saved=setup(tmp_path,monkeypatch);episode=episode_with_proof(service,monkeypatch);ledger=BudgetLedger(tmp_path)
    operation,_=reserve(ledger,episode)
    service.save_channel({'name':'Changed after quote'},'main')
    with pytest.raises(ProviderError,match='Настройки изменились'):ledger.claim_submission(operation['operation_id'])
    assert ledger.get('fixture')['status']=='reserved'
    with pytest.raises(ProviderError,match='Настройки изменились'):reserve(ledger,episode,'later')
    assert ledger.summary()['operation_count']==1
    assert ledger.get('fixture')['reservation_micros']==10000


def test_started_episode_keeps_frozen_budget_and_existing_unknown_charge(tmp_path,monkeypatch):
    service,client,saved=setup(tmp_path,monkeypatch);episode=episode_with_proof(service,monkeypatch);ledger=BudgetLedger(tmp_path)
    operation,_=reserve(ledger,episode);assert ledger.claim_submission(operation['operation_id'])
    service.save_channel({'name':'New future course profile'},'main')
    later,_=reserve(ledger,episode,'later')
    assert later['reservation_micros']==10000
    assert ledger.get('fixture')['status']=='submitting'
    assert ledger.summary()['operation_count']==2
