"""Real calendar/account calculator; explicit synthetic entitlement, no HTTP."""
from copy import deepcopy
from decimal import Decimal

import pytest

from autotube.story import demo_config
from studio.budget import AccountPlan,calculate_budget,project_budget
from studio.cloud import BudgetLedger


def scenario(*,start='2026-10-31',cost=.1,policy=None):
    return {'month':'2026-10','channels':[{'channel_id':'main','billing_accounts':{'fal':'shared'},'formats':[{
        'id':'main','config':demo_config().model_dump(),'schedule':{'start_date':start},
        'supplementary_stages':[{'stage':'synthetic-usage','provider':'fal','model':'model-A','unit':'image','units':1,
            'estimated_usd':cost,'price_verified':True,'price_status':'synthetic_fixture'}],
        'production_minutes_per_video':0,'power_watts':0,'electricity_usd_per_kwh':0}]}],
        'accounts':[{'account_id':'shared','provider':'fal','name':'Synthetic rollover','included_credit_usd':1,
            'monthly_credit_rollover':{'effective_from':'2026-10-01','ongoing':True}|(policy if policy is not None else {'expires_after_months':1,'no_carry_cap':True,'source':'Synthetic explicit one-month rollover'})}]}


def conservation(flow):
    assert Decimal(flow['opening_usd'])==sum(Decimal(flow[key]) for key in ('used_usd','expired_usd','remaining_usd'))
    if 'cap_forfeited_usd' in flow:assert Decimal(flow['cap_forfeited_usd'])<=Decimal(flow['expired_usd'])


def test_explicit_monthly_entitlement_carries_once_and_refines_next_month_cash(tmp_path):
    value=scenario();before=deepcopy(value)
    report=project_budget(value,data_dir=tmp_path,months=2)
    assert report['complete'] and value==before
    assert [month['accounts'][0]['cash_payment_usd'] for month in report['months']]==[0,1.1]
    first=report['months'][0]['accounts'][0]['plan_pricing']['monthly_credit_flow']
    assert Decimal(first['remaining_usd'])==Decimal('.9') and first['expires_on']=='2026-11-30'
    for month in report['months']:
        detail=month['accounts'][0]['plan_pricing'];conservation(detail['monthly_credit_flow'])
        for flow in detail['credit_flow']:conservation(flow)
    repeated=project_budget(value,data_dir=tmp_path,months=2)
    assert repeated['projected_next_scenario']==report['projected_next_scenario']
    assert [month['accounts'] for month in repeated['months']]==[month['accounts'] for month in report['months']]
    assert [month['total'] for month in repeated['months']]==[month['total'] for month in report['months']]
    assert BudgetLedger(tmp_path).summary()['operation_count']==0
    legacy=deepcopy(value);legacy['accounts'][0]['monthly_credit_rollover']=None
    assert project_budget(legacy,data_dir=tmp_path,months=2)['months'][1]['accounts'][0]['cash_payment_usd']==2


def test_fixed_grant_expiry_never_renews_during_month_chain(tmp_path):
    report=project_budget(scenario(start='2026-10-01',cost=.01),data_dir=tmp_path,months=3)
    assert report['complete']
    second=report['months'][1]['accounts'][0]['plan_pricing']
    october=next(row for row in second['credit_flow'] if row['id']=='forecast:2026-10:monthly-included')
    assert october['expires_on']=='2026-11-30'
    assert Decimal(october['used_usd'])==Decimal('.3') and Decimal(october['expired_usd'])==Decimal('.39')
    assert Decimal(second['monthly_credit_flow']['used_usd'])==0
    third=report['months'][2]['accounts'][0]['plan_pricing']
    old=next(row for row in third['credit_flow'] if row['id']=='forecast:2026-10:monthly-included')
    assert old['expires_on']=='2026-11-30' and Decimal(old['opening_usd'])==0
    for month in report['months']:
        detail=month['accounts'][0]['plan_pricing'];conservation(detail['monthly_credit_flow'])
        for flow in detail['credit_flow']:conservation(flow)


def test_per_grant_cap_forfeits_excess_once_and_keeps_exact_microfractions(tmp_path):
    value=scenario(cost=.0000001,policy={'expires_after_months':2,'max_per_grant_usd':'.99999985','source':'Synthetic cap, not invoice'})
    first=project_budget(value,data_dir=tmp_path,months=1)
    assert first['complete']
    flow=first['months'][0]['accounts'][0]['plan_pricing']['monthly_credit_flow']
    assert Decimal(flow['cap_forfeited_usd'])==Decimal('.00000005')
    assert Decimal(flow['remaining_usd'])==Decimal('.99999985');conservation(flow)
    next_state=first['projected_next_scenario']
    carry=next_state['accounts'][0]['carryover_credits'][0]
    assert Decimal(carry['amount_usd'])==Decimal('.99999985') and carry['expires_on']=='2026-12-31'
    assert carry['basis']=='forecast_projection' and carry['origin']=='included'
    # Display rounding is never converted back into a minted balance.
    assert Decimal(carry['amount_usd'])!=Decimal('1')


@pytest.mark.parametrize('policy',[{}, {'expires_after_months':1,'source':'Synthetic but missing cap'},
    {'no_carry_cap':True,'source':'Synthetic but missing expiry'},
    {'expires_after_months':1,'no_carry_cap':True,'source':'Missing effective start','effective_from':None},
    {'expires_after_months':1,'no_carry_cap':True,'source':'Missing effective end','ongoing':False}, {'expires_after_months':1,'no_carry_cap':True,'source':''}])
