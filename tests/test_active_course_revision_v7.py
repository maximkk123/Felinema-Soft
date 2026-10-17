"""Explicit revisions preserve authority, evidence, costs and existing jobs."""
from concurrent.futures import ThreadPoolExecutor
import json

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from autotube.router import create_router
from autotube.service import AutoTubeService
from studio.cloud import BudgetLedger


def setup(path):
    service=AutoTubeService(path,lambda _:pytest.fail('A course revision never enqueues media'),lambda:[],lambda _:None)
    candidate=service.courses.propose('main',approve_if_trusted=False)['candidate']
    return service,service.courses.approve('main',candidate['id'],candidate['version'])['active']


def test_revision_copies_exact_profile_and_dated_evidence_without_authority_or_money_changes(tmp_path):
    service,active=setup(tmp_path)
    evidence=active['evidence']|{'references':[{'asset_id':'historical-reference','observed':{'hash':'a'*64,'observed_at':'2020-01-01'}}],
                               'production_feasibility':{'status':'expired','observed_at':'2020-01-01'},'proposal_job_id':'autotube:course-'+'b'*64}
    with service.db() as db:db.execute('UPDATE courses SET evidence=? WHERE id=?',(json.dumps(evidence),active['id']))
    active=service.courses.state('main')['active']
    config=service.config()
    episode=service._insert_episode('main','manual:old-course','custom',config,config.channels[0].production)
    snapshot=service.episode(episode['id'])
    ledger=BudgetLedger(tmp_path)
    row,_=ledger.reserve(request_hash='unresolved-course',job_id='autotube:course-'+'b'*64,scene_id=None,stage='autotube_editor',provider='fixture',model='fixture',endpoint='none',amount_usd=.1,budget_usd=1,channel_id='main')
    ledger.update(row['operation_id'],status='outcome_unknown')
    with ledger.connect() as db:money=[dict(item) for item in db.execute('SELECT * FROM operations')]
    service.reserve(.1,'role:course-fixture','main')
    budget=service.budget_summary('main');settings=service.setting('config')
    result=service.courses.revise_active('main',active['id'],active['version'])
    candidate=result['candidate']
    assert result['active']==active and candidate['id']!=active['id']
    assert candidate['version']==active['version']+1 and candidate['state']=='candidate'
    assert candidate['profile']==active['profile'] and candidate['approval'] is None
    assert candidate['approved'] is None and candidate['approval_method'] is None
    assert candidate['evidence']==evidence|{'revision_of':{'id':active['id'],'version':active['version'],'method':'explicit_user_revision'}}
    assert service.setting('config')==settings and service.budget_summary('main')==budget
    assert service.episode(episode['id'])==snapshot
    restarted=AutoTubeService(tmp_path,lambda _:pytest.fail('No media'),lambda:[],lambda _:None)
    assert restarted.courses.state('main')==result
    changed=service.courses.edit('main',candidate['id'],candidate['version'],candidate['profile']|{'audience':'Explicitly changed audience'})['candidate']
    service.courses.approve('main',changed['id'],changed['version'])
    assert service.episode(episode['id'])==snapshot
    assert service.courses.state('main')['active']['id']==changed['id']
    with ledger.connect() as db:assert [dict(item) for item in db.execute('SELECT * FROM operations')]==money


def test_pending_candidate_cannot_be_overwritten_by_active_revision(tmp_path):
    service,active=setup(tmp_path)
    pending=service.courses.propose('main',text='A pending manual concept',approve_if_trusted=False)['candidate']
    pending=service.courses.edit('main',pending['id'],pending['version'],pending['profile']|{'brief':'An unfinished user-authored draft that must remain unchanged.'})['candidate']
    before=service.courses.state('main')
    with pytest.raises(ValueError,match='unfinished candidate'):
        service.courses.revise_active('main',active['id'],active['version'])
    assert service.courses.state('main')==before


def test_stale_active_identity_and_other_channel_are_rejected(tmp_path):
    service,old=setup(tmp_path)
    new=service.courses.propose('main',approve_if_trusted=False)['candidate']
    service.courses.approve('main',new['id'],new['version'])
    before=service.courses.state('main')
    with pytest.raises(ValueError,match='Active course changed'):
        service.courses.revise_active('main',old['id'],old['version'])
    service.save_channel({'id':'other','name':'Other'})
    with pytest.raises(ValueError,match='Active course changed'):
        service.courses.revise_active('other',new['id'],new['version'])
    assert service.courses.state('main')==before and service.courses.state('other')['candidate'] is None


def test_two_parallel_revisions_create_one_pending_copy(tmp_path):
    service,active=setup(tmp_path)
    def attempt():
        try:return service.courses.revise_active('main',active['id'],active['version'])
        except ValueError as exc:return str(exc)
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(lambda _:attempt(),range(2)))
    assert len([result for result in results if isinstance(result,dict)])==1
    assert len([result for result in results if isinstance(result,str) and 'unfinished candidate' in result])==1
    state=service.courses.state('main')
    assert len(state['history'])==2 and state['active']==active and state['candidate']['approval'] is None


def test_deleted_channel_history_does_not_authorize_a_new_revision(tmp_path):
    service,active=setup(tmp_path)
    service.save_channel({'id':'other','name':'Other'})
    service.delete_channel('main')
    with pytest.raises(ValueError,match='no longer exists'):
        service.courses.revise_active('main',active['id'],active['version'])
    assert service.courses.state('main')['active']==active and service.courses.state('main')['candidate'] is None


def test_revision_does_not_refresh_expired_discovery_or_bypass_new_approval(tmp_path):
    from autotube.niche_research import NicheResearch
    service,active=setup(tmp_path);NicheResearch(service)
    with service.db() as db:
        db.execute('INSERT INTO niche_research VALUES(?,?,?,?,?)',('old-discovery','main','2020-01-01','2020-01-02',json.dumps({'selection_ready':True})))
        evidence=active['evidence']|{'discovery_id':'old-discovery','observed_at':'2020-01-01','expires_at':'2020-01-02'}
        db.execute('UPDATE courses SET evidence=? WHERE id=?',(json.dumps(evidence),active['id']))
    candidate=service.courses.revise_active('main',active['id'],active['version'])['candidate']
    assert candidate['evidence']['expires_at']=='2020-01-02'
    with pytest.raises(ValueError,match='истекло'):
        service.courses.approve('main',candidate['id'],candidate['version'])
    state=service.courses.state('main')
    assert state['active']['id']==active['id'] and state['candidate']['approval'] is None


def test_http_revision_is_strict_and_does_not_accept_permission_or_profile_fields(tmp_path):
    router=create_router(tmp_path,lambda _:pytest.fail('No media'),lambda:[],lambda _:None)
    service=router.service;candidate=service.courses.propose('main',approve_if_trusted=False)['candidate']
    active=service.courses.approve('main',candidate['id'],candidate['version'])['active']
    app=FastAPI();app.include_router(router);client=TestClient(app)
    url='/api/autotube/channels/main/course/revise-active'
    body={'active_id':active['id'],'version':active['version']}
    for invalid in (body|{'paid_operations_approved':True},body|{'profile':active['profile']},body|{'version':True},body|{'version':'1'}):
        assert client.post(url,json=invalid).status_code==422
    response=client.post(url,json=body);assert response.status_code==200,response.text
    assert response.json()['candidate']['approval'] is None
