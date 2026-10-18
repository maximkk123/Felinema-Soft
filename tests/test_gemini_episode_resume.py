"""Durable episode orchestration contracts; narration and upstream responses are mocked."""
from datetime import datetime, timezone
import json
import time

import pytest

from autotube.config import LLMConfig
from autotube.gemini import GeminiDeferred, GeminiTextConfig
from autotube.service import AutoTubeService
from autotube.workflows import Workflow, writer_request_count


def service_at(directory, jobs):
    def enqueue(payload):
        ident=str(len(jobs)+1)
        jobs[ident]=dict(payload,id=ident,status='queued')
        return jobs[ident]
    return AutoTubeService(directory,enqueue,lambda:list(jobs.values()),lambda ident:jobs.get(ident))


def test_manual_quota_wait_survives_restart_without_attempt_or_profile_change(tmp_path,monkeypatch):
    jobs={};service=service_at(tmp_path,jobs)
    config=service.config()
    episode=service._insert_episode('main','manual:quota','custom',config,config.production)
    due=time.time()+60
    def deferred(_):raise GeminiDeferred('Project waits',due)
    monkeypatch.setattr(service,'_payload',deferred)
    result=service._dispatch(episode)
    assert result['status']=='waiting_quota' and not jobs
    waiting=service.episode(episode['id'])
    assert waiting['attempts']==0 and waiting['started_at']
    original=waiting['config']
    service.save_channel({'name':'Future profile'},'main')
    updated=service.config()
    assert service._insert_episode('main',episode['slot'],'custom',updated,updated.production)['config']==original
    restarted=service_at(tmp_path,jobs)
    seen=[]
    def payload(row):
        seen.append(row['config'])
        return {'mode':'story','kind':'automatic','config':{}}
    monkeypatch.setattr(restarted,'_payload',payload)
    assert not restarted.setting('running')
    restarted.tick(datetime.fromtimestamp(due-1,timezone.utc))
    assert not seen and not jobs
    restarted.tick(datetime.fromtimestamp(due+1,timezone.utc))
    assert seen==[original] and len(jobs)==1
    final=restarted.episode(episode['id'])
    assert final['attempts']==1 and final['job_id']=='1' and final['next_attempt_at']==0
    assert jobs['1']['execution_context']['channel_id']=='main'
    assert json.loads(final['config'])['channel_profile']['name']!='Future profile'


def test_scheduled_quota_wait_obeys_stop_and_waits_do_not_exhaust_retries(tmp_path,monkeypatch):
    jobs={};service=service_at(tmp_path,jobs);config=service.config()
    episode=service._insert_episode('main','2027-01-01T00:00:00+00:00','long',config,config.production)
    due=time.time()-1;calls=[]
    def payload(row):
        calls.append(row['id']);raise GeminiDeferred('Quota',due)
    monkeypatch.setattr(service,'_payload',payload)
    service._dispatch(episode)
    now=datetime.now(timezone.utc)
    service.tick(now)
    assert len(calls)==1
    for _ in range(config.scheduler.max_job_attempts+2):
        service._resume_deferred(now,config,{'main':config.channels[0]})
    assert service.episode(episode['id'])['attempts']==0
    assert service.episode(episode['id'])['state']=='waiting_quota'
    assert not jobs


def test_metadata_quota_wait_cannot_publish_or_regenerate_video(tmp_path,monkeypatch):
    jobs={};service=service_at(tmp_path,jobs);config=service.config();config.mode='live'
    episode=service._insert_episode('main','manual:metadata','custom',config,config.production)
    service._update(episode['id'],state='ready',job_id='rendered',metadata=json.dumps({'title':'Already rendered'}),attempts=1)
    monkeypatch.setattr(service,'_ensure_thumbnail',lambda _:None)
    calls=[]
    def metadata(self,scenes,value):
        calls.append(value)
        if len(calls)==1:raise GeminiDeferred('Metadata quota',time.time()+60)
        return value
    monkeypatch.setattr(Workflow,'metadata',metadata)
    monkeypatch.setattr(Workflow,'analyst',lambda *_:[])
    service._finish_metadata()
    assert service.episode(episode['id'])['state']=='waiting_metadata'
    service._finish_metadata()
    assert len(calls)==1
    service._update(episode['id'],next_attempt_at=0)
    service._finish_metadata()
    done=service.episode(episode['id'])
    assert done['state']=='ready' and done['job_id']=='rendered' and done['attempts']==1 and not jobs
    assert (service.directory/'episodes'/episode['id']/'metadata-finalized.json').exists()


