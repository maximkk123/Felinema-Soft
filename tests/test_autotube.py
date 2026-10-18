from datetime import datetime,timezone
import json
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from novelty_fixture import novelty_reply
from autotube.config import AutoTubeConfig,Channel,ScheduleRule,effective_llm_config
from autotube.metadata import prepare_metadata,tag_cost,canonical_video_path,measured_chapters
from autotube.scheduling import future_slots,next_available_slot
from autotube.service import AutoTubeService
from autotube.publisher import YouTubePublisher,PublicationBlocked,UploadUncertain


def test_defaults_and_strict_validation():
    config=AutoTubeConfig()
    assert not config.editorial_review.enabled
    assert config.timezone=='Europe/Minsk'
    assert not config.publishing.enabled
    with pytest.raises(ValidationError): AutoTubeConfig.model_validate({'budget':{'monthly_limit_usd':float('nan')}})
    with pytest.raises(ValidationError): Channel(id='CON')
    with pytest.raises(ValidationError): Channel(youtube_channel_id='not-a-channel')
    with pytest.raises(ValidationError): AutoTubeConfig.model_validate({'publishing':{'enabled':True}})


def test_role_inheritance():
    config=AutoTubeConfig.model_validate({'llm':{'model':'shared'},'agent_profiles':{'writer':{'enabled':False,'model':'ignored'},'publisher':{'enabled':True,'model':'metadata','key_ref':'role'}}})
    assert effective_llm_config(config,'writer').model=='shared'
    assert effective_llm_config(config,'publisher').model=='metadata'
    assert effective_llm_config(config,'publisher').api_key_env=='FELINEMA_AUTOTUBE_PUBLISHER_KEY'
    with pytest.raises(ValidationError): AutoTubeConfig.model_validate({'llm':{'base_url':'https://key@example.com'}})


def test_minsk_utc_and_missed_slot():
    channel=Channel(schedule=[ScheduleRule(weekday=0,time='12:00')])
    monday=datetime(2026,10,12,7,tzinfo=timezone.utc)
    slots=future_slots(channel,'Europe/Minsk',monday,7,60)
    assert slots[0]['slot']=='2026-10-12T09:00:00+00:00'
    later=future_slots(channel,'Europe/Minsk',monday.replace(hour=10),8,60)
    assert later[0]['slot']=='2026-10-19T09:00:00+00:00'
    assert next_available_slot(channel,'Europe/Minsk',monday,{slots[0]['slot']},'short')=='2026-10-19T09:00:00+00:00'
    with pytest.raises(ValidationError): Channel(schedule=[ScheduleRule(weekday=0),ScheduleRule(weekday=0)])


def test_short_and_measured_chapters():
    scenes=[{'start':0,'heading':'First'},{'start':6,'heading':'Merged'},{'start':12,'heading':'Second'},{'start':24,'heading':'Third'},{'start':38,'heading':'Too short'}]
    assert measured_chapters(scenes,40,'short')==[]
    assert [x['time'] for x in measured_chapters(scenes,40)]==['00:00','00:12','00:24']
    assert measured_chapters(scenes,20)==[]


def test_metadata_byte_limits_keep_attribution():
    result=prepare_metadata(scene_timings=[],duration=45,title='Title',description='я'*5000,attributions=['Photo: Alice / CC BY 4.0'],tags=['two words']*20+['x'*480,'next'])
    assert len(result['description'].encode())<=5000
    assert result['description'].endswith('Photo: Alice / CC BY 4.0')
    assert tag_cost(result['tags'])<=500
    assert result['tags'].count('two words')==1
    assert not result['editorial_review']['enabled']


def test_canonical_actual_output(tmp_path):
    folder=tmp_path/'job'; (folder/'media').mkdir(parents=True)
    (folder/'media'/'output.mp4').write_bytes(b'video')
    assert canonical_video_path(folder,{'output':'media/output.mp4'}).name=='output.mp4'
    with pytest.raises(ValueError): canonical_video_path(folder,{'output':'../../secret.mp4'})


def fake_service(tmp_path):
    jobs={}
    def enqueue(payload):
        external=payload.get('external_id')
        old=next((j for j in jobs.values() if j.get('external_id')==external),None)
        if old: return old
        ident=str(len(jobs)+1); job=dict(payload,id=ident,status='queued',result=None)
        jobs[ident]=job; return job
    service=AutoTubeService(tmp_path,enqueue,lambda:list(jobs.values()),lambda ident:jobs.get(ident))
    return service,jobs


