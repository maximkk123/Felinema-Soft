"""Part B v7 regressions: preserved story plans and explicit auto-course consent.

Role answers are contract fixtures, not evidence of live API generation. Course,
queue and persistence checks use the real service and SQLite implementation.
"""
from datetime import datetime,timezone
import json

import pytest

from novelty_fixture import novelty_reply
from autotube.config import Channel,Production
from autotube.service import AutoTubeService
from autotube.story import demo_config
from autotube.workflows import Workflow,WorkflowError


def service_at(path):
    jobs={}
    def enqueue(payload):
        job=payload|{'id':str(len(jobs)+1),'status':'queued','result':None}
        jobs[job['id']]=job
        return job
    return AutoTubeService(path,enqueue,lambda:list(jobs.values()),jobs.get),jobs


def workflow_at(tmp_path,count=3):
    service,_=service_at(tmp_path)
    config=service.config()
    config.production=Production(format='story',story=demo_config().model_dump()|{'generation_count':count,'target_duration_seconds':720})
    config.budget.paid_operations_approved=True
    service.save_config(config.model_dump())
    episode=service._insert_episode('main','test:writer','custom',config,config.production)
    return service,Workflow(service,episode,config,config.production)


def answers(count):
    return {
        'editor':{'title':'The repaired harbor lamp','topic_key':'harbor lamp repair signals rescue boat','angle':'cooperation'},
        'writer':{'title':'The repaired harbor lamp','scenes':[{'heading':f'Block {n+1}','narration':f'Complete distinct narration for causal block {n+1}.','visual_query':'writer draft'} for n in range(count)]},
        'director':{'scenes':[{'scene_index':n,'visual_query':f'Approved visual scene {n+1}','motion':f'The object moves naturally in scene {n+1}'} for n in reversed(range(count))]},
    }


def writer_reply(replies,role,prompt):
    """The long-writer transport fixture follows the actual outline/part schema."""
    if role!='writer':return replies[role]
    data=json.loads(prompt.split('\n',1)[1])
    scenes=replies['writer']['scenes']
    if 'part_index' in data:
        return scenes[data['scene_index']]|{'narration':scenes[data['scene_index']]['narration']+f" Part {data['part_index']+1} continues this block."}
    if 'outline only' in prompt:
        return {'title':replies['writer']['title'],'scenes':[{'scene_index':i,'heading':scene['heading'],'summary':scene['narration'],'visual_query':scene['visual_query']} for i,scene in enumerate(scenes)]}
    return replies[role]


def test_writer_receives_scene_count_duration_and_speech_rate(tmp_path,monkeypatch):
    _,workflow=workflow_at(tmp_path)
    monkeypatch.setattr(workflow.roles,'run',lambda role,prompt,**kw:novelty_reply(prompt))
    replies=answers(3);prompts={}
    def call(role,prompt,checkpoint):
        prompts[role]=prompt
        return writer_reply(replies,role,prompt)
    monkeypatch.setattr(workflow,'call',call)
    script,text=workflow.generated_script()
    writer_context=json.loads(prompts['writer'].split('\n',1)[1])
    assert writer_context['requested_scene_count']==3
    assert writer_context['target_seconds']==720
    assert writer_context['speech_words_per_minute']==workflow.production.story['speech_speed']
    assert len(script.scenes)==3
    assert [scene.visual_query for scene in script.scenes]==[f'Approved visual scene {n+1}' for n in range(3)]
    assert all(scene.motion_prompt for scene in script.scenes)
    assert text=='\n\n'.join(scene.narration for scene in script.scenes)
    assert (workflow.directory/'directed-script.json').is_file()


@pytest.mark.parametrize('returned',[1,2,4])
def test_writer_cannot_silently_reduce_or_increase_selected_images(tmp_path,monkeypatch,returned):
    service,workflow=workflow_at(tmp_path)
    replies=answers(returned);called=[]
    def call(role,prompt,*args):called.append(role);return writer_reply(replies,role,prompt)
    monkeypatch.setattr(workflow,'call',call)
    with pytest.raises(WorkflowError,match='selected image/scene count is 3'):
        workflow.generated_script()
    assert called==['editor','writer']
    assert workflow.production.story['generation_count']==3
    with service.db() as db:assert db.execute('SELECT COUNT(*) FROM story_reservations').fetchone()[0]==0


def test_director_missing_motion_is_rejected_before_visual_generation(tmp_path,monkeypatch):
    _,workflow=workflow_at(tmp_path)
    monkeypatch.setattr(workflow.roles,'run',lambda role,prompt,**kw:novelty_reply(prompt))
    replies=answers(3);replies['director']['scenes'][0]['motion']=''
    monkeypatch.setattr(workflow,'call',lambda role,prompt,*args:writer_reply(replies,role,prompt))
    with pytest.raises(WorkflowError,match='every story block'):workflow.generated_script()
    assert not (workflow.directory/'directed-script.json').exists()