def test_unknown_entitlement_stops_direct_and_sequential_calculation(tmp_path,policy):
    value=scenario(policy=policy)
    direct=calculate_budget(value,data_dir=tmp_path)
    assert not direct['prices_known'] and direct['accounts'][0]['cash_payment_usd'] is None
    report=project_budget(value,data_dir=tmp_path,months=2)
    assert not report['complete'] and report['projected_next_scenario'] is None
    assert len(report['months'])==1 and report['blocked_accounts']==['shared']


def test_shared_models_fifo_and_permanent_channel_order_are_deterministic(tmp_path):
    value=scenario();channel=deepcopy(value['channels'][0]);channel['channel_id']='aaa';channel['formats'][0]['supplementary_stages'][0]['model']='model-B'
    value['channels'].append(channel);value['accounts'][0]['eligible_models']=['model-A']
    before=deepcopy(value);one=project_budget(value,data_dir=tmp_path,months=2)
    value['channels'].reverse();two=project_budget(value,data_dir=tmp_path,months=2)
    assert [row['accounts'] for row in one['months']]==[row['accounts'] for row in two['months']]
    for report in one['months']:
        account=report['accounts'][0]
        assert sum(Decimal(str(ch['allocation']['cash_payment_usd'])) for ch in report['channels'])==Decimal(str(account['cash_payment_usd']))
    # Noneligible model B pays 30*$0.1; model A pays $1.1 after its own shared credits.
    assert one['months'][1]['accounts'][0]['cash_payment_usd']==4.1
    carry=one['months'][1]['accounts'][0]['plan_pricing']['credit_flow'][0]
    assert Decimal(carry['used_usd'])==Decimal('.9')
    assert value['accounts']==before['accounts']


def test_existing_absolute_expiry_and_timezone_are_not_overridden_by_entitlement(tmp_path):
    value=scenario();value['accounts'][0]['included_expires']='2026-10-31'
    report=project_budget(value,data_dir=tmp_path,months=1)
    assert report['complete'] and report['projected_next_scenario']['accounts'][0]['carryover_credits']==[]
    flow=report['months'][0]['accounts'][0]['plan_pricing']['monthly_credit_flow']
    assert flow['expires_on']=='2026-10-31' and Decimal(flow['expired_usd'])==Decimal('.9')
    value=scenario();value['channels'][0]['timezone']='America/Los_Angeles'
    unknown=project_budget(value,data_dir=tmp_path,months=2)
    assert not unknown['complete'] and unknown['projected_next_scenario'] is None


def test_no_unit_conversion_or_contradictory_cap_entitlement():
    for patch in ({'included_model_units':[{'model_id':'A','unit':'input_token','units':1}]},
                  {'monthly_credit_rollover':{'expires_after_months':1,'max_per_grant_usd':1,'no_carry_cap':True}}):
        value=scenario()['accounts'][0]|patch
        with pytest.raises(ValueError):AccountPlan.model_validate(value)


def test_zero_cap_is_known_zero_rollover_not_unknown(tmp_path):
    value=scenario(policy={'expires_after_months':1,'max_per_grant_usd':0,'source':'Synthetic zero rollover cap'})
    report=project_budget(value,data_dir=tmp_path,months=2)
    assert report['complete'] and report['months'][1]['accounts'][0]['cash_payment_usd']==2
    flow=report['months'][0]['accounts'][0]['plan_pricing']['monthly_credit_flow']
    assert Decimal(flow['cap_forfeited_usd'])==Decimal('.9') and Decimal(flow['remaining_usd'])==0
    conservation(flow)


def test_entitlement_dates_apply_to_grant_not_consumption_and_preserve_earned_credit(tmp_path):
    value=scenario(policy={'effective_from':'2026-10-01','effective_through':'2026-10-20','ongoing':False,
        'expires_after_months':1,'no_carry_cap':True,'source':'Synthetic October grants only'})
    report=project_budget(value,data_dir=tmp_path,months=2)
    assert report['complete']
    first,second=[m['accounts'][0]['plan_pricing'] for m in report['months']]
    assert first['monthly_credit_flow']['rollover_eligible'] is True
    assert second['monthly_credit_flow']['rollover_eligible'] is False
    # An October grant remains valid through November even when entitlement
    # ended before October's last consumption day.
    assert report['months'][1]['accounts'][0]['cash_payment_usd']==1.1
    assert next(row for row in second['credit_flow'] if row['id']=='forecast:2026-10:monthly-included')['expires_on']=='2026-11-30'
    value['accounts'][0]['monthly_credit_rollover'].update(effective_from='2026-10-02',effective_through=None,ongoing=True)
    report=project_budget(value,data_dir=tmp_path,months=2)
    assert report['months'][0]['accounts'][0]['plan_pricing']['monthly_credit_flow']['rollover_eligible'] is False
    assert report['months'][1]['accounts'][0]['cash_payment_usd']==2


def test_source_maximum_and_capacity_do_not_truncate_or_overflow_projection(tmp_path):
    value=scenario();value['accounts'][0]['monthly_credit_rollover']['source']='S'*2000
    report=project_budget(value,data_dir=tmp_path,months=1)
    assert report['complete'] and report['projected_next_scenario']['accounts'][0]['carryover_credits'][0]['source']=='S'*2000
    value['accounts'][0]['carryover_credits']=[{'id':str(i),'amount_usd':0,'opening_month':'2026-10',
        'available_on':'2026-10-01','expires_on':'2026-12-31','source':'Synthetic existing terms'} for i in range(200)]
    report=project_budget(value,data_dir=tmp_path,months=1)
    assert not report['complete'] and report['projected_next_scenario'] is None
    assert report['blocked_accounts']==['shared'] and any('200' in text for text in report['blockers'])
    assert len(value['accounts'][0]['carryover_credits'])==200
