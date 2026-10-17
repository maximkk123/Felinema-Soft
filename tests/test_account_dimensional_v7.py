"""Actual calculator/API dimensional quotas; all prices explicitly synthetic."""
from copy import deepcopy
from decimal import Decimal

import pytest

from autotube.story import demo_config
from studio.budget import AccountPlan,calculate_budget


def scenario(*,legacy=None,quotas=None):
    model='gemini-synthetic'
    stages=[{'stage':'synthetic_'+unit,'provider':'gemini','model':model,'unit':unit,'units':50,
             'estimated_usd':amount,'price_verified':True,'price_status':'synthetic_fixture',
             'source':'Synthetic dimensional test only; not an official quote'} for unit,amount in [('input_token',.5),('output_token',1)]]
    plan={'config':demo_config().model_dump(mode='json'),'schedule':{'start_date':'2026-10-01','stop_date':'2026-10-01'},
          'production_minutes_per_video':0,'power_watts':0,'electricity_usd_per_kwh':0,'supplementary_stages':stages}
    return {'month':'2026-10','channels':[{'channel_id':ident,'billing_accounts':{'gemini':'shared'},'formats':[deepcopy(plan)]} for ident in ('a','b')],
            'accounts':[{'account_id':'shared','provider':'gemini','included_units':legacy or {},'included_model_units':quotas or [],
                         'graduated_rates':[{'model_id':model,'unit':unit,'bands':[{'price_usd':price}]} for unit,price in [('input_token','.01'),('output_token','.02')]],
                         'source':'Synthetic shared plan; not provider settlement'}]}


def test_legacy_model_quota_cannot_cover_two_distinct_units_as_one_free_pool(tmp_path):
    value=scenario(legacy={'gemini-synthetic':100});before=deepcopy(value)
    result=calculate_budget(value,data_dir=tmp_path)
    assert not result['prices_known'] and result['total']['cash_payment_usd'] is None
    assert not result['accounts'][0]['known']
    assert any('model+unit' in reason for reason in result['warnings'])
    assert all(not row['within_budget'] for row in result['channels']) and value==before


def test_explicit_input_quota_is_shared_once_and_does_not_cover_output(tmp_path):
    value=scenario(quotas=[{'model_id':'gemini-synthetic','unit':'input_token','units':'100'}]);before=deepcopy(value)
    result=calculate_budget(value,data_dir=tmp_path);account=result['accounts'][0]
    assert account['known'] and account['cash_payment_usd']==2
    assert sum(Decimal(str(row['cash_payment_usd'])) for row in account['allocated_to_channels'].values())==Decimal(2)
    flow=account['plan_pricing']['unit_quota_flow'][0]
    assert flow['unit']=='input_token' and Decimal(flow['used_units'])==100 and Decimal(flow['unused_units'])==0
    assert result['total']['conservative_api_usd']==3
    value['channels'].reverse()
    assert calculate_budget(value,data_dir=tmp_path)['accounts']==result['accounts']
    value['channels'].reverse();assert value==before


def test_independent_input_output_quotas_preserve_each_dimension_exactly(tmp_path):
    value=scenario(quotas=[{'model_id':'gemini-synthetic','unit':unit,'units':count} for unit,count in [('input_token','60.25'),('output_token','20.125')]])
    account=calculate_budget(value,data_dir=tmp_path)['accounts'][0]
    assert account['cash_payment_usd']==1.995
    for row in account['plan_pricing']['unit_quota_flow']:
        assert Decimal(row['opening_units'])==Decimal(row['used_units'])+Decimal(row['unused_units'])


@pytest.mark.parametrize('change', [
    {'included_units':{'model':1},'included_model_units':[{'model_id':'model','unit':'input_token','units':1}]},
    {'included_credit_usd':1,'included_model_units':[{'model_id':'model','unit':'input_token','units':1}]},
    {'included_model_units':[{'model_id':'model','unit':'input_token','units':1}]*2},
])
def test_duplicate_quota_forms_are_rejected(change):
    with pytest.raises(ValueError):AccountPlan(account_id='account',provider='gemini',**change)


def test_plain_legacy_quota_with_mixed_usage_is_unknown_without_graduated_rates(tmp_path):
    value=scenario(legacy={'gemini-synthetic':100});value['accounts'][0]['graduated_rates']=[]
    result=calculate_budget(value,data_dir=tmp_path)
    assert not result['prices_known'] and result['accounts'][0]['cash_payment_usd'] is None
