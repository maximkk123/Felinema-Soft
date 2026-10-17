"""Quota contracts on real SQLite, with in-memory credentials (no live OAuth)."""
import json
import sqlite3
from concurrent.futures import ThreadPoolExecutor
import threading
import pytest
from studio.channel_quota import accept_connection,quota_status,connection_lock
from studio.store import Store
from studio.publishing_api import PublishingService
from autotube.publisher import YouTubePublisher
from test_publishing import MemorySecrets
import httpx


def uc(index):return 'UC'+str(index).zfill(22)


def seed(path,count=100):
    (path/'autotube').mkdir(exist_ok=True)
    with sqlite3.connect(path/'autotube/state.sqlite3') as db:
        db.execute('CREATE TABLE settings(key TEXT PRIMARY KEY,value TEXT)')
        db.execute('INSERT INTO settings VALUES(?,?)',('config',json.dumps({'channels':[{'id':f'local-{i}','youtube_channel_id':uc(i)} for i in range(count)]})))
    stores={'autotube':MemorySecrets(),'manual':MemorySecrets()}
    return stores


def test_only_verified_distinct_connections_use_capacity_across_namespaces(tmp_path):
    stores=seed(tmp_path)
    assert quota_status(tmp_path,stores=stores)['verified_distinct_connected']==0
    for i in range(100):stores['autotube'].set(f'token:local-{i}',{'youtube_channel_id':uc(i)})
    assert quota_status(tmp_path,stores=stores)['remaining']==0
    with pytest.raises(ValueError,match='100 разных'):
        with accept_connection(tmp_path,'manual','new',uc(100),stores=stores):pytest.fail('101st accepted')
    with accept_connection(tmp_path,'manual','same',uc(1),stores=stores):pass
    # Replacing a binding frees only that binding, never others' references.
    with accept_connection(tmp_path,'autotube','local-99',uc(101),stores=stores):pass
    stores['autotube'].set('token:local-99',{'youtube_channel_id':uc(777)})
    assert quota_status(tmp_path,stores=stores)['verified_distinct_connected']==99
    with accept_connection(tmp_path,'manual','hundredth',uc(100),stores=stores):pass


def test_unavailable_secure_store_does_not_claim_free_quota(tmp_path):
    stores=seed(tmp_path,1)
    def unavailable(_):raise RuntimeError('secure storage locked')
    stores['autotube'].get=unavailable
    with pytest.raises(RuntimeError,match='locked'):quota_status(tmp_path,stores=stores)


def test_competing_connections_cannot_both_take_last_slot(tmp_path):
    stores=seed(tmp_path,99)
    for i in range(99):stores['autotube'].set(f'token:local-{i}',{'youtube_channel_id':uc(i)})
    folder=tmp_path/'youtube';folder.mkdir()
    with sqlite3.connect(folder/'accounts.sqlite3') as db:db.execute('CREATE TABLE accounts(id TEXT PRIMARY KEY,youtube_channel_id TEXT)')
    barrier=threading.Barrier(2)
    def add(index):
        barrier.wait()
        try:
            with accept_connection(tmp_path,'manual',str(index),uc(index),stores=stores):
                stores['manual'].set('token:'+str(index),{'youtube_channel_id':uc(index)})
                with sqlite3.connect(folder/'accounts.sqlite3') as db:db.execute('INSERT INTO accounts VALUES(?,?)',(str(index),uc(index)))
            return True
        except ValueError:return False
    with ThreadPoolExecutor(2) as pool:assert sum(pool.map(add,[100,101]))==1
    assert quota_status(tmp_path,stores=stores)['verified_distinct_connected']==100


def test_manual_oauth_rejection_restores_previous_token_and_holds_lock_before_exchange(tmp_path,monkeypatch):
    stores=seed(tmp_path)
    for i in range(100):stores['autotube'].set(f'token:local-{i}',{'youtube_channel_id':uc(i)})
    monkeypatch.setattr('autotube.publisher.SecureStore',lambda namespace='felinema/autotube_youtube':stores['autotube' if namespace=='felinema/autotube_youtube' else 'manual'])
    pub=YouTubePublisher(secrets_store=stores['manual'],transport=httpx.MockTransport(lambda _:pytest.fail('No network')))
    service=PublishingService(tmp_path,Store(tmp_path),publisher=pub)
    with service.db() as db:db.execute("INSERT INTO accounts(id,name,youtube_channel_id,status,created) VALUES('new','New','','connecting','now')")
    previous={'youtube_channel_id':uc(909),'access_token':'old'}
    stores['manual'].set('token:new',previous)
    pub.pending['state']={'channel':'new','previous_token':previous}
    def finish(*_):
        assert connection_lock(tmp_path).is_locked
        stores['manual'].set('token:new',{'youtube_channel_id':uc(100),'access_token':'new'})
        return {'channel_id':'new','youtube_channel_id':uc(100)}
    monkeypatch.setattr(pub,'finish_connect',finish)
    with pytest.raises(ValueError,match='100 разных'):service.callback('state','code')
    assert stores['manual'].get('token:new')==previous
    assert service.account('new')['youtube_channel_id']==''


