import json
import subprocess

import httpx
import pytest
from pydantic import ValidationError

from autotube.publisher import YouTubePublisher
from studio.publishing_api import PublishingService,UploadRequest
from studio.runtime import ffmpeg,atomic_json
from studio.store import Store
from studio.media import verify_video


class MemorySecrets:
    def __init__(self): self.values={}
    def get(self,key): return self.values.get(key)
    def set(self,key,value): self.values[key]=value
    def delete(self,key): self.values.pop(key,None)


@pytest.fixture
def completed_job(tmp_path):
    # A completed job now needs the actual worker's material receipt. Fabricating
    # output.json must never stand in for render provenance in publication tests.
    from studio.asset_rights import AssetRights,file_hash
    from studio.media import probe
    from studio.models import ProjectConfig
    from studio.worker import Worker
    from test_asset_rights_v7 import declaration
    store=Store(tmp_path/'data')
    source=store.directory/'assets'/'source.mp4'
    subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-nostdin','-y','-f','lavfi','-i','testsrc2=s=160x90:r=24:d=0.5','-f','lavfi','-i','sine=frequency=440:duration=0.5','-c:v','libx264','-preset','ultrafast','-c:a','aac','-shortest',str(source)],check=True,capture_output=True)
    asset=store.add_asset({'id':'source','name':'source.mp4','path':str(source),'category':'video','hash':file_hash(source),'metadata':probe(source)})
    AssetRights(store.directory).save(asset,declaration(asset,attribution=''))
    config=ProjectConfig(name='My local film',format='16:9',resolution=360,fps=24,normalize=False,
        clips=[{'asset_id':'source','end':.5}],subtitles={'enabled':False,'export':True,'cues':[{'start':0,'end':.5,'text':'A real caption.'}]})
    job=store.enqueue({'mode':'general','kind':'export','config':config.model_dump()})
    Worker(store.directory).execute_job(job)
    completed=store.job(job['id']);assert completed['status']=='completed',completed.get('error')
    return store,completed


def publisher(handler):
    secrets=MemorySecrets(); secrets.set('token:account',{'access_token':'fake-token','youtube_channel_id':'UC'+'x'*22,'expires_at':9999999999})
    return YouTubePublisher(secrets_store=secrets,transport=httpx.MockTransport(handler))


def add_account(service):
    with service.db() as db: db.execute('INSERT INTO accounts(id,name,youtube_channel_id,status,created,error) VALUES(?,?,?,?,?,NULL)',('account','My channel','UC'+'x'*22,'connected','now'))


def test_manual_metadata_comes_from_real_timeline(completed_job):
    store,job=completed_job
    service=PublishingService(store.directory,store,publisher=publisher(lambda req:pytest.fail('No API call allowed')))
    metadata=service.metadata(job['id'])
    assert metadata['title']=='My local film'
    assert 'A real caption.' in metadata['description']
    assert metadata['paid_api_calls']==0
    assert metadata['duration']>0
    assert not metadata['chapters']


def test_manual_upload_requires_confirm_and_rejects_preview(completed_job):
    store,job=completed_job; service=PublishingService(store.directory,store,publisher=publisher(lambda req:pytest.fail('No API call allowed')))
    add_account(service)
    request=UploadRequest(account_id='account',job_id=job['id'],title='My film')
    with pytest.raises(ValueError,match='Confirm'): service.submit(request,background=False)
    preview=store.enqueue({'mode':'general','kind':'preview','config':{}})
    store.finish_job(preview['id'],'completed',result={'output':'output.mp4'})
    with pytest.raises(ValueError,match='previews'): service.output(preview['id'])
    with pytest.raises(ValidationError): UploadRequest(account_id='account',job_id=job['id'],title='Film',description='я'*3000)
    with pytest.raises(ValidationError): UploadRequest(account_id='account',job_id=job['id'],title='Film',confirm='true')