def test_budget_caps_and_idempotent_reservation(tmp_path):
    service,_=fake_service(tmp_path)
    config=service.config(); config.budget.monthly_limit_usd=2; config.channels[0].monthly_limit_usd=1
    service.save_config(config.model_dump())
    service.reserve(.6,'operation1','main'); service.reserve(.6,'operation1','main')
    assert service.budget_summary()['reserved_usd']==.6
    with pytest.raises(ValueError): service.reserve(.5,'operation2','main')
    assert service.budget_summary()['reserved_usd']==.6
    for amount in [-1,float('inf'),float('nan')]:
        with pytest.raises(ValueError): service.reserve(amount,'bad','main')


def test_calendar_no_duplicates_and_stop_is_not_cancel(tmp_path,monkeypatch):
    service,jobs=fake_service(tmp_path)
    monkeypatch.setattr(service,'_payload',lambda episode:{'mode':'story','kind':'automatic','config':{}})
    config=service.config();config.channels[0].operating_mode='autotube';config.channels[0].scheduler_enabled=True;config.scheduler.active_channel_ids=['main'];service.save_config(config.model_dump())
    candidate=service.courses.propose('main')['candidate'];service.courses.approve('main',candidate['id'],candidate['version'])
    service.set_setting('running',True)
    when=datetime(2026,10,12,7,tzinfo=timezone.utc)
    service.tick(when); service.tick(when)
    assert len(jobs)==1
    with service.db() as db:
        assert db.execute('SELECT count(*) FROM episodes').fetchone()[0]==1
    service.stop()
    assert jobs['1']['status']=='queued'
    assert service.status()['state']=='stopping'
    assert not service.status()['running']
    before=service.episode(jobs['1']['episode_id']) if jobs['1'].get('episode_id') else None
    # Changes affect future episodes; the active render is already snapshotted.
    service.save_channel({'name':'Renamed while rendering'},'main')
    assert jobs['1']['status']=='queued'


def test_source_intervals_remain_reserved_after_failure(tmp_path):
    service,_=fake_service(tmp_path)
    assets=[{'id':'video','hash':'hash1','metadata':{'duration':30}}]
    service.list_assets=lambda:assets
    config=service.config(); production=config.production.model_copy(update={'format':'general','mode':'sources','source_asset_ids':['video'],'target_duration_seconds':20,'subtitles':False})
    episode=service._insert_episode('main','slot1','long',config,production)
    clips=service._select_sources(episode,production)
    assert clips==[{'asset_id':'video','start':0.,'end':30.,'speed':1}]
    service._update(episode['id'],state='failed')
    next_episode=service._insert_episode('main','slot2','long',config,production)
    with pytest.raises(ValueError,match='unused'): service._select_sources(next_episode,production)
    shorter=production.model_copy(update={'target_duration_seconds':10})
    # A minimum preserves the complete source ending, so the original whole
    # interval remains reserved even after failure and for a smaller next job.
    with pytest.raises(ValueError,match='unused'): service._select_sources(next_episode,shorter)


class MemorySecrets:
    def __init__(self): self.values={}
    def get(self,key): return self.values.get(key)
    def set(self,key,value): self.values[key]=value
    def delete(self,key): self.values.pop(key,None)


def publisher_fixture(handler):
    store=MemorySecrets(); store.set('token:main',{'access_token':'test-token','expires_at':9999999999,'youtube_channel_id':'UC'+'x'*22})
    return YouTubePublisher(secrets_store=store,transport=httpx.MockTransport(handler)),store


