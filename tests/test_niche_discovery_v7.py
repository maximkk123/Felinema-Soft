from concurrent.futures import ThreadPoolExecutor
import json
import threading
import uuid

import httpx
import pytest

from autotube.niche_discovery import NicheDiscovery
from test_niche_research_v7 import Service


def video(ident, title, channel='one'):
    return {'id': ident, 'snippet': {'title': title, 'channelId': channel, 'publishedAt': '2026-10-01T00:00:00Z'},
            'statistics': {'viewCount': '120'}, 'contentDetails': {'duration': 'PT4M'}}


def upstream(calls, after_search=None):
    def handler(request):
        calls.append(request)
        if request.url.params.get('chart'):
            return httpx.Response(200, json={'items': [video('aaaaaaaaaaa', 'Harbor night mystery'), video('bbbbbbbbbbb', 'Garden weather diary')]})
        if request.url.path.endswith('/search'):
            if after_search:
                after_search()
            return httpx.Response(200, json={'items': [{'id': {'videoId': 'ccccccccccc'}}, {'id': {'videoId': 'ddddddddddd'}}]})
        return httpx.Response(200, json={'items': [video('ccccccccccc', 'Coastal lighthouse history', 'two'), video('ddddddddddd', 'Coastal dawn sketch', 'three')]})
    return handler


def test_bounded_live_contract_builds_cards_and_idempotent_restart_preserves_dates(tmp_path):
    calls=[]; service=Service(tmp_path, upstream(calls)); discovery=NicheDiscovery(service)
    ident=str(uuid.uuid4())
    result=discovery.run('one',request_id=ident,max_queries=4,max_quota_units=203)
    # Both searches return the same IDs: the second detail lookup reuses its receipt.
    assert result['status']=='completed' and len(calls)==4
    report=result['report']
    assert report['reserved_quota_units']==202 and len(report['branches'])==2
    assert report['branches'][1]['stopped']=='no_new_observations'
    assert report['selection_ready'] and len(report['evidence_cards'])==2
    assert len(report['items'])==4 and all(c['faceless']['state']=='unknown' and c['anomaly'] is None for c in report['evidence_cards'])
    assert 'следующая' in report['diagnostic'].lower()
    assert not report['derived_metrics_enabled'] and not report['quota_is_money']
    assert report['requests'][1]['resource']=='search' and report['requests'][1]['units']==100
    assert NicheDiscovery(service).run('one',request_id=ident,max_queries=4,max_quota_units=203)==result
    assert len(calls)==4
    # Rebuild a checkpoint whose final report was not committed: request receipts
    # are reused even though all quota is already reserved.
    with service.db() as db:db.execute("UPDATE niche_discovery_runs SET status='running',report=NULL WHERE id=?",(ident,))
    recovered=NicheDiscovery(service).run('one',request_id=ident,max_queries=4,max_quota_units=203)
    assert len(calls)==4 and recovered['report']['items']==report['items']
    assert recovered['report']['evidence_cards']==report['evidence_cards']
    with pytest.raises(ValueError,match='другим каналом'):
        discovery.run('two',request_id=ident,max_queries=4,max_quota_units=203)
    assert 'synthetic-test-token' not in service.path.read_bytes().decode('latin1')


def test_unknown_search_outcome_keeps_reserved_quota_and_does_not_replay(tmp_path):
    calls=[]
    def handler(request):
        calls.append(request)
        if request.url.params.get('chart'):
            return httpx.Response(200,json={'items':[video('aaaaaaaaaaa','A precise unusual theme')]})
        raise httpx.ReadTimeout('private transport token',request=request)
    service=Service(tmp_path,handler);discovery=NicheDiscovery(service);ident=str(uuid.uuid4())
    result=discovery.run('one',request_id=ident)
    assert result['status']=='partial' and result['reserved_quota_units']==101
    assert not result['report']['selection_ready'] and len(result['report']['items'])==1
    assert 'private transport' not in json.dumps(result)
    with service.db() as db:db.execute("UPDATE niche_discovery_runs SET status='running',report=NULL WHERE id=?",(ident,))
    retry=NicheDiscovery(service).run('one',request_id=ident)
    assert len(calls)==2 and retry['reserved_quota_units']==101
    assert 'неизвестен' in retry['report']['diagnostic']


def test_cancel_during_active_request_returns_promptly_and_blocks_detail_fetch(tmp_path):
    entered=threading.Event();release=threading.Event();calls=[]
    def pause():
        entered.set();assert release.wait(5)
    service=Service(tmp_path,upstream(calls,pause));discovery=NicheDiscovery(service);ident=str(uuid.uuid4())
    with ThreadPoolExecutor() as pool:
        future=pool.submit(discovery.run,'one',request_id=ident)
        assert entered.wait(5)
        assert discovery.cancel('one',ident)['cancelled']
        release.set();result=future.result(timeout=5)
    assert result['status']=='cancelled' and len(calls)==2
    assert result['reserved_quota_units']==101 and len(result['report']['items'])==2
    assert not result['report']['selection_ready']
    assert NicheDiscovery(service).run('one',request_id=ident)['status']=='cancelled' and len(calls)==2


def test_one_channel_does_not_establish_independent_evidence_and_expired_rows_are_purged(tmp_path):
    def handler(request):
        if request.url.path.endswith('/search'):
            return httpx.Response(200,json={'items':[{'id':{'videoId':'bbbbbbbbbbb'}}]})
        return httpx.Response(200,json={'items':[video('aaaaaaaaaaa' if request.url.params.get('chart') else 'bbbbbbbbbbb','Observational sketch','same-channel')]})
    service=Service(tmp_path,handler);discovery=NicheDiscovery(service)
    result=discovery.run('one',request_id=str(uuid.uuid4()),max_queries=1,max_quota_units=102)
    assert len(result['report']['evidence_cards'])==1 and not result['report']['selection_ready']
    with service.db() as db:db.execute("UPDATE niche_discovery_runs SET expires='2000-01-01T00:00:00+00:00'")
    assert discovery.latest('one') is None
    with service.db() as db:assert db.execute('SELECT COUNT(*) FROM niche_discovery_requests').fetchone()[0]==0


@pytest.mark.parametrize('patch',[{'max_queries':True},{'max_results':26},{'max_quota_units':10000},{'language':'../../x'},{'region':'usa'},{'request_id':'not-uuid'}])
def test_invalid_or_unbounded_options_never_call_upstream(tmp_path,patch):
    service=Service(tmp_path,lambda _:pytest.fail('No network'))
    with pytest.raises(ValueError):NicheDiscovery(service).run('one',**({'request_id':str(uuid.uuid4())}|patch))


def test_automatic_discovery_reuses_exact_policy_without_manual_selection(tmp_path):
    calls=[];service=Service(tmp_path,upstream(calls))
    service.niche.research_scope='discovery';service.niche.research_max_queries=2;service.niche.research_max_quota_units=203
    from autotube.niche_research import NicheResearch
    first=NicheResearch(service).ensure_automatic('one')
    assert first['selection_ready'] and len(calls)==4
    assert NicheResearch(service).ensure_automatic('one')['id']==first['id'] and len(calls)==4
