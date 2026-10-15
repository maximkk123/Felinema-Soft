"""Persistent niche decisions and bounded retries; no live paid provider calls."""
from concurrent.futures import ThreadPoolExecutor
import copy
import json
import sqlite3
import threading

import pytest

from autotube.service import AutoTubeService


def service_at(path):
    return AutoTubeService(path,lambda payload: payload,lambda: [],lambda ident: None)


def candidate(service,**kwargs):
    return service.courses.propose('main',**kwargs)['candidate']


def reject(service,value):
    service.courses.reject('main',value['id'],value['version'])


def configure_api(service):
    config=service.config()
    config.budget.paid_operations_approved=True
    config.llm.model='test-course-model'
    service.save_config(config.model_dump())


def test_rejected_local_course_gets_another_direction_across_restart(tmp_path):
    service=service_at(tmp_path)
    first=candidate(service)
    reject(service,first)
    restarted=service_at(tmp_path)
    second=candidate(restarted)
    assert second['profile']['niche']!=first['profile']['niche']
    assert second['profile']['visual_style']!=first['profile']['visual_style']
    assert second['evidence']['replaces_rejected_versions']==[first['version']]
    third=candidate(restarted)
    assert third['profile']==second['profile'] # A technical retry is not another creative request.
    assert restarted.budget_summary('main')['reserved_usd']==0


def test_api_rejection_changes_paid_operation_but_retries_reuse_checkpoint(tmp_path,monkeypatch):
    from autotube.agents import RoleRunner
    service=service_at(tmp_path)
    template=candidate(service)['profile']
    configure_api(service)
    calls=[]
    def run(self,role,prompt):
        payload=json.loads(prompt.split('\n',1)[1])
        calls.append(payload)
        profile=copy.deepcopy(template)
        if payload['rejected_proposals']:
            profile['niche']='Новая предложенная ниша'
            profile['brief']='Другая содержательная концепция после отказа от первого предложения.'
        return profile
    monkeypatch.setattr(RoleRunner,'run',run)
    first=candidate(service,method='api')
    retry=candidate(service,method='api')
    assert first['profile']==retry['profile'] and len(calls)==1
    first_reserved=service.budget_summary('main')['reserved_usd']
    reject(service,retry)
    restarted=service_at(tmp_path)
    second=candidate(restarted,method='api')
    assert len(calls)==2 and second['profile']['niche']!=first['profile']['niche']
    assert calls[-1]['rejected_proposals'][0]['candidate_id']==retry['id']
    assert restarted.budget_summary('main')['reserved_usd']==pytest.approx(2*first_reserved)
    assert candidate(restarted,method='api')['profile']==second['profile']
    assert len(calls)==2
    assert restarted.budget_summary('main')['reserved_usd']==pytest.approx(2*first_reserved)


def test_repeated_rejected_api_result_stays_cached_without_unbounded_charges(tmp_path,monkeypatch):
    from autotube.agents import RoleRunner
    service=service_at(tmp_path)
    first=candidate(service)
    reject(service,first)
    configure_api(service)
    calls=[]
    def repeated(self,*args):
        calls.append(True)
        return copy.deepcopy(first['profile'])
    monkeypatch.setattr(RoleRunner,'run',repeated)
    for _ in range(2):
        with pytest.raises(ValueError,match='model repeated a rejected'):
            candidate(service,method='api')
    assert len(calls)==1
    assert service.courses.state('main')['candidate'] is None


def test_acceptance_provenance_survives_restart_and_candidate_edit(tmp_path):
    service=service_at(tmp_path)
    first=candidate(service)
    changed=service.courses.edit('main',first['id'],first['version'],first['profile']|{'niche':'Одобренная исправленная ниша'})['candidate']
    with pytest.raises(ValueError,match='current candidate'):
        service.courses.approve('main',first['id'],first['version'])
    service.courses.approve('main',changed['id'],changed['version'])
    active=service_at(tmp_path).courses.state('main')['active']
    assert active['approval']=={'candidate_id':changed['id'],'version':changed['version'],'method':'explicit_user','at':active['approved']}
    next_value=candidate(service)
    reject(service,next_value)
    assert service_at(tmp_path).courses.state('main')['active']['approval']==active['approval']


