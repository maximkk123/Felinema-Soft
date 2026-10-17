"""Synthetic tariffs only: exact arithmetic is not provider settlement proof."""
from copy import deepcopy
from decimal import Decimal

import pytest

from studio.budget import AccountPlan,calculate_budget,project_budget


def scenario(*,days=('2026-10-01','2026-10-01'),units=(8,8),account=None):
    return {'month':'2026-10','channels':[
        {'channel_id':str(i),'billing_accounts':{'fal':'shared'},'formats':[{
            'id':'main','config':{'fixture_units':units[i]},'schedule':{'start_date':day,'stop_date':day},
            'production_minutes_per_video':0,'power_watts':0,'electricity_usd_per_kwh':0}]} for i,day in enumerate(days)],
        'accounts':[{'account_id':'shared','provider':'fal','name':'Synthetic fixture',
            'source':'Synthetic plan, not an official tariff or invoice','user_estimate':True,**(account or {})}]}


@pytest.fixture(autouse=True)
def synthetic_quote(monkeypatch):
    def quote(config,*args,**kwargs):
        units=config.get('fixture_units',8)
        return {'stages':[{'stage':'image','provider':'fal','model':'model-A','units':units,'unit':config.get('fixture_unit','image'),
            'estimated_usd':float(Decimal(str(units or 8))/10),'price_verified':True}],
            'subtotal':float(Decimal(str(units or 8))/10),'total':float(Decimal(str(units or 8))/10),'prices_verified':True}
    monkeypatch.setattr('studio.budget.video_estimate',quote)


def rate(**changes):
    return {'model_id':'model-A','unit':'image','quantity':1,
            'bands':[{'up_to':5,'price_usd':'.10'},{'up_to':None,'price_usd':'.05'}],**changes}


def credit(id,amount,**changes):
    return {'id':id,'amount_usd':amount,'opening_month':'2026-10','available_on':'2026-09-01',
        'expires_on':'2026-11-30','source':'Synthetic opening remainder',**changes}


def test_tiers_apply_after_shared_included_units_once_and_are_order_independent(tmp_path):
    value=scenario(account={'monthly_fee_usd':5,'included_units':{'model-A':4},'graduated_rates':[rate()]})
    original=deepcopy(value)
    result=calculate_budget(value,data_dir=tmp_path);account=result['accounts'][0]
    assert account['usage_equivalent_usd']==1.6 and account['included_used_usd']==.4
    assert account['metered_consumption_usd']==.85 and account['cash_payment_usd']==5.85
    assert account['plan_pricing']['priced_after_unit_quota_usd']=='0.850'
    assert sum(Decimal(str(row['allocation']['metered_usd'])) for row in result['channels'])==Decimal('.85')
    assert sum(Decimal(str(row['allocation']['cash_payment_usd'])) for row in result['channels'])==Decimal('5.85')
    value['channels'].reverse()
    assert calculate_budget(value,data_dir=tmp_path)['accounts']==result['accounts']
    value['channels'].reverse();assert value==original


def test_opening_credits_expire_and_conserve_value_with_fifo_and_distinct_cash(tmp_path):
    value=scenario(units=(2,8),account={'carryover_credits':[
        credit('later','.5',expires_on='2026-12-31'),credit('earlier','.3',expires_on='2026-10-01'),
        credit('paid','.4',origin='prepaid'),credit('expired','.7',expires_on='2026-09-30')]})
    before=deepcopy(value)
    account=calculate_budget(value,data_dir=tmp_path)['accounts'][0]
    assert account['included_used_usd']==.8 and account['metered_consumption_usd']==.2
    assert account['prepaid_used_usd']==.2 and account['cash_payment_usd']==0
    flows={row['id']:row for row in account['plan_pricing']['credit_flow']}
    assert Decimal(flows['earlier']['used_usd'])==Decimal('.3')
    assert Decimal(flows['expired']['expired_usd'])==Decimal('.7')
    assert Decimal(flows['paid']['remaining_usd'])==Decimal('.2')
    for flow in flows.values():
        assert Decimal(flow['opening_usd'])==sum(Decimal(flow[key]) for key in ('used_usd','expired_usd','remaining_usd'))
    assert calculate_budget(value,data_dir=tmp_path)['accounts'][0]==account and value==before


