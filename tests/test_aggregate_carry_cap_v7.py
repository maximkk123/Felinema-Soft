"""Actual dated forecast, synthetic cap terms; no provider requests."""
from copy import deepcopy
from decimal import Decimal,localcontext

import pytest

from studio.budget import AccountPlan,calculate_budget,project_budget
from studio.cloud import BudgetLedger
from test_monthly_credit_rollover_v7 import scenario as usd_scenario,conservation as usd_conservation
from test_unit_quota_rollover_v7 import scenario as unit_scenario,conservation as unit_conservation


def cap(**changes):
    return {'kind':'included_usd','maximum':'1','effective_from':'2026-10-01','ongoing':True,
        'overflow_order':'newest_grant_first','source':'Synthetic aggregate cap; not official terms'}|changes


def old_usd(**changes):
    return {'id':'old','amount_usd':'.8','opening_month':'2026-10','available_on':'2026-09-01',
        'expires_on':'2026-12-31','source':'Synthetic earned subscription balance'}|changes


def test_aggregate_cap_bounds_all_carried_grants_once_without_touching_prepaid_or_source(tmp_path):
    value=usd_scenario();plan=value['accounts'][0]
    plan.update(carryover_credits=[old_usd()],carry_balance_caps=[cap()],prepaid_balance_usd=5,prepaid_never_expires=True)
    before=deepcopy(value);report=project_budget(value,data_dir=tmp_path,months=2)
    assert report['complete'] and value==before
    october=report['months'][0]['accounts'][0];detail=october['plan_pricing'];flow=detail['carry_cap_flow'][0]
    assert flow['applied'] and flow['known'] and flow['assessment_date']=='2026-10-31'
    assert (Decimal(flow['balance_before']),Decimal(flow['forfeited']),Decimal(flow['balance_after']))==(Decimal('1.7'),Decimal('.7'),Decimal(1))
    assert flow['grant_losses'][0]['grant_id']=='@monthly-included'
    assert Decimal(detail['monthly_credit_flow']['aggregate_forfeited_usd'])==Decimal('.7')
    assert Decimal(detail['legacy_prepaid_remaining_usd'])==5
    for month in report['months']:
        detail=month['accounts'][0]['plan_pricing'];usd_conservation(detail['monthly_credit_flow'])
        for row in detail['credit_flow']:usd_conservation(row)
    assert BudgetLedger(tmp_path).summary()['operation_count']==0
    replay=project_budget(value,data_dir=tmp_path,months=2)
    assert [m['accounts'] for m in replay['months']]==[m['accounts'] for m in report['months']]
    assert report['projected_next_scenario']==replay['projected_next_scenario']
    # Prepaid offsets cash, not metered subscription use or the aggregate cap.
    assert report['months'][1]['accounts'][0]['metered_consumption_usd']==1
    assert report['months'][1]['accounts'][0]['cash_payment_usd']==0


@pytest.mark.parametrize('order,expected',[('newest_grant_first','@monthly-included'),('earliest_expiry_first','old')])
def test_explicit_overflow_order_selects_loss_grant_and_preserves_its_terms(tmp_path,order,expected):
    value=usd_scenario();value['accounts'][0].update(carryover_credits=[old_usd(expires_on='2026-11-15')],carry_balance_caps=[cap(overflow_order=order)])
    report=project_budget(value,data_dir=tmp_path,months=1);detail=report['months'][0]['accounts'][0]['plan_pricing']
    assert report['complete'];flow=detail['carry_cap_flow'][0]
    assert flow['grant_losses'][0]['grant_id']==expected and Decimal(flow['forfeited'])==Decimal('.7')
    old=next(row for row in detail['credit_flow'] if row['id']=='old')
    assert old['expires_on']=='2026-11-15' and old['source']=='Synthetic earned subscription balance'
    usd_conservation(old);usd_conservation(detail['monthly_credit_flow'])


def test_per_grant_and_aggregate_unit_caps_are_distinct_and_do_not_cover_other_units(tmp_path):
    value=unit_scenario();plan=value['accounts'][0]
    plan['included_model_units'][0]['rollover'].update(no_carry_cap=False,max_per_grant_units='5')
    plan['carryover_unit_credits']=[{'id':'old-input','model_id':'gemini-synthetic','unit':'input_token','units':'5',
        'opening_month':'2026-10','available_on':'2026-09-01','expires_on':'2026-12-31','source':'Synthetic earned input tokens'}]
    plan['carry_balance_caps']=[cap(kind='unit',model_id='gemini-synthetic',unit='input_token',maximum='6')]
    report=project_budget(value,data_dir=tmp_path,months=2);assert report['complete']
    detail=report['months'][0]['accounts'][0]['plan_pricing'];monthly=detail['unit_quota_flow'][0]
    assert Decimal(monthly['cap_forfeited_units'])==4
    assert Decimal(monthly['aggregate_forfeited_units'])==4
    assert Decimal(monthly['remaining_units'])==1;unit_conservation(monthly)
    assert Decimal(detail['unit_quota_flow'][1]['remaining_units'])==2
    assert detail['carry_cap_flow'][0]['unit']=='input_token'
    assert report['months'][1]['accounts'][0]['cash_payment_usd']==6.4
    assert report['months'][1]['total']['conservative_api_usd']==9
    for month in report['months']:
        detail=month['accounts'][0]['plan_pricing']
        for row in detail['unit_quota_flow']+detail['unit_credit_flow']:unit_conservation(row)


