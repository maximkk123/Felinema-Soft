"""Real local media and localhost HTTP bytes; no external publication or models."""
import copy
import hashlib
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
import json
import os
from pathlib import Path
import shutil
import socket
from threading import Thread

import httpx
import pytest

from autotube.factual import digest
from autotube.factual_spoken import check_packaging_export_budget
from autotube.metadata import prepare_metadata
from autotube.models import StoryConfig
from autotube.publisher import PublicationBlocked,YouTubePublisher
from autotube.story import run_story
from autotube.workflows import Workflow
from test_autotube import MemorySecrets
from test_factual_claims_v7 import source
from test_factual_spoken_v7 import prepare,context


@pytest.mark.parametrize('body',['x'*4500,'я'*2250])
def test_full_disclosure_export_budget_blocks_before_final_pair_and_voice(tmp_path,monkeypatch,body):
    def publisher(request,response):response['description']=body;return response
    _,_,_,payload,calls=prepare(tmp_path,monkeypatch,publisher_transform=publisher,
        policy_changes={'sources':[source(url='https://example.org/'+('a'*1500)).model_dump()]})
    monkeypatch.setattr('autotube.story._voice',lambda *a,**k:pytest.fail('Unexportable packaging reached TTS'))
    with pytest.raises(ValueError,match='conservative chapter envelope.*UTF-8 bytes'):
        run_story(StoryConfig.model_validate(payload['config']),tmp_path/'bad',context(tmp_path,payload))
    assert len(calls)==3 # Original pair + publisher; no final pair or media request.


def test_chapter_envelope_and_strict_assembler_never_drop_reviewed_text():
    content={'title':'Title','description':'x'*4500,'tags':[],'hashtags':['Урок'],
             'chapters':[{'title':'я'*80} for _ in range(3)]}
    with pytest.raises(ValueError,match='conservative chapter envelope'):
        check_packaging_export_budget(content,'Required source disclosure')
    with pytest.raises(ValueError,match='no text was truncated'):
        prepare_metadata(scene_timings=[{'start':i*20,'heading':row['title']} for i,row in enumerate(content['chapters'])],
            duration=60,title=content['title'],description=content['description'],strict=True)


def test_hashtags_are_complete_reviewed_tokens_before_final_calls(tmp_path,monkeypatch):
    def publisher(request,response):response['hashtags']=['two words'];return response
    _,_,_,payload,calls=prepare(tmp_path,monkeypatch,publisher_transform=publisher)
    monkeypatch.setattr('autotube.story._voice',lambda *a,**k:pytest.fail('Invalid hashtag reached TTS'))
    with pytest.raises(ValueError,match='complete tokens'):
        run_story(StoryConfig.model_validate(payload['config']),tmp_path/'bad',context(tmp_path,payload))
    assert len(calls)==3


