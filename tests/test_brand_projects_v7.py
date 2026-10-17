"""Durable local onboarding, real SQLite/Pillow; no YouTube mutation."""
import json
import pytest
from fastapi.testclient import TestClient
from autotube.service import AutoTubeService
from autotube.onboarding_projects import OnboardingProjects
from studio.api import create_app
from studio.store import Conflict


def service(path):return AutoTubeService(path,lambda _:pytest.fail('No job may start'),lambda:[],lambda _:None)


def test_draft_survives_restart_stale_cas_and_real_kit_promotion(tmp_path):
    s=service(tmp_path);p=OnboardingProjects(s)
    config=s.config().model_dump()
    row=p.create({'name':'Морской атлас','first_topics':['Берега','Глубины'],'operating_mode':'autotube','schedule':[{'weekday':2,'time':'15:30'}]})
    assert s.config().model_dump()==config and row['channel_id'] is None
    row=p.save(row['id'],row['document']|{'description':'Описание'},1)
    with pytest.raises(Conflict):p.save(row['id'],row['document']|{'name':'Stale'},1)
    assert OnboardingProjects(service(tmp_path)).get(row['id'])['document']['description']=='Описание'
    ready=p.prepare(row['id'],row['revision'])
    assert ready['kit_current'] and not ready['oauth_verified']
    changed=p.save(row['id'],row['document']|{'name':'Новый атлас'},row['revision'])
    assert not changed['kit_current'] and changed['kit']['kit_id']==ready['kit']['kit_id']
    ready=p.prepare(row['id'],changed['revision'])
    out=p.promote(row['id'],ready['revision']);channel=out['channel']
    assert channel['id']==row['id'] and not channel['scheduler_enabled'] and not channel['publishing']['enabled']
    assert channel['schedule'][0]['time']=='15:30' and channel['production']['format']=='story'
    assert p.promote(row['id'],ready['revision'])['channel']['id']==channel['id']
    assert len(s.config().channels)==len(config['channels'])+1
    from autotube.channel_setup import ChannelSetup
    assert ChannelSetup(s).status(channel['id'])['draft']['banner_asset_id']==ready['kit']['assets']['banner_asset_id']
    with s.db() as db:assert db.execute('SELECT count(*) FROM onboarding_project_versions WHERE project_id=?',(row['id'],)).fetchone()[0]==3


def test_existing_unowned_profile_never_adopted_or_overwritten(tmp_path):
    s=service(tmp_path);p=OnboardingProjects(s);row=p.create()
    original=s.save_channel({'id':row['id'],'name':'Existing unrelated profile'})
    with pytest.raises(Conflict,match='другим локальным'):p.promote(row['id'],1)
    assert s.channel_config(row['id'])[1].model_dump()==original and p.get(row['id'])['channel_id'] is None


def test_crash_after_profile_commit_reconciles_once_without_overwriting(tmp_path,monkeypatch):
    s=service(tmp_path);p=OnboardingProjects(s);row=p.create({'name':'Recovered project'})
    actual=s.save_channel
    def crash(*args,**kwargs):
        actual(*args,**kwargs)
        raise RuntimeError('crash after local profile commit')
    monkeypatch.setattr(s,'save_channel',crash)
    with pytest.raises(RuntimeError,match='crash'):p.promote(row['id'],1)
    s=service(tmp_path);p=OnboardingProjects(s)
    s.save_channel({'name':'User edit after crash'},row['id'])
    result=p.promote(row['id'],1)
    assert result['channel']['name']=='User edit after crash'
    assert len([c for c in s.config().channels if c.id==row['id']])==1


def test_100_existing_local_profiles_do_not_prevent_independent_project(tmp_path):
    s=service(tmp_path);cfg=s.config().model_dump()
    cfg['channels']=[{**cfg['channels'][0],'id':f'local-{i}'} for i in range(100)]
    s.save_config(cfg);p=OnboardingProjects(s);row=p.create()
    assert len(s.config().channels)==100
    p.promote(row['id'],1)
    assert len(s.config().channels)==101
    assert s.config().scheduler.active_group_limit<=100


@pytest.mark.parametrize('route,body',[
    ('/propose',{}),('',{'unknown':True}),('/prepare',{}),('/prepare',{'expected_revision':'1'}),
    ('/promote',{'expected_revision':1,'enable_publishing':True}),('/step',{'expected_revision':1,'step':'connected'}),
    ('/generations',{'expected_revision':1,'request_id':'../escape','expected_quote':'0'*64}),
    ('/generation-quote',{'paid_approved':True}),
])
def test_request_contract_rejects_missing_unknown_or_unsafe_fields(tmp_path,route,body):
    client=TestClient(create_app(tmp_path),headers={'X-Felinema':'1'})
    row=client.post('/api/autotube/onboarding-projects',json={}).json()
    endpoint='/api/autotube/onboarding-projects'+('' if route in ('','/propose') else '/'+row['id'])+route
    result=client.post(endpoint,json=body)
    assert result.status_code==422,result.text


def test_failed_promotion_keeps_history_until_reconciliation(tmp_path,monkeypatch):
    s=service(tmp_path);p=OnboardingProjects(s);row=p.create()
    actual=s.save_channel
    def crash(*args,**kwargs):
        actual(*args,**kwargs)
        raise RuntimeError('crash')
    monkeypatch.setattr(s,'save_channel',crash)
    with pytest.raises(RuntimeError):p.promote(row['id'],1)
    with pytest.raises(ValueError,match='Начато создание'):p.delete(row['id'],1)
    assert p.get(row['id'])['id']==row['id']
