"""Actual calendar/account projection; synthetic unit prices, no network."""
from copy import deepcopy
from decimal import Decimal,localcontext,getcontext

import pytest

from studio.budget import AccountPlan,BudgetScenario,calculate_budget,project_budget
from studio.cloud import BudgetLedger
from test_account_dimensional_v7 import scenario as dimensional_scenario


def scenario(*,policy=None):
    terms={'effective_from':'2026-10-01','ongoing':True,'expires_after_months':1,
           'no_carry_cap':True,'source':'Synthetic unit rollover; not provider entitlement'}
    if policy is not None:terms=policy
    value=dimensional_scenario(quotas=[{'model_id':'gemini-synthetic','unit':unit,'units':units,'rollover':deepcopy(terms)}
                                     for unit,units in [('input_token','10'),('output_token','3')]])
    value['channels']=value['channels'][:1]
    production=value['channels'][0]['formats'][0]
    production['schedule']={'start_date':'2026-10-31'}
    for stage in production['supplementary_stages']:
        stage['units']=1;stage['estimated_usd']=.1 if stage['unit']=='input_token' else .2
    for rate in value['accounts'][0]['graduated_rates']:
        rate['bands'][0]['price_usd']='.1' if rate['unit']=='input_token' else '.2'
    return value


def conservation(flow):
    assert Decimal(flow['opening_units'])==sum(Decimal(flow[key]) for key in ('used_units','expired_units','remaining_units'))
    assert Decimal(flow['cap_forfeited_units'])<=Decimal(flow['expired_units'])


def test_pair_specific_rollover_changes_cash_without_converting_units_or_source_balance(tmp_path):
    value=scenario();before=deepcopy(value)
    report=project_budget(value,data_dir=tmp_path,months=2)
    assert report['complete'] and value==before
    assert [row['accounts'][0]['cash_payment_usd'] for row in report['months']]==[0,6.1]
    assert [row['total']['conservative_api_usd'] for row in report['months']]==[.3,9]
    flows=report['months'][0]['accounts'][0]['plan_pricing']['unit_quota_flow']
    assert {row['unit']:Decimal(row['remaining_units']) for row in flows}=={'input_token':Decimal(9),'output_token':Decimal(2)}
    for month in report['months']:
        detail=month['accounts'][0]['plan_pricing']
        for flow in detail['unit_quota_flow']+detail['unit_credit_flow']:conservation(flow)
    replay=project_budget(value,data_dir=tmp_path,months=2)
    assert replay['projected_next_scenario']==report['projected_next_scenario']
    assert [m['accounts'] for m in replay['months']]==[m['accounts'] for m in report['months']]
    assert BudgetLedger(tmp_path).summary()['operation_count']==0
    legacy=deepcopy(value)
    for quota in legacy['accounts'][0]['included_model_units']:quota.pop('rollover')
    unchanged=project_budget(legacy,data_dir=tmp_path,months=2)
    assert unchanged['months'][1]['accounts'][0]['cash_payment_usd']==7.4
    assert unchanged['projected_next_scenario']['accounts'][0]['carryover_unit_credits']==[]


def test_expiring_grants_keep_original_pair_and_terms_when_current_plan_changes(tmp_path):
    first=project_budget(scenario(),data_dir=tmp_path,months=1)
    next_state=first['projected_next_scenario'];plan=next_state['accounts'][0]
    originals=deepcopy(plan['carryover_unit_credits'])
    plan['included_model_units']=[];plan['eligible_models']=['different-model'];plan['included_expires']='2026-11-01'
    report=project_budget(next_state,data_dir=tmp_path,months=2)
    assert report['complete']
    november=report['months'][0]['accounts'][0]
    assert november['cash_payment_usd']==7.7  # Only the earned 9 input + 2 output units.
    flows={row['id']:row for row in november['plan_pricing']['unit_credit_flow']}
    for old in originals:
        current=flows[old['id']]
        assert current['expires_on']==old['expires_on']=='2026-11-30'
        assert (current['model_id'],current['unit'],current['source'])==(old['model_id'],old['unit'],old['source'])
    assert report['months'][1]['accounts'][0]['cash_payment_usd']==9.3


