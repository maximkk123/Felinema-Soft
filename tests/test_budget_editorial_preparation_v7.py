"""Channel calculator → immutable save → apply → working monthly forecast."""
from copy import deepcopy
import socket

import pytest
from fastapi.testclient import TestClient

from autotube.config import LLMConfig, Production
from autotube.factual import FactualPolicy
from autotube.service import AutoTubeService
from autotube.story import demo_config
from studio.api import create_app
from studio.cloud import BudgetLedger
from studio.network_profiles import NetworkProfileService
from test_factual_claims_v7 import source


@pytest.mark.parametrize('source_mode,local,model,per_video', [
    ('search', False, '', .05),
    ('search', False, 'editorial-contract', .2),
    ('provided', False, 'editorial-contract', .15),
    ('provided', True, 'local-editorial-contract', 0),
])
def test_prepared_channel_budget_matches_applied_forecast_with_review_routes(tmp_path, monkeypatch, source_mode, local, model, per_video):
    monkeypatch.setattr(socket, 'create_connection', lambda *a, **kw: pytest.fail('A budget quote must not contact any provider'))
    service = AutoTubeService(tmp_path, lambda _: pytest.fail('No job'), lambda: [], lambda _: None)
    config = service.config()
    config.editorial_review.enabled = True
    config.llm = LLMConfig(provider='local_model' if local else 'openai_compatible',
                           base_url='http://127.0.0.1:11434/v1' if local else 'https://openrouter.ai/api/v1', model=model)
    production = Production(story=demo_config().model_dump(), factual=FactualPolicy(
        source_mode=source_mode, sources=(source(),) if source_mode=='provided' else ()))
    config.production = production
    config.channels[0].production = production
    config.channels[0].schedule = [{'weekday': 0, 'time': '12:00', 'kind': 'custom'}]
    # Assignment validates nested schedule objects on the full save.
    config = service.save_config(config.model_dump())
    network = NetworkProfileService(tmp_path).save({'label':'Calculator fixture','mode':'proxy','host':'proxy.example',
        'monthly_cost_usd':12,'traffic_gb_per_video':.5,'traffic_usd_per_gb':2})
    service.save_channel({'network_profile_id':network['id'],'network_profile_version':network['version']}, 'main')
    value = {'month':'2026-10','channels':[{'channel_id':'main','timezone':'Europe/Minsk',
        'network_profile_id':network['id'],'network_profile_version':network['version'],
        'fixed_monthly_usd':3,'setup_cost_usd':7,'include_setup':True,'formats':[{
            'format':'story','config':demo_config().model_dump(),'schedule':{'weekdays':[0]},
            'production_minutes_per_video':10,'power_watts':120,'electricity_usd_per_kwh':.5}]}]}
    original = deepcopy(value)
    config_before = service.config().model_dump()
    client = TestClient(create_app(tmp_path), headers={'X-Felinema':'1'})
    prepared_response = client.post('/api/autotube/budget/prepare-scenario', json=value)
    assert prepared_response.status_code == 200, prepared_response.text
    prepared = prepared_response.json()
    assert value == original and service.config().model_dump() == config_before
    plan = prepared['scenario']['channels'][0]['formats'][0]
    stages = plan['supplementary_stages']
    assert plan['planning_context'] == 'autotube'
    assert any(stage['stage']=='autotube_research_search' for stage in stages) is (source_mode=='search')
    assert sum(stage['estimated_usd'] for stage in stages) == pytest.approx(per_video)
    if local: assert all(stage['provider']=='local' and stage['estimated_usd']==0 for stage in stages)
    replay = client.post('/api/autotube/budget/prepare-scenario', json=prepared['scenario']).json()
    assert replay == prepared
    calculation = client.post('/api/budget/calculate', json=prepared['scenario']).json()
    saved_response = client.post('/api/budget/scenarios', json={'name':'Working channel calculation','scenario':prepared['scenario']})
    assert saved_response.status_code == 200, saved_response.text
    saved = saved_response.json()
    assert saved['calculation']['total'] == calculation['total']
    applied = client.post('/api/autotube/channels/main/budget/apply-scenario', json={'scenario_id':saved['id']})
    assert applied.status_code == 200, applied.text
    current = client.get('/api/autotube/channels/main/budget?month=2026-10').json()
    following = client.get('/api/autotube/channels/main/budget?month=2026-11').json()
    assert current['baseline']['editorial_reservation_monthly_usd'] == pytest.approx(4*per_video)
    assert current['baseline']['operational_monthly_usd'] == calculation['total']['operational_usd'] == pytest.approx(26.04+4*per_video)
    assert current['baseline']['cash_payment_monthly_usd'] == calculation['total']['cash_payment_usd']
    assert following['baseline']['setup_usd'] == 0
    assert following['baseline']['operational_monthly_usd'] == pytest.approx(20.05+5*per_video)
    assert next(row for row in client.get('/api/budget/scenarios').json() if row['id']==saved['id']) == saved
    assert BudgetLedger(tmp_path).summary()['operation_count'] == 0


def test_preparation_replaces_stale_editorial_quote_instead_of_appending_or_mutating_it(tmp_path):
    service = AutoTubeService(tmp_path, lambda _: None, lambda: [], lambda _: None)
    config = service.config(); config.editorial_review.enabled = True
    config.channels[0].production = Production(story=demo_config().model_dump())
    service.save_config(config.model_dump())
    value = {'month':'2026-10','channels':[{'channel_id':'main','formats':[{'format':'story','config':demo_config().model_dump()}]}]}
    first = service.prepare_budget_scenario(value)
    assert first['plans'][0]['editorial_reservation_usd'] == .05
    config.editorial_review.enabled = False
    service.save_config(config.model_dump())
    after = service.prepare_budget_scenario(first['scenario'])
    assert after['plans'][0]['editorial_reservation_usd'] == 0
    assert after['scenario']['channels'][0]['formats'][0]['supplementary_stages'] == []
    assert first['scenario']['channels'][0]['formats'][0]['supplementary_stages'][0]['estimated_usd'] == .05