def test_manual_publish_real_transport_contract_no_duplicate(completed_job):
    store,job=completed_job; calls=[]; remote={'privacy':'private'}
    def handle(request):
        calls.append(request)
        if request.method=='POST':
            remote['snippet']=json.loads(request.content)['snippet']|{'channelId':'UC'+'x'*22}
            return httpx.Response(200,headers={'Location':'https://www.googleapis.com/upload/session/1'})
        if request.headers.get('Content-Range','').startswith('bytes */'): return httpx.Response(308)
        if request.method=='GET':
            return httpx.Response(200,json={'items':[{'id':'test-video','snippet':remote['snippet'],'status':{'privacyStatus':remote['privacy']}}]})
        if request.url.path=='/youtube/v3/videos':
            assert json.loads(request.content)['status']['privacyStatus']=='public'
            remote['privacy']='public'
            return httpx.Response(200,json={'id':'test-video'})
        return httpx.Response(200,json={'id':'test-video'})
    service=PublishingService(store.directory,store,publisher=publisher(handle)); add_account(service)
    request=UploadRequest(account_id='account',job_id=job['id'],title='My film',privacy='public',language='de-DE',audio_language='en-GB',confirm=True)
    first=service.submit(request,background=False)
    assert first['status']=='published'
    second=service.submit(request,background=False)
    assert second['id']==first['id']
    assert len([r for r in calls if r.method=='POST'])==1
    journal=(service.root/'uploads'/first['id']/'upload_state.json').read_text(encoding='utf-8')
    assert 'fake-token' not in journal
    assert json.loads(journal)['manual_privacy']['state']=='verified'
    assert remote['snippet']['defaultLanguage']=='de-DE'
    assert remote['snippet']['defaultAudioLanguage']=='en-GB'
    mismatched={'id':'test-video','snippet':remote['snippet']|{'defaultAudioLanguage':'de-DE'}}
    with pytest.raises(ValueError,match='defaultAudioLanguage'):
        service.publisher._verify_metadata(mismatched,json.loads(journal)['metadata'],'22')


def test_story_metadata_retains_saved_packaging_and_separate_voice_language(completed_job):
    store,job=completed_job
    config={'title':'Исходное название','language':'ru','language_profile':{'voice_locale':'en-GB','packaging_language':'de-DE'}}
    with store.connection(write=True) as db:
        db.execute("UPDATE jobs SET mode='story',config=? WHERE id=?",(json.dumps(config),job['id']))
    directory=store.directory/'jobs'/job['id']
    atomic_json(directory/'metadata.json',{'title':'Der Leuchtturm','description':'Eine neue Geschichte.','tags':['Geschichte'],'language':'de-DE','audio_language':'en-GB'})
    service=PublishingService(store.directory,store,publisher=publisher(lambda _:pytest.fail('No external API')))
    value=service.metadata(job['id'])
    assert value['title']=='Der Leuchtturm' and value['description']=='Eine neue Geschichte.'
    assert value['language']=='de-DE' and value['audio_language']=='en-GB'
    with pytest.raises(ValidationError):
        UploadRequest(account_id='account',job_id=job['id'],title='Film',audio_language='../../ru')


def test_manual_visibility_readback_retry_never_repeats_accepted_or_uncertain_put(completed_job):
    store,job=completed_job;calls=[];remote={'privacy':'private'}
    def handle(request):
        calls.append(request)
        if request.method=='POST':
            remote['snippet']=json.loads(request.content)['snippet']|{'channelId':'UC'+'x'*22}
            return httpx.Response(200,headers={'Location':'https://www.googleapis.com/upload/session/1'})
        if request.headers.get('Content-Range','').startswith('bytes */'):return httpx.Response(308)
        if request.method=='GET':
            return httpx.Response(200,json={'items':[{'id':'test-video','snippet':remote['snippet'],'status':{'privacyStatus':remote['privacy']}}]})
        if request.url.path=='/youtube/v3/videos':
            raise httpx.ReadTimeout('lost response',request=request)
        return httpx.Response(200,json={'id':'test-video'})
    service=PublishingService(store.directory,store,publisher=publisher(handle));add_account(service)
    result=service.submit(UploadRequest(account_id='account',job_id=job['id'],title='Film',privacy='public',confirm=True),background=False)
    assert result['status']=='privacy_pending' and result['video_id']=='test-video'
    assert service.retry(result['id'],background=False)['status']=='privacy_pending'
    remote['privacy']='public'
    assert service.retry(result['id'],background=False)['status']=='published'
    assert len([r for r in calls if r.method=='POST'])==1
    assert len([r for r in calls if r.method=='PUT' and r.url.path=='/youtube/v3/videos'])==1


