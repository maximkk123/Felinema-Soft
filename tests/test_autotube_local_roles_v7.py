"""Real loopback HTTP contract server; responses are fixtures, not model inference."""
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
from pathlib import Path
import threading
import time
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient

from autotube.agents import RoleRunner, role_reservation
from autotube.config import AutoTubeConfig, AgentProfile, LLMConfig, Production, effective_llm_config
from autotube.story import demo_config
from autotube.workflows import Workflow
from studio.api import create_app
from studio.cloud import ProviderError
from studio.pipelines import assess_pipeline
from studio.runtime import Cancelled, JobContext


@contextmanager
def loopback(*, slow=False, reply=None):
    seen=[]; entered=threading.Event(); stopping=threading.Event()
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *_): pass
        def do_GET(self):
            seen.append({'method':'GET','path':self.path,'authorization':self.headers.get('Authorization')})
            assert self.path=='/v1/models'
            raw=json.dumps({'data':[{'id':'local-role-fixture'},{'id':'director-fixture'}]}).encode()
            self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(raw)));self.end_headers();self.wfile.write(raw)
        def do_POST(self):
            body=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            seen.append({'method':'POST','path':self.path,'authorization':self.headers.get('Authorization'),'body':body})
            assert self.path=='/v1/chat/completions' and body['stream'] is True
            self.send_response(200);self.send_header('Content-Type','text/event-stream');self.end_headers();entered.set()
            try:
                if slow:
                    while not stopping.wait(.02):self.wfile.write(b': heartbeat\n\n');self.wfile.flush()
                    return
                data=reply(body) if reply else {'model':body['model'],'prompt':body['messages'][-1]['content'],'fixture':True}
                self.wfile.write(('data: '+json.dumps({'choices':[{'delta':{'content':json.dumps(data)},'finish_reason':'stop'}]})+'\n\ndata: [DONE]\n\n').encode());self.wfile.flush()
            except (BrokenPipeError,ConnectionResetError): pass
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler)
    thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start()
    try:yield f'http://127.0.0.1:{server.server_port}/v1',seen,entered
    finally:
        stopping.set();server.shutdown();server.server_close();thread.join(3)


def local(endpoint='http://127.0.0.1:11434/v1', **changes):
    return LLMConfig.model_validate({'provider':'local_model','base_url':endpoint,'model':'local-role-fixture',**changes})


def service_at(directory):
    from autotube.service import AutoTubeService
    app=create_app(directory)
    store=app.state.store
    return app,AutoTubeService(directory,store.enqueue,store.jobs,store.job,list_assets=store.assets)


def test_explicit_local_schema_never_accepts_remote_urls_or_unbounded_json():
    for endpoint in ('https://example.com/v1','http://127.0.0.1:11434/v1/redirect','http://user:secret@localhost/v1'):
        with pytest.raises((ValueError,ProviderError)):local(endpoint)
    for options in ({'max_output_tokens':8193},{'json_mode':False}):
        with pytest.raises(ValueError):local(**options)
    profile=local(reservation_usd_per_call=20)
    assert profile.reservation_usd_per_call==0 and profile.base_url.endswith('/v1')
    config=AutoTubeConfig(llm=profile)
    assert all(role_reservation(config,role,Path('/unused'))==0 for role in config.agent_profiles)
    # Selecting a role never silently reroutes inherited remote configuration.
    with pytest.raises((ValueError,ProviderError)):
        AutoTubeConfig(channels=[{'id':'a','name':'A','agent_profiles':{'writer':{'enabled':True,'provider':'local_model'}}}])


def test_role_channel_bindings_persist_and_freeze_independently(tmp_path):
    app,service=service_at(tmp_path)
    service.save_channel({'llm':local().model_dump(),'agent_profiles':{'director':{'enabled':True,'provider':'local_model','base_url':'http://localhost:12345/v1','model':'director-fixture'}}},'main')
    effective,_=service.channel_config('main')
    assert effective_llm_config(effective,'writer').provider=='local_model'
    assert effective_llm_config(effective,'director').model=='director-fixture'
    frozen=AutoTubeConfig.model_validate(effective.model_dump())
    service.copy_channel('main',new_id='other',name='Other')
    service.save_channel({'llm':local(model='changed-model').model_dump()},'other')
    assert effective_llm_config(service.channel_config('main')[0],'writer').model=='local-role-fixture'
    assert effective_llm_config(frozen,'director').base_url=='http://localhost:12345/v1'
    reloaded=type(service)(tmp_path,service.enqueue,service.list_jobs,service.get_job)
    assert reloaded.channel_config('main')[0].llm.provider=='local_model'