def test_resumable_upload_and_no_duplicate_after_thumbnail_failure(tmp_path):
    requests=[]
    def handler(request):
        requests.append(request)
        if request.method=='POST' and request.url.path.endswith('/videos'):
            assert json.loads(request.content)['status']['privacyStatus']=='private'
            return httpx.Response(200,headers={'location':'https://www.googleapis.com/upload/session/123'})
        if request.method=='PUT' and '/session/' in request.url.path:
            if request.headers.get('content-range')=='bytes */6': return httpx.Response(308)
            return httpx.Response(200,json={'id':'youtube-video'})
        if request.method=='GET' and request.url.path.endswith('/videos'):
            return httpx.Response(200,json={'items':[{'id':'youtube-video','snippet':{'channelId':'UC'+'x'*22,'title':'Story','description':'','tags':[],'categoryId':'22','defaultLanguage':'ru'},'status':{'privacyStatus':'private'}}]})
        if request.url.path.endswith('/thumbnails/set'): return httpx.Response(503)
        raise AssertionError(str(request.url))
    publisher,store=publisher_fixture(handler)
    video=tmp_path/'output.mp4'; video.write_bytes(b'abcdef'); journal=tmp_path/'upload_state.json'
    arguments=dict(channel='main',youtube_channel_id='UC'+'x'*22,video=video,metadata={'title':'Story'},journal=journal,publishing_enabled=True)
    result=publisher.upload(**arguments)
    assert result['video_id']=='youtube-video'
    publisher.upload(**arguments)
    assert len([r for r in requests if r.method=='POST' and r.url.path.endswith('/videos')])==1
    assert 'test-token' not in journal.read_text(encoding='utf-8')
    assert 'session/123' not in journal.read_text(encoding='utf-8')
    from PIL import Image
    thumbnail=tmp_path/'thumb.jpg';Image.new('RGB',(1280,720),'#123456').save(thumbnail)
    for _ in range(3): publisher.upload_thumbnail(channel='main',youtube_channel_id='UC'+'x'*22,video_id='youtube-video',thumbnail=thumbnail,journal=journal)
    with pytest.raises(PublicationBlocked): publisher.upload_thumbnail(channel='main',youtube_channel_id='UC'+'x'*22,video_id='youtube-video',thumbnail=thumbnail,journal=journal)
    assert len([r for r in requests if r.method=='POST' and r.url.path.endswith('/videos')])==1


def test_final_chunk_lost_response_blocks_new_upload(tmp_path):
    sessions=[]
    def handler(request):
        if request.method=='POST': sessions.append(1); return httpx.Response(200,headers={'location':'https://www.googleapis.com/upload/session/123'})
        if request.headers.get('content-range')=='bytes */6': return httpx.Response(308)
        raise httpx.ReadTimeout('lost response')
    publisher,_=publisher_fixture(handler)
    video=tmp_path/'output.mp4'; video.write_bytes(b'abcdef')
    args=dict(channel='main',youtube_channel_id='UC'+'x'*22,video=video,metadata={'title':'Story'},journal=tmp_path/'upload_state.json',publishing_enabled=True)
    with pytest.raises(UploadUncertain): publisher.upload(**args)
    with pytest.raises(UploadUncertain): publisher.upload(**args)
    assert len(sessions)==1
    assert json.loads(args['journal'].read_text(encoding='utf-8'))['state']=='upload_uncertain'


def test_publication_requires_optin_before_any_http(tmp_path):
    publisher,_=publisher_fixture(lambda request:pytest.fail('No network request permitted'))
    with pytest.raises(PublicationBlocked,match='disabled'):
        publisher.upload(channel='main',youtube_channel_id='UC'+'x'*22,video=tmp_path/'none',metadata={},journal=tmp_path/'journal',publishing_enabled=False)


def test_oauth_pkce_and_channel_mismatch():
    store=MemorySecrets()
    def handler(request):
        if request.url.path=='/token': return httpx.Response(200,json={'access_token':'not-real','refresh_token':'not-real'})
        return httpx.Response(200,json={'items':[{'id':'UC'+'z'*22}]})
    publisher=YouTubePublisher(secrets_store=store,transport=httpx.MockTransport(handler))
    client={'installed':{'client_id':'x.apps.googleusercontent.com','client_secret':'secret','auth_uri':'https://accounts.google.com/o/oauth2/auth','token_uri':'https://oauth2.googleapis.com/token'}}
    publisher.save_oauth_client('main',client)
    result=publisher.begin_connect('main','UC'+'x'*22,'http://127.0.0.1:8123/api/autotube/oauth/callback')
    assert 'code_challenge_method=S256' in result['authorize_url']
    state=next(iter(publisher.pending))
    with pytest.raises(PublicationBlocked,match='match'): publisher.finish_connect(state,'code')
    assert store.get('token:main') is None
    with pytest.raises(PublicationBlocked): publisher.finish_connect(state,'code')