def test_manual_restart_preserves_unknown_and_blocks_duplicate(completed_job):
    store,job=completed_job; pub=publisher(lambda req:pytest.fail('No API call allowed'))
    service=PublishingService(store.directory,store,publisher=pub); add_account(service)
    request=UploadRequest(account_id='account',job_id=job['id'],title='Film',confirm=True)
    with service.db() as db: db.execute('INSERT INTO uploads VALUES(?,?,?,?,?,NULL,NULL,?,?,?)',('upload','account',job['id'],0,'running',request.model_dump_json(),'now','now'))
    restarted=PublishingService(store.directory,store,publisher=pub)
    assert restarted.uploads()[0]['status']=='unknown'
    with pytest.raises(ValueError,match='Studio'): restarted.submit(request,background=False)
    with pytest.raises(ValueError,match='No confirmed video ID'): restarted.retry('upload',background=False)


def test_manual_thumbnail_pending_and_restart_recover_only_identified_video(completed_job,monkeypatch):
    from PIL import Image
    store,job=completed_job;calls=[];remote={}
    image=store.directory/'thumbnail.png';Image.new('RGB',(1280,720),'navy').save(image)
    from studio.asset_rights import AssetRights,file_hash
    from test_asset_rights_v7 import declaration
    thumb=store.add_asset({'id':'thumb','name':'thumbnail.png','path':str(image),'hash':file_hash(image),'metadata':{'type':'image'},'category':'image'})
    AssetRights(store.directory).save(thumb,declaration(thumb,attribution=''))
    def handle(request):
        calls.append(request)
        if request.method=='POST':
            remote['snippet']=json.loads(request.content)['snippet']|{'channelId':'UC'+'x'*22}
            return httpx.Response(200,headers={'Location':'https://www.googleapis.com/upload/session/1'})
        if request.headers.get('Content-Range','').startswith('bytes */'):return httpx.Response(308)
        if request.method=='GET':
            return httpx.Response(200,json={'items':[{'id':'test-video','snippet':remote['snippet'],'status':{'privacyStatus':'private'}}]})
        return httpx.Response(200,json={'id':'test-video'})
    pub=publisher(handle);thumbnails=[]
    def thumbnail(**kwargs):
        thumbnails.append(kwargs['video_id'])
        return {'thumbnail_status':'readback_pending' if len(thumbnails)==1 else 'uploaded'}
    monkeypatch.setattr(pub,'upload_thumbnail',thumbnail)
    service=PublishingService(store.directory,store,publisher=pub);add_account(service)
    result=service.submit(UploadRequest(account_id='account',job_id=job['id'],title='Film',confirm=True,thumbnail_asset_id='thumb'),background=False)
    assert result['status']=='thumbnail_pending'
    # Model an interruption after the upload was identified, during a readback.
    service._update(result['id'],'running')
    restarted=PublishingService(store.directory,store,publisher=pub)
    assert restarted.upload_record(result['id'])['status']=='unknown'
    assert restarted.retry(result['id'],background=False)['status']=='uploaded_private'
    assert thumbnails==['test-video','test-video']
    assert len([r for r in calls if r.method=='POST'])==1
    restarted._update(result['id'],'thumbnail_pending')
    with restarted.db() as db:
        db.execute('UPDATE accounts SET youtube_channel_id=?',('UC'+'y'*22,))
    before=len(calls)
    with pytest.raises(ValueError,match='channel changed'):
        restarted.retry(result['id'],background=False)
    assert len(calls)==before
