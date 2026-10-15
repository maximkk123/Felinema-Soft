"""Gemini transport contract tests. No live requests, credentials or paid calls."""
from datetime import datetime, timezone
import json
import sqlite3
from types import SimpleNamespace

import httpx
import pytest

from autotube.gemini import GeminiTextConfig, GeminiTextClient, GeminiDeferred, gemini_preflight, gemini_estimate
from studio.providers import ProviderError


def configured(**values):
    now = datetime.now(timezone.utc).isoformat()
    return GeminiTextConfig(project_id="shared-project", model="gemini-contract-test", billing_tier="free",
                            tier_confirmed_at=now, price_confirmed_at=now, model_free_tier_confirmed=True,
                            data_use_accepted=True, **values)


def context(path):
    return SimpleNamespace(data_dir=path, job_id="test", check_cancel=lambda: None)


def complete(text="Complete narration."):
    return httpx.Response(200, json={"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": text}]}}], "usageMetadata": {"promptTokenCount": 5, "candidatesTokenCount": 5}})


def test_unknown_tier_is_not_zero_and_never_calls_transport(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "contract-secret")
    config = GeminiTextConfig(model="gemini-contract-test", project_id="project")
    assert gemini_estimate(config, calls=1, input_characters=100)["estimated_usd"] is None
    requests = []
    client = GeminiTextClient(config, context(tmp_path), transport=httpx.MockTransport(lambda request: requests.append(request)))
    with pytest.raises(ProviderError, match="тариф"):
        client.generate_text("Write", json_mode=False)
    assert not requests
    client.close()


def test_explicit_credential_overrides_google_env_and_cache_survives_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("CHANNEL_A_GEMINI", "chosen-key")
    monkeypatch.setenv("GOOGLE_API_KEY", "wrong-project-key")
    monkeypatch.setenv("GEMINI_API_KEY", "wrong-default-key")
    requests = []
    def transport(request):
        requests.append(request)
        assert request.headers["x-goog-api-key"] == "chosen-key"
        assert request.url.host == "generativelanguage.googleapis.com" and str(request.url).endswith("gemini-contract-test:generateContent")
        assert not request.url.query
        assert json.loads(request.content)["generationConfig"]["responseMimeType"] == "application/json"
        return complete('{"text":"chosen-key"}')
    config = configured(key_env="CHANNEL_A_GEMINI", profile_id="channel-a")
    for _ in range(2):
        client = GeminiTextClient(config, context(tmp_path), transport=httpx.MockTransport(transport))
        assert json.loads(client.generate_text("Prompt"))["text"] == "[REDACTED]"
        client.close()
    assert len(requests) == 1
    with sqlite3.connect(tmp_path / "provider-ledger.sqlite3") as db:
        row = db.execute("SELECT provider,confirmed_micros,response_json FROM operations").fetchone()
        assert row[:2] == ("gemini", 0)
        assert "chosen-key" not in row[2]
    assert "chosen-key" not in (tmp_path / "gemini-text.sqlite3").read_bytes().decode("latin1")


def test_free_only_cannot_spend_even_with_video_approval(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "contract-secret")
    cfg = configured().model_copy(update={"billing_tier": "paid", "input_usd_per_million": 1, "output_usd_per_million": 2})
    assert any("Только бесплатно" in e for e in gemini_preflight(cfg, paid_approved=True))
    cfg.spend_policy = "free_first"
    assert any("отдельного разрешения" in e for e in gemini_preflight(cfg, paid_approved=True))
    cfg.paid_fallback_approved = True
    assert not gemini_preflight(cfg, paid_approved=True)


def test_project_quota_shared_across_channels_keys_and_restart(tmp_path, monkeypatch):
    monkeypatch.setenv("CHANNEL_A_GEMINI", "a")
    monkeypatch.setenv("CHANNEL_B_GEMINI", "b")
    requests = []
    def transport(request):
        requests.append(request)
        return httpx.Response(429, headers={"Retry-After": "120"}, json={"error": {"details": [{"@type": "type.googleapis.com/google.rpc.RetryInfo", "retryDelay": "150s"}]}})
    one = GeminiTextClient(configured(key_env="CHANNEL_A_GEMINI"), context(tmp_path), transport=httpx.MockTransport(transport))
    with pytest.raises(GeminiDeferred) as first:
        one.generate_text("Part one", json_mode=False)
    one.close()
    two = GeminiTextClient(configured(key_env="CHANNEL_B_GEMINI", profile_id="b"), context(tmp_path), transport=httpx.MockTransport(transport))
    with pytest.raises(GeminiDeferred) as second:
        two.generate_text("Different channel prompt", json_mode=False)
    two.close()
    assert second.value.retry_at >= first.value.retry_at and len(requests) == 1
    with sqlite3.connect(tmp_path / "gemini-text.sqlite3") as db:
        assert db.execute("SELECT state FROM requests").fetchone()[0] == "waiting"


