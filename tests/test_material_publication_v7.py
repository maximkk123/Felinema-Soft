"""Actual worker outputs and localhost HTTP; no real account or publication."""
import json
import os
from pathlib import Path
import shutil
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from threading import Thread
from types import SimpleNamespace

import httpx
import pytest

from studio.asset_rights import AssetRights,file_hash
from studio.publishing_api import PublishingService,UploadRequest
from studio.rights_closure import MaterialAuthorizationError
from autotube.publisher import YouTubePublisher
from autotube.service import AutoTubeService
from test_publishing import completed_job,add_account,publisher,MemorySecrets
from test_asset_rights_v7 import declaration


def service_with_observer(store):
    calls=[];remote={}
    def handle(request):
        calls.append(request)
        if request.method=='POST':
            remote['snippet']=json.loads(request.content)['snippet']|{'channelId':'UC'+'x'*22}
            return httpx.Response(200,headers={'Location':'https://www.googleapis.com/upload/session/1'})
        if request.headers.get('Content-Range','').startswith('bytes */'):return httpx.Response(308)
        if request.method=='GET':return httpx.Response(200,json={'items':[{'id':'video','snippet':remote['snippet'],'status':{'privacyStatus':'private'}}]})
        return httpx.Response(200,json={'id':'video'})
    service=PublishingService(store.directory,store,publisher=publisher(handle));add_account(service)
    return service,calls


def test_missing_then_current_rights_retry_same_identity_before_any_http(completed_job):
    store,job=completed_job;rights=AssetRights(store.directory);source=store.asset('source')
    rights.save(source,declaration(source,1,state='revoked',attribution='Author © 2026'))
    service,calls=service_with_observer(store)
    request=UploadRequest(account_id='account',job_id=job['id'],title='Film',confirm=True)
    first=service.submit(request,background=False)
    assert first['status']=='rights_blocked' and not calls
    assert not (service.root/'uploads'/first['id']/'upload_state.json').exists()
    rights.save(source,declaration(source,2,attribution='Author © 2026'))
    assert service.retry(first['id'],background=False)['status']=='rights_blocked' and not calls
    prepared=service.metadata(job['id'])
    assert 'Author © 2026' in prepared['description']
    second=service.submit(request.model_copy(update={'description':prepared['description']}),background=False)
    assert second['id']==first['id'] and second['status']=='uploaded_private'
    assert len([r for r in calls if r.method=='POST'])==1
    assert json.loads(next(r.content for r in calls if r.method=='POST'))['snippet']['description']==prepared['description']


def test_revocation_after_queue_blocks_http_but_does_not_remove_local_video(completed_job,monkeypatch):
    store,job=completed_job;service,calls=service_with_observer(store)
    monkeypatch.setattr('studio.publishing_api.threading.Thread.start',lambda self:None)
    request=UploadRequest(account_id='account',job_id=job['id'],title='Film',confirm=True)
    row=service.submit(request,background=True)
    AssetRights(store.directory).save(store.asset('source'),declaration(store.asset('source'),1,state='revoked'))
    _,path=service.output(job['id']);before=file_hash(path)
    service._run(row['id'],request,service.account('account'),path,None)
    assert service.upload_record(row['id'])['status']=='rights_blocked' and not calls
    assert file_hash(path)==before


def test_unknown_selected_thumbnail_blocks_entire_manual_package(completed_job):
    from PIL import Image
    store,job=completed_job;service,calls=service_with_observer(store)
    path=store.directory/'assets'/'thumbnail.png';Image.new('RGB',(1280,720),'blue').save(path)
    store.add_asset({'id':'thumbnail','name':path.name,'path':str(path),'category':'image','hash':file_hash(path),'metadata':{'type':'image'}})
    request=UploadRequest(account_id='account',job_id=job['id'],title='Film',thumbnail_asset_id='thumbnail',confirm=True)
    blocked=service.submit(request,background=False)
    assert blocked['status']=='rights_blocked' and not calls
    # Explicitly selecting a package without this optional imported thumbnail is
    # allowed only while no journal/session exists, under the same upload ID.
    allowed=service.submit(request.model_copy(update={'thumbnail_asset_id':None}),background=False)
    assert allowed['id']==blocked['id'] and allowed['status']=='uploaded_private'
    assert len([r for r in calls if r.method=='POST'])==1


def test_existing_confirmed_video_readback_remains_available_after_revocation(completed_job):
    store,job=completed_job;service,calls=service_with_observer(store)
    row=service.submit(UploadRequest(account_id='account',job_id=job['id'],title='Film',confirm=True),background=False)
    assert row['status']=='uploaded_private'
    AssetRights(store.directory).save(store.asset('source'),declaration(store.asset('source'),1,state='revoked'))
    service._update(row['id'],'metadata_pending');before=len(calls)
    assert service.retry(row['id'],background=False)['status']=='uploaded_private'
    assert [r.method for r in calls[before:]]==['GET']
    assert len([r for r in calls if r.method=='POST'])==1


