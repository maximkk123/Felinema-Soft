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


def test_local_voice_preview_produces_real_cached_audio(api,monkeypatch):
    from studio.languages import espeak_executable
    if not espeak_executable():pytest.skip('Local voice engine not installed in this test machine')
    payload={'provider':'local','language':'ru','voice':'ru','text':'Проверка бесплатного голоса.'}
    first=api.post('/api/voices/preview',json=payload)
    assert first.status_code==200
    data=first.json()
    assert data['duration']>0 and data['api_cost_usd']==0 and not data['cached']
    audio=api.get(data['audio_url'])
    assert audio.status_code==200 and audio.content[:4]==b'RIFF'
    assert api.post('/api/voices/preview',json=payload).json()['cached']


def test_budget_scenario_export_preserves_immutable_version(api):
    from studio.budget import load_scenario
    scenario={'month':'2026-02','channels':[{'channel_id':'a','formats':[{'format':'general'}]}]}
    first=api.post('/api/budget/scenarios',json={'name':'February plan','scenario':scenario})
    assert first.status_code==200
    saved=first.json()
    assert saved['calculation']['total']['new_productions']==28
    scenario['month']='2026-03'
    second=api.post('/api/budget/scenarios',json={'name':'March plan','scenario':scenario}).json()
    assert saved['id']!=second['id']
    stored=api.get('/api/budget/scenarios').json()
    assert stored[0]['scenario']['month']=='2026-02'
    csv=api.get('/api/budget/scenarios/'+saved['id']+'/export?format=csv')
    assert csv.status_code==200 and csv.content.startswith(b'\xef\xbb\xbf')


def test_voice_preview_long_root_passes_short_relative_output_and_renders(tmp_path,monkeypatch):
    import subprocess
    from studio.languages import espeak_executable
    if not espeak_executable():pytest.skip('Local voice engine not installed in this test machine')
    # Exercise eSpeak's 199-character argument limit without also crossing
    # Windows MAX_PATH: temporary WAV = 220 chars, cached WAV = 244 chars.
    # Exact padding keeps both bounds independent of the test root length.
    padding=175-len(str(tmp_path/'voice-previews'))-1
    assert padding>0, 'The voice fixture requires a temporary root shorter than 175 characters.'
    directory=tmp_path/('v'*padding)
    assert len(str(directory/'voice-previews'))==175
    directory.mkdir(parents=True)
    app=FastAPI();app.include_router(create_router(directory,Store(directory)))
    original=subprocess.run;captured=[]
    def run(command,**options):
        if '-w' in command:
            output=command[command.index('-w')+1]
            assert Path(command[0]).is_absolute()
            assert not Path(output).is_absolute() and len(output)<64
            assert options['cwd']==directory/'voice-previews'
            assert 199<len(str(options['cwd']/output))<260
            captured.append(output)
        return original(command,**options)
    monkeypatch.setattr(subprocess,'run',run)
    with TestClient(app) as client:
        payload={'provider':'local','language':'en-US','voice':'en-us','text':'An actual long path voice preview.'}
        response=client.post('/api/voices/preview',json=payload)
        assert response.status_code==200
        result=response.json();assert result['duration']>0 and result['api_cost_usd']==0
        cached_path=directory/'voice-previews'/result['audio_url'].rsplit('/',1)[-1]
        assert cached_path.is_file() and 199<len(str(cached_path))<260
        audio=client.get(result['audio_url']);assert audio.status_code==200 and audio.content[:4]==b'RIFF'
        repeated=client.post('/api/voices/preview',json=payload)
        assert repeated.status_code==200 and repeated.json()['cached']
        assert repeated.json()['audio_url']==result['audio_url']
    assert len(captured)==1
