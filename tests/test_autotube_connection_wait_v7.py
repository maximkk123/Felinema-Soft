"""Durable connection waits: actual scheduler/DB and isolated HTTP contracts."""
from datetime import datetime, timedelta, timezone
import json
from types import SimpleNamespace

import httpx
import pytest

from autotube.publisher import PublicationConnectionDeferred, UploadUncertain
from autotube.service import AutoTubeService
from studio.network_profiles import NetworkProfileError
from test_publishing import completed_job
from test_publisher_readback_v7 import upload_fixture


@pytest.fixture
def setup(completed_job, monkeypatch):
    store,job=completed_job
    service=AutoTubeService(store.directory,lambda _:pytest.fail('No new render'),lambda:[],store.job)
    config=service.config();config.mode='live';config.publishing.enabled=True
    config.channels[0].youtube_channel_id='UC'+'x'*22
    config.channels[0].publishing=config.publishing.model_copy(deep=True)
    config.channels.append(config.channels[0].model_copy(update={'id':'second','youtube_channel_id':'UC'+'y'*22}))
    config.scheduler.max_uploads=2;config.scheduler.retry_backoff_seconds=60
    service.save_config(config.model_dump());service.set_setting('running',True)
    now=datetime.now(timezone.utc)
    episodes=[]
    for channel in config.channels:
        episode=service._insert_episode(channel.id,(now+timedelta(hours=2)).isoformat(),'long',config,config.production)
        snapshot=json.loads(episode['config'])
        snapshot['network_profile']={'id':'frozen-'+channel.id,'version':3,'mode':'proxy','scope':'publishing'}
        with service.db() as db:db.execute('UPDATE episodes SET config=? WHERE id=?',(json.dumps(snapshot),episode['id']))
        service._update(episode['id'],state='ready',job_id=job['id'],metadata=json.dumps({'title':'Ready video'}))
        episodes.append(service.episode(episode['id']))
    def isolate(instance):
        monkeypatch.setattr(instance,'reconcile',lambda:None)
        monkeypatch.setattr(instance,'_finish_metadata',lambda:None)
        monkeypatch.setattr(instance,'_prepare_automatic_courses',lambda value:value)
        monkeypatch.setattr(instance,'channel_eligible',lambda *args:{'eligible':True,'reasons':[]})
        monkeypatch.setattr(instance,'thumbnail_file',lambda _:(_ for _ in ()).throw(FileNotFoundError('No thumbnail')))
    isolate(service)
    monkeypatch.setattr('autotube.service.future_slots',lambda *args:[])
    yield service,episodes,now,isolate,store
    service.close()


@pytest.mark.parametrize('failure', ['profile', 'timeout'])
def test_connection_wait_survives_restart_keeps_route_and_does_not_stall_other_channel(setup,monkeypatch,failure):
    service,episodes,now,isolate,store=setup
    routes=[];uploads=[];unavailable=True
    def route(channel,snapshot):
        routes.append((channel.id,snapshot))
        if channel.id=='main' and unavailable:
            if failure=='profile':raise NetworkProfileError('profile_expired','expired')
            raise httpx.ConnectTimeout('https://private:secret@proxy.invalid')
        def upload(**args):
            assert args['video'].is_file()
            uploads.append(args)
            return {'state':'scheduled','video_id':'video-'+channel.id}
        return SimpleNamespace(upload=upload)
    monkeypatch.setattr(service,'publisher_for',route)
    service.tick(now)
    first=service.episode(episodes[0]['id']);second=service.episode(episodes[1]['id'])
    assert first['state']=='waiting_connection' and first['next_attempt_at']==now.timestamp()+60
    assert 'secret' not in first['error'] and first['attempts']==0
    assert second['state']=='scheduled' and len(uploads)==1
    service.tick(now+timedelta(seconds=1));assert len(routes)==2
    service.close()
    restarted=AutoTubeService(store.directory,lambda _:pytest.fail('No new render'),lambda:[],store.job)
    try:
        isolate(restarted);monkeypatch.setattr(restarted,'publisher_for',route)
        restarted.tick(now+timedelta(seconds=59));assert len(routes)==2
        unavailable=False
        restarted.tick(now+timedelta(seconds=61))
        recovered=restarted.episode(first['id'])
        assert recovered['state']=='scheduled' and recovered['next_attempt_at']==0 and recovered['error'] is None
        assert recovered['job_id']==first['job_id'] and recovered['config']==first['config']
        assert [item[1] for item in routes if item[0]=='main']==[json.loads(first['config'])['network_profile']]*2
        assert [item['channel'] for item in uploads]==['second','main']
    finally:restarted.close()


