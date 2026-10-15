"""Calendar, persisted scenarios and actual ledger categories; no paid requests."""
import copy

import pytest

from autotube.config import Production
from autotube.service import AutoTubeService
from autotube.story import demo_config
from studio.budget import BudgetScenario,calculate_budget,marginal_budget
from studio.cloud import BudgetLedger
from studio.network_profiles import NetworkProfileService
from studio.providers import ProviderError
from studio.store import Store


def plan(**overrides):
    return {'format':'story','config':demo_config().model_dump(),
            'schedule':{'weekdays':[0]},'production_minutes_per_video':10,
            'power_watts':120,'electricity_usd_per_kwh':.5,**overrides}


def network(path,**overrides):
    return NetworkProfileService(path).save({'label':'Shared proxy','mode':'proxy','host':'proxy.example',
        'monthly_cost_usd':12,'traffic_gb_per_video':.5,'traffic_usd_per_gb':2,**overrides})


def channel(ident,net=None,**overrides):
    return {'channel_id':ident,'name':ident,'formats':[plan()],
            'network_profile_id':net['id'] if net else None,
            'network_profile_version':net['version'] if net else None,**overrides}


def test_shared_network_monthly_fee_is_once_with_real_calendar_and_no_api(tmp_path):
    net=network(tmp_path)
    value={'month':'2026-10','channels':[channel('a',net),channel('b',net)]}
    original=copy.deepcopy(value)
    result=calculate_budget(value,data_dir=tmp_path)
    assert value==original
    assert result['total']['new_productions']==8
    assert result['total']['api_usage_usd']==0
    assert len(result['accounts'])==1
    assert result['accounts'][0]['cash_payment_usd']==12
    assert result['accounts'][0]['tariff_status']=='user_estimate'
    for row in result['channels']:
        assert row['allocation']['subscription_usd']==6
        assert row['proxy_variable_usd']==4
        assert row['electricity_usd']==pytest.approx(.04)
        assert row['operational_usd']==10.04
        assert row['cash_payment_usd']==10.04
    assert result['total']['operational_usd']==20.08
    assert result['total']['cash_payment_usd']==20.08
    assert BudgetLedger(tmp_path).summary()['operation_count']==0


def test_explicit_shared_billing_account_deduplicates_routes_and_rejects_conflicting_rates(tmp_path):
    first=network(tmp_path,billing_account_id='subscription-one')
    second=network(tmp_path,billing_account_id='subscription-one',host='other.example')
    value={'month':'2026-10','channels':[channel('a',first),channel('b',second)]}
    assert len(calculate_budget(value,data_dir=tmp_path)['accounts'])==1
    conflicting=network(tmp_path,billing_account_id='subscription-one',monthly_cost_usd=15)
    value['channels'][1]=channel('b',conflicting)
    with pytest.raises(ProviderError,match='противоречивые тарифы'):calculate_budget(value,data_dir=tmp_path)


def test_unknown_traffic_and_expired_route_never_become_known_free(tmp_path):
    unknown=network(tmp_path,traffic_gb_per_video=None,traffic_usd_per_gb=None)
    value={'month':'2026-10','channels':[channel('a',unknown)]}
    result=calculate_budget(value,data_dir=tmp_path)
    assert result['prices_known']  # API prices are separate from operating expenses.
    assert result['channels'][0]['proxy_variable_usd'] is None
    assert result['total']['operational_usd'] is None
    assert result['total']['cash_payment_usd'] is None
    flat=network(tmp_path,traffic_gb_per_video=None,traffic_usd_per_gb=0)
    result=calculate_budget({'month':'2026-10','channels':[channel('a',flat)]},data_dir=tmp_path)
    assert result['total']['operational_usd']==12.04
    assert result['channels'][0]['network']['traffic_usage_verified'] is False
    expired=network(tmp_path,expires_at='2026-10-02T00:00:00Z')
    result=calculate_budget({'month':'2026-10','channels':[channel('a',expired)]},data_dir=tmp_path)
    assert result['total']['operational_usd'] is None
    assert result['warnings'] and not result['channels'][0]['network']['costs_known']


def test_saved_explicit_traffic_assumption_and_tax_are_not_overwritten(tmp_path):
    net=network(tmp_path)
    value={'month':'2026-10','channels':[channel('a',net,formats=[plan(proxy_gb_per_video=2,proxy_usd_per_gb=3)])],
           'include_tax':True,'tax_percent':10}
    result=calculate_budget(value,data_dir=tmp_path)
    assert result['channels'][0]['proxy_variable_usd']==24
    assert result['total']['operational_usd']==39.644
    assert result['total']['cash_payment_usd']==39.644


def test_old_automatic_network_account_does_not_charge_after_direct_route(tmp_path):
    value={'month':'2026-10','channels':[channel('a',billing_accounts={'network':'network:old'})],
           'accounts':[{'account_id':'network:old','provider':'network','monthly_fee_usd':12,'source':'felinema-network:network:old'}]}
    result=calculate_budget(value,data_dir=tmp_path)
    assert result['accounts']==[]
    assert result['total']['operational_usd']==.04