def test_long_gemini_writer_resumes_only_unfinished_parts(tmp_path,monkeypatch):
    service=service_at(tmp_path,{})
    config=service.config();now=datetime.now(timezone.utc).isoformat()
    config.llm=LLMConfig(provider='gemini',gemini=GeminiTextConfig(project_id='free-project',model='gemini-mock',
        billing_tier='free',tier_confirmed_at=now,price_confirmed_at=now,model_free_tier_confirmed=True,data_use_accepted=True))
    config.production.target_duration_seconds=600
    config.production.story.update(target_duration_seconds=600,duration_min_seconds=600,generation_count=4)
    episode=service._insert_episode('main','manual:long','custom',config,config.production)
    workflow=Workflow(service,episode,config,config.production)
    from autotube.models import StoryConfig
    assert writer_request_count(config,StoryConfig.model_validate(config.production.story))==9
    calls=[];semantic_calls=[];interrupted=False
    def run(role,prompt,*,stage=None):
        nonlocal interrupted
        data=json.loads(prompt.split('\n',1)[1])
        if role=='editor' and 'source_sha256' in data:
            assert stage is not None and data['script'].endswith('Part 3.1 is complete.')
            semantic_calls.append(stage)
            return {'canonical':{'summary_en':'A complete journey across four causal blocks.',
                'events_en':['The journey begins in the first block.','The journey concludes in the fourth block.'],
                'ending_en':'Part 3.1 is complete.'},'covered_source_sha256':data['source_sha256']}
        if role=='editor':return {'title':'Complete journey','topic_key':'journey-rescue','angle':'fiction'}
        if role=='director':return {'scenes':[{'scene_index':i,'visual_query':f'Scene {i}','motion':'The person walks'} for i in range(4)]}
        assert role=='writer'
        if 'part_index' not in data:
            calls.append('outline')
            return {'title':'Complete journey','scenes':[{'scene_index':i,'heading':f'Block {i}','summary':f'Causal event {i}','visual_query':'A place'} for i in range(4)]}
        key=(data['scene_index'],data['part_index'])
        if key==(1,0) and not interrupted:
            interrupted=True;raise GeminiDeferred('Free quota',time.time()+60)
        calls.append(key)
        assert data['target_part_seconds']==75
        if key==(1,0):assert data['completed_scenes'][0]['narration'].endswith('Part 0.1 is complete.')
        if data['final_episode_part']:assert key==(3,1)
        return {'heading':f'Block {key[0]}','narration':f'Part {key[0]}.{key[1]} is complete.','visual_query':'A place','source_ids':[]}
    monkeypatch.setattr(workflow.roles,'run',run)
    with pytest.raises(GeminiDeferred):workflow.generated_script()
    assert calls==['outline',(0,0),(0,1)]
    assert semantic_calls==[]
    assert not (workflow.directory/'script.json').exists()
    restarted=Workflow(service,episode,config,config.production)
    monkeypatch.setattr(restarted.roles,'run',run)
    script,text=restarted.generated_script()
    assert len(script.scenes)==4 and text.endswith('Part 3.1 is complete.')
    assert len(calls)==9 and len(set(calls))==9
    assert len(semantic_calls)==1
    restarted.generated_script()
    assert len(calls)==9 and len(semantic_calls)==1
    assert service.budget_summary()['reserved_usd']==0
    assert len(list(workflow.directory.glob('writer-scene-*-part-*.json')))==8