def test_workflow_roles_review_off_no_search(tmp_path,monkeypatch):
    from autotube.workflows import Workflow
    service,_=fake_service(tmp_path)
    config=service.config(); config.mode='live'; config.budget.paid_operations_approved=True; config.llm.model='configured-model'
    config.production.story['generation_count']=1  # This fixture intentionally supplies one complete story block.
    config.production.target_duration_seconds=30  # Long multipart writing has its own provider contract tests.
    config.production.story.update(target_duration_seconds=30,duration_min_seconds=30)
    service.save_config(config.model_dump())
    episode=service._insert_episode('main','slot','custom',config,config.production)
    workflow=Workflow(service,episode,config,config.production)
    roles=[]
    def run(role,prompt,*,stage=None):
        roles.append(role)
        novelty=novelty_reply(prompt)
        if novelty is not None:return novelty
        if role=='editor': return {'title':'A cat','topic_key':'cat','angle':'fiction'}
        if role=='writer': return {'title':'A cat','scenes':[{'heading':'Home','narration':'The cat found a home.'}]}
        if role=='director': return {'scenes':[{'scene_index':0,'visual_query':'cat','motion':'walk'}]}
        pytest.fail('Hidden role call: '+role)
    monkeypatch.setattr(workflow.roles,'run',run)
    monkeypatch.setattr(workflow,'search',lambda *a,**kw:pytest.fail('Tavily must not run'))
    script,text=workflow.generated_script()
    assert text=='The cat found a home.'
    assert roles==['editor','writer','editor','director']
    assert json.loads((workflow.directory/'quality_report.json').read_text(encoding='utf-8'))['status']=='disabled_by_user'
    workflow.generated_script()
    assert roles==['editor','writer','editor','director']


def test_optin_review_validates_source_ids(tmp_path,monkeypatch):
    from autotube.workflows import Workflow,WorkflowError
    service,_=fake_service(tmp_path)
    config=service.config(); config.mode='live'; config.budget.paid_operations_approved=True; config.llm.model='configured-model'; config.editorial_review.enabled=True
    episode=service._insert_episode('main','slot','custom',config,config.production)
    workflow=Workflow(service,episode,config,config.production)
    sources=[{'id':'S1','domain':'first.example'},{'id':'S2','domain':'second.example'}]
    monkeypatch.setattr(workflow,'search',lambda *a,**kw:{'sources':sources})
    monkeypatch.setattr(workflow.roles,'run',lambda role,prompt:{'usable_source_ids':['unknown'],'supported_points':[{'text':'Claim','source_ids':['unknown']}]})
    with pytest.raises(WorkflowError,match='unknown source'): workflow.review('Claim')


def test_real_source_episode_preview_endpoint(tmp_path):
    import subprocess
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from studio.runtime import ffmpeg
    from studio.media import probe
    from studio.store import Store
    from studio.worker import Worker
    from autotube.publisher import file_hash
    from autotube.router import create_router
    source=tmp_path/'source.mp4'
    subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-nostdin','-y','-f','lavfi','-i','testsrc2=s=320x180:r=24:d=1','-f','lavfi','-i','sine=frequency=440:duration=1','-c:v','libx264','-preset','ultrafast','-c:a','aac','-shortest',str(source)],check=True,capture_output=True)
    store=Store(tmp_path/'data')
    store.add_asset({'id':'source','name':'source.mp4','path':str(source),'category':'video','hash':file_hash(source),'metadata':probe(source)})
    router=create_router(store.directory,store.enqueue,store.jobs,store.job,retry_job=store.retry_job,list_assets=store.assets)
    service=router.service
    config=service.config(); config.mode='live'
    production=config.production.model_copy(update={'format':'general','mode':'sources','source_asset_ids':['source'],'target_duration_seconds':1,'subtitles':False,'resolution':'360p'})
    config.production=production; service.save_config(config.model_dump())
    episode=service._insert_episode('main','test-slot','custom',config,production)
    job=service._dispatch(episode)
    Worker(store.directory).run(once=True)
    assert store.job(job['id'])['status']=='completed',store.job(job['id'])['error']
    app=FastAPI(); app.include_router(router)
    with TestClient(app) as client:
        state=client.get('/api/autotube/status').json()
        ready=next(item for item in state['jobs'] if item['id']==episode['id'])
        assert ready['state']=='ready',ready['error']
        response=client.get(ready['video_url'])
        assert response.status_code==200
        assert response.headers['content-type']=='video/mp4'
        saved=tmp_path/'download.mp4'; saved.write_bytes(response.content)
        assert probe(saved)['has_audio']
        assert probe(saved)['height']==360