@pytest.mark.parametrize('field,value', [('fixture_units',None),('fixture_unit','second')])
def test_unknown_or_mismatched_units_never_become_zero_tier_price(tmp_path,field,value):
    data=scenario(account={'graduated_rates':[rate()]});data['channels'][0]['formats'][0]['config'][field]=value
    result=calculate_budget(data,data_dir=tmp_path)
    assert not result['prices_known'] and result['accounts'][0]['cash_payment_usd'] is None
    assert result['accounts'][0]['plan_pricing']['priced_after_unit_quota_usd'] is None


def test_finite_last_band_without_remaining_rate_is_unknown(tmp_path):
    value=scenario(account={'graduated_rates':[rate(bands=[{'up_to':5,'price_usd':'.1'}])]})
    result=calculate_budget(value,data_dir=tmp_path)
    assert not result['accounts'][0]['known'] and result['total']['cash_payment_usd'] is None
    assert any('ставка остатка неизвестна' in row for row in result['warnings'])


def test_previous_month_opening_credit_is_not_reissued_without_projection_chain(tmp_path):
    value=scenario(account={'carryover_credits':[credit('carry','1',opening_month='2026-09')]})
    result=calculate_budget(value,data_dir=tmp_path)
    assert not result['accounts'][0]['known'] and result['accounts'][0]['remaining_prepaid_usd'] is None
    assert result['accounts'][0]['plan_pricing']['credit_flow'][0]['remaining_usd'] is None


def test_timezone_ambiguity_at_credit_expiry_is_unknown_not_assumed_covered(tmp_path):
    value=scenario(days=('2026-10-15',),units=(8,),account={'carryover_credits':[credit('expires','.8',expires_on='2026-10-15')]})
    value['channels'][0]['timezone']='America/Los_Angeles'
    result=calculate_budget(value,data_dir=tmp_path)
    assert not result['accounts'][0]['known'] and result['accounts'][0]['included_used_usd'] is None
    assert any('неоднозначна' in warning for warning in result['warnings'])


@pytest.mark.parametrize('bands',[
    [{'up_to':5,'price_usd':1},{'up_to':5,'price_usd':2}],
    [{'up_to':None,'price_usd':1},{'up_to':10,'price_usd':2}],
    [{'up_to':0,'price_usd':1}], [{'up_to':None,'price_usd':-1}],
])
def test_invalid_tier_boundaries_and_prices_are_rejected(bands):
    with pytest.raises(ValueError):AccountPlan(account_id='shared',provider='fal',graduated_rates=[rate(bands=bands)])


def test_projection_consumes_opening_once_and_rolls_exact_remaining_through_months(tmp_path):
    value=scenario(days=('2026-10-01',),units=(1,),account={'carryover_credits':[credit('carried','.6')]})
    value['channels'][0]['formats'][0]['schedule']={'weekdays':[0]}
    original=deepcopy(value)
    chain=project_budget(value,data_dir=tmp_path,months=2)
    assert chain['complete'] and chain['no_paid_requests'] and not chain['source_balance_mutated']
    october,november=[month['accounts'][0] for month in chain['months']]
    assert october['cash_payment_usd']==0 and november['cash_payment_usd']==.3
    assert Decimal(october['plan_pricing']['credit_flow'][0]['remaining_usd'])==Decimal('.2')
    next_flow=november['plan_pricing']['credit_flow'][0]
    assert Decimal(next_flow['opening_usd'])==Decimal('.2') and next_flow['basis']=='forecast_projection'
    assert value==original
    assert [m['accounts'] for m in project_budget(value,data_dir=tmp_path,months=2)['months']]==[m['accounts'] for m in chain['months']]