def test_real_loopback_roles_need_no_keys_permissions_or_cloud_client_and_replay_offline(tmp_path,monkeypatch):
    monkeypatch.setenv('HTTP_PROXY','http://127.0.0.1:1')
    monkeypatch.setenv('OPENAI_API_KEY','must-never-be-sent')
    monkeypatch.setattr('studio.cloud.ProviderClient',lambda *args,**kwargs:pytest.fail('Local role cannot create paid client'))
    with loopback() as (endpoint,seen,_):
        config=AutoTubeConfig(llm=local(endpoint))
        config.editorial_review.enabled=True
        runner=RoleRunner(tmp_path,config,'local-roles')
        for role in config.agent_profiles:
            result=runner.run(role,'Complete '+role)
            assert result['model']=='local-role-fixture' and result['fixture'] is True
        assert len(seen)==7 and all(item['method']=='POST' and item['authorization'] is None for item in seen)
        assert all(item['body']['max_tokens']==2000 for item in seen)
    for role in config.agent_profiles:
        assert runner.run(role,'Complete '+role)['fixture'] is True
    assert not (tmp_path/'operations.sqlite3').exists()


def test_loopback_role_cancellation_and_service_shutdown_leave_no_checkpoint(tmp_path):
    with loopback(slow=True) as (endpoint,seen,entered):
        service=SimpleNamespace(data_dir=tmp_path,directory=tmp_path,_shutdown=threading.Event(),reserve=lambda *_:pytest.fail('Local role must not reserve external money'))
        workflow=Workflow(service,{'id':'cancelled','channel':'main'},AutoTubeConfig(llm=local(endpoint)),Production())
        failures=[]
        def run():
            try:workflow.call('writer','Long prompt','writer.json')
            except BaseException as exc:failures.append(exc)
        thread=threading.Thread(target=run);thread.start()
        assert entered.wait(5)
        started=time.monotonic();service._shutdown.set();thread.join(3)
        assert not thread.is_alive() and time.monotonic()-started<3
        assert len(failures)==1 and isinstance(failures[0],Cancelled)
        assert not (workflow.directory/'writer.json').exists()
        assert len(seen)==1 and not list((tmp_path/'cache/local-llm').glob('*.json'))


def test_workflow_checkpoint_is_available_without_model_server_or_money(tmp_path):
    service=SimpleNamespace(data_dir=tmp_path,directory=tmp_path,reserve=lambda *_:pytest.fail('No financial reservation for local role'))
    with loopback() as (endpoint,seen,_):
        workflow=Workflow(service,{'id':'saved','channel':'main'},AutoTubeConfig(llm=local(endpoint)),Production())
        first=workflow.call('publisher','Metadata','metadata.json')
        assert len(seen)==1
    assert workflow.call('publisher','Metadata','metadata.json')==first


def test_full_estimate_and_each_selected_local_role_readiness_are_separate(tmp_path,monkeypatch):
    app,service=service_at(tmp_path)
    with loopback() as (endpoint,seen,_):
        config=service.config()
        config.llm=local(endpoint)
        production=Production(story=demo_config().model_dump()|{'input_mode':'idea','script_text':'','idea':'A new episode','text_provider':'local_rules'})
        config.production=production
        config.channels[0].production=production
        config.channels[0].llm=None
        service.save_config(config.model_dump())
        quote=service.test_estimate('main')
        assert quote['editorial_reservation_usd']==0 and not quote['requires_paid_approval']
        assert all(stage['provider']=='local' and stage['estimated_usd']==0 for stage in quote['editorial_stages'])
        story=service._story(production)
        report=assess_pipeline(story,tmp_path,quote=quote,prepared_text_profile=config.llm,probe_runtime=True)
        assert report['admissible'],report
        doctor={item['name']:item for item in service.doctor()['checks']}
        assert doctor['main:story']['ok'] and doctor['main:story']['text_provider']=='local_model'
        assert {row['source'] for row in report['stages'] if row.get('source','').startswith('autotube_')}=={'autotube_writer','autotube_editor','autotube_director','autotube_publisher'}
        assert seen and all(row['method']=='GET' for row in seen)
        before=len(seen)
        unprobed=assess_pipeline(story,tmp_path,quote=quote,prepared_text_profile=config.llm,probe_runtime=False)
        assert not unprobed['admissible'] and unprobed['unknowns'] and len(seen)==before
        quote['editorial_profiles']['director']['model']='missing-director'
        next(row for row in quote['editorial_stages'] if row['stage']=='autotube_director')['model']='missing-director'
        blocked=assess_pipeline(story,tmp_path,quote=quote,prepared_text_profile=config.llm,probe_runtime=True)
        assert not blocked['admissible'] and any('director' in reason for reason in blocked['reasons'])


def test_existing_readiness_endpoint_has_no_generation_side_effect(tmp_path):
    app,_=service_at(tmp_path)
    with loopback() as (endpoint,seen,_):
        with TestClient(app,headers={'X-Felinema':'1'}) as client:
            result=client.post('/api/local-llm/test',json={'endpoint':endpoint,'model':'local-role-fixture'})
            assert result.status_code==200 and result.json()['ready'],result.text
            rejected=client.post('/api/local-llm/test',json={'endpoint':'https://example.com/v1','model':'local-role-fixture'})
            assert rejected.status_code==400
        assert len(seen)==1 and seen[0]['method']=='GET'


