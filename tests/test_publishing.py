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
    store=Store(tmp_path/'data'); job=store.enqueue({'mode':'general','kind':'export','config':{'name':'My local film'}})
    directory=store.directory/'jobs'/job['id']; directory.mkdir(parents=True)
    output=directory/'output.mp4'
    subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-nostdin','-y','-f','lavfi','-i','testsrc2=s=160x90:r=24:d=0.5','-f','lavfi','-i','sine=frequency=440:duration=0.5','-c:v','libx264','-preset','ultrafast','-c:a','aac','-shortest',str(output)],check=True,capture_output=True)
    atomic_json(directory/'verification.json',verify_video(output))
    atomic_json(directory/'timeline.json',{'spans':[{'out_in':0,'out_out':.5}],'cues':[{'start':0,'end':.5,'text':'A real caption.'}]})
    store.finish_job(job['id'],'completed',result={'output':'output.mp4','outputs':[{'filename':'output.mp4'}]})
    return store,store.job(job['id'])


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
    store,job=completed_job; calls=[]
    def handle(request):
        calls.append(request)
        if request.method=='POST': return httpx.Response(200,headers={'Location':'https://www.googleapis.com/upload/session/1'})
        if request.headers.get('Content-Range','').startswith('bytes */'): return httpx.Response(308)
        if request.url.path=='/youtube/v3/videos':
            assert json.loads(request.content)['status']['privacyStatus']=='public'
            return httpx.Response(200,json={'id':'test-video'})
        return httpx.Response(200,json={'id':'test-video'})
    service=PublishingService(store.directory,store,publisher=publisher(handle)); add_account(service)
    request=UploadRequest(account_id='account',job_id=job['id'],title='My film',privacy='public',confirm=True)
    first=service.submit(request,background=False)
    assert first['status']=='published'
    second=service.submit(request,background=False)
    assert second['id']==first['id']
    assert len([r for r in calls if r.method=='POST'])==1
    assert 'fake-token' not in (service.root/'uploads'/first['id']/'upload_state.json').read_text(encoding='utf-8')


def test_manual_restart_preserves_unknown_and_blocks_duplicate(completed_job):
    store,job=completed_job; pub=publisher(lambda req:pytest.fail('No API call allowed'))
    service=PublishingService(store.directory,store,publisher=pub); add_account(service)
    request=UploadRequest(account_id='account',job_id=job['id'],title='Film',confirm=True)
    with service.db() as db: db.execute('INSERT INTO uploads VALUES(?,?,?,?,?,NULL,NULL,?,?,?)',('upload','account',job['id'],0,'running',request.model_dump_json(),'now','now'))
    restarted=PublishingService(store.directory,store,publisher=pub)
    assert restarted.uploads()[0]['status']=='unknown'
    with pytest.raises(ValueError,match='Studio'): restarted.submit(request,background=False)
