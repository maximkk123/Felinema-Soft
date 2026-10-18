"""Recipes disclose dependencies/prices without executing or changing a pipeline."""
from datetime import datetime, timedelta, timezone
import hashlib
import json
import sqlite3

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from autotube.config import AgentProfile, LLMConfig
from autotube.service import AutoTubeService
from studio import provider_packs as packs
from studio.cloud import set_model_tariff


@pytest.fixture
def service(tmp_path, monkeypatch):
    instance = AutoTubeService(tmp_path, lambda _: pytest.fail('No job'), lambda: [], lambda _: None)
    monkeypatch.setattr(packs, '_credential_present', lambda *args: False)
    monkeypatch.setattr(packs, 'gemini_key', lambda _: None)
    yield instance
    instance.close()


def by_id(items, ident):
    return next(item for item in items if item['id'] == ident)


def test_read_only_api_has_no_network_process_credential_migration_or_db_write(service, tmp_path, monkeypatch):
    import httpx
    import subprocess
    import studio.providers
    app = FastAPI()
    app.include_router(packs.create_router(tmp_path, service))
    client = TestClient(app)
    before = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in tmp_path.rglob('*') if path.is_file()}
    def forbidden(*args, **kwargs):
        pytest.fail('Catalogue cannot execute, fetch, or migrate credentials')
    monkeypatch.setattr(httpx.Client, 'send', forbidden)
    monkeypatch.setattr(subprocess, 'Popen', forbidden)
    monkeypatch.setattr(studio.providers, 'get_key', forbidden)
    # The ASGI client's own transport remains necessary; only external requests are forbidden.
    result = packs.catalogue(tmp_path, service)
    assert result['read_only'] and result['external_requests'] == 0
    after = {str(path): hashlib.sha256(path.read_bytes()).hexdigest() for path in tmp_path.rglob('*') if path.is_file()}
    assert before == after
    assert not (tmp_path / 'provider-ledger.sqlite3').exists()
    assert all(item['readiness']['status'] != 'ready' and item['total_price'] is None for item in result['packs'])
    client.close()


@pytest.mark.parametrize('mode', ['general', 'edits', 'autocut', 'story', 'faceless'])
def test_router_filters_supported_modes_and_explains_unsaved_channel(service, tmp_path, mode):
    app = FastAPI()
    app.include_router(packs.create_router(tmp_path, service))
    with TestClient(app) as client:
        response = client.get('/api/provider-packs', params={'mode': mode, 'channel_id': 'unsaved'})
        assert response.status_code == 200
        data = response.json()
        assert data['mode'] == mode and data['channel_warning']
        assert data['packs'] and all(mode in item['modes'] for item in data['packs'])
        assert client.get('/api/provider-packs?mode=not-supported').status_code == 422
        assert client.post('/api/provider-packs').status_code == 405


def test_manual_economy_does_not_require_hidden_text_api_and_visual_autocut_needs_no_asr(service, tmp_path):
    data = packs.catalogue(tmp_path, service)
    manual = by_id(data['packs'], 'story-economy-manual')
    generated = by_id(data['packs'], 'story-economy-generated')
    assert manual['text_input'] == 'manual'
    assert by_id(manual['dependencies'], 'manual-text')['model'] == 'local_rules'
    assert 'cloud-text' not in {item['id'] for item in manual['dependencies']}
    text = by_id(generated['dependencies'], 'cloud-text')
    assert text['price']['unit'] == 'reserved_call' and not text['price']['verified']
    assert 'Резерв' in text['price']['unknown_reason']
    visual = by_id(data['packs'], 'autocut-visual')
    assert all(dep['provider'] == 'local' for dep in visual['dependencies'])
    assert not {'transcript', 'local-planner', 'api-planner'} & {dep['id'] for dep in visual['dependencies']}
    for item in data['packs']:
        if item['cost_tier'] == 'local':
            assert all(dep['price']['amount'] == 0 and dep['price']['unit'] == 'API' for dep in item['dependencies'])


def test_current_and_expired_user_tariff_values_units_sources_are_preserved(service, tmp_path):
    model = 'fal-ai/flux/schnell'
    date = datetime.now(timezone.utc).date().isoformat()
    source = 'https://fal.ai/models/fal-ai/flux/schnell'
    set_model_tariff(tmp_path, model, usd=.012, unit='megapixel_rounded_up', source=source, checked_at=date, reviewed=True)
    price = by_id(by_id(packs.catalogue(tmp_path, service)['packs'], 'story-economy-manual')['dependencies'], 'cloud-images')['price']
    assert price['amount'] == .012 and price['unit'] == 'megapixel_rounded_up'
    assert price['source_url'] == source and price['observed_at'] == date
    assert price['verified'] and price['status'] == 'user_reviewed'
    with sqlite3.connect(tmp_path / 'provider-ledger.sqlite3') as db:
        quote = json.loads(db.execute('SELECT quote_json FROM model_tariffs WHERE model=?', (model,)).fetchone()[0])
        quote['checked_at'] = (datetime.now(timezone.utc).date() - timedelta(days=31)).isoformat()
        db.execute('UPDATE model_tariffs SET quote_json=? WHERE model=?', (json.dumps(quote), model))
    expired = packs.model_price(tmp_path, model)
    assert expired['amount'] == .012 and expired['unit'] == price['unit']
    assert not expired['verified'] and expired['status'] == 'expired'


