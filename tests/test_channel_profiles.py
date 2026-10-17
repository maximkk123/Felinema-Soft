"""100-profile automation invariants. All network traffic uses explicit mock transports."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json
from pathlib import Path

import httpx
import pytest
from pydantic import ValidationError

from autotube.config import AutoTubeConfig,Channel,Production
from autotube.publisher import YouTubePublisher,PublicationBlocked
from autotube.service import AutoTubeService
from autotube.story import demo_config


def service_at(path):
    jobs={}
    def enqueue(payload):
        existing=next((job for job in jobs.values() if job.get('external_id')==payload.get('external_id')),None)
        if existing:return existing
        job=dict(payload,id=str(len(jobs)+1),status='queued',result=None);jobs[job['id']]=job;return job
    return AutoTubeService(path,enqueue,lambda:list(jobs.values()),jobs.get),jobs


def approve(service,channel='main'):
    value=service.courses.propose(channel)['candidate']
    return service.courses.approve(channel,value['id'],value['version'])['active']


def active_config(service,count=2):
    config=service.config();config.channels=[Channel(id='c'+str(n),operating_mode='autotube',scheduler_enabled=True) for n in range(count)]
    config.scheduler.active_channel_ids=[c.id for c in config.channels];config.scheduler.max_concurrent_renders=2;config.scheduler.max_jobs_per_tick=2
    service.save_config(config.model_dump())
    for channel in config.channels:approve(service,channel.id)
    return service.config()


def test_one_hundred_profiles_and_isolated_edits(tmp_path):
    service,_=service_at(tmp_path);config=service.config();config.channels=[Channel(id='c'+str(n),name='Канал '+str(n)) for n in range(100)]
    service.save_config(config.model_dump());assert len(service.config().channels)==100
    service.save_channel({'production':Production(master_prompt='Changed only 73',resolution='2160p').model_dump()},'c73')
    loaded=service.config();assert loaded.channels[73].production.master_prompt=='Changed only 73'
    assert all(not channel.production.master_prompt for channel in loaded.channels if channel.id!='c73')
    restarted,_=service_at(tmp_path);assert restarted.config().channels[73].production.resolution=='2160p'
    # Local drafts do not consume the distinct verified OAuth quota. That
    # 100th/101st boundary, including cross-flow races, is tested separately in
    # test_branding_quota_v7.py against credential-bound YouTube IDs.
    service.save_channel({'id':'local-draft-101'})
    assert len(service.config().channels)==101
    config=service.config();config.channels.extend(Channel(id='draft-'+str(n)) for n in range(899))
    service.save_config(config.model_dump())
    with pytest.raises(ValueError,match='1000'):service.save_channel({'id':'overflow'})


def test_new_manual_legacy_no_invented_approval(tmp_path):
    service,_=service_at(tmp_path);new=service.config().channels[0]
    assert new.operating_mode=='manual' and not new.scheduler_enabled
    legacy=AutoTubeConfig.model_validate({'version':1,'channels':[{'id':'old','enabled':True}],'production':{'master_prompt':'preserved'}})
    service.save_config(legacy.model_dump());old=service.config().channels[0]
    assert old.production.master_prompt=='preserved' and old.operating_mode=='autotube'
    assert service.channel_eligible(old)['reasons']==['course_approval_required']
    assert service.courses.state('old')['active'] is None


def test_active_group_limit_never_drops_random_channels(tmp_path):
    service,_=service_at(tmp_path);config=active_config(service,3)
    with pytest.raises(ValidationError):AutoTubeConfig.model_validate(config.model_dump()|{'scheduler':config.scheduler.model_dump()|{'active_group_limit':2}})
    assert service.config().scheduler.active_channel_ids==['c0','c1','c2']
    service.save_channel({'operating_mode':'manual'},'c1')
    assert not service.channel_eligible(service.config().channels[1])['eligible']


def test_real_youtube_bindings_unique():
    with pytest.raises(ValidationError):AutoTubeConfig(channels=[Channel(id='one',youtube_channel_id='UC'+'x'*22),Channel(id='two',youtube_channel_id='UC'+'x'*22)])


def test_course_candidate_cas_rejection_and_immutable_snapshot(tmp_path):
    service,_=service_at(tmp_path);first=approve(service)
    config,channel=service.channel_config('main');episode=service._insert_episode('main','slot','long',config,config.production)
    second=service.courses.propose('main',text='Новая ниша с другим визуальным направлением')['candidate']
    edited=service.courses.edit('main',second['id'],second['version'],second['profile']|{'niche':'Исправленная ниша'})['candidate']
    with pytest.raises(ValueError,match='current candidate'):service.courses.approve('main',second['id'],second['version'])
    assert service.courses.state('main')['active']['id']==first['id']
    service.courses.reject('main',edited['id'],edited['version']);assert service.courses.state('main')['active']['id']==first['id']
    third=service.courses.propose('main')['candidate'];service.courses.approve('main',third['id'],third['version'])
    assert json.loads(service.episode(episode['id'])['config'])['course']['id']==first['id']
    assert service.config().channels[0].active_course_id==third['id']


def test_candidate_approval_race_only_one_wins(tmp_path):
    service,_=service_at(tmp_path);candidate=service.courses.propose('main')['candidate']
    def run(_):
        try:service.courses.approve('main',candidate['id'],candidate['version']);return True
        except ValueError:return False
    with ThreadPoolExecutor(max_workers=6) as pool:results=list(pool.map(run,range(6)))
    assert sum(results)==1


def test_empty_auto_niche_is_valid_and_later_is_not_approval(tmp_path):
    service,_=service_at(tmp_path);candidate=service.courses.propose('main',mode='auto',text='')['candidate']
    assert candidate['profile']['niche'] and candidate['profile']['character_policy']=='auto'
    assert candidate['evidence']['limitations'] and service.courses.state('main')['active'] is None
    service.save_channel({'name':'Decided later'},'main');assert service.courses.state('main')['active'] is None
    with pytest.raises(ValueError,match='References mode'):service.courses.propose('main',mode='references',text='',reference_asset_ids=[])


def test_scheduler_round_robin_bound_and_restart_dedup(tmp_path,monkeypatch):
    service,jobs=service_at(tmp_path);active_config(service,4)
    monkeypatch.setattr(service,'_payload',lambda episode:{'mode':'story','kind':'automatic','config':{}})
    service.set_setting('running',True);when=datetime(2026,10,12,7,tzinfo=timezone.utc)
    service.tick(when);service.tick(when)
    assert len(jobs)==2 and {job['execution_context']['channel_id'] for job in jobs.values()}=={'c0','c1'}
    with service.db() as db:
        snapshots=[json.loads(row[0]) for row in db.execute('SELECT config FROM episodes')]
        assert len(snapshots)==4
        db.execute("UPDATE episodes SET state='blocked' WHERE job_id IS NOT NULL")
    service.tick(when);assert len(jobs)==4
    assert {jobs[str(n)]['execution_context']['channel_id'] for n in (3,4)}=={'c2','c3'}
    service.tick(when);assert len(jobs)==4
    assert all(snapshot['course'] and snapshot['publish_policy']=='scheduled' for snapshot in snapshots)


def test_one_channel_failure_does_not_stop_other(tmp_path,monkeypatch):
    service,jobs=service_at(tmp_path);active_config(service,2)
    def payload(episode):
        if episode['channel']=='c0':raise ValueError('No API key for this channel')
        return {'mode':'story','kind':'automatic','config':{}}
    monkeypatch.setattr(service,'_payload',payload);service.set_setting('running',True)
    service.tick(datetime(2026,10,12,7,tzinfo=timezone.utc))
    assert len(jobs)==1 and jobs['1']['execution_context']['channel_id']=='c1'
    assert service.setting('channel_cooldown')['c0']>0


def test_real_profile_test_no_publication_survives_restart(tmp_path,monkeypatch):
    service,jobs=service_at(tmp_path);story=demo_config()
    service.save_channel({'production':Production(story=story.model_dump()).model_dump()},'main')
    monkeypatch.setattr(service,'_payload',lambda e:{'mode':'story','kind':'automatic','config':story.model_dump()})
    result=service.test_episode('main')
    assert not service.setting('running') and result['publishing']=='never'
    snapshot=json.loads(service.episode(result['episode_id'])['config']);assert snapshot['publish_policy']=='never'
    resumed,_=service_at(tmp_path);config=resumed.config();config.mode='live';config.channels[0].publishing.enabled=True;resumed.save_config(config.model_dump())
    with pytest.raises(PublicationBlocked,match='permanent'):resumed._publish(resumed.episode(result['episode_id']),resumed.config(),datetime.now(timezone.utc))
    assert snapshot['channel_profile']['production']['story']['output_resolution']==story.output_resolution


def test_per_channel_daily_reservations_atomic_and_not_reset(tmp_path):
    service,_=service_at(tmp_path);channel=service.config().channels[0]
    service.save_channel({'budget':channel.budget.model_dump()|{'daily_limit_usd':.6}},'main')
    def reserve(index):
        try:service.reserve(.2,'r'+str(index),'main');return True
        except ValueError:return False
    with ThreadPoolExecutor(max_workers=10) as pool:results=list(pool.map(reserve,range(10)))
    assert sum(results)==3
    service.save_channel({'name':'New name does not reset costs','niche':{'text':'Another topic'}},'main')
    with pytest.raises(ValueError,match='Daily'):service.reserve(.01,'extra','main')
    assert service.budget_summary('main')['reserved_usd']==.6


def test_copy_strips_account_activation_and_course(tmp_path):
    service,_=service_at(tmp_path);approve(service)
    service.save_channel({'youtube_channel_id':'UC'+'x'*22},'main')
    copy=service.copy_channel('main','clone')
    assert copy['youtube_channel_id']=='' and not copy['scheduler_enabled'] and not copy['publishing']['enabled']
    assert copy['active_course_id'] is None and service.courses.state('clone')['active'] is None


def test_global_plot_reservation_detects_small_rewrites_and_concurrency(tmp_path):
    service,_=service_at(tmp_path)
    script='The courier finds a lost red envelope behind the old station clock. Its letter leads him to a forgotten garden where a violin maker repairs the clock and reunites two neighbors.'
    first=service.courses.reserve_plot({'id':'e1','channel':'main'},{'topic_key':'lost letter','angle':'courier repair'},script)
    assert first['method']=='local_text_shingle_overlap'
    assert service.courses.reserve_plot({'id':'e1','channel':'main'},{'topic_key':'lost letter','angle':'courier repair'},script)['cached']
    with pytest.raises(ValueError,match='similar'):service.courses.reserve_plot({'id':'e2','channel':'other'},{'topic_key':'a brand new title','angle':'different title'},script.replace('courier','postman'))
    with pytest.raises(ValueError,match='Retry changed'):service.courses.reserve_plot({'id':'e1','channel':'main'},{'topic_key':'different'},'Completely new script.')


def test_approved_style_applies_to_source_free_faceless(tmp_path):
    service,_=service_at(tmp_path);approved=approve(service)
    story=demo_config();production=Production(format='faceless',story=story.model_dump())
    service.save_channel({'production':production.model_dump()},'main')
    config,channel=service.channel_config('main');episode=service._insert_episode('main','test:style','custom',config,config.production)
    payload=service._payload(episode)
    assert payload['mode']=='story' and payload['config']['mode']=='faceless'
    assert payload['config']['visual_style']==approved['profile']['visual_style']['description']
    assert payload['config']['character_mode']=='auto' and payload['config']['channel_id']=='main'


class Secrets:
    def __init__(self):self.items={}
    def get(self,key):return self.items.get(key)
    def set(self,key,value):self.items[key]=value
    def delete(self,key):self.items.pop(key,None)


def test_official_branding_banner_transport_and_readback(tmp_path):
    from PIL import Image
    banner=tmp_path/'banner.png';Image.new('RGB',(2560,1440),'#345678').save(banner)
    requests=[];saved={}
    def transport(request):
        requests.append(request)
        if request.method=='POST':
            assert request.url.path=='/upload/youtube/v3/channelBanners/insert' and request.headers['content-type']=='image/png'
            assert request.content.startswith(b'\x89PNG')
            return httpx.Response(200,json={'url':'https://yt3.ggpht.com/example-banner'})
        if request.method=='PUT':
            saved.update(json.loads(request.content));assert saved['brandingSettings']['channel']['trackingAnalyticsAccountId']=='existing';return httpx.Response(200,json=saved)
        return httpx.Response(200,json={'items':[saved or {'id':'UC'+'x'*22,'brandingSettings':{'channel':{'description':'old','title':'Preserved name','trackingAnalyticsAccountId':'existing'}}}]})
    secrets=Secrets();secrets.set('token:main',{'access_token':'mock','expires_at':9999999999,'youtube_channel_id':'UC'+'x'*22})
    publisher=YouTubePublisher(secrets_store=secrets,client=httpx.Client(transport=httpx.MockTransport(transport)))
    with pytest.raises(PublicationBlocked,match='confirmation'):publisher.apply_channel_branding('main','UC'+'x'*22,description='Description',keywords=['test channel'],language='en',banner=banner)
    assert not requests
    result=publisher.apply_channel_branding('main','UC'+'x'*22,description='Description',keywords=['test channel'],language='en',banner=banner,confirmed=True)
    assert result['banner']=='verified_by_readback' and result['verified']
    assert 'title' not in saved['brandingSettings']['channel']
    assert [r.method for r in requests]==['GET','POST','PUT','GET']


def test_branding_unconfirmed_readback_never_claims_success():
    def transport(request):
        if request.method=='PUT':return httpx.Response(200,json={})
        return httpx.Response(200,json={'items':[{'id':'UC'+'x'*22,'brandingSettings':{'channel':{'description':'unchanged'}}}]})
    secrets=Secrets();secrets.set('token:main',{'access_token':'mock','expires_at':9999999999,'youtube_channel_id':'UC'+'x'*22})
    publisher=YouTubePublisher(secrets_store=secrets,transport=httpx.MockTransport(transport))
    with pytest.raises(PublicationBlocked,match='did not confirm'):publisher.apply_channel_branding('main','UC'+'x'*22,description='wanted',keywords=[],language='en',confirmed=True)


def test_channel_forecast_uses_real_calendar_and_approval_hash(tmp_path):
    service,_=service_at(tmp_path);story=demo_config()
    service.save_channel({'production':Production(story=story.model_dump()).model_dump()},'main')
    result=service.channel_forecast('main','2026-02');assert result['forecast']['total']['new_productions']==4
    with pytest.raises(ValueError,match='changed'):service.accept_forecast('main','fake','2026-02')
    accepted=service.accept_forecast('main',result['forecast_hash'],'2026-02');assert accepted['per_video_usd']==0
    assert service.config().channels[0].budget.baseline['forecast_hash']==result['forecast_hash']


def add_reference(path,name='blue-reference.png',color='#2244CC'):
    from PIL import Image
    from studio.store import Store
    from autotube.publisher import file_hash
    source=path/name;Image.new('RGB',(240,135),color).save(source)
    return Store(path).add_asset({'id':'reference','name':name,'path':str(source),'category':'image','hash':file_hash(source),'metadata':{'width':240,'height':135,'type':'image'}})


def test_measured_reference_palette_affects_approved_story(tmp_path):
    service,_=service_at(tmp_path);asset=add_reference(tmp_path)
    candidate=service.courses.propose('main',mode='references',reference_asset_ids=[asset['id']])['candidate']
    assert candidate['profile']['visual_style']['palette']==['#2244CC']
    assert '#2244CC' in candidate['profile']['visual_style']['description']
    assert candidate['evidence']['references'][0]['observed']['observations']['visual']['mean_rgb']==[34,68,204]
    assert 'локальный анализ' in candidate['profile']['brief']
    service.courses.approve('main',candidate['id'],candidate['version'])
    production=Production(story=demo_config().model_dump());service.save_channel({'production':production.model_dump()},'main')
    config,_=service.channel_config('main');episode=service._insert_episode('main','test:palette','custom',config,config.production)
    payload=service._payload(episode)
    assert '#2244CC' in payload['config']['visual_style']
    next_candidate=service.courses.propose('main',mode='references',reference_asset_ids=[asset['id']])['candidate']
    assert next_candidate['evidence']['references'][0]['observed']['cache_hit']


def test_actual_reference_frames_sent_to_vision_adapter_cached(tmp_path,monkeypatch):
    from autotube.workflows import Workflow
    from studio.cloud import ProviderClient
    service,_=service_at(tmp_path);asset=add_reference(tmp_path)
    config=service.config();config.budget.paid_operations_approved=True;config.llm.model='mock-vision';service.save_config(config.model_dump())
    calls=[]
    def vision(self,prompt,images,model,**kwargs):
        from PIL import Image
        calls.append((prompt,images,model))
        assert len(images)==1 and Image.open(images[0]).size==(240,135)
        return json.dumps({'observations':[{'asset_id':'reference','observed_visual_content':'blue image','style_features':['blue'],'uncertain_inferences':[]}],'suggested_shared_direction':'blue illustrations','limitations':[]})
    monkeypatch.setattr(ProviderClient,'generate_compatible_vision',vision)
    profile=service.courses.propose('main')['candidate']['profile']
    monkeypatch.setattr(Workflow,'call',lambda self,*args:profile)
    first=service.courses.propose('main',mode='references',method='api',reference_asset_ids=['reference'])
    second=service.courses.propose('main',mode='references',method='api',reference_asset_ids=['reference'])
    assert len(calls)==1
    assert first['candidate']['evidence']['references'][-1]['semantic_analysis']['method']=='configured_multimodal_api'
    assert second['candidate']['evidence']['references'][-1]['semantic_analysis']['cache_hit']
    assert service.budget_summary('main')['reserved_usd']==.05


def test_two_bound_publishing_clients_never_mix_tokens_or_routes(tmp_path,monkeypatch):
    from studio.network_profiles import NetworkProfileService
    service,_=service_at(tmp_path);network=NetworkProfileService(tmp_path)
    first=network.save({'label':'network A','mode':'direct'});second=network.save({'label':'network B','mode':'direct'})
    service.save_channel({'id':'second','network_profile_id':second['id'],'youtube_channel_id':'UC'+'b'*22})
    service.save_channel({'network_profile_id':first['id'],'youtube_channel_id':'UC'+'a'*22},'main')
    calls=[]
    def client_for(self,snapshot,channel_id='',oauth_binding='',**options):
        def route(request):
            calls.append((snapshot['id'],channel_id,request.headers['authorization']))
            return httpx.Response(200,json={'items':[]})
        return httpx.Client(transport=httpx.MockTransport(route),trust_env=False)
    monkeypatch.setattr(NetworkProfileService,'client_for',client_for)
    shared=Secrets()
    for channel in service.config().channels:
        publisher=service.publisher_for(channel);publisher.secrets=shared
        shared.set('token:'+channel.id,{'access_token':'token-'+channel.id,'expires_at':9999999999,'youtube_channel_id':channel.youtube_channel_id})
        publisher.client.get('https://www.googleapis.com/youtube/v3/channels',headers={'Authorization':'Bearer '+publisher._token(channel.id,channel.youtube_channel_id)})
    assert calls==[(first['id'],'main','Bearer token-main'),(second['id'],'second','Bearer token-second')]
    channel=service.config().channels[0];frozen=network.snapshot(first['id'])
    network.save({'label':'network A newer','mode':'direct'},first['id'])
    assert service.publisher_for(channel,frozen) is not service.publisher_for(channel)
    service.close();assert all(p.client.is_closed for p in service._publishers.values())


def test_engine_reservation_is_same_episode_but_blocks_canonical_translation(tmp_path):
    from autotube.courses import reserve_story_plot
    service,_=service_at(tmp_path)
    original='A clockmaker finds a letter in a stopped station clock and returns it to the gardener.'
    service.courses.reserve_plot({'id':'same','channel':'main'},{'topic_key':'clock letter','canonical_event_key':'clockmaker returns lost letter to gardener'},original)
    assert reserve_story_plot(tmp_path,'same','main','Different display title',original)['cached']
    with pytest.raises(ValueError,match='similar'):service.courses.reserve_plot({'id':'translation','channel':'other'},{'canonical_event_key':'clockmaker returns lost letter to gardener'},'Часовщик находит письмо в остановившихся часах и возвращает его садовнику.')


def test_fallback_cannot_reduce_duration_quality_or_scene_count(tmp_path,monkeypatch):
    service,_=service_at(tmp_path);_,channel=service.channel_config('main');production=Production(story=demo_config().model_dump())
    channel.budget.economy_policy='approved_fallbacks';channel.budget.approved_fallbacks=[{'id':'bad','changes':{'target_duration_seconds':1,'generation_count':1,'output_resolution':'480p'}}]
    monkeypatch.setattr(service,'test_estimate',lambda *a,**k:{'within_budget':False,'estimated_usd':3,'requires_paid_approval':True})
    with pytest.raises(ValueError,match='no quality'):service._economy_preflight(channel,production)
    assert production.story['target_duration_seconds']==demo_config().target_duration_seconds


def test_retired_profile_preserves_budget_history_and_cannot_reset_id(tmp_path):
    service,_=service_at(tmp_path);service.save_channel({'id':'other'});service.reserve(.5,'spent','main')
    service.delete_channel('main')
    assert service.budget_summary()['reserved_usd']==.5
    with pytest.raises(ValueError,match='retired'):service.save_channel({'id':'main'})


def saved_execution_scenario(path,*,ready_stock=0,test_videos=0):
    from studio.budget import BudgetScenario
    from studio.store import Store
    scenario=BudgetScenario.model_validate({'month':'2026-10','channels':[{'channel_id':'main','timezone':'Europe/Minsk','formats':[{'format':'story','config':demo_config().model_dump(),'schedule':{'videos_per_day':1,'weekdays':[0,1,2,3,4,5,6],'start_date':'2026-10-15','stop_date':'2026-10-16','ready_stock':ready_stock,'test_videos':test_videos}}]}]})
    Store(path).set_setting('budget_scenarios',[{'id':'bounded','name':'Two days','scenario':scenario.model_dump(mode='json')}])
    return 'bounded'


def test_applied_scenario_dates_and_tests_are_persistent_and_never_publish(tmp_path,monkeypatch):
    from autotube.scheduling import future_slots
    service,jobs=service_at(tmp_path);approve(service)
    ident=saved_execution_scenario(tmp_path,test_videos=2)
    service.apply_budget_scenario('main',ident)
    service.save_channel({'operating_mode':'autotube','scheduler_enabled':True},'main')
    config=service.config();config.scheduler.active_channel_ids=['main'];service.save_config(config.model_dump())
    channel=service.config().channels[0]
    slots=future_slots(channel,channel.timezone,datetime(2026,10,14,7,tzinfo=timezone.utc),7,0)
    assert len(slots)==2 and all(item['local'][:10] in ('2026-10-15','2026-10-16') for item in slots)
    assert service.channel_forecast('main','2026-10')['forecast']['total']['new_productions']==4
    monkeypatch.setattr(service,'_payload',lambda episode:{'mode':'story','kind':'automatic','config':{}})
    service.set_setting('running',True)
    when=datetime(2026,10,15,7,tzinfo=timezone.utc);service.tick(when)
    assert jobs['1']['execution_context']['publish_policy']=='never'
    with service.db() as db:db.execute("UPDATE episodes SET state='blocked' WHERE job_id IS NOT NULL")
    service.tick(when)
    assert jobs['2']['execution_context']['publish_policy']=='never'
    restarted,_=service_at(tmp_path)
    assert restarted.config().channels[0].schedule_execution.test_videos==2
    with restarted.db() as db:
        assert db.execute("SELECT COUNT(*) FROM episodes WHERE slot LIKE 'test:scenario:%'").fetchone()[0]==2
    service.tick(datetime(2026,10,17,7,tzinfo=timezone.utc))
    with service.db() as db:
        assert not db.execute("SELECT 1 FROM episodes WHERE state='queued' AND attempts=0").fetchone()
    assert len(jobs)==2


def test_scenario_ready_stock_requires_real_matching_unpublished_video(tmp_path):
    import subprocess
    from studio.runtime import ffmpeg
    service,jobs=service_at(tmp_path);ident=saved_execution_scenario(tmp_path,ready_stock=1)
    with pytest.raises(ValueError,match='Ready stock requires'):service.apply_budget_scenario('main',ident)
    config,_=service.channel_config('main')
    episode=service._insert_episode('main','2026-10-15T09:00:00+00:00','custom',config,config.production)
    folder=tmp_path/'jobs'/'stock';folder.mkdir(parents=True)
    subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-nostdin','-y','-f','lavfi','-i','color=c=blue:s=160x90:r=24:d=0.2','-f','lavfi','-i','sine=frequency=440:duration=0.2','-c:v','libx264','-preset','ultrafast','-c:a','aac','-shortest',str(folder/'output.mp4')],check=True,capture_output=True)
    jobs['stock']={'id':'stock','status':'completed','result':{'output':'output.mp4'}}
    service._update(episode['id'],state='ready',job_id='stock')
    applied=service.apply_budget_scenario('main',ident)
    assert applied['channel']['schedule_execution']['ready_episode_ids']==[episode['id']]
    assert service.channel_forecast('main','2026-10')['forecast']['total']['new_productions']==1
    assert service.episode(episode['id'])['state']=='ready'


def test_future_snapshot_refresh_does_not_change_started_episode(tmp_path):
    service,_=service_at(tmp_path);first=approve(service)
    config,_=service.channel_config('main')
    future=service._insert_episode('main','future','custom',config,config.production)
    started=service._insert_episode('main','started','custom',config,config.production)
    service._update(started['id'],state='running',attempts=1,job_id='running-job')
    second=approve(service);config,_=service.channel_config('main')
    service._insert_episode('main','future','custom',config,config.production)
    service._insert_episode('main','started','custom',config,config.production)
    assert json.loads(service.episode(future['id'])['config'])['course']['id']==second['id']
    assert json.loads(service.episode(started['id'])['config'])['course']['id']==first['id']


def test_monthly_tariff_overrun_can_use_explicitly_approved_fallback(tmp_path,monkeypatch):
    service,_=service_at(tmp_path);_,channel=service.channel_config('main')
    production=Production(story=demo_config().model_dump())
    channel.budget.baseline={'per_video_usd':1,'monthly_usd':4}
    channel.budget.allowed_variance_pct=0
    channel.budget.economy_policy='approved_fallbacks'
    channel.budget.approved_fallbacks=[{'id':'cheaper','changes':{'voice':'ru+f2'}}]
    def estimate(*args,production,**kwargs):
        cost=.5 if production.story.get('voice')=='ru+f2' else 1.5
        return {'within_budget':True,'estimated_usd':cost,'requires_paid_approval':True}
    monkeypatch.setattr(service,'test_estimate',estimate)
    chosen,price,ident=service._economy_preflight(channel,production,scheduled=True)
    assert ident=='cheaper' and price['estimated_usd']==.5
    assert chosen.story['generation_count']==production.story['generation_count']


def test_doctor_local_idea_uses_local_model_readiness_without_fal_or_paid(tmp_path,monkeypatch):
    service,_=service_at(tmp_path)
    story=demo_config().model_copy(update={'input_mode':'idea','idea':'Новая история о маяке','text_provider':'local_model','local_text_model':'configured-local','animation_provider':'camera'})
    service.save_channel({'production':Production(story=story.model_dump()).model_dump()},'main')
    monkeypatch.setattr('studio.cloud.local_llm_status',lambda *args:{'ready':True})
    def unexpected_key(*args,**kwargs):raise AssertionError('A local Story must not require API keys')
    monkeypatch.setattr('studio.providers.get_key',unexpected_key)
    report=service.doctor();checks={item['name']:item for item in report['checks']}
    assert checks['main:story']['ok'] and checks['main:story']['text_provider']=='local_model', report
    assert checks['main:story']['requires_keys']==[] and 'main:paid_approval' not in checks
    monkeypatch.setattr('studio.cloud.local_llm_status',lambda *args:{'ready':False,'errors':['model unavailable']})
    failed={item['name']:item for item in service.doctor()['checks']}['main:story']
    assert not failed['ok'] and 'model unavailable' in failed['detail'] and 'fal' not in failed['detail']


def test_doctor_faceless_channel_publishing_override_and_selected_paid_stages(tmp_path,monkeypatch):
    service,_=service_at(tmp_path)
    service.save_channel({'production':Production(format='faceless',story=demo_config().model_dump()).model_dump(),'publishing':{'enabled':True},'youtube_channel_id':'UC'+'x'*22},'main')
    seen=[]
    monkeypatch.setattr(service.publisher,'connected',lambda *args:seen.append(args) or True)
    checks={item['name']:item for item in service.doctor()['checks']}
    assert checks['main:faceless']['ok'] and checks['main:youtube']['ok'], checks
    assert seen==[('main','UC'+'x'*22)] and not service.config().publishing.enabled
    paid=demo_config().model_copy(update={'image_provider':'fal'})
    service.save_channel({'production':Production(format='faceless',story=paid.model_dump()).model_dump()},'main')
    monkeypatch.setattr('studio.providers.get_key',lambda *args,**kwargs:None)
    checks={item['name']:item for item in service.doctor()['checks']}
    assert not checks['main:faceless']['ok'] and 'fal' in checks['main:faceless']['requires_keys']
    assert not checks['main:paid_approval']['ok']


def test_russian_source_snapshots_are_utf8_under_windows_default_encoding(tmp_path,monkeypatch):
    from studio.runtime import atomic_json
    service,_=service_at(tmp_path);asset=add_reference(tmp_path,name='История.png')
    config,_=service.channel_config('main')
    episode=service._insert_episode('main','test:encoding','custom',config,config.production)
    folder=service.directory/'episodes'/episode['id'];folder.mkdir(parents=True)
    source={'asset_id':asset['id'],'sha256':asset['hash'],'title':'История у маяка'}
    atomic_json(folder/'source_plan.json',{'provenance':[source]})
    atomic_json(folder/'production.json',{'assets':[source]})
    original_open=Path.open
    def windows_open(self,mode='r',buffering=-1,encoding=None,errors=None,newline=None):
        if 'b' not in mode and encoding in (None,'locale'):encoding='cp1252'
        return original_open(self,mode,buffering,encoding,errors,newline)
    monkeypatch.setattr(Path,'open',windows_open)
    with pytest.raises(UnicodeDecodeError):
        (folder/'production.json').read_text(encoding='cp1252')
    service._verify_sources(episode)


def test_manual_pending_accounts_have_separate_storage_limit(tmp_path):
    from studio.publishing_api import PublishingService
    from studio.store import Store
    pub=YouTubePublisher(secrets_store=Secrets(),transport=httpx.MockTransport(lambda req:pytest.fail('No network request allowed')))
    manual=PublishingService(tmp_path,Store(tmp_path),publisher=pub)
    with manual.db() as db:
        for index in range(100):db.execute('INSERT INTO accounts(id,name,status,created) VALUES(?,?,?,?)',(str(index),'Channel '+str(index),'disconnected','now'))
    assert len(manual.accounts())==100
    from autotube.publisher import AUTH_URL,TOKEN_URL
    started=manual.connect({'client_json':{'installed':{'client_id':'fixture.apps.googleusercontent.com','client_secret':'fixture','auth_uri':AUTH_URL,'token_uri':TOKEN_URL}}},'http://127.0.0.1:8765/api/youtube/oauth/callback')
    assert started['status']=='pending' and len(manual.accounts())==101
    with manual.db() as db:
        for index in range(101,1000):db.execute('INSERT INTO accounts(id,name,status,created) VALUES(?,?,?,?)',(str(index),'Draft '+str(index),'disconnected','now'))
    with pytest.raises(ValueError,match='1000'):manual.connect({},'http://127.0.0.1:8765/api/youtube/oauth/callback')


def test_actual_semantic_adapter_blocks_translation_and_renamed_retelling(tmp_path):
    from autotube.originality import reserve_semantic_plot
    from studio.runtime import JobContext
    service,_=service_at(tmp_path);config=demo_config().model_copy(update={'text_provider':'local_model','local_text_model':'mock-local','local_text_endpoint':'http://127.0.0.1:11434/v1'})
    ctx=JobContext(tmp_path,'semantic-job',lambda _:None,lambda:False,lambda *args:None)
    calls=[]
    canonical={'summary_en':'A clockmaker returns a letter found in a broken clock to a gardener.','events_en':['ROLE_A repairs a clock and finds a lost letter.','ROLE_A returns the letter to ROLE_B.'],'ending_en':'The lost letter reaches its intended recipient.'}
    def transport(request):
        payload=json.loads(request.content);text=payload['messages'][-1]['content'];calls.append(text)
        data=json.loads(text.split('\n')[-1])
        if 'script' in data:decision={'canonical':canonical,'covered_source_sha256':data['source_sha256']}
        else:
            prior=data['prior_plots']
            decision={'distinct':False,'covered_episode_ids':[row['episode_id'] for row in prior],'duplicate_episode_id':prior[0]['episode_id'],'reason':'The causal event sequence and ending are the same despite translated text and changed names.'}
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(decision)},'finish_reason':'stop'}]})
    mock=httpx.MockTransport(transport)
    first=reserve_semantic_plot(tmp_path,'english','a','Clock','Alex repairs a clock, discovers a letter and returns it to gardener Bob.',ctx=ctx,config=config,transport=mock)
    assert first['method']=='local_model_semantic' and first['comparison_count']==0
    with pytest.raises(ValueError,match='translated or renamed'):reserve_semantic_plot(tmp_path,'russian','b','Часы','Иван чинит часы, находит письмо и возвращает его садовнику Павлу.',ctx=ctx,config=config,transport=mock)
    assert len(calls)==3 and 'Иван' in calls[1] and 'ROLE_A' in calls[2]
    cached=reserve_semantic_plot(tmp_path,'english','a','Other title','Alex repairs a clock, discovers a letter and returns it to gardener Bob.',ctx=ctx,config=config,transport=mock)
    assert cached['cache_hit'] and len(calls)==3


def test_semantic_catalog_cas_rechecks_concurrent_new_plot(tmp_path):
    from autotube.originality import reserve_semantic_plot
    from studio.runtime import JobContext
    service,_=service_at(tmp_path);config=demo_config().model_copy(update={'text_provider':'local_model','local_text_model':'race-model'})
    ctx=JobContext(tmp_path,'race-job',lambda _:None,lambda:False,lambda *args:None)
    calls=[]
    def transport(request):
        calls.append(request)
        if len(calls)==1:service.courses.reserve_plot({'id':'concurrent','channel':'b'},{'topic_key':'clock'},'A mechanic finds a letter and returns it to its owner.')
        data=json.loads(json.loads(request.content)['messages'][-1]['content'].split('\n')[-1])
        if 'script' in data:decision={'canonical':{'summary_en':'A mechanic returns a letter to its owner.','events_en':['A mechanic discovers a letter.','The mechanic finds its owner.'],'ending_en':'The letter is returned.'},'covered_source_sha256':data['source_sha256']}
        else:decision={'distinct':False,'covered_episode_ids':[row['episode_id'] for row in data['prior_plots']],'duplicate_episode_id':'concurrent','reason':'First pass snapshot was stale; a concurrent plot has the same event sequence.'}
        return httpx.Response(200,json={'choices':[{'message':{'content':json.dumps(decision)},'finish_reason':'stop'}]})
    with pytest.raises(ValueError,match='retelling'):reserve_semantic_plot(tmp_path,'candidate','a','Letter','A clockmaker returns a letter.',ctx=ctx,config=config,transport=httpx.MockTransport(transport))
    assert len(calls)==2
    with service.db() as db:assert not db.execute("SELECT 1 FROM semantic_plots WHERE episode='candidate'").fetchone()


def test_source_pool_reserves_actual_selection_accumulates_batch_and_deduplicates_hash(tmp_path):
    from autotube.source_pool import reserve_channel_source_clips
    from studio.store import Store
    store=Store(tmp_path)
    for ident in ['film','same-bytes']:store.add_asset({'id':ident,'name':ident,'path':str(tmp_path/'film.mp4'),'category':'video','hash':'identical-sha','metadata':{'duration':7200}})
    reserve_channel_source_clips(tmp_path,'episode-a','channel-a',[{'asset_id':'film','start':600,'end':620}])
    reserve_channel_source_clips(tmp_path,'episode-a','channel-a',[{'asset_id':'film','start':3600,'end':3620}])
    reserve_channel_source_clips(tmp_path,'episode-a','channel-a',[{'asset_id':'film','start':600,'end':620}])
    with pytest.raises(ValueError,match='already reserved'):reserve_channel_source_clips(tmp_path,'episode-b','channel-a',[{'asset_id':'same-bytes','start':610,'end':630}])
    reserve_channel_source_clips(tmp_path,'episode-b','channel-a',[{'asset_id':'film','start':620,'end':640}])
    import sqlite3
    with sqlite3.connect(tmp_path/'autotube'/'state.sqlite3') as db:assert db.execute('SELECT count(*) FROM source_intervals').fetchone()[0]==3


def test_explicit_direct_snapshot_is_not_replaced_when_channel_changes_network(tmp_path,monkeypatch):
    from studio.network_profiles import NetworkProfileService
    service,_=service_at(tmp_path);config,channel=service.channel_config('main')
    episode=service._insert_episode('main','future-slot','long',config,config.production)
    frozen=json.loads(episode['config'])['network_profile']
    assert frozen=={'id':None,'version':0,'mode':'direct','scope':'publishing'}
    named=NetworkProfileService(tmp_path).save({'label':'later network','mode':'proxy','host':'proxy.example.com'})
    service.save_channel({'network_profile_id':named['id']},'main');_,changed=service.channel_config('main')
    routes=[]
    def client_for(self,snapshot,**kwargs):
        routes.append(snapshot)
        return httpx.Client(transport=httpx.MockTransport(lambda req:httpx.Response(200)))
    monkeypatch.setattr(NetworkProfileService,'client_for',client_for)
    service.publisher_for(changed,frozen)
    assert routes[0]['mode']=='direct' and routes[0]['id'] is None
    service.close()


def test_oauth_connected_status_requires_actual_channel_identity():
    secrets=Secrets();secrets.set('token:main',{'access_token':'opaque','youtube_channel_id':'UC'+'a'*22})
    publisher=YouTubePublisher(secrets_store=secrets,transport=httpx.MockTransport(lambda req:pytest.fail('No network request needed')))
    assert publisher.connected('main','UC'+'a'*22)
    assert not publisher.connected('main','UC'+'b'*22)


def test_closing_during_active_scheduler_does_not_close_its_transport(tmp_path):
    service,_=service_at(tmp_path)
    class Busy:
        def join(self,timeout):pass
        def is_alive(self):return True
    service._thread=Busy();service.close()
    assert not service.publisher.client.is_closed
    service._thread=None;service.close();assert service.publisher.client.is_closed
