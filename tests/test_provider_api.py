from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio.provider_api import create_router,inspect_roles,test_connection as check_connection
from studio.providers import ProviderError
from studio.models import ProjectConfig
from studio.store import Store


@pytest.fixture
def api(tmp_path):
    app=FastAPI()
    app.include_router(create_router(tmp_path,Store(tmp_path)))
    return TestClient(app)


def test_profile_round_trip_forbids_keys_and_resets_all_approvals(api):
    profiles=api.get('/api/provider-profiles').json()
    assert {x['id'] for x in profiles}>={'local-native','openai-story-local-asr','openai-story-whisper'}
    payload={'name':'My profile','config':{'automation':{'planner':'cloud','provider':'openai','model':'gpt-4.1-mini','execution_mode':'hybrid'}}}
    response=api.post('/api/provider-profiles',json=payload)
    assert response.status_code==200
    ident=response.json()['id']
    config=ProjectConfig().model_dump()
    config['automation']['approved']=True
    config['subtitles']['approved']=True
    config['faceless']['approved']=True
    result=api.post('/api/provider-profiles/'+ident+'/apply',json={'config':config})
    assert result.status_code==200
    result=result.json()
    assert result['automation']['planner']=='cloud'
    assert all(result[section]['approved'] is False for section in ['automation','subtitles','faceless'])
    payload['config']['automation']['api_key']='must-not-save'
    assert api.post('/api/provider-profiles',json=payload).status_code==422
    assert api.delete('/api/provider-profiles/'+ident).status_code==200
    assert api.delete('/api/provider-profiles/local-native').status_code==409


def test_general_direct_export_inspection_is_local():
    config=ProjectConfig(mode='general')
    config.automation.planner='cloud';config.subtitles.provider='openai';config.subtitles.source='asr';config.subtitles.enabled=True
    result=inspect_roles(config,'export')
    assert result['direct_general_local']
    assert all(x['local'] for x in result['roles'] if x['active'])


def test_default_connection_test_never_contacts_network(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','not-real')
    def forbidden(*args,**kwargs):pytest.fail('Unexpected network')
    monkeypatch.setattr(httpx.Client,'get',forbidden)
    result=check_connection('openai')
    assert result['configured'] and not result['remote_verified'] and result['paid_calls']==0


def test_explicit_connection_check_reads_catalog_and_rejects_redirect(monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','not-real')
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(200,json={'data':[{'id':'gpt-4.1-mini'}]})
    result=check_connection('openai',remote=True,transport=httpx.MockTransport(handler))
    assert result['remote_verified'] and result['available_models'][0]['id']=='gpt-4.1-mini'
    assert len(calls)==1 and calls[0].method=='GET'
    with pytest.raises(ProviderError,match='302'):
        check_connection('openai',remote=True,transport=httpx.MockTransport(lambda r:httpx.Response(302,headers={'Location':'https://other.test'})))