def test_supplied_script_adaptation_uses_story_provider_not_unused_autotube_writer(tmp_path):
    from autotube.config import effective_llm_config
    app,service=service_at(tmp_path)
    with loopback() as (endpoint,seen,_):
        config=service.config()
        config.agent_profiles['writer']=AgentProfile(enabled=True,provider='local_model',base_url=endpoint,model='missing-writer')
        production=Production(story=demo_config().model_dump()|{'input_mode':'script','adapt_script':True,
            'text_provider':'local_model','local_text_model':'director-fixture','local_text_endpoint':endpoint})
        config.production=production
        config.channels[0].production=production
        service.save_config(config.model_dump())
        quote=service.test_estimate('main')
        assert not any(row['stage']=='autotube_writer' for row in quote['editorial_stages'])
        writer=effective_llm_config(config,'writer')
        story=service._story(production)
        facts=assess_pipeline(story,tmp_path,quote=quote,prepared_text_profile=writer,probe_runtime=True)
        assert facts['admissible'],facts
        text=next(row for row in facts['stages'] if row['stage']=='text')
        assert text['model']=='director-fixture' and text.get('source')!='autotube_writer'
        checks={item['name']:item for item in service.doctor()['checks']}
        assert checks['main:story']['ok'],checks['main:story']
        config.agent_profiles['publisher']=AgentProfile(enabled=True,provider='local_model',base_url=endpoint,model='missing-publisher')
        service.save_config(config.model_dump())
        checks={item['name']:item for item in service.doctor()['checks']}
        assert not checks['main:story']['ok'] and 'publisher' in checks['main:story']['detail'],checks['main:story']
        assert seen and all(row['method']=='GET' for row in seen)


def test_mixed_cloud_writer_and_local_publisher_keep_actual_readiness_routes(tmp_path,monkeypatch):
    app,service=service_at(tmp_path)
    monkeypatch.setenv('OPENAI_API_KEY','contract-fixture-no-network')
    monkeypatch.setattr('studio.cloud.validate_public_api_url',lambda value: value)
    with loopback() as (endpoint,seen,_):
        config=service.config()
        config.llm=LLMConfig(provider='openai_compatible',base_url='https://api.openai.com/v1',model='cloud-writer-fixture',api_key_env='OPENAI_API_KEY')
        config.budget.paid_operations_approved=True
        config.agent_profiles['publisher']=AgentProfile(enabled=True,provider='local_model',base_url=endpoint,model='local-role-fixture')
        production=Production(story=demo_config().model_dump()|{'input_mode':'idea','script_text':'','idea':'A new episode','text_provider':'local_rules'})
        config.production=production;config.channels[0].production=production
        service.save_config(config.model_dump())
        checks={item['name']:item for item in service.doctor()['checks']}
        assert checks['main:story']['ok'],checks['main:story']
        assert checks['main:story']['text_provider']=='openai_compatible'
        assert seen and all(row['method']=='GET' for row in seen)


def test_local_multimodal_editor_receives_actual_reference_bytes_and_reuses_cache(tmp_path,monkeypatch):
    import base64,hashlib,io
    from PIL import Image
    source=tmp_path/'reference.png';Image.new('RGB',(60,40),'red').save(source)
    asset={'id':'ref-one','hash':hashlib.sha256(source.read_bytes()).hexdigest(),'category':'image','path':str(source)}
    def reply(body):
        content=body['messages'][-1]['content']
        assert len(content)==2 and content[1]['image_url']['url'].startswith('data:image/jpeg;base64,')
        with Image.open(io.BytesIO(base64.b64decode(content[1]['image_url']['url'].split(',',1)[1]))) as image:
            assert image.size==(60,40) and image.getpixel((0,0))[0]>245
        return {'observations':[{'asset_id':'ref-one','observed_visual_content':'red fixture','style_features':[],'uncertain_inferences':[]}],'limitations':['Fixture response, no model quality evidence']}
    service=SimpleNamespace(data_dir=tmp_path,directory=tmp_path,reserve=lambda *_:pytest.fail('No paid reserve for local vision'))
    monkeypatch.setattr('studio.cloud.ProviderClient',lambda *args,**kwargs:pytest.fail('No remote vision adapter'))
    with loopback(reply=reply) as (endpoint,seen,_):
        workflow=Workflow(service,{'id':'vision','channel':'main'},AutoTubeConfig(llm=local(endpoint)),Production())
        first=workflow.analyze_visual_references([asset])
        assert first['method']=='configured_local_multimodal' and not first['cache_hit']
        assert len(seen)==1 and seen[0]['authorization'] is None
    assert workflow.analyze_visual_references([asset])['cache_hit']