def test_expiry_removes_unused_opening_before_next_month_and_never_recreates_it(tmp_path):
    value=scenario(days=('2026-10-01',),units=(1,),account={'carryover_credits':[credit('expires','.6',expires_on='2026-10-31')]})
    value['channels'][0]['formats'][0]['schedule']={'weekdays':[0]}
    chain=project_budget(value,data_dir=tmp_path,months=2)
    october,november=[month['accounts'][0] for month in chain['months']]
    assert Decimal(october['plan_pricing']['credit_flow'][0]['expired_usd'])==Decimal('.2')
    assert november['cash_payment_usd']==.5
    assert Decimal(november['plan_pricing']['credit_flow'][0]['opening_usd'])==0


def test_minimum_topup_forecast_remainder_carries_without_repurchase(tmp_path):
    value=scenario(days=('2026-10-01',),units=(1,),account={'minimum_topup_usd':1,'prepaid_never_expires':True})
    value['channels'][0]['formats'][0]['schedule']={'weekdays':[0]}
    chain=project_budget(value,data_dir=tmp_path,months=2)
    october,november=[month['accounts'][0] for month in chain['months']]
    assert october['cash_payment_usd']==1 and november['cash_payment_usd']==0
    flow=november['plan_pricing']['credit_flow'][0]
    assert flow['basis']=='forecast_projection' and Decimal(flow['opening_usd'])==Decimal('.6')
    assert Decimal(flow['remaining_usd'])==Decimal('.1')


def test_subscription_and_topup_share_one_micro_rounding(tmp_path):
    value=scenario(account={'monthly_fee_usd':.0000003,'graduated_rates':[rate(bands=[{'up_to':None,'price_usd':'.00000003'}])]})
    result=calculate_budget(value,data_dir=tmp_path)
    account=result['accounts'][0]
    assert account['cash_payment_usd']==.000001
    assert result['total']['operational_usd']==.000001
    assert sum(Decimal(str(row['cash_payment_usd'])) for row in account['allocated_to_channels'].values())==Decimal('.000001')


def test_annual_renewal_unknown_stops_projection_instead_of_zero_future_payment(tmp_path):
    value=scenario(account={'annual_upfront_usd':120,'annual_payment_due':False})
    chain=project_budget(value,data_dir=tmp_path,months=2)
    assert not chain['complete'] and len(chain['months'])==1 and chain['projected_next_scenario'] is None
    assert any('годовой предоплаты неизвестна' in item for item in chain['blockers'])


def test_known_annual_payment_renews_at_twelve_months_without_charging_every_month(tmp_path):
    value=scenario(days=('2026-10-01',),units=(1,),account={'annual_upfront_usd':120,'annual_payment_due':True})
    chain=project_budget(value,data_dir=tmp_path,months=13)
    assert chain['complete']
    payments=[row['accounts'][0]['cash_payment_usd'] for row in chain['months']]
    assert payments[0]==120.1 and payments[1:12]==[0]*11 and payments[12]==120


def test_unknown_expiry_is_distinct_from_explicit_nonexpiring_credit(tmp_path):
    value=scenario(account={'carryover_credits':[credit('unknown','2',expires_on=None)]})
    assert calculate_budget(value,data_dir=tmp_path)['accounts'][0]['cash_payment_usd'] is None
    value['accounts'][0]['carryover_credits'][0]['never_expires']=True
    assert calculate_budget(value,data_dir=tmp_path)['accounts'][0]['cash_payment_usd']==0


def test_topup_with_unknown_expiry_does_not_become_free_next_month(tmp_path):
    value=scenario(days=('2026-10-01',),units=(1,),account={'minimum_topup_usd':1})
    value['channels'][0]['formats'][0]['schedule']={'weekdays':[0]}
    chain=project_budget(value,data_dir=tmp_path,months=2)
    assert not chain['complete'] and chain['months'][0]['accounts'][0]['cash_payment_usd']==1
    assert chain['months'][1]['accounts'][0]['cash_payment_usd'] is None