def test_autotube_payload_preserves_selected_blocks_and_director_data(tmp_path,monkeypatch):
    service,_=service_at(tmp_path)
    story=demo_config().model_dump()|{'generation_count':3,'script_text':'','input_mode':'idea','idea':'A repaired harbor lamp','target_duration_seconds':720,'text_provider':'local_model','local_text_model':'contract-fixture'}
    service.save_channel({'production':Production(format='faceless',story=story).model_dump()},'main')
    config=service.config();config.llm.model='configured-writer';config.budget.paid_operations_approved=True
    service.save_config(config.model_dump())
    config,_=service.channel_config('main')
    episode=service._insert_episode('main','test:blocks','custom',config,config.production)
    replies=answers(3)
    monkeypatch.setattr(Workflow,'call',lambda self,role,prompt,*args:writer_reply(replies,role,prompt))
    monkeypatch.setattr('autotube.agents.RoleRunner.run',lambda self,role,prompt,**kw:novelty_reply(prompt))
    payload=service._payload(episode)
    assert payload['config']['generation_count']==3
    assert payload['config']['target_duration_seconds']==720
    assert payload['config']['mode']=='faceless'
    assert payload['config']['channel_id']=='main' and payload['config']['episode_id']==episode['id']
    blocks=payload['config']['story_blocks']
    assert [block['block_id'] for block in blocks]==['scene-001','scene-002','scene-003']
    assert [block['visual_prompt'] for block in blocks]==[f'Approved visual scene {n+1}' for n in range(3)]
    assert all(block['motion_prompt'] for block in blocks)
    assert payload['config']['script_text']=='\n\n'.join(block['text'] for block in blocks)
    assert json.loads(episode['config'])['publish_policy']=='never'


def configure_trusted(service,*,approval=False,trust=True,count=2):
    config=service.config()
    config.channels=[Channel(id=f'c{n}',operating_mode='autotube',scheduler_enabled=True,niche={'require_initial_approval':approval,'trust_auto_selection':trust}) for n in range(count)]
    config.scheduler.active_channel_ids=[channel.id for channel in config.channels]
    service.save_config(config.model_dump())
    return service.config()


def test_explicit_trust_bootstraps_each_channel_once_and_survives_restart(tmp_path,monkeypatch):
    service,jobs=service_at(tmp_path)
    configure_trusted(service)
    monkeypatch.setattr(service,'_payload',lambda episode:{'mode':'story','kind':'automatic','config':{}})
    service.start()
    first={channel.id:service.courses.state(channel.id)['active']['id'] for channel in service.config().channels}
    assert len(set(first.values()))==2
    service.tick(datetime(2026,10,12,7,tzinfo=timezone.utc))
    assert jobs
    restarted,_=service_at(tmp_path)
    config=restarted._prepare_automatic_courses(restarted.config())
    assert all(restarted.channel_eligible(channel,config)['eligible'] for channel in config.channels)
    assert {channel.id:restarted.courses.state(channel.id)['active']['id'] for channel in config.channels}==first
    assert all(len(restarted.courses.state(channel.id)['history'])==1 for channel in config.channels)


@pytest.mark.parametrize('approval,trust',[(True,True),(False,False),(True,False)])
def test_initial_approval_or_absent_trust_never_creates_or_approves_courses(tmp_path,approval,trust):
    service,jobs=service_at(tmp_path)
    config=configure_trusted(service,approval=approval,trust=trust)
    config=service._prepare_automatic_courses(config)
    assert not jobs
    for channel in config.channels:
        assert service.courses.state(channel.id)=={'active':None,'candidate':None,'history':[]}
        assert 'course_approval_required' in service.channel_eligible(channel,config)['reasons']


def test_course_bootstrap_failure_does_not_block_other_channels(tmp_path,monkeypatch):
    service,_=service_at(tmp_path);configure_trusted(service)
    propose=service.courses.propose
    def fail_one(channel_id,**kwargs):
        if channel_id=='c0':raise ValueError('Required model unavailable')
        return propose(channel_id,**kwargs)
    monkeypatch.setattr(service.courses,'propose',fail_one)
    config=service._prepare_automatic_courses(service.config())
    assert service.courses.state('c0')['active'] is None
    assert service.courses.state('c1')['active'] is not None
    assert not service.channel_eligible(config.channels[0],config)['eligible']
    assert service.channel_eligible(config.channels[1],config)['eligible']