def test_channel_roles_use_effective_overrides_and_actual_credential_adapter(service, tmp_path, monkeypatch):
    config = service.config()
    config.llm.model = 'global-model'
    channel = config.channels[0]
    channel.llm = LLMConfig(model='channel-model', api_key_env='OPENAI_API_KEY')
    channel.agent_profiles = {'editor': AgentProfile(enabled=True, provider='fal', model='openai/gpt-4.1-mini', key_ref='role')}
    channel.niche.proposal_method = 'api'
    service.save_config(config.model_dump())
    calls = []
    monkeypatch.setattr(packs, '_credential_present', lambda provider, env=None: calls.append((provider, env)) or provider in ('fal', 'openai'))
    global_data = packs.catalogue(tmp_path, service)
    data = packs.catalogue(tmp_path, service, channel_id='main')
    assert data['scope'] == 'effective_channel'
    assert by_id(global_data['addons'], 'role-writer')['model'] == 'global-model'
    assert by_id(data['addons'], 'role-writer')['model'] == 'channel-model'
    assert by_id(data['addons'], 'role-writer')['readiness'] == 'configured'
    editor = by_id(data['addons'], 'role-editor')
    assert editor['model'] == 'openai/gpt-4.1-mini' and editor['required']
    assert editor['readiness'] == 'configured'
    assert ('fal', None) in calls and ('openai', 'OPENAI_API_KEY') in calls
    assert not any(provider == 'autotube_editor' for provider, _ in calls)
    assert all(item['readiness']['status'] != 'ready' for item in data['packs'])


def test_channel_required_research_publishing_and_review_are_not_sold_as_optional(service, tmp_path):
    config = service.config()
    channel = config.channels[0]
    channel.niche.proposal_method = 'api'
    channel.niche.research_mode = 'youtube'
    channel.publishing.enabled = True
    channel.production.fiction = False
    config.editorial_review.enabled = True
    service.save_config(config.model_dump())
    data = packs.catalogue(tmp_path, service, 'story', 'main')
    for ident in ('role-editor', 'role-researcher', 'role-quality', 'fact-sources', 'youtube-research', 'youtube-publish'):
        assert by_id(data['addons'], ident)['required'], ident
    local = by_id(data['packs'], 'story-own')
    assert 'AutoTube · Проверка качества' in local['readiness']['missing']
    assert 'Публикация на YouTube' in local['readiness']['unchecked']
    assert any('не делает' in note for note in local['limitations'])


def test_named_gemini_profile_and_its_input_output_tariff_are_shown_without_exposing_key(service, tmp_path, monkeypatch):
    config = service.config()
    gemini = dict(profile_id='named', model='gemini-2.5-flash', input_usd_per_million=.3, output_usd_per_million=2.5,
                  price_confirmed_at=datetime.now(timezone.utc).date().isoformat())
    config.production.story.update(gemini=gemini)
    service.save_config(config.model_dump())
    monkeypatch.setattr(packs, 'gemini_key', lambda cfg: 'synthetic-secret-never-output' if cfg.profile_id == 'named' else None)
    data = packs.catalogue(tmp_path, service)
    item = by_id(data['addons'], 'gemini-text')
    assert item['readiness'] == 'configured' and item['price']['amount'] == .3
    assert item['price']['verified'] and '2.5 USD / 1M output tokens' in item['price']['unknown_reason']
    assert 'synthetic-secret' not in json.dumps(data)


def test_visual_channel_does_not_require_editorial_director_but_enabled_captions_need_transcript(service, tmp_path):
    config = service.config()
    config.channels[0].production.format = 'autocut'
    service.save_config(config.model_dump())
    data = packs.catalogue(tmp_path, service, 'autocut', 'main')
    assert not by_id(data['addons'], 'role-director')['required']
    assert by_id(data['addons'], 'channel-subtitles')['required']
    assert by_id(data['packs'], 'autocut-visual')['dependencies'][0]['provider'] == 'local'


def test_reviewed_fiction_needs_sources_but_story_never_runs_analyst(service, tmp_path):
    config = service.config()
    config.llm.model = 'configured-model'
    config.editorial_review.enabled = True
    assert config.channels[0].production.fiction
    service.save_config(config.model_dump())
    data = packs.catalogue(tmp_path, service, 'story', 'main')
    assert by_id(data['addons'], 'fact-sources')['required']
    assert not by_id(data['addons'], 'role-analyst')['required']


def test_fal_role_discloses_larger_configured_reservation(service, tmp_path):
    config = service.config()
    config.llm = LLMConfig(provider='fal', model='openai/gpt-4.1-mini', reservation_usd_per_call=.5)
    service.save_config(config.model_dump())
    editor = by_id(packs.catalogue(tmp_path, service)['addons'], 'role-editor')
    assert '0.5 USD/запрос' in editor['price']['unknown_reason']
    assert editor['price']['unit'] == 'reserved_call'