def test_prepaid_only_unknown_expiry_is_consistent_in_calculation_and_projection(tmp_path):
    value=scenario(days=('2026-10-01',),units=(1,),account={'prepaid_balance_usd':1})
    direct=calculate_budget(value,data_dir=tmp_path)
    projected=project_budget(value,data_dir=tmp_path,months=1)
    assert not direct['accounts'][0]['known'] and direct['accounts'][0]['cash_payment_usd'] is None
    assert not projected['months'][0]['accounts'][0]['known']
    value['accounts'][0]['prepaid_never_expires']=True
    assert calculate_budget(value,data_dir=tmp_path)['accounts'][0]['cash_payment_usd']==0


def test_decimal_retry_units_do_not_create_phantom_paid_microdollar(tmp_path):
    value=scenario(days=('2026-10-01',),units=(.1,),account={'included_units':{'model-A':.11},
        'graduated_rates':[rate(bands=[{'up_to':None,'price_usd':'.1'}])]})
    value['channels'][0]['formats'][0]['expected_paid_retries']=.1
    account=calculate_budget(value,data_dir=tmp_path)['accounts'][0]
    assert account['cash_payment_usd']==0
    assert Decimal(account['plan_pricing']['tier_usage'][0]['charged_units'])==0


def test_premium_tariff_raises_all_hard_forecast_limits_even_with_free_credits(tmp_path):
    value=scenario(days=('2026-10-01',),units=(8,),account={'included_units':{'model-A':100},
        'graduated_rates':[rate(bands=[{'up_to':None,'price_usd':'1'}])]})
    value['workspace_monthly_limit_usd']=1
    value['channels'][0]['monthly_budget_usd']=1
    value['channels'][0]['formats'][0]['per_video_budget_usd']=1
    result=calculate_budget(value,data_dir=tmp_path);channel=result['channels'][0]
    assert result['accounts'][0]['cash_payment_usd']==0
    assert result['total']['conservative_api_usd']==8
    assert not result['workspace_within_limit'] and not channel['within_budget'] and not channel['per_video_limits_satisfied']
    assert channel['formats'][0]['per_video']['uncredited_plan_conservative_usd']==8


def test_premium_preserves_margin_retries_and_individual_productions(tmp_path,monkeypatch):
    def quote(*a,**k):return {'stages':[{'stage':'image','provider':'fal','model':'model-A','units':1,'unit':'image',
        'estimated_usd':.1,'price_verified':True}],'subtotal':.1,'total':.15,'prices_verified':True}
    monkeypatch.setattr('studio.budget.video_estimate',quote)
    value=scenario(days=('2026-10-01',),units=(1,),account={'graduated_rates':[rate(bands=[{'up_to':1,'price_usd':'1'},{'up_to':None,'price_usd':'.2'}])]})
    plan=value['channels'][0]['formats'][0];plan['schedule']['videos_per_day']=2;plan['expected_paid_retries']=1;plan['per_video_budget_usd']=.5
    result=calculate_budget(value,data_dir=tmp_path);channel=result['channels'][0]
    assert result['total']['api_usage_usd']==1.6 and result['total']['conservative_api_usd']==2.4
    assert channel['formats'][0]['per_video']['uncredited_plan_conservative_usd']==.9
    assert not channel['per_video_limits_satisfied']


def test_projection_capacity_does_not_return_an_invalid_or_truncated_scenario(tmp_path):
    value=scenario(days=('2026-10-01',),units=(1,),account={'minimum_topup_usd':1,'prepaid_never_expires':True,
        'carryover_credits':[credit(str(i),0) for i in range(200)]})
    original=deepcopy(value);chain=project_budget(value,data_dir=tmp_path,months=2)
    assert not chain['complete'] and chain['projected_next_scenario'] is None
    assert chain['blocked_accounts']==['shared'] and any('200' in reason for reason in chain['blockers'])
    assert value==original