def service_with_scenario(path):
    service=AutoTubeService(path,lambda _:None,lambda:[],lambda _:None)
    cfg=service.config()
    cfg.channels[0].production=Production(story=demo_config().model_dump())
    cfg.channels[0].schedule[0].weekday=0
    cfg.channels[0].budget.selected_scenario_id='operating-plan'
    cfg.channels[0].budget.limit_scope='operating'
    service.save_config(cfg.model_dump())
    value=BudgetScenario.model_validate({'month':'2026-10','channels':[channel('main',
            setup_cost_usd=7,include_setup=True,fixed_monthly_usd=3,
            formats=[plan(proxy_gb_per_video=.5,proxy_usd_per_gb=2,expected_paid_retries=.1)])],
            'include_tax':True,'tax_percent':10,'available_production_hours':20}).model_dump(mode='json')
    Store(path).set_setting('budget_scenarios',[{'id':'operating-plan','scenario':value}])
    return service,value


def test_channel_forecast_preserves_operating_plan_across_restart_and_setup_only_first_month(tmp_path):
    service,value=service_with_scenario(tmp_path)
    expected=calculate_budget(value,data_dir=tmp_path)
    before=service.channel_forecast('main','2026-10')
    assert before['forecast']['total']['operational_usd']==expected['total']['operational_usd']==15.444
    assert before['forecast']['total']['cash_payment_usd']==expected['total']['cash_payment_usd']
    assert before['scenario']['available_production_hours']==20
    service.accept_forecast('main',before['forecast_hash'],'2026-10')
    restarted=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    same=restarted.channel_forecast('main','2026-10')
    assert same['baseline']['operational_monthly_usd']==before['baseline']['operational_monthly_usd']
    later=restarted.channel_forecast('main','2026-11')
    assert later['forecast']['total']['new_productions']==5
    assert later['baseline']['setup_usd']==0
    assert later['baseline']['operational_monthly_usd']==8.855
    assert Store(tmp_path).setting('budget_scenarios')[0]['scenario']==value


def test_channel_approval_binds_network_version_and_rejects_unknown_operating_cost(tmp_path):
    service,_=service_with_scenario(tmp_path)
    first=network(tmp_path)
    service.save_channel({'network_profile_id':first['id'],'network_profile_version':first['version']},'main')
    before=service.channel_forecast('main','2026-10')
    new=network(tmp_path,monthly_cost_usd=15)
    service.save_channel({'network_profile_id':new['id'],'network_profile_version':new['version']},'main')
    with pytest.raises(ValueError,match='changed'):service.accept_forecast('main',before['forecast_hash'],'2026-10')
    # A known API price cannot approve an unknown renewal cost in operating scope.
    expired=network(tmp_path,expires_at='2026-10-01T00:00:00Z')
    service.save_channel({'network_profile_id':expired['id'],'network_profile_version':expired['version']},'main')
    quote=service.channel_forecast('main','2026-10')
    with pytest.raises(ValueError,match='unknown operating'):service.accept_forecast('main',quote['forecast_hash'],'2026-10')


def test_setup_ledger_category_preserves_total_and_batch_transfer_once(tmp_path):
    ledger=BudgetLedger(tmp_path)
    common={'job_id':'brand-setup:project','channel_id':'main','budget_usd':10}
    ledger.reserve_batch(request_hash='batch',amount_usd=4,stage='setup_branding_hold',**common)
    row,_=ledger.reserve(request_hash='image',scene_id='image',stage='setup_branding_image',provider='fal',
        model='fixture',endpoint='https://example.test',amount_usd=1,batch_credit_hash='batch',**common)
    ledger.update(row['operation_id'],status='succeeded')
    before=ledger.summary()
    assert before['total_accounted_usd']==4
    assert before['categories']['setup']['total_accounted_usd']==4
    assert before['categories']['setup']['operation_count']==1
    assert before['categories']['setup']['batch_hold_count']==1
    ledger.release_batch_credit('batch')
    after=BudgetLedger(tmp_path).summary(channel_id='main')
    assert after['total_accounted_usd']==1
    assert after['categories']['setup']['total_accounted_usd']==1
    assert after['categories']['production']['total_accounted_usd']==0
    assert sum(x['total_accounted_usd'] for x in after['categories'].values())==after['total_accounted_usd']


def test_marginal_channel_crosses_shared_credit_and_minimum_topup_once(tmp_path):
    production=plan(schedule={'start_date':'2026-10-01','stop_date':'2026-10-01'},
        supplementary_stages=[{'stage':'writer-fixture','provider':'fal','model':'fixture','estimated_usd':2,'price_verified':True}])
    value={'month':'2026-10','channels':[channel(name,formats=[production],billing_accounts={'fal':'shared'}) for name in ('a','b')],
        'accounts':[{'account_id':'shared','provider':'fal','monthly_fee_usd':5,'included_credit_usd':3,'minimum_topup_usd':5}]}
    original=copy.deepcopy(value)
    result=marginal_budget(value,'b',data_dir=tmp_path)
    assert result['before']['accounts'][0]['included_used_usd']==2
    assert result['with_channel']['accounts'][0]['included_used_usd']==3
    assert result['additional']['api_usage_usd']==2
    assert result['additional']['operational_usd']==1.01
    assert result['additional']['cash_payment_usd']==5.01
    assert value==original and BudgetLedger(tmp_path).summary()['operation_count']==0


def test_marginal_shared_network_is_not_charged_again_and_unknown_is_retained(tmp_path):
    net=network(tmp_path)
    value={'month':'2026-10','channels':[channel('a',net),channel('b',net)]}
    result=marginal_budget(value,'b',data_dir=tmp_path)
    assert result['additional']['operational_usd']==4.04
    assert result['additional']['cash_payment_usd']==4.04
    value['channels'][1]['formats'][0]['production_minutes_per_video']=None
    assert marginal_budget(value,'b',data_dir=tmp_path)['additional']['operational_usd'] is None