def test_actual_factual_video_and_entire_snippet_reach_localhost_and_tamper_sends_nothing(tmp_path,monkeypatch):
    resolver=socket.getaddrinfo
    service,config,episode,payload,calls=prepare(tmp_path,monkeypatch)
    out=tmp_path/'jobs/spoken-render';settings=StoryConfig.model_validate(payload['config'])
    result=run_story(settings,out,context(tmp_path,payload))
    assert len(calls)==5
    workflow=Workflow(service,episode,config,config.production)
    metadata=workflow.metadata([],json.loads((out/'metadata.json').read_text(encoding='utf-8')))
    accepted=metadata['final_spoken_review']['accepted']
    assert metadata['publication_metadata']['input_sha256']==accepted['input_sha256']
    assert '\n\n#Unterricht\n\n' in metadata['description']
    # Previously finalized v1/v2 metadata can receive only a checked, local
    # format upgrade. It must not rerun publisher, thumbnail or the final pair.
    legacy={key:value for key,value in metadata.items() if key!='publication_metadata'}
    legacy['description']=legacy['description'].replace('\n\n#Unterricht','')
    workflow._write('metadata-finalized.json',{'ready':True,'recommendations':['Keep this saved recommendation']})
    monkeypatch.setattr(service,'_ensure_thumbnail',lambda *a:pytest.fail('Export refresh must not generate a thumbnail'))
    service._update(episode['id'],state='ready',metadata=json.dumps(legacy,ensure_ascii=False))
    service._finish_metadata()
    assert json.loads(service.episode(episode['id'])['metadata'])==metadata and len(calls)==5
    assert json.loads((workflow.directory/'metadata-finalized.json').read_text(encoding='utf-8'))['recommendations']==['Keep this saved recommendation']
    workflow._write('upload_state.json',{'existing_session':'must stay frozen'})
    service._update(episode['id'],metadata=json.dumps(legacy,ensure_ascii=False));service._finish_metadata()
    assert json.loads(service.episode(episode['id'])['metadata'])==legacy
    (workflow.directory/'upload_state.json').unlink()
    service._update(episode['id'],metadata=json.dumps(legacy|{'language':'fr'},ensure_ascii=False));service._finish_metadata()
    assert service.episode(episode['id'])['state']=='blocked' and len(calls)==5
    observed={'requests':[],'video':b''}
    channel='UC'+'x'*22
    # The editorial contract fixture replaces DNS for its inert provider. The
    # real transport below must resolve only loopback, with the real resolver.
    def loopback_only(host,port,*args,**kwargs):
        assert host in {'127.0.0.1',b'127.0.0.1'}
        return resolver(host,port,*args,**kwargs)
    monkeypatch.setattr(socket,'getaddrinfo',loopback_only)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self,*args):pass
        def respond(self,status,payload=None,headers=None):
            body=json.dumps(payload).encode('utf-8') if payload is not None else b''
            self.send_response(status)
            for key,value in (headers or {}).items():self.send_header(key,value)
            self.send_header('Content-Length',str(len(body)));self.end_headers();self.wfile.write(body)
        def do_POST(self):
            body=self.rfile.read(int(self.headers.get('Content-Length',0)))
            observed['requests'].append(['POST',self.path]);observed['payload']=json.loads(body)
            self.respond(200,headers={'Location':'https://www.googleapis.com/upload/session/local-contract'})
        def do_PUT(self):
            body=self.rfile.read(int(self.headers.get('Content-Length',0)))
            observed['requests'].append(['PUT',self.path])
            if self.headers['Content-Range'].startswith('bytes */'):self.respond(308);return
            observed['video']+=body;self.respond(200,{'id':'localhost-contract'})
        def do_GET(self):
            observed['requests'].append(['GET',self.path])
            self.respond(200,{'items':[{'id':'localhost-contract','snippet':observed['payload']['snippet']|{'channelId':channel},'status':{'privacyStatus':'private'}}]})

    server=ThreadingHTTPServer(('127.0.0.1',0),Handler);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    class LocalhostTransport(httpx.BaseTransport):
        """Use a real socket; only this local server can receive adapter traffic."""
        def __init__(self):self.transport=httpx.HTTPTransport(trust_env=False)
        def handle_request(self,request):
            assert request.url.host=='www.googleapis.com'
            local=request.url.copy_with(scheme='http',host='127.0.0.1',port=server.server_port)
            try:return self.transport.handle_request(httpx.Request(request.method,local,headers=request.headers,content=request.read()))
            except httpx.HTTPError as exc:raise AssertionError('Localhost transport failed: '+repr(exc)) from exc
        def close(self):self.transport.close()
    secrets=MemorySecrets();secrets.set('token:main',{'access_token':'synthetic-local-token','expires_at':9999999999,'youtube_channel_id':channel})
    publisher=YouTubePublisher(secrets_store=secrets,transport=LocalhostTransport())
    args={'channel':'main','youtube_channel_id':channel,'video':out/'output.mp4','metadata':metadata,
          'journal':tmp_path/'local-upload.json','publishing_enabled':True}
    try:
        receipt=publisher.upload(**args)
        expected=metadata['publication_metadata']['fields']|{'categoryId':'22'}
        assert observed['payload']['snippet']==expected
        assert observed['video']==(out/'output.mp4').read_bytes()
        assert receipt['metadata_readback']['verified'] and receipt['snippet']==expected
        assert digest({key:value for key,value in expected.items() if key!='categoryId'})==metadata['publication_metadata']['fields_sha256']
        for field,value in [('description',metadata['description'].replace('#Unterricht','#Invented')),('language','fr'),('tags',['invented'])]:
            changed=copy.deepcopy(metadata);changed[field]=value;before=len(observed['requests'])
            with pytest.raises(PublicationBlocked,match='exact export validation'):
                publisher.upload(**(args|{'metadata':changed,'journal':tmp_path/(field+'.json')}))
            assert len(observed['requests'])==before
        for change in ({'description':'я'*2501},{'tags':['x'*501]}):
            before=len(observed['requests'])
            with pytest.raises(PublicationBlocked,match='exact export validation'):
                publisher.upload(**(args|{'metadata':metadata|change}))
            assert len(observed['requests'])==before
        stripped={key:value for key,value in metadata.items() if key!='final_spoken_review'}
        before=len(observed['requests'])
        with pytest.raises(PublicationBlocked,match='final-review ownership'):
            publisher.upload(**(args|{'metadata':stripped,'journal':tmp_path/'stripped.json'}))
        assert len(observed['requests'])==before
        before=len(observed['requests']);publisher.upload(**args)
        assert len(observed['requests'])==before+1 # Read-back only; no duplicate video/session.
        assert len([r for r in observed['requests'] if r[0]=='POST'])==1
        destination=os.environ.get('FELINEMA_PUBLICATION_EVIDENCE')
        if destination:
            folder=Path(destination);folder.mkdir(parents=True,exist_ok=True)
            shutil.copy2(out/'output.mp4',folder/'final.mp4')
            for name,value in [('metadata.json',metadata),('actual-localhost-payload.json',observed['payload']),
                ('verification.json',{'transport':'actual loopback HTTP socket','external_publication':False,'external_api_calls':0,
                 'editorial_contract_calls':len(calls),'actual_video_bytes_equal':True,'video_sha256':hashlib.sha256(observed['video']).hexdigest(),
                 'full_snippet_equal':True,'late_tamper_new_requests':0,'retry_session_posts':1,'requests':observed['requests']})]:
                (folder/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
    finally:
        publisher.client.close();server.shutdown();server.server_close();thread.join(timeout=5)