def test_autotube_oauth_quota_refusal_restores_token_without_enabling_work(tmp_path,monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from autotube.router import create_router
    stores={'autotube':MemorySecrets(),'manual':MemorySecrets()}
    monkeypatch.setattr('autotube.publisher.SecureStore',lambda namespace='felinema/autotube_youtube':stores['autotube' if namespace=='felinema/autotube_youtube' else 'manual'])
    router=create_router(tmp_path,lambda _:pytest.fail('No enqueue'),lambda:[],lambda _:None)
    service=router.service;cfg=service.config().model_dump()
    cfg['channels']=[{**cfg['channels'][0],'id':f'local-{i}','youtube_channel_id':uc(i)} for i in range(100)]+[{**cfg['channels'][0],'id':'new'}]
    service.save_config(cfg)
    for i in range(100):stores['autotube'].set(f'token:local-{i}',{'youtube_channel_id':uc(i)})
    app=FastAPI();app.include_router(router);client=TestClient(app)
    service.publisher.pending['state']={'previous_token':None}
    def finish(*_):
        assert connection_lock(tmp_path).is_locked
        stores['autotube'].set('token:new',{'youtube_channel_id':uc(100)})
        return {'channel_id':'new','youtube_channel_id':uc(100)}
    monkeypatch.setattr(service.publisher,'finish_connect',finish)
    before=service.config().model_dump()
    result=client.get('/api/autotube/oauth/callback?state=state&code=synthetic')
    assert result.status_code==422 and '100 разных' in result.text
    assert service.config().model_dump()==before and stores['autotube'].get('token:new') is None


def test_bind_verified_manual_account_preserves_upload_state_and_publishing(tmp_path,monkeypatch):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from autotube.router import create_router
    stores={'autotube':MemorySecrets(),'manual':MemorySecrets()}
    monkeypatch.setattr('autotube.publisher.SecureStore',lambda namespace='felinema/autotube_youtube':stores['autotube' if namespace=='felinema/autotube_youtube' else 'manual'])
    router=create_router(tmp_path,lambda _:pytest.fail('No enqueue'),lambda:[],lambda _:None)
    app=FastAPI();app.include_router(router);client=TestClient(app)
    manual=PublishingService(tmp_path,Store(tmp_path),publisher=YouTubePublisher(secrets_store=stores['manual'],transport=httpx.MockTransport(lambda _:pytest.fail('No HTTP'))))
    with manual.db() as db:
        db.execute("INSERT INTO accounts(id,name,youtube_channel_id,status,created) VALUES('account','Existing',?,'connected','now')",(uc(1),))
        db.execute("INSERT INTO uploads(id,account_id,job_id,output_index,status,request,created,updated) VALUES('upload','account','job',0,'running','{}','now','now')")
    stores['manual'].set('token:account',{'youtube_channel_id':uc(1),'access_token':'fixture'})
    stores['manual'].set('client:account',{'client_id':'fixture'})
    before=router.service.channel_config('main')[1].model_dump()
    assert client.post('/api/autotube/channels/main/bind-account',json={'account_id':'account','expected_youtube_channel_id':uc(2)}).status_code==422
    result=client.post('/api/autotube/channels/main/bind-account',json={'account_id':'account','expected_youtube_channel_id':uc(1)})
    assert result.status_code==200,result.text
    assert result.json()['connected'] and not result.json()['external_changes_applied']
    after=router.service.channel_config('main')[1].model_dump()
    assert after['publishing']==before['publishing'] and after['scheduler_enabled']==before['scheduler_enabled']
    with manual.db() as db:assert db.execute("SELECT status FROM uploads WHERE id='upload'").fetchone()[0]=='running'
    assert quota_status(tmp_path,stores=stores)['verified_distinct_connected']==1