@pytest.mark.parametrize('missing',['maximum','effective_from','ongoing','overflow_order','source'])
def test_unknown_aggregate_terms_are_not_zero_or_implicitly_allowed(tmp_path,missing):
    value=usd_scenario();terms=cap();terms.pop(missing);value['accounts'][0]['carry_balance_caps']=[terms]
    direct=calculate_budget(value,data_dir=tmp_path);flow=direct['accounts'][0]['plan_pricing']['carry_cap_flow'][0]
    assert not direct['prices_known'] and direct['accounts'][0]['cash_payment_usd'] is None
    assert not flow['known'] and flow['balance_after'] is None and flow['grant_losses'] is None
    chain=project_budget(value,data_dir=tmp_path,months=2)
    assert not chain['complete'] and chain['projected_next_scenario'] is None


def test_effective_boundary_future_grants_and_zero_cap(tmp_path):
    value=usd_scenario();plan=value['accounts'][0]
    plan['carryover_credits']=[old_usd(id='future',available_on='2026-11-10')]
    plan['carry_balance_caps']=[cap(maximum='0',effective_from='2026-10-31',effective_through='2026-10-31',ongoing=False)]
    result=project_budget(value,data_dir=tmp_path,months=1);detail=result['months'][0]['accounts'][0]['plan_pricing']
    assert result['complete'] and Decimal(detail['carry_cap_flow'][0]['balance_before'])==Decimal('.9')
    assert Decimal(detail['carry_cap_flow'][0]['balance_after'])==0
    assert Decimal(detail['credit_flow'][0]['remaining_usd'])==Decimal('.8')
    assert result['projected_next_scenario']['accounts'][0]['carryover_credits'][0]['available_on']=='2026-11-10'
    plan['carry_balance_caps'][0].update(effective_from='2026-11-01',effective_through=None,ongoing=True)
    flow=calculate_budget(value,data_dir=tmp_path)['accounts'][0]['plan_pricing']['carry_cap_flow'][0]
    assert flow['known'] and not flow['applied'] and Decimal(flow['balance_after'])==Decimal('.9')


def test_tiny_cap_preserves_exact_remainder_and_excess_precision_is_unknown(tmp_path):
    value=usd_scenario();plan=value['accounts'][0];plan['carry_balance_caps']=[cap(maximum='1E-100')]
    result=project_budget(value,data_dir=tmp_path,months=1);assert result['complete']
    detail=result['months'][0]['accounts'][0]['plan_pricing'];flow=detail['carry_cap_flow'][0]
    with localcontext() as context:
        context.prec=700
        usd_conservation(detail['monthly_credit_flow'])
        assert Decimal(flow['balance_before'])==Decimal(flow['forfeited'])+Decimal(flow['balance_after'])
        assert Decimal(flow['balance_after'])==Decimal('1E-100')
    assert Decimal(result['projected_next_scenario']['accounts'][0]['carryover_credits'][0]['amount_usd'])==Decimal('1E-100')
    plan['carry_balance_caps'][0]['maximum']='1E-600'
    result=project_budget(value,data_dir=tmp_path,months=1)
    flow=result['months'][0]['accounts'][0]['plan_pricing']['carry_cap_flow'][0]
    assert not result['complete'] and not flow['known'] and flow['balance_before'] is None and flow['applied'] is None


def test_shared_channel_order_and_cap_debit_order_are_stable(tmp_path):
    value=unit_scenario();value['accounts'][0]['carry_balance_caps']=[cap(kind='unit',model_id='gemini-synthetic',unit='input_token',maximum='3')]
    other=deepcopy(value['channels'][0]);other['channel_id']='z';value['channels'].append(other)
    one=project_budget(value,data_dir=tmp_path,months=2);value['channels'].reverse()
    two=project_budget(value,data_dir=tmp_path,months=2)
    assert [m['accounts'] for m in one['months']]==[m['accounts'] for m in two['months']]


def test_cap_schema_rejects_mixed_dimensions_duplicates_and_contradictions():
    for caps in ([cap(model_id='forbidden')],[cap(kind='unit')],[cap(),cap()],
                 [cap(ongoing=True,effective_through='2026-10-31')],[cap(maximum='1000000001')]):
        with pytest.raises(ValueError):AccountPlan(account_id='account',provider='gemini',carry_balance_caps=caps)


def test_product_scale_cannot_consume_tiny_money_and_leave_opening_balance_unchanged(tmp_path):
    value=usd_scenario();plan=value['accounts'][0]
    stage=value['channels'][0]['formats'][0]['supplementary_stages'][0]
    stage['units']=1e-300
    plan['graduated_rates']=[{'model_id':'model-A','unit':'image','bands':[{'price_usd':'1E-300'}]}]
    plan['carry_balance_caps']=[cap()]
    report=project_budget(value,data_dir=tmp_path,months=1)
    assert not report['complete'] and report['projected_next_scenario'] is None
    account=report['months'][0]['accounts'][0];detail=account['plan_pricing']
    assert not account['known'] and account['cash_payment_usd'] is None
    assert detail['monthly_credit_flow']['used_usd'] is None and detail['monthly_credit_flow']['remaining_usd'] is None
    assert not detail['carry_cap_flow'][0]['known'] and detail['carry_cap_flow'][0]['balance_after'] is None
    assert any('512' in warning for warning in report['months'][0]['warnings'])


def test_extreme_divisor_is_unknown_before_unsupported_tariff_arithmetic(tmp_path):
    value=usd_scenario();value['accounts'][0]['graduated_rates']=[{'model_id':'model-A','unit':'image',
        'quantity':'1E-10000000','bands':[{'price_usd':'1'}]}]
    report=project_budget(value,data_dir=tmp_path,months=1)
    assert not report['complete'] and report['months'][0]['accounts'][0]['cash_payment_usd'] is None