def test_unit_cap_is_per_new_grant_and_preserves_decimal_residual(tmp_path):
    value=scenario()
    quota=value['accounts'][0]['included_model_units'][0]
    quota['units']='10.0000000000000001'
    quota['rollover'].update(no_carry_cap=False,max_per_grant_units='8.00000000000000005')
    report=project_budget(value,data_dir=tmp_path,months=1)
    assert report['complete']
    flow=report['months'][0]['accounts'][0]['plan_pricing']['unit_quota_flow'][0]
    conservation(flow)
    assert Decimal(flow['remaining_units'])==Decimal('8.00000000000000005')
    assert Decimal(flow['cap_forfeited_units'])==Decimal('1.00000000000000005')
    carry=next(row for row in report['projected_next_scenario']['accounts'][0]['carryover_unit_credits'] if row['unit']=='input_token')
    assert Decimal(carry['units'])==Decimal(flow['remaining_units']) and carry['basis']=='forecast_projection'
    assert carry['expires_on']=='2026-11-30'


@pytest.mark.parametrize('missing',['effective_from','ongoing','expires_after_months','no_carry_cap','source'])
def test_incomplete_unit_entitlement_is_unknown_in_direct_and_chain(tmp_path,missing):
    value=scenario();value['accounts'][0]['included_model_units'][0]['rollover'].pop(missing)
    direct=calculate_budget(value,data_dir=tmp_path)
    assert not direct['prices_known'] and direct['accounts'][0]['cash_payment_usd'] is None
    assert direct['accounts'][0]['plan_pricing']['unit_quota_flow'][0]['remaining_units'] is None
    report=project_budget(value,data_dir=tmp_path,months=2)
    assert not report['complete'] and report['projected_next_scenario'] is None and report['blocked_accounts']==['shared']


def test_effective_dates_and_zero_cap_are_explicit_and_do_not_renew_old_expiry(tmp_path):
    value=scenario()
    for quota in value['accounts'][0]['included_model_units']:
        quota['rollover'].update(ongoing=False,effective_through='2026-10-15')
    report=project_budget(value,data_dir=tmp_path,months=2)
    assert report['months'][1]['accounts'][0]['cash_payment_usd']==6.1
    assert all(not q['rollover_eligible'] for q in report['months'][1]['accounts'][0]['plan_pricing']['unit_quota_flow'])
    value=scenario()
    for quota in value['accounts'][0]['included_model_units']:
        quota['rollover'].update(no_carry_cap=False,max_per_grant_units='0')
    report=project_budget(value,data_dir=tmp_path,months=2)
    assert report['complete'] and report['months'][1]['accounts'][0]['cash_payment_usd']==7.4
    assert report['projected_next_scenario']['accounts'][0]['carryover_unit_credits']==[]


def test_shared_pool_fifo_and_exact_allocations_ignore_input_channel_order(tmp_path):
    value=scenario();second=deepcopy(value['channels'][0]);second['channel_id']='b';value['channels'].append(second)
    one=project_budget(value,data_dir=tmp_path,months=2)
    value['channels'].reverse();two=project_budget(value,data_dir=tmp_path,months=2)
    assert [m['accounts'] for m in one['months']]==[m['accounts'] for m in two['months']]
    for month in one['months']:
        account=month['accounts'][0]
        assert sum(Decimal(str(ch['allocation']['cash_payment_usd'])) for ch in month['channels'])==Decimal(str(account['cash_payment_usd']))
    assert one['months'][1]['accounts'][0]['cash_payment_usd']==15.4


def test_opening_unit_expiry_timezone_and_no_cross_unit_coverage(tmp_path):
    value=scenario();plan=value['accounts'][0];plan['included_model_units']=[]
    plan['carryover_unit_credits']=[{'id':'old','model_id':'gemini-synthetic','unit':'input_token','units':'1000',
        'opening_month':'2026-10','available_on':'2026-10-01','expires_on':'2026-10-31','source':'Synthetic earned input only'}]
    direct=calculate_budget(value,data_dir=tmp_path)
    assert direct['accounts'][0]['cash_payment_usd']==.2
    flow=direct['accounts'][0]['plan_pricing']['unit_credit_flow'][0]
    assert Decimal(flow['used_units'])==1 and Decimal(flow['expired_units'])==999;conservation(flow)
    value['channels'][0]['timezone']='America/Los_Angeles'
    assert not calculate_budget(value,data_dir=tmp_path)['prices_known']
    value['channels'][0]['timezone']='UTC';plan['carryover_unit_credits'][0]['expires_on']=None
    assert not calculate_budget(value,data_dir=tmp_path)['prices_known']
    plan['carryover_unit_credits'][0]['never_expires']=True
    assert calculate_budget(value,data_dir=tmp_path)['accounts'][0]['cash_payment_usd']==.2
    value['month']='2026-11'
    assert not calculate_budget(value,data_dir=tmp_path)['prices_known']