def test_commercial_permission_is_separate_and_no_legacy_manifest_authority(completed_job):
    store,job=completed_job;service,calls=service_with_observer(store)
    request=UploadRequest(account_id='account',job_id=job['id'],title='Film',confirm=True,commercial_use=True)
    row=service.submit(request,background=False)
    assert row['status']=='rights_blocked' and not calls and 'commercial_use_unknown' in row['error']
    AssetRights(store.directory).save(store.asset('source'),declaration(store.asset('source'),1,commercial_use=True,attribution=''))
    assert service.retry(row['id'],background=False)['status']=='uploaded_private'


def test_autotube_required_unknown_thumbnail_blocks_whole_package_before_lookup(completed_job):
    store,job=completed_job
    service=object.__new__(AutoTubeService);service.data_dir=store.directory
    service.video_file=lambda ident:store.directory/'jobs'/job['id']/'output.mp4'
    episode={'id':'episode','job_id':job['id'],'kind':'long','metadata':'{"description":""}'}
    config=SimpleNamespace(publishing=SimpleNamespace(commercial_use=False))
    guard=service._material_authorizer(episode,config)
    for action in ('video_upload','schedule_video','thumbnail_upload'):
        with pytest.raises(MaterialAuthorizationError,match='обязательной обложки'):guard(action)
    # Shorts do not upload a separate thumbnail and therefore don't acquire its
    # permission dependency. Their actual source rights still have to be valid.
    assert service._material_authorizer(episode|{'kind':'short'},config)('video_upload')['records']


def test_actual_localhost_full_mp4_exact_attribution_and_same_video_readback(completed_job):
    store,job=completed_job;source=store.asset('source')
    AssetRights(store.directory).save(source,declaration(source,1,attribution='Кадры и музыка: Автор © 2026'))
    observed={'requests':[],'video':b''};channel='UC'+'x'*22
    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def respond(self,status,payload=None,headers=None):
            body=json.dumps(payload).encode() if payload is not None else b''
            self.send_response(status)
            for key,value in (headers or {}).items():self.send_header(key,value)
            self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        def do_POST(self):
            observed['requests'].append(['POST',self.path]);observed['payload']=json.loads(self.rfile.read(int(self.headers['Content-Length'])))
            self.respond(200,headers={'Location':'https://www.googleapis.com/upload/session/local-rights'})
        def do_PUT(self):
            observed['requests'].append(['PUT',self.path]);body=self.rfile.read(int(self.headers.get('Content-Length',0)))
            if self.headers['Content-Range'].startswith('bytes */'):self.respond(308);return
            observed['video']+=body;self.respond(200,{'id':'local-rights-video'})
        def do_GET(self):
            observed['requests'].append(['GET',self.path])
            self.respond(200,{'items':[{'id':'local-rights-video','snippet':observed['payload']['snippet']|{'channelId':channel},'status':{'privacyStatus':'private'}}]})
    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    class LocalTransport(httpx.BaseTransport):
        def __init__(self):self.transport=httpx.HTTPTransport(trust_env=False)
        def handle_request(self,request):
            assert request.url.host=='www.googleapis.com'
            local=request.url.copy_with(scheme='http',host='127.0.0.1',port=server.server_port)
            return self.transport.handle_request(httpx.Request(request.method,local,headers=request.headers,content=request.read()))
        def close(self):self.transport.close()
    secrets=MemorySecrets();secrets.set('token:account',{'access_token':'synthetic-local-token','expires_at':9999999999,'youtube_channel_id':channel})
    pub=YouTubePublisher(secrets_store=secrets,transport=LocalTransport())
    service=PublishingService(store.directory,store,publisher=pub);add_account(service)
    try:
        metadata=service.metadata(job['id']);request=UploadRequest(account_id='account',job_id=job['id'],title=metadata['title'],description=metadata['description'],confirm=True)
        result=service.submit(request,background=False)
        assert result['status']=='uploaded_private',result
        _,output=service.output(job['id'])
        assert observed['video']==output.read_bytes()
        assert observed['payload']['snippet']['description']==metadata['description']
        assert 'Кадры и музыка: Автор © 2026' in observed['payload']['snippet']['description']
        AssetRights(store.directory).save(source,declaration(source,2,state='revoked'))
        service._update(result['id'],'metadata_pending');before=len(observed['requests'])
        assert service.retry(result['id'],background=False)['status']=='uploaded_private'
        assert [r[0] for r in observed['requests'][before:]]==['GET']
        assert len([r for r in observed['requests'] if r[0]=='POST'])==1
        destination=os.environ.get('FELINEMA_RIGHTS_EVIDENCE')
        if destination:
            folder=Path(destination);folder.mkdir(parents=True,exist_ok=True)
            for name in ('output.mp4','asset-usage.json','verification.json'):shutil.copy2(output.parent/name,folder/name)
            (folder/'localhost-proof.json').write_text(json.dumps({'transport':'actual localhost HTTP socket','external_publication':False,'video_bytes_equal':True,'attribution_exact':True,'revoked_readback_only':True,'session_posts':1,'payload':observed['payload'],'requests':observed['requests']},ensure_ascii=False,indent=2)+'\n')
    finally:
        pub.client.close();server.shutdown();server.server_close();thread.join(timeout=5)