def test_eligible_models_share_fifo_in_stable_order_without_input_order_effect(tmp_path,monkeypatch):
    def quote(config,*a,**k):return {'stages':[{'stage':'image','provider':'fal','model':config['model'],
        'units':1,'unit':'image','estimated_usd':.3,'price_verified':True}],'subtotal':.3,'total':.3,'prices_verified':True}
    monkeypatch.setattr('studio.budget.video_estimate',quote)
    value=scenario(account={'carryover_credits':[credit('both','.4',eligible_models=['A','B']),credit('A-only','.2',eligible_models=['A'])]})
    for i,c in enumerate(value['channels']):c['formats'][0]['config']['model']='AB'[i]
    result=calculate_budget(value,data_dir=tmp_path)['accounts'][0]
    value['channels'].reverse()
    assert calculate_budget(value,data_dir=tmp_path)['accounts'][0]==result
    assert result['cash_payment_usd']==0
    assert [event['model'] for event in result['plan_pricing']['allocation_order']]==['A','B']
    for flow in result['plan_pricing']['credit_flow']:
        assert Decimal(flow['opening_usd'])==sum(Decimal(flow[k]) for k in ('used_usd','expired_usd','remaining_usd'))


def test_remaining_calendar_reconciliation_uses_premium_and_unknown_plan_costs(tmp_path):
    from datetime import datetime,timezone
    from studio.budget import BudgetScenario,reconcile_forecast
    value=scenario(days=('2026-10-30',),units=(8,),account={'graduated_rates':[rate(bands=[{'up_to':None,'price_usd':'1'}])]})
    value['workspace_monthly_limit_usd']=1;value['channels'][0]['monthly_budget_usd']=1
    result=calculate_budget(value,data_dir=tmp_path)
    actual=reconcile_forecast(BudgetScenario.model_validate(value),result['channels'],data_dir=tmp_path,as_of=datetime(2026,10,17,tzinfo=timezone.utc))
    assert actual['end_of_month_accounted_api_usd']==8 and not actual['within_workspace_api_limit']
    value['accounts'][0]['graduated_rates'][0]['unit']='unknown'
    unknown=calculate_budget(value,data_dir=tmp_path)
    actual=reconcile_forecast(BudgetScenario.model_validate(value),unknown['channels'],data_dir=tmp_path,as_of=datetime(2026,10,17,tzinfo=timezone.utc))
    assert actual['end_of_month_accounted_api_usd'] is None and not actual['within_workspace_api_limit']


def test_real_projection_api_is_pure_and_validates_input(tmp_path):
    from fastapi.testclient import TestClient
    from studio.api import create_app
    from studio.cloud import BudgetLedger
    from studio.store import Store
    client=TestClient(create_app(tmp_path),headers={'X-Felinema':'1'})
    value=scenario(account={'carryover_credits':[credit('opening','2')]})
    saved=client.post('/api/budget/scenarios',json={'name':'Synthetic only','scenario':value})
    assert saved.status_code==200
    before=Store(tmp_path).setting('budget_scenarios')
    response=client.post('/api/budget/projection',json={'scenario':value,'months':2})
    assert response.status_code==200 and response.json()['complete']
    assert Store(tmp_path).setting('budget_scenarios')==before
    with BudgetLedger(tmp_path).connect() as db:assert db.execute('SELECT COUNT(*) FROM operations').fetchone()[0]==0
    for payload in ({'scenario':value,'months':True},{'scenario':value,'months':25},{'scenario':value,'purchase':True}):
        assert client.post('/api/budget/projection',json=payload).status_code==400
    value['accounts'][0]['billing_timezone']='Unknown/Billing-Zone'
    rejected=client.post('/api/budget/projection',json={'scenario':value})
    assert rejected.status_code==422 and 'Неизвестный часовой пояс' in rejected.text
