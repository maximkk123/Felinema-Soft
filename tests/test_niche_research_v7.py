from datetime import datetime, timedelta, timezone
from types import SimpleNamespace
import json
import sqlite3
from contextlib import contextmanager

import httpx
import pytest

from autotube.niche_research import NicheResearch, authorized_anomalies


def test_empty_research_http_response_has_explicit_report_field(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from autotube.router import create_router
    router=create_router(tmp_path,lambda _:None,lambda:[],lambda _:None)
    app=FastAPI();app.include_router(router)
    try:
        response=TestClient(app).get('/api/autotube/channels/main/niche/research')
        assert response.status_code==200 and response.json()=={'report':None}
    finally:
        router.service.close()


class Service:
    def __init__(self,path,handler):
        self.data_dir=path
        self.path=path/'research.db'
        self.niche=SimpleNamespace(research_mode='youtube',proposal_method='api',research_region='US',research_refresh_hours=24)
        self.publisher=SimpleNamespace(client=httpx.Client(transport=httpx.MockTransport(handler)),_token=lambda a,b:'synthetic-test-token')
    @contextmanager
    def db(self):
        with sqlite3.connect(self.path) as db:
            db.row_factory=sqlite3.Row
            yield db
    def channel_config(self,ident,config_override=None):
        # Match the service interface; this research fixture has no production
        # profile and must not manufacture admissible production capabilities.
        return config_override,SimpleNamespace(id=ident,youtube_channel_id='UCsynthetic',language='ru',niche=self.niche)
    def publisher_for(self,channel):return self.publisher


def test_no_topic_queries_real_api_contract_chart_and_records_provenance(tmp_path):
    calls=[]
    def handler(request):
        calls.append(request)
        assert request.url.host=='www.googleapis.com'
        assert request.url.params['chart']=='mostPopular'
        assert request.headers['Authorization']=='Bearer synthetic-test-token'
        return httpx.Response(200,json={'items':[{'id':'abcdefghijk','snippet':{'title':'Example','publishedAt':'2026-01-01T00:00:00Z','channelId':'UCexample'},'statistics':{'viewCount':'100'},'contentDetails':{'duration':'PT30S'}}]})
    service=Service(tmp_path,handler);research=NicheResearch(service)
    result=research.collect('one')
    assert len(calls)==1 and result['items'][0]['statistics']['viewCount']==100
    assert result['items'][0]['faceless']==result['items'][0]['format']=='unknown'
    assert not result['derived_metrics_enabled']
    assert research.latest('one')['id']==result['id']
    assert research.latest('two') is None
    assert 'synthetic-test-token' not in service.path.read_bytes().decode('latin1')
    with service.db() as db:db.execute('UPDATE niche_research SET expires=?',('2000-01-01T00:00:00+00:00',))
    assert research.latest('one') is None


def test_api_failure_stops_without_partial_or_guessed_evidence(tmp_path):
    research=NicheResearch(Service(tmp_path,lambda request:httpx.Response(403,json={'error':{'message':'private'}})))
    with pytest.raises(ValueError,match='HTTP 403'):research.collect('one')
    assert research.latest('one') is None


@pytest.mark.parametrize('failure', ['network', 'json', 'items', 'limit', 'nested'])
def test_invalid_upstream_is_bounded_sanitized_and_never_saved(tmp_path, failure):
    def handler(request):
        if failure == 'network':
            raise httpx.ConnectError('private-token-in-upstream-error', request=request)
        if failure == 'json':
            return httpx.Response(200, text='private-token-in-upstream-error')
        if failure == 'items':
            return httpx.Response(200, json={'items': [None]})
        if failure == 'limit':
            return httpx.Response(200, json={'items': [{}] * 13})
        return httpx.Response(200, json={'items': [{'id': 'abcdefghijk', 'snippet': None}]})
    research=NicheResearch(Service(tmp_path, handler))
    with pytest.raises(ValueError) as error:
        research.collect('one')
    assert 'private-token' not in str(error.value)
    assert research.latest('one') is None


def test_search_details_must_match_requested_ids(tmp_path):
    def handler(request):
        if request.url.path.endswith('/search'):
            return httpx.Response(200, json={'items': [{'id': {'videoId': 'abcdefghijk'}}]})
        return httpx.Response(200, json={'items': [{'id': 'zzzzzzzzzzz', 'snippet': {}}]})
    research=NicheResearch(Service(tmp_path, handler))
    with pytest.raises(ValueError, match='вне запрошенного набора'):
        research.collect('one', query='topic')
    assert research.latest('one') is None


def test_automatic_research_reuses_fresh_exact_profile_and_disabled_never_calls(tmp_path):
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(200,json={'items':[{'id':'abcdefghijk','snippet':{'title':'Observed example'}}]})
    service=Service(tmp_path,handler)
    research=NicheResearch(service)
    first=research.ensure_automatic('one')
    assert first['language']=='ru' and first['query']==''
    assert NicheResearch(service).ensure_automatic('one')['id']==first['id']
    assert len(calls)==1
    service.niche.research_region='DE'
    assert research.ensure_automatic('one')['region']=='DE'
    assert len(calls)==2
    service.niche.research_mode='off'
    assert research.ensure_automatic('one') is None and len(calls)==2


def test_automatic_research_failure_cooldown_survives_restart(tmp_path):
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(429)
    service=Service(tmp_path,handler)
    with pytest.raises(ValueError,match='HTTP 429'):
        NicheResearch(service).ensure_automatic('one')
    with pytest.raises(ValueError,match='ожидает повторной проверки'):
        NicheResearch(service).ensure_automatic('one')
    assert len(calls)==1
    assert NicheResearch(service).latest('one') is None


def test_autopilot_observations_are_attached_to_exact_approved_course_once(tmp_path, monkeypatch):
    from autotube.service import AutoTubeService
    from autotube.workflows import Workflow
    service=AutoTubeService(tmp_path,lambda _:pytest.fail('No render should start'),lambda:[],lambda _:None)
    # Obtain a valid creative profile using the actual local proposal schema.
    profile=service.courses.propose('main',approve_if_trusted=False)['candidate']['profile']
    candidate=service.courses.state('main')['candidate']
    service.courses.reject('main',candidate['id'],candidate['version'])
    profile=profile | {'niche':'A different evidence-based creative direction'}
    config=service.config()
    channel=config.channels[0]
    channel.operating_mode='autotube';channel.scheduler_enabled=True
    channel.youtube_channel_id='UC'+'a'*22
    channel.niche.require_initial_approval=False;channel.niche.trust_auto_selection=True
    channel.niche.proposal_method='api';channel.niche.research_mode='youtube'
    config.scheduler.active_channel_ids=['main']
    service.save_config(config.model_dump())
    requests=[];prompts=[]
    def upstream(request):
        requests.append(request)
        return httpx.Response(200,json={'items':[{'id':'abcdefghijk','snippet':{'title':'Current observation'}}]})
    publisher=SimpleNamespace(client=httpx.Client(transport=httpx.MockTransport(upstream)),_token=lambda *args:'synthetic-only')
    monkeypatch.setattr(service,'publisher_for',lambda _:publisher)
    def course_response(self,role,prompt,checkpoint):
        prompts.append(prompt)
        return profile
    monkeypatch.setattr(Workflow,'call',course_response)
    service._prepare_automatic_courses(service.config())
    active=service.courses.state('main')['active']
    assert active and active['approval']['method']=='explicit_trust_auto_selection'
    research=NicheResearch(service).latest('main')
    assert any(item.get('research_id')==research['id'] for item in active['evidence']['references'])
    assert 'Current observation' in prompts[0]
    service._prepare_automatic_courses(service.config())
    assert len(requests)==len(prompts)==1
    assert service.courses.state('main')['active']['id']==active['id']
    publisher.client.close()


def test_authorized_statistics_have_no_future_leakage_or_invented_velocity():
    now=datetime(2026,10,15,tzinfo=timezone.utc)
    def row(ident,views,at=now):
        return {'source':'authorized_dataset','video_id':ident,'channel_id':ident,'views':views,'format':'long','language':'ru','published_at':(now-timedelta(days=2)).isoformat(),'observed_at':at.isoformat()}
    values=[row(str(i),100) for i in range(6)]+[row('outlier',1000),row('outlier',999999,now+timedelta(days=1))]
    result=authorized_anomalies(values,as_of=now.isoformat(),derivatives_permitted=True)
    outlier=next(r for r in result if r['video_id']=='outlier')
    assert outlier['views']==1000 and outlier['score']>9
    assert all(r['velocity_views_per_hour'] is None for r in result)
    values.append(row('outlier',500,now-timedelta(hours=1)))
    result=authorized_anomalies(values,as_of=now.isoformat(),derivatives_permitted=True)
    assert next(r for r in result if r['video_id']=='outlier')['velocity_views_per_hour']==500
    with pytest.raises(ValueError):authorized_anomalies(values,as_of=now.isoformat())
    values[0]['source']='youtube_data_api'
    with pytest.raises(ValueError,match='YouTube'):authorized_anomalies(values,as_of=now.isoformat(),derivatives_permitted=True)


def test_sparse_or_incomparable_cohort_keeps_unknown_score():
    values=[{'video_id':'a','views':999999,'source':'authorized_dataset','observed_at':'2026-10-15T00:00:00Z','published_at':'2020-01-01T00:00:00Z'}]
    result=authorized_anomalies(values,as_of='2026-10-15T00:00:00Z',derivatives_permitted=True)
    assert result[0]['score'] is None and result[0]['confidence']=='insufficient_data'