def test_api_auto_course_without_paid_approval_sends_no_role_request(tmp_path,monkeypatch):
    service,_=service_at(tmp_path);configure_trusted(service,count=1)
    service.save_channel({'niche':{'require_initial_approval':False,'trust_auto_selection':True,'proposal_method':'api'}},'c0')
    from autotube.agents import RoleRunner
    monkeypatch.setattr(RoleRunner,'run',lambda *args:pytest.fail('Unapproved paid request'))
    service._prepare_automatic_courses(service.config())
    assert service.courses.state('c0')['active'] is None
    assert service.courses.state('c0')['candidate'] is None


def test_unapproved_candidate_preview_is_frozen_never_publish_and_not_approval(tmp_path,monkeypatch):
    service,_=service_at(tmp_path)
    service.save_channel({'niche':{'mode':'auto','require_initial_approval':False,'trust_auto_selection':True}},'main')
    # The test exercises real course/snapshot persistence. Rendering is owned by the
    # worker and separately tested; this contract fixture performs no generation.
    monkeypatch.setattr(service,'test_estimate',lambda *a,**kw:{'requires_paid_approval':False,'estimated_usd':0})
    monkeypatch.setattr(service,'_dispatch',lambda episode:{'episode_id':episode['id']})
    result=service.test_episode('main')
    state=service.courses.state('main')
    assert state['active'] is None and state['candidate'] is not None
    assert result['course_approved'] is False
    assert service.setting('running') is False
    frozen=json.loads(service.episode(result['episode_id'])['config'])
    assert frozen['publish_policy']=='never'
    assert frozen['course']['id']==state['candidate']['id']
    assert frozen['course']['state']=='candidate'
    candidate=state['candidate'];service.courses.approve('main',candidate['id'],candidate['version'])
    restarted,_=service_at(tmp_path)
    assert json.loads(restarted.episode(result['episode_id'])['config'])['publish_policy']=='never'


@pytest.mark.parametrize('channel_languages,story_languages,voice,expected_languages',[
    ({},{},'ru',{'script_language':'ru','voice_locale':'ru','subtitle_language':'ru','packaging_language':'ru'}),
    ({'script_language':'en','voice_locale':'en-US','subtitle_language':'de','packaging_language':'de'},
     {'voice_locale':'en-GB','subtitle_language':'fr'},'en-GB',
     {'script_language':'en','voice_locale':'en-GB','subtitle_language':'fr','packaging_language':'de'}),
])
def test_short_preview_preserves_whole_selected_blocks_and_full_profile(tmp_path,monkeypatch,channel_languages,story_languages,voice,expected_languages):
    service,_=service_at(tmp_path)
    blocks=[{'block_id':f'b{n}','text':f'Complete spoken causal story block {n}.'} for n in range(6)]
    text='\n\n'.join(block['text'] for block in blocks)
    story=demo_config().model_dump()|{'generation_count':6,'story_blocks':blocks,'script_text':text,'target_duration_seconds':720,
                                   'language_profile':story_languages,'voice':voice}
    service.save_channel({'production':Production(format='story',story=story).model_dump(),'language_profile':channel_languages},'main')
    original=json.loads(json.dumps(service.config().channels[0].production.story))
    monkeypatch.setattr(service,'test_estimate',lambda *a,**kw:{'requires_paid_approval':False,'estimated_usd':0})
    monkeypatch.setattr(service,'_dispatch',lambda episode:{'episode_id':episode['id']})
    result=service.test_episode('main',preview=True)
    frozen=json.loads(service.episode(result['episode_id'])['config'])['production']['story']
    assert frozen['generation_count']==result['preview_scene_count']==4
    assert [block['block_id'] for block in frozen['story_blocks']]==['b0','b1','b2','b3']
    assert frozen['script_text']=='\n\n'.join(block['text'] for block in blocks[:4])
    assert frozen['language_profile']==expected_languages
    actual=service.config().channels[0].production.story
    assert json.loads(json.dumps(actual))==original
    assert actual['generation_count']==6 and len(actual['story_blocks'])==6
    assert actual['script_text']==text and actual['target_duration_seconds']==720
    full=service.test_episode('main',preview=False)
    frozen_full=json.loads(service.episode(full['episode_id'])['config'])['production']['story']
    # Languages are resolved and creative choices receive an integrity-bound
    # snapshot. Validate that snapshot, then compare every other authored field.
    from studio.creative_policies import assert_effective_snapshot
    from autotube.models import StoryConfig
    selected=StoryConfig.model_validate(frozen_full)
    assert selected.creative_selection.snapshot is not None
    assert_effective_snapshot(selected)
    for key,value in expected_languages.items():
        assert selected.creative_selection.snapshot.values['language_profile.'+key]==value
    expected=json.loads(json.dumps(actual))
    expected['language_profile']=expected_languages
    expected['creative_selection']['snapshot']=selected.creative_selection.snapshot.model_dump(mode='json')
    assert frozen_full==expected
    assert json.loads(json.dumps(service.config().channels[0].production.story))==original