def test_auto_approval_needs_persisted_explicit_trust_and_records_it(tmp_path):
    service=service_at(tmp_path)
    first=candidate(service)
    with pytest.raises(ValueError,match='explicit trust'):
        service.courses.approve('main',first['id'],first['version'],approval='explicit_trust_auto_selection')
    _,channel=service.channel_config('main')
    niche=channel.niche.model_dump()|{'trust_auto_selection':True,'require_initial_approval':False}
    service.save_channel({'niche':niche},'main')
    result=service.courses.propose('main')
    assert result['candidate'] is None
    assert service_at(tmp_path).courses.state('main')['active']['approval']['method']=='explicit_trust_auto_selection'
    with pytest.raises(ValueError,match='Unsupported'):
        service.courses.approve('main',first['id'],first['version'],approval='implicit')


def test_old_approved_rows_do_not_gain_invented_user_approval(tmp_path):
    directory=tmp_path/'autotube'
    directory.mkdir()
    path=directory/'state.sqlite3'
    with sqlite3.connect(path) as db:
        db.execute('CREATE TABLE courses(id TEXT PRIMARY KEY,channel TEXT NOT NULL,version INTEGER NOT NULL,state TEXT NOT NULL,profile TEXT NOT NULL,evidence TEXT NOT NULL,method TEXT NOT NULL,created TEXT NOT NULL,approved TEXT,UNIQUE(channel,version))')
        db.execute('INSERT INTO courses VALUES(?,?,?,?,?,?,?,?,?)',('legacy','main',1,'active','{}','{}','local','old','old'))
        db.execute('CREATE TABLE course_active(channel TEXT PRIMARY KEY,course_id TEXT NOT NULL)')
        db.execute('INSERT INTO course_active VALUES(?,?)',('main','legacy'))
    state=service_at(tmp_path).courses.state('main')
    assert state['active']['approval']['method']=='not_recorded_legacy'
    assert state['active']['approval']['version']==1


def test_preview_proposal_preserves_active_course_even_with_explicit_trust(tmp_path):
    service=service_at(tmp_path)
    first=candidate(service)
    service.courses.approve('main',first['id'],first['version'])
    _,channel=service.channel_config('main')
    service.save_channel({'niche':channel.niche.model_dump()|{'trust_auto_selection':True,'require_initial_approval':False}},'main')
    preview=candidate(service,text='Новый курс только для предварительного теста',approve_if_trusted=False)
    state=service.courses.state('main')
    assert preview['state']=='candidate' and preview['approval'] is None
    assert state['active']['id']==first['id']


def test_slow_proposal_cannot_supersede_concurrent_manual_edit(tmp_path,monkeypatch):
    from autotube.workflows import Workflow
    service=service_at(tmp_path)
    first=candidate(service)
    entered=threading.Event();resume=threading.Event()
    def delayed(*args):
        entered.set()
        assert resume.wait(5)
        return first['profile']
    monkeypatch.setattr(Workflow,'call',delayed)
    with ThreadPoolExecutor(max_workers=1) as pool:
        future=pool.submit(candidate,service,method='api')
        assert entered.wait(5)
        edited=service.courses.edit('main',first['id'],first['version'],first['profile']|{'niche':'Пользовательская версия'})['candidate']
        resume.set()
        with pytest.raises(ValueError,match='Course changed'):
            future.result()
    assert service.courses.state('main')['candidate']['id']==edited['id']


def test_slow_proposal_cannot_replace_concurrent_approval(tmp_path,monkeypatch):
    from autotube.workflows import Workflow
    service=service_at(tmp_path)
    first=candidate(service)
    def approve_during_generation(*args):
        service.courses.approve('main',first['id'],first['version'])
        return first['profile']
    monkeypatch.setattr(Workflow,'call',approve_during_generation)
    with pytest.raises(ValueError,match='Course changed'):
        candidate(service,method='api')
    state=service.courses.state('main')
    assert state['active']['id']==first['id'] and state['candidate'] is None
