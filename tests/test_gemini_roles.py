"""Gemini role and Workflow policy contracts; HTTP responses are explicit mocks."""
from datetime import datetime, timezone
import json
from types import SimpleNamespace

import httpx
import pytest

from autotube.agents import RoleRunner, role_reservation
from autotube.config import AutoTubeConfig, AgentProfile, LLMConfig, Production, effective_llm_config
from autotube.gemini import GeminiTextConfig, GeminiTextClient
from autotube.workflows import Workflow, WorkflowError


def profile(**values):
    now=datetime.now(timezone.utc).isoformat()
    return GeminiTextConfig(project_id="same-project",model="gemini-role-test",billing_tier="free",tier_confirmed_at=now,
                            price_confirmed_at=now,model_free_tier_confirmed=True,data_use_accepted=True,requests_per_minute=30,**values)


def test_gemini_role_resolution_is_explicit_and_preserves_other_roles():
    config=AutoTubeConfig()
    old=effective_llm_config(config,'editor').model_dump()
    config.agent_profiles['writer']=AgentProfile(enabled=True,provider='gemini',gemini=profile(),key_ref='role',max_output_tokens=4096)
    writer=effective_llm_config(config,'writer')
    assert writer.provider=='gemini' and writer.model=='gemini-role-test'
    assert writer.gemini.key_env=='FELINEMA_AUTOTUBE_WRITER_KEY'
    assert writer.max_output_tokens==4096 and writer.gemini.max_output_tokens==4096
    assert effective_llm_config(config,'editor').model_dump()==old
    frozen=AutoTubeConfig.model_validate(config.model_dump())
    assert effective_llm_config(frozen,'writer').model_dump()==writer.model_dump()


def test_free_gemini_workflow_runs_without_paid_permission_and_research_stays_separate(tmp_path,monkeypatch):
    monkeypatch.setenv('GEMINI_API_KEY','chosen-gemini-role-key')
    config=AutoTubeConfig(llm=LLMConfig(provider='gemini',gemini=profile()))
    assert not config.budget.paid_operations_approved
    calls=[]
    def transport(request):
        calls.append(request)
        assert request.url.host=='generativelanguage.googleapis.com'
        assert request.headers['x-goog-api-key']=='chosen-gemini-role-key'
        return httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{"result":"complete"}'}]}}]})
    original=GeminiTextClient
    monkeypatch.setattr('autotube.gemini.GeminiTextClient',lambda settings,ctx,**kwargs:original(settings,ctx,transport=httpx.MockTransport(transport),**kwargs))
    reservations=[]
    service=SimpleNamespace(data_dir=tmp_path,directory=tmp_path,reserve=lambda amount,label,channel:reservations.append((amount,label,channel)))
    workflow=Workflow(service,{'id':'episode','channel':'main'},config,Production())
    for role in ('editor','writer','director','publisher'):
        assert role_reservation(config,role,tmp_path)==0
        assert workflow.call(role,'Complete '+role,role+'.json')=={'result':'complete'}
    assert len(calls)==4 and all(amount==0 for amount,_,_ in reservations)
    assert workflow.call('writer','Complete writer','writer.json')=={'result':'complete'}
    assert len(calls)==4
    with pytest.raises(WorkflowError,match='paid-operation approval'):
        workflow.search('This search was not authorized')
    assert len(calls)==4


def test_unknown_or_paid_gemini_role_is_never_zero_cost(tmp_path):
    config=AutoTubeConfig(llm=LLMConfig(provider='gemini',gemini=GeminiTextConfig(project_id='p',model='gemini-test')))
    with pytest.raises(ValueError,match='тариф'):
        role_reservation(config,'writer',tmp_path)
    confirmed=profile().model_copy(update={'billing_tier':'paid','input_usd_per_million':1,'output_usd_per_million':2})
    config.llm=LLMConfig(provider='gemini',gemini=confirmed)
    config.budget.paid_operations_approved=True
    with pytest.raises(ValueError,match='Только бесплатно'):
        role_reservation(config,'writer',tmp_path)


def test_free_project_shared_by_different_explicit_role_keys(tmp_path,monkeypatch):
    monkeypatch.setenv('FELINEMA_AUTOTUBE_WRITER_KEY','writer-key')
    monkeypatch.setenv('FELINEMA_AUTOTUBE_DIRECTOR_KEY','director-key')
    config=AutoTubeConfig(llm=LLMConfig(provider='gemini',gemini=profile()))
    for role in ('writer','director'):
        config.agent_profiles[role]=AgentProfile(enabled=True,key_ref='role')
    seen=[]
    original=GeminiTextClient
    def transport(request):
        seen.append(request.headers['x-goog-api-key'])
        return httpx.Response(200,json={'candidates':[{'finishReason':'STOP','content':{'parts':[{'text':'{"ok":true}'}]}}]})
    monkeypatch.setattr('autotube.gemini.GeminiTextClient',lambda settings,ctx,**kwargs:original(settings,ctx,transport=httpx.MockTransport(transport),**kwargs))
    runner=RoleRunner(tmp_path,config,'role-job',channel_id='main')
    assert runner.run('writer','Write')=={'ok':True}
    assert runner.run('director','Direct')=={'ok':True}
    assert seen==['writer-key','director-key']
    import sqlite3
    with sqlite3.connect(tmp_path/'gemini-text.sqlite3') as db:
        assert db.execute('SELECT COUNT(*) FROM projects').fetchone()[0]==1
