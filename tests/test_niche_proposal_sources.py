"""Manual niche selection uses saved evidence and never silently starts research."""
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import httpx
import pytest

from autotube.niche_research import NicheResearch
from autotube.service import AutoTubeService
from autotube.workflows import Workflow


@pytest.fixture
def configured(tmp_path, monkeypatch):
    service = AutoTubeService(tmp_path, lambda _: pytest.fail('No render requested'), lambda: [], lambda _: None)
    template = service.courses.propose('main', approve_if_trusted=False)['candidate']['profile']
    config = service.config()
    channel = config.channels[0]
    channel.language = 'en'
    channel.youtube_channel_id = 'UC' + 'a' * 22
    channel.niche.proposal_method = 'api'
    channel.niche.research_mode = 'youtube'
    config.budget.paid_operations_approved = True
    config.llm.model = 'test-editor-model'
    service.save_config(config.model_dump())
    requests, prompts = [], []

    def upstream(request):
        requests.append(request)
        return httpx.Response(200, json={'items': [{'id': 'abcdefghijk', 'snippet': {'title': 'Observed lighthouse example'}}]})

    client = httpx.Client(transport=httpx.MockTransport(upstream))
    monkeypatch.setattr(service, 'publisher_for', lambda _: SimpleNamespace(client=client, _token=lambda *_: 'synthetic-oauth'))
    monkeypatch.setattr(Workflow, 'call', lambda self, role, prompt, checkpoint: prompts.append(prompt) or template)
    yield service, requests, prompts
    client.close()
    service.close()


def test_local_template_source_is_explicit_and_reject_changes_direction(tmp_path, monkeypatch):
    service = AutoTubeService(tmp_path, lambda _: None, lambda: [], lambda _: None)
    monkeypatch.setattr(Workflow, 'call', lambda *_: pytest.fail('Template cannot call an editor'))
    monkeypatch.setattr(service, 'publisher_for', lambda *_: pytest.fail('Template cannot research YouTube'))
    try:
        first = service.courses.propose('main')['candidate']
        repeated = service.courses.propose('main')['candidate']
        assert first['profile'] == repeated['profile']
        assert repeated['evidence']['proposal_source'] == {
            'kind': 'local_template', 'template_count': 4, 'user_brief_used': False,
            'measured_references': 0, 'youtube_observations_used': False,
        }
        service.courses.reject('main', repeated['id'], repeated['version'])
        other = service.courses.propose('main')['candidate']
        assert other['profile']['niche'] != first['profile']['niche']
        assert other['evidence']['replaces_rejected_versions'] == [repeated['version']]
        assert service.budget_summary('main')['reserved_usd'] == 0
    finally:
        service.close()


def test_configured_research_missing_stops_before_model_or_external_request(configured):
    service, requests, prompts = configured
    with pytest.raises(ValueError, match='нужны свежие наблюдения'):
        service.courses.propose('main', method='api')
    assert requests == prompts == []


@pytest.mark.parametrize('research_mode', ['youtube', 'off'])
def test_manual_model_uses_matching_saved_observations_and_records_source(configured, research_mode):
    service, requests, prompts = configured
    config = service.config()
    config.channels[0].niche.research_mode = research_mode
    service.save_config(config.model_dump())
    report = NicheResearch(service).collect('main')
    result = service.courses.propose('main', method='api')['candidate']
    assert len(requests) == 1, 'Proposal must reuse the explicit research, not query YouTube again'
    assert len(prompts) == 1 and 'Observed lighthouse example' in prompts[0]
    assert any(item.get('research_id') == report['id'] for item in result['evidence']['references'])
    assert result['evidence']['proposal_source'] == {
        'kind': 'editor_model', 'provider': service.config().llm.provider,
        'model': 'test-editor-model', 'youtube_observations_used': True, 'research_id': report['id'],
    }


@pytest.mark.parametrize('change', ['region', 'language', 'scope', 'old', 'empty', 'query_limits'])
@pytest.mark.parametrize('research_mode', ['youtube', 'off'])
def test_configured_research_mismatch_stops_before_model(configured, change, research_mode):
    service, requests, prompts = configured
    research = NicheResearch(service)
    report = research.collect('main')
    config = service.config()
    channel = config.channels[0]
    channel.niche.research_mode = research_mode
    if change == 'region':
        channel.niche.research_region = 'DE'
    elif change == 'language':
        channel.language = 'ru'
    elif change == 'scope':
        channel.niche.research_scope = 'discovery'
    elif change == 'old':
        report['observed_at'] = (datetime.now(timezone.utc) - timedelta(hours=25)).isoformat()
    elif change == 'empty':
        report['items'] = []
    else:
        channel.niche.research_scope = 'discovery'
        report.update(research_scope='discovery', selection_ready=True,
                      discovery_options={'max_queries': 1, 'max_quota_units': 102})
    service.save_config(config.model_dump())
    with service.db() as db:
        db.execute('UPDATE niche_research SET report=? WHERE id=?', (json.dumps(report), report['id']))
    with pytest.raises(ValueError, match='нужны свежие наблюдения'):
        service.courses.propose('main', method='api')
    assert len(requests) == 1 and prompts == []


def test_model_without_research_does_not_claim_observations(configured):
    service, requests, prompts = configured
    config = service.config()
    config.channels[0].niche.research_mode = 'off'
    service.save_config(config.model_dump())
    candidate = service.courses.propose('main', method='api')['candidate']
    assert candidate['evidence']['proposal_source']['youtube_observations_used'] is False
    assert candidate['evidence']['proposal_source']['research_id'] is None
    assert len(prompts) == 1 and requests == []