def test_source_identity_capacity_and_valid_projected_schema(tmp_path):
    value=scenario();value['accounts'][0]['included_model_units'][0]['rollover']['source']='S'*2000
    report=project_budget(value,data_dir=tmp_path,months=1)
    projected=BudgetScenario.model_validate(report['projected_next_scenario'])
    assert projected.accounts[0].carryover_unit_credits[0].source=='S'*2000
    seed=projected.accounts[0].carryover_unit_credits[0].model_dump(mode='json')
    value['accounts'][0]['carryover_unit_credits']=[seed|{'id':str(i),'units':'0','opening_month':'2026-10'} for i in range(200)]
    report=project_budget(value,data_dir=tmp_path,months=1)
    assert not report['complete'] and report['projected_next_scenario'] is None and any('200' in text for text in report['blockers'])
    assert len(value['accounts'][0]['carryover_unit_credits'])==200
    value=scenario();value['accounts'][0]['carryover_unit_credits']=[seed|{'opening_month':'2026-10'}]
    with pytest.raises(Exception,match='ID'):project_budget(value,data_dir=tmp_path,months=1)


def test_unit_grant_schema_rejects_duplicate_reserved_ids_and_contradictory_terms():
    for change in ({'included_model_units':[{'model_id':'m','unit':'image','units':1,'rollover':{'max_per_grant_units':1,'no_carry_cap':True}}]},
        {'carryover_unit_credits':[{'id':'@reserved','model_id':'m','unit':'image','units':1,'opening_month':'2026-10','available_on':'2026-10-01','source':'Synthetic'}]}):
        with pytest.raises(ValueError):AccountPlan(account_id='shared',provider='gemini',**change)


def test_high_precision_units_are_conserved_in_local_context_and_excess_is_unknown(tmp_path):
    value=scenario();quota=value['accounts'][0]['included_model_units'][0]
    quota['units']='100000000000000.0000000000000001'
    original_precision=getcontext().prec
    report=project_budget(value,data_dir=tmp_path,months=1)
    assert report['complete'] and getcontext().prec==original_precision
    flow=report['months'][0]['accounts'][0]['plan_pricing']['unit_quota_flow'][0]
    with localcontext() as context:
        context.prec=100
        conservation(flow)
        assert Decimal(flow['remaining_units'])==Decimal(quota['units'])-1
    carry=next(item for item in report['projected_next_scenario']['accounts'][0]['carryover_unit_credits'] if item['unit']=='input_token')
    assert carry['units']==flow['remaining_units']
    quota['units']='1E-600'
    excessive=project_budget(value,data_dir=tmp_path,months=1)
    assert not excessive['complete'] and excessive['projected_next_scenario'] is None
    assert excessive['months'][0]['accounts'][0]['cash_payment_usd'] is None
    assert any('512' in warning for warning in excessive['months'][0]['warnings'])


def test_tiny_metered_remainder_survives_subscription_addition_and_shared_micro_rounding(tmp_path):
    value=scenario();production=value['channels'][0]['formats'][0]
    production['supplementary_stages']=production['supplementary_stages'][:1]
    plan=value['accounts'][0];plan['included_model_units']=plan['included_model_units'][:1]
    plan['included_model_units'][0]['units']='0.'+'9'*100;plan['monthly_fee_usd']=1
    original=getcontext().prec
    first=calculate_budget(value,data_dir=tmp_path);account=first['accounts'][0]
    assert account['plan_pricing']['priced_after_unit_quota_usd']=='1E-101'
    assert account['cash_payment_usd']==first['total']['cash_payment_usd']==1.000001
    assert first['total']['operational_usd']==1.000001
    assert account['allocated_to_channels']['a']['cash_payment_usd']==1.000001
    second=deepcopy(value['channels'][0]);second['channel_id']='b';value['channels'].append(second)
    shared=calculate_budget(value,data_dir=tmp_path)
    assert shared['accounts'][0]['cash_payment_usd']==1.100001
    assert sum(Decimal(str(row['cash_payment_usd'])) for row in shared['accounts'][0]['allocated_to_channels'].values())==Decimal('1.100001')
    assert getcontext().prec==original