def test_autotube_nested_story_4k_and_orientation_are_preserved(tmp_path):
    service,_=fake_service(tmp_path)
    config=service.config().model_dump()
    assert config['production']['story']['output_resolution']=='1080p'
    config['production']['story']['output_resolution']='2160p'
    config['production']['story']['orientation']='portrait'
    saved=service.save_config(config)
    assert saved['production']['resolution']=='2160p'
    assert saved['production']['aspect_ratio']=='vertical'
    story=service._story(service.config().production)
    assert story.output_size()==(2160,3840)
    config=service.config().model_dump(); config['production']['resolution']='720p'; config['production']['aspect_ratio']='horizontal'
    service.save_config(config)
    story=service._story(service.config().production)
    assert story.output_size()==(1280,720)


def test_semantic_source_plan_uses_transcript_and_rejects_fabricated_interval(tmp_path,monkeypatch):
    from studio.store import Store
    from autotube.workflows import Workflow,WorkflowError
    store=Store(tmp_path/'data')
    source=tmp_path/'video.mp4'; source.write_bytes(b'schema-only fixture')
    transcript=tmp_path/'transcript.srt'; transcript.write_text('1\n00:00:00,000 --> 00:00:05,000\nFirst actual line.\n\n2\n00:00:05,000 --> 00:00:10,000\nSecond actual line.\n',encoding='utf-8')
    store.add_asset({'id':'video','name':'video','path':str(source),'hash':'hash','category':'video','metadata':{'duration':10,'width':1920,'height':1080,'has_audio':True,'type':'video'}})
    store.add_asset({'id':'sub','name':'sub','path':str(transcript),'hash':'subhash','category':'subtitle','metadata':{'type':'subtitle'}})
    service=AutoTubeService(store.directory,store.enqueue,store.jobs,store.job,list_assets=store.assets)
    config=service.config(); config.mode='live'; config.budget.paid_operations_approved=True; config.llm.model='semantic-model'
    production=config.production.model_copy(update={'mode':'sources','format':'general','source_asset_ids':['video'],'transcript_asset_ids':['sub'],'target_duration_seconds':10})
    episode=service._insert_episode('main','slot','long',config,production)
    workflow=Workflow(service,episode,config,production)
    def director(role,prompt):
        assert role=='director'
        assert 'First actual line.' in prompt
        assert 'Second actual line.' in prompt
        return {'title':'Two actual lines','description':'Only selected speech','selection_reason':'source evidence','clips':[{'asset_id':'video','start':0,'end':10,'speed':1}],'style':{}}
    monkeypatch.setattr(workflow.roles,'run',director)
    plan=workflow.source_plan({'mode':'general','clips':[{'asset_id':'video','start':0,'end':10}]})
    assert plan['clips'][0]['end']==10
    assert json.loads((workflow.directory/'quality_report.json').read_text(encoding='utf-8'))['status']=='disabled_by_user'
    (workflow.directory/'source_direction.json').unlink()
    monkeypatch.setattr(workflow.roles,'run',lambda role,prompt:{'clips':[{'asset_id':'unapproved-video','start':0,'end':10}],'style':{}})
    with pytest.raises(WorkflowError,match='outside'): workflow.source_plan({'mode':'general','clips':[{'asset_id':'video','start':0,'end':10}]})


def test_duplicate_source_bytes_do_not_bypass_interval_reservation(tmp_path):
    service,_=fake_service(tmp_path)
    service.list_assets=lambda:[{'id':name,'hash':'same-bytes','metadata':{'duration':10}} for name in ['first','second']]
    config=service.config(); production=config.production.model_copy(update={'format':'general','mode':'sources','source_asset_ids':['first','second'],'target_duration_seconds':20})
    episode=service._insert_episode('main','slot','long',config,production)
    with pytest.raises(ValueError,match='unused'): service._select_sources(episode,production)
    with pytest.raises(ValueError,match='repeated'): service._reserve_source_clips(episode,[{'asset_id':'first','start':0,'end':8},{'asset_id':'second','start':5,'end':10}])