@pytest.mark.parametrize("finish", ["MAX_TOKENS", "SAFETY", "RECITATION", None])
def test_truncation_and_refusal_never_become_finished_script(tmp_path, monkeypatch, finish):
    monkeypatch.setenv("GEMINI_API_KEY", "contract-secret")
    calls = []
    def transport(request):
        calls.append(request)
        return httpx.Response(200, json={"candidates": [{"finishReason": finish, "content": {"parts": [{"text": "partial"}]}}]})
    client = GeminiTextClient(configured(), context(tmp_path), transport=httpx.MockTransport(transport))
    for _ in range(2):
        with pytest.raises(ProviderError):
            client.generate_text("Part", json_mode=False)
    assert len(calls) == 1
    client.close()


def test_local_limiter_is_project_wide_not_key_wide(tmp_path, monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "contract-secret")
    a = GeminiTextClient(configured(requests_per_minute=1), context(tmp_path), transport=httpx.MockTransport(lambda _: complete()))
    assert a.generate_text("One", json_mode=False)
    a.close()
    b = GeminiTextClient(configured(requests_per_minute=100, profile_id="b"), context(tmp_path), transport=httpx.MockTransport(lambda _: pytest.fail("Project cap escaped")))
    with pytest.raises(GeminiDeferred):
        b.generate_text("Two", json_mode=False)
    b.close()


def test_usage_metadata_persists_only_documented_nonnegative_integer_counters(tmp_path, monkeypatch):
    key='AIza'+'q'*35
    monkeypatch.setenv('GEMINI_API_KEY',key)
    def response(_):
        value=complete().json()
        value['usageMetadata']={'promptTokenCount':5,'candidatesTokenCount':9,'totalTokenCount':14,
            'cachedContentTokenCount':-1,'thoughtsTokenCount':True,'toolUsePromptTokenCount':'3',
            'apiKey':key,'unknown':{'token':key},'promptTokensDetails':[{'secret':key}]}
        return httpx.Response(200,json=value)
    client=GeminiTextClient(configured(),context(tmp_path),transport=httpx.MockTransport(response))
    client.generate_text('Narration',json_mode=False);client.close()
    with sqlite3.connect(tmp_path/'gemini-text.sqlite3') as db:
        details=json.loads(db.execute('SELECT details FROM requests').fetchone()[0])
    assert details['usage']=={'promptTokenCount':5,'candidatesTokenCount':9,'totalTokenCount':14}
    assert details['project_limits']['effective_requests_per_minute']==5
    for path in (tmp_path/'gemini-text.sqlite3',tmp_path/'provider-ledger.sqlite3'):
        assert key.encode() not in path.read_bytes()


