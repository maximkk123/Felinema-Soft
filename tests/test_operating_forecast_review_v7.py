"""Independently reproduced forecast bugs: rounding, annual period, expiry."""
from copy import deepcopy
from decimal import Decimal

import pytest

from autotube.config import Production
from autotube.service import AutoTubeService
from autotube.story import demo_config
from studio.budget import BudgetScenario,calculate_budget,marginal_budget
from studio.network_profiles import NetworkProfileService
from studio.store import Store


def channel(ident,**updates):
    return {'channel_id':ident,'name':ident,'formats':[{'format':'story','config':demo_config().model_dump(),
        'schedule':{'weekdays':[0]},'production_minutes_per_video':0,'power_watts':0,'electricity_usd_per_kwh':0}],**updates}


@pytest.mark.parametrize('tax',[0,7,20])
def test_subscription_shares_sum_to_invoice_and_are_stable_after_reordering(tmp_path,tax):
    value={'month':'2026-10','channels':[channel(name,billing_accounts={'network':'shared'}) for name in ('c','a','b')],
        'accounts':[{'account_id':'shared','provider':'network','monthly_fee_usd':1}],
        'include_tax':bool(tax),'tax_percent':tax}
    result=calculate_budget(value,data_dir=tmp_path)
    shares={row['channel_id']:row['allocation']['subscription_usd'] for row in result['channels']}
    assert sum(Decimal(str(x)) for x in shares.values())==Decimal('1')
    total=Decimal(1)+Decimal(tax)/100
    for key in ('operational_usd','cash_payment_usd'):
        assert Decimal(str(result['total'][key]))==total
        assert sum(Decimal(str(row[key])) for row in result['channels'])==total
    assert result['total']['unallocated_subscription_usd']==0
    value['channels'].reverse()
    reordered=calculate_budget(value,data_dir=tmp_path)
    assert shares=={row['channel_id']:row['allocation']['subscription_usd'] for row in reordered['channels']}
    value['channels'].append(channel('d',billing_accounts={'network':'shared'}))
    added=marginal_budget(value,'d',data_dir=tmp_path)
    assert added['additional']['operational_usd']==added['additional']['cash_payment_usd']==0


def test_annual_payment_is_not_repeated_by_next_month_forecast(tmp_path):
    service=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    config=service.config();config.channels[0].production=Production(story=demo_config().model_dump())
    config.channels[0].budget.selected_scenario_id='annual';config.channels[0].budget.limit_scope='payments'
    service.save_config(config.model_dump())
    value=BudgetScenario.model_validate({'month':'2026-10','channels':[channel('main',billing_accounts={'network':'annual'})],
        'accounts':[{'account_id':'annual','provider':'network','annual_upfront_usd':120,'annual_payment_due':True}]}).model_dump(mode='json')
    Store(tmp_path).set_setting('budget_scenarios',[{'id':'annual','scenario':deepcopy(value)}])
    assert service.channel_forecast('main','2026-10')['baseline']['cash_payment_monthly_usd']==120
    next_month=service.channel_forecast('main','2026-11')
    assert next_month['baseline']['cash_payment_monthly_usd']==0
    assert next_month['baseline']['operational_monthly_usd']==10
    assert Store(tmp_path).setting('budget_scenarios')[0]['scenario']==value


@pytest.mark.parametrize('expiry,known',[
    ('2026-10-31T00:00:00Z',False),('2026-10-31T23:59:59Z',False),
    ('2026-11-01T00:00:00Z',True),('2026-11-01T01:00:00+03:00',False),
])
def test_network_expiry_must_cover_whole_forecast_month(tmp_path,expiry,known):
    net=NetworkProfileService(tmp_path).save({'label':'Expiring','mode':'proxy','host':'proxy.example','monthly_cost_usd':12,
        'traffic_gb_per_video':0,'traffic_usd_per_gb':0,'expires_at':expiry})
    result=calculate_budget({'month':'2026-10','channels':[channel('a',timezone='UTC',network_profile_id=net['id'],network_profile_version=net['version'])]},data_dir=tmp_path)
    assert result['network']['channels']['a']['costs_known'] is known
    assert (result['total']['operational_usd'] is not None) is known