def test_unknown_upload_outcome_never_becomes_an_automatic_connection_retry(setup,monkeypatch):
    service,episodes,now,_,_=setup
    calls=[]
    def route(channel,snapshot):
        def upload(**args):
            calls.append(channel.id)
            if channel.id=='main':raise UploadUncertain('Final upload response was lost')
            return {'state':'scheduled','video_id':'second'}
        return SimpleNamespace(upload=upload)
    monkeypatch.setattr(service,'publisher_for',route)
    service.tick(now);service.tick(now+timedelta(days=1))
    first=service.episode(episodes[0]['id'])
    assert first['state']=='upload_uncertain' and first['next_attempt_at']==0
    assert calls==['main','second']


def test_existing_resumable_session_survives_connection_failure_without_second_upload(tmp_path):
    publisher,server,_,args=upload_fixture(tmp_path)
    failed=False
    def interrupt(request):
        nonlocal failed
        if '/session/' in request.url.path and not failed:
            failed=True
            raise httpx.ReadTimeout('Disconnected while querying the saved session')
        return server(request)
    publisher.client.close();publisher.client=httpx.Client(transport=httpx.MockTransport(interrupt))
    try:
        with pytest.raises(PublicationConnectionDeferred):publisher.upload(**args)
        before=json.loads(args['journal'].read_text())
        assert before['state']=='upload_paused' and before['session_ref']
        result=publisher.upload(**args)
        assert result['state']=='uploaded_private'
        assert server.count('POST','/videos')==1
        after=json.loads(args['journal'].read_text())
        assert after['session_ref']==before['session_ref'] and after['sha256']==before['sha256']
    finally:publisher.client.close()


def test_thumbnail_connection_wait_preserves_published_state_and_other_work(setup,monkeypatch):
    service,episodes,now,_,_=setup
    first=episodes[0]
    service._update(first['id'],state='published',video_id='already-public')
    journal=service.directory/'episodes'/first['id']/'upload_state.json'
    journal.parent.mkdir(parents=True,exist_ok=True)
    journal.write_text(json.dumps({'thumbnail_status':'failed','thumbnail_attempts':0}))
    routes=[]
    def route(channel,snapshot):
        routes.append(channel.id)
        if channel.id=='main':raise NetworkProfileError('credentials_missing','missing')
        return SimpleNamespace(upload=lambda **args:{'state':'scheduled','video_id':'second'})
    monkeypatch.setattr(service,'publisher_for',route)
    service.tick(now);service.tick(now+timedelta(seconds=1))
    saved=service.episode(first['id'])
    assert saved['state']=='published' and saved['video_id']=='already-public'
    assert saved['next_attempt_at']==now.timestamp()+60
    assert service.episode(episodes[1]['id'])['state']=='scheduled'
    assert routes==['main','second']


def test_stopped_scheduler_does_not_resume_due_network_wait(setup,monkeypatch):
    service,episodes,now,_,_=setup
    service._update(episodes[0]['id'],state='waiting_connection',next_attempt_at=now.timestamp())
    service.stop()
    monkeypatch.setattr(service,'publisher_for',lambda *args:pytest.fail('Stopped scheduler cannot publish'))
    service.tick(now+timedelta(hours=1))
    assert service.episode(episodes[0]['id'])['state']=='waiting_connection'


def test_cached_publisher_client_does_not_bypass_expired_network_profile(setup):
    from studio.network_profiles import NetworkProfileService
    service,_,_,_,_=setup
    network=NetworkProfileService(service.data_dir)
    saved=network.save({'label':'Expired frozen route','mode':'proxy','host':'127.0.0.1','port':1,'expires_at':'2000-01-01'})
    snapshot=network.snapshot(saved['id'])
    channel=service.config().channels[0]
    key=(channel.id,snapshot['id'],snapshot['version'])
    service._publishers[key]=SimpleNamespace(client=SimpleNamespace(close=lambda:None))
    with pytest.raises(NetworkProfileError,match='истёк'):service.publisher_for(channel,snapshot)