def test_key_shaped_project_is_rejected_without_http_error_echo_or_profile_export(tmp_path,monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from autotube.router import create_router
    key='AIza'+'x'*35
    router=create_router(tmp_path,lambda _:None,lambda:[],lambda _:None)
    app=FastAPI();app.include_router(router)
    with TestClient(app) as http:
        response=http.put('/api/autotube/channels/main',json={'llm':{'provider':'gemini','gemini':{'project_id':key}}})
        assert response.status_code==422 and key not in response.text
        assert '[REDACTED]' in response.text
        monkeypatch.setenv('GEMINI_API_KEY',key)
        saved=http.put('/api/autotube/channels/main',json={'llm':{'provider':'gemini','gemini':configured().model_dump()}})
        assert saved.status_code==200
        exported=http.get('/api/autotube/channels/export')
        assert exported.status_code==200 and key not in exported.text
        assert 'GEMINI_API_KEY' in exported.text


def test_project_limit_readout_is_read_only_and_exposes_sticky_minimum(tmp_path):
    from autotube.gemini import project_limit_status
    from autotube.models import StoryConfig
    from autotube.story_budget import estimate_story
    initial=project_limit_status(configured(requests_per_minute=50),tmp_path)
    assert not initial['persisted'] and initial['effective_requests_per_minute'] is None
    assert not (tmp_path/'gemini-text.sqlite3').exists()
    low=GeminiTextClient(configured(requests_per_minute=2,max_parallel=1),context(tmp_path),transport=httpx.MockTransport(lambda _:pytest.fail('Readout must not call API')))
    low.close()
    before=(tmp_path/'gemini-text.sqlite3').read_bytes()
    high=configured(requests_per_minute=50,max_parallel=8)
    limits=project_limit_status(high,tmp_path)
    assert limits['effective_requests_per_minute']==2 and limits['effective_max_parallel']==1
    assert limits['requested_requests_per_minute']==50 and limits['next_requests_per_minute']==2
    assert limits['increase_supported'] is True and limits['policy']=='persisted_conservative_minimum'
    assert limits['provider_quota_remaining'] is None
    assert (tmp_path/'gemini-text.sqlite3').read_bytes()==before
    quote=estimate_story(StoryConfig(text_provider='gemini',gemini=high),data_dir=tmp_path)
    assert quote['text_project_limits']==limits


def test_story_budget_higher_limit_requires_explicit_override_and_preserves_gemini_unknown():
    from autotube.models import StoryConfig
    from autotube.story_budget import estimate_story
    with pytest.raises(ValueError):
        StoryConfig(max_video_budget_usd=2.01)
    config = StoryConfig(script_text="A valid short narration.", generation_count=1, max_video_budget_usd=10, budget_override_approved=True)
    assert estimate_story(config)["budget"] == 10
    config.text_provider = "gemini"
    estimate = estimate_story(config)
    assert not estimate["prices_verified"] and not estimate["within_budget"]
    assert next(s for s in estimate["stages"] if s["stage"] == "storyboard")["estimated_usd"] is None
    config.gemini = configured()
    free = estimate_story(config)
    assert free["prices_verified"] and free["text_requires_key"] == "gemini"
    assert next(s for s in free["stages"] if s["stage"] == "storyboard")["price_status"] == "user_confirmed_free_tier"
    assert free["budget"] == 10


def test_direct_openai_uses_official_endpoint_and_independent_key(tmp_path, monkeypatch):
    from autotube.openai_text import OpenAITextConfig, OpenAITextClient
    from studio.providers import ProviderClient
    monkeypatch.setenv("MY_OPENAI_WRITER_KEY", "openai-contract-secret")
    monkeypatch.setenv("FAL_KEY", "wrong-fal-key")
    monkeypatch.setattr("studio.cloud.socket.getaddrinfo", lambda *a, **k: [(2,1,6,"",("93.184.216.34",443))])
    requests = []
    def transport(request):
        requests.append(request)
        assert str(request.url) == "https://api.openai.com/v1/chat/completions"
        assert request.headers["Authorization"] == "Bearer openai-contract-secret"
        payload = json.loads(request.content)
        assert payload["model"] == "model-contract-test" and payload["max_tokens"] == 8192
        return httpx.Response(200, json={"choices":[{"finish_reason":"stop","message":{"content":"Complete direct narration."}}]})
    ctx = context(tmp_path)
    underlying = ProviderClient(tmp_path, "test", 2, approved=True, ctx=ctx, transport=httpx.MockTransport(transport))
    client = OpenAITextClient(OpenAITextConfig(model="model-contract-test",key_env="MY_OPENAI_WRITER_KEY"), ctx, budget_usd=2, paid_approved=True, provider_client=underlying)
    assert client.generate_text("Write", json_mode=False) == "Complete direct narration."
    assert client.generate_text("Write", json_mode=False) == "Complete direct narration."
    assert len(requests) == 1
    client.close(); underlying.close()


def test_measured_duration_dominates_targets_in_final_estimate():
    from autotube.models import StoryConfig
    from autotube.story_budget import estimate_story
    config = StoryConfig(script_text="A complete sentence.", generation_count=1, target_duration_seconds=10, duration_mode="exact")
    assert estimate_story(config, actual_seconds=9.8)["estimated_duration_seconds"] == 9.8
    config.duration_mode = "range"
    config.duration_min_seconds = 5
    config.duration_max_seconds = 20
    assert estimate_story(config, actual_seconds=14.7)["estimated_duration_seconds"] == 14.7
