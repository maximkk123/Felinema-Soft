"""Actual editorial adapter/ledger contracts with explicit synthetic HTTP replies.

The final integration also synthesizes real local speech and decodes an MP4.
None of these fixtures establishes a live provider's creative quality.
"""
from datetime import datetime, timezone
import hashlib
import json
import socket
from pathlib import Path
import subprocess

import httpx
import pytest

from autotube.config import AutoTubeConfig, LLMConfig, Production
from autotube.gemini import GeminiDeferred, GeminiTextConfig
from autotube.models import StoryConfig
from autotube.service import AutoTubeService
from autotube.story import demo_config, run_story
from autotube.workflows import Workflow, WorkflowError, Scene
from autotube.writer_plan import writer_plan, writer_request_count, generated_role_counts
from studio.cloud import BudgetLedger, ProviderClient, UnknownOutcome
from studio.runtime import JobContext, ffmpeg
from novelty_fixture import novelty_reply


def configured(tmp_path, *, count=3, seconds=18, review=True, retries=1, budget=2, tokens=2000):
    service=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    config=service.config()
    config.mode='live';config.language='en'
    config.llm=LLMConfig(model='fixture-editorial-a',base_url='https://api.openai.com/v1',reservation_usd_per_call=.01,max_output_tokens=tokens)
    config.budget.paid_operations_approved=True
    config.editorial_review.enabled=review;config.editorial_review.max_retries=retries
    config.channels[0].budget.target_per_video_usd=min(1.5,budget)
    config.channels[0].budget.hard_per_video_usd=budget
    story=demo_config().model_dump()|{'generation_count':count,'target_duration_seconds':seconds,
        'input_mode':'idea','script_text':'','idea':'A lighthouse helps a boat return home.','language':'en','voice':'en-us',
        'output_resolution':'720p','max_video_budget_usd':budget,'budget_override_approved':budget>2,'thumbnail':False}
    config.production=Production(format='story',fiction=True,story=story)
    config.channels[0].production=config.production
    service.save_config(config.model_dump())
    episode=service._insert_episode('main','manual:writer-contract','custom',config,config.production)
    workflow=Workflow(service,episode,config,config.production)
    return service,config,episode,workflow


def fixture_sources(workflow,monkeypatch):
    # User-authored source contract; not a live search or proof of factual truth.
    monkeypatch.setattr(workflow,'search',lambda *args,**kwargs:{'sources':[
        {'id':'S1','url':'https://one.example/source','content':'The supplied story has a lighthouse and a boat.'},
        {'id':'S2','url':'https://two.example/source','content':'The boat returns to shore.'}]})


def response_transport(monkeypatch, responder):
    calls=[]
    monkeypatch.setenv('FELINEMA_AUTOTUBE_LLM_KEY','contract-only-key')
    monkeypatch.setattr('studio.cloud.socket.getaddrinfo',lambda *args,**kwargs:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',443))])
    original=ProviderClient
    def handle(request):
        payload=json.loads(request.content)
        assert request.url.host=='api.openai.com' and request.url.path=='/v1/chat/completions'
        assert request.headers['authorization']=='Bearer contract-only-key'
        prompt=payload['messages'][0]['content']
        calls.append({'model':payload['model'],'max_tokens':payload['max_tokens'],'prompt':prompt})
        result=responder(prompt)
        if isinstance(result,httpx.Response):return result
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(result)}}]})
    monkeypatch.setattr('studio.cloud.ProviderClient',lambda *args,**kwargs:original(*args,transport=httpx.MockTransport(handle),**kwargs))
    return calls


class Replies:
    def __init__(self, *, count=3, reject=True, indices=None):
        self.count=count;self.reject=reject;self.indices=[1] if indices is None else indices
        self.quality_calls=0
        self.texts=['The lighthouse lit the dark coast.','The boat moved inland.','The crew reached the harbor.'][:count]

    def __call__(self,prompt):
        novelty=novelty_reply(prompt)
        if novelty is not None:return novelty
        data=json.loads(prompt.split('\n',1)[1])
        if 'topic_key,angle' in prompt:
            return {'title':'A harbor light','topic_key':'lighthouse guides boat toward harbor','angle':'A safe return'}
        if prompt.startswith('Return JSON {usable_source_ids'):
            return {'usable_source_ids':['S1','S2'],'supported_points':[{'text':'The boat returns to shore.','source_ids':['S2']}]}
        if 'accepted:boolean' in prompt:
            self.quality_calls+=1
            return {'accepted':not self.reject or self.quality_calls>1,'issues':[] if not self.reject or self.quality_calls>1 else [{'message':'The boat must return toward shore, not travel inland.','scene_indices':self.indices}]}
        if 'scene_index:integer,visual_query' in prompt:
            return {'scenes':[{'scene_index':i,'visual_query':f'Harbor scene {i}','motion':'The boat moves toward the harbor.'} for i in range(self.count)]}
        if 'part_index' in data:
            assert data.get('supported_evidence',{}).get('sources')
            return {'heading':'The return','narration':'The boat returned safely to shore.','visual_query':'A boat returns to shore.','source_ids':['S2']}
        return {'title':'A harbor light','scenes':[{'heading':f'Block {i+1}','narration':text,'visual_query':f'Original scene {i}','source_ids':[]} for i,text in enumerate(self.texts)]}


@pytest.mark.parametrize('model,tokens',[('fixture-compatible-one',768),('fixture-compatible-two',2000)])
def test_all_compatible_models_share_bounded_plan_and_restore_only_missing_parts(tmp_path,monkeypatch,model,tokens):
    service,config,episode,workflow=configured(tmp_path,seconds=600,count=4,review=False,retries=0,budget=20,tokens=tokens)
    config.llm.model=model
    workflow=Workflow(service,episode,config,config.production)
    plan=writer_plan(config,StoryConfig.model_validate(config.production.story))
    assert plan.bounded and plan.request_count==plan.outline_calls+4*plan.parts_per_scene
    observed=[];interrupted=False
    def run(role,prompt,*,stage=None):
        nonlocal interrupted
        novelty=novelty_reply(prompt)
        if novelty is not None:return novelty
        data=json.loads(prompt.split('\n',1)[1])
        if role=='editor':return {'title':'Connected journey','topic_key':'harbor discovery resolution','angle':'fiction'}
        if role=='director':return {'scenes':[{'scene_index':i,'visual_query':f'Scene {i}','motion':'A boat moves'} for i in range(4)]}
        if 'part_index' not in data:
            indices=data.get('requested_scene_indices',list(range(4)))
            observed.append(('outline',tuple(indices)))
            return {'title':'Connected journey','scenes':[{'scene_index':i,'heading':f'Block {i}','summary':f'Event {i}; the crew now knows marker {i}.','visual_query':'A harbor'} for i in indices]}
        key=(data['scene_index'],data['part_index'])
        if key==(1,0) and not interrupted:
            interrupted=True;raise GeminiDeferred('Simulated technical quota wait, not creative rejection',datetime.now(timezone.utc).timestamp()+60)
        observed.append(key)
        if key[0]:assert data['completed_scenes'][-1]['narration'].endswith(f"Complete marker {key[0]-1}.{plan.parts_per_scene-1}.")
        if key[1]:assert data['current_scene_prior_narration'].endswith(f'Complete marker {key[0]}.{key[1]-1}.')
        assert data['final_episode_part']==(key==(3,plan.parts_per_scene-1))
        return {'heading':f'Block {key[0]}','narration':f'Complete marker {key[0]}.{key[1]}.','visual_query':'A harbor'}
    monkeypatch.setattr(workflow.roles,'run',run)
    with pytest.raises(GeminiDeferred):workflow.generated_script()
    assert not list(workflow.directory.glob('creative-*/attempt.json'))
    before={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in workflow.directory.glob('writer-scene-*-part-*.json')}
    restarted=Workflow(service,episode,config,config.production);monkeypatch.setattr(restarted.roles,'run',run)
    script,text=restarted.generated_script()
    assert len(observed)==plan.request_count and len(set(observed))==len(observed)
    assert text.endswith(f'Complete marker 3.{plan.parts_per_scene-1}.') and len(script.scenes)==4
    assert all(hashlib.sha256((workflow.directory/name).read_bytes()).hexdigest()==sha for name,sha in before.items())
    restarted.generated_script();assert len(observed)==plan.request_count
    assert json.loads((workflow.directory/'creative-state.json').read_text())['accepted_attempt']==0


def test_small_output_limit_pages_outline_and_gemini_keeps_existing_partition():
    config=AutoTubeConfig(llm={'model':'configured','max_output_tokens':768})
    settings=StoryConfig(generation_count=30,target_duration_seconds=1800)
    plan=writer_plan(config,settings)
    assert plan.outline_calls>1 and plan.parts_per_scene>1
    assert writer_request_count(config,settings)==plan.request_count
    config.llm=LLMConfig(provider='gemini',gemini=GeminiTextConfig(model='gemini-fixture'))
    assert writer_request_count(config,StoryConfig(generation_count=4,target_duration_seconds=600))==9


def test_real_adapter_repairs_only_rejected_scene_and_replays_accepted_version(tmp_path,monkeypatch):
    service,config,episode,workflow=configured(tmp_path)
    fixture_sources(workflow,monkeypatch)
    calls=response_transport(monkeypatch,Replies())
    script,text=workflow.generated_script()
    assert len(calls)==10
    rejected=json.loads((workflow.directory/'creative-000/candidate-script.json').read_text())
    accepted=json.loads((workflow.directory/'creative-001/candidate-script.json').read_text())
    assert accepted['scenes'][0]==rejected['scenes'][0] and accepted['scenes'][2]==rejected['scenes'][2]
    assert accepted['scenes'][1]['narration']=='The boat returned safely to shore.'
    assert json.loads((workflow.directory/'creative-001/attempt.json').read_text())['changed_scene_indices']==[1]
    assert json.loads((workflow.directory/'quality_report.json').read_text())['status']=='automated_review_passed'
    report=json.loads((workflow.directory/'creative-001/quote.json').read_text())
    assert next(row['calls'] for row in report['roles'] if row['role']=='writer')==1
    assert report['within_budget'] and report['already_accounted_usd']==pytest.approx(.05)
    assert BudgetLedger(tmp_path).summary()['operation_count']==10
    restarted=Workflow(service,episode,config,config.production)
    fixture_sources(restarted,monkeypatch)
    again,again_text=restarted.generated_script()
    assert again.model_dump()==script.model_dump() and again_text==text and len(calls)==10
    assert 'inland' not in json.loads((workflow.directory/'script.json').read_text())['scenes'][1]['narration']


def test_repair_budget_exhaustion_preserves_rejected_material_without_another_request(tmp_path,monkeypatch):
    _,_,_,workflow=configured(tmp_path,budget=.065)
    fixture_sources(workflow,monkeypatch);calls=response_transport(monkeypatch,Replies())
    with pytest.raises(WorkflowError,match='remaining episode budget'):workflow.generated_script()
    assert len(calls)==5 and (workflow.directory/'creative-000/candidate-script.json').exists()
    assert not (workflow.directory/'direction.json').exists()
    quote=json.loads((workflow.directory/'creative-001/quote.json').read_text())
    assert not quote['within_budget'] and quote['already_accounted_usd']==pytest.approx(.05)
    assert BudgetLedger(tmp_path).summary()['operation_count']==5


def test_zero_retries_rejects_without_new_writer_and_invalid_scene_indices_are_not_trusted(tmp_path,monkeypatch):
    _,_,_,workflow=configured(tmp_path,retries=0)
    fixture_sources(workflow,monkeypatch);calls=response_transport(monkeypatch,Replies())
    with pytest.raises(WorkflowError,match='repair limit exhausted'):workflow.generated_script()
    assert len(calls)==5
    with pytest.raises(WorkflowError,match='repair limit exhausted'):workflow.generated_script()
    assert len(calls)==5
    with pytest.raises(WorkflowError,match='unavailable story scene'):
        workflow._issues([{'message':'Fix it','scene_indices':[999]}],3)


@pytest.mark.parametrize('change',['permission','cap'])
def test_repair_rechecks_current_paid_permission_and_lowered_channel_cap(tmp_path,monkeypatch,change):
    service,config,episode,workflow=configured(tmp_path)
    fixture_sources(workflow,monkeypatch);fixture=Replies()
    original_quote=workflow._repair_quote
    monkeypatch.setattr(workflow,'_repair_quote',lambda *a,**kw:(_ for _ in ()).throw(GeminiDeferred('Pause before repair',1)))
    calls=response_transport(monkeypatch,fixture)
    with pytest.raises(GeminiDeferred):workflow.generated_script()
    assert len(calls)==5
    current=service.config()
    if change=='permission':current.budget.paid_operations_approved=False
    else:
        current.channels[0].budget.target_per_video_usd=.05
        current.channels[0].budget.hard_per_video_usd=.05
    service.save_config(current.model_dump())
    monkeypatch.setattr(workflow,'_repair_quote',original_quote)
    with pytest.raises(WorkflowError,match='permission|remaining episode budget'):
        workflow.generated_script()
    assert len(calls)==5 and not (workflow.directory/'direction.json').exists()


def test_quality_feedback_is_not_silently_truncated_and_parts_cannot_be_blank():
    with pytest.raises(WorkflowError,match='more than 20'):
        Workflow._issues([{'message':f'Known issue {i}','scene_indices':[0]} for i in range(21)],1)
    with pytest.raises(WorkflowError,match='1500'):
        Workflow._issues([{'message':'X'*1501,'scene_indices':[0]}],1)
    with pytest.raises(ValueError,match='nonempty'):
        Scene(heading='A real scene',narration=' \n\t ')


def test_raising_retry_count_cannot_reopen_exhausted_frozen_attempt(tmp_path,monkeypatch):
    service,config,episode,workflow=configured(tmp_path,retries=0)
    fixture_sources(workflow,monkeypatch);calls=response_transport(monkeypatch,Replies())
    with pytest.raises(WorkflowError,match='repair limit exhausted'):workflow.generated_script()
    revised=config.model_copy(deep=True);revised.editorial_review.max_retries=2
    resumed=Workflow(service,episode,revised,revised.production)
    with pytest.raises(WorkflowError,match='Frozen writer inputs changed'):resumed.generated_script()
    assert len(calls)==5


def test_provider_truncation_keeps_unknown_receipt_and_never_auto_repays(tmp_path,monkeypatch):
    _,_,_,workflow=configured(tmp_path,review=False)
    fixture=Replies(reject=False)
    def respond(prompt):
        if 'Return ONLY JSON {title,scenes:' in prompt:
            return httpx.Response(200,json={'choices':[{'finish_reason':'length','message':{'content':'{"title":"truncated"}'}}]})
        return fixture(prompt)
    calls=response_transport(monkeypatch,respond)
    with pytest.raises(UnknownOutcome):workflow.generated_script()
    with pytest.raises(UnknownOutcome):workflow.generated_script()
    assert len(calls)==2 and not (workflow.directory/'script.json').exists()
    assert not list(workflow.directory.glob('creative-*/attempt.json'))
    assert len(BudgetLedger(tmp_path).summary()['unknown_operations'])==1


def test_factual_route_cannot_disable_source_review_before_any_request(tmp_path,monkeypatch):
    service,config,episode,_=configured(tmp_path,review=False)
    config.production.fiction=False;config.channels[0].production=config.production
    service.save_config(config.model_dump())
    workflow=Workflow(service,episode,config,config.production)
    calls=response_transport(monkeypatch,Replies(reject=False))
    for run in (workflow.generated_script,lambda:workflow.review('An unverified factual claim.')):
        with pytest.raises(WorkflowError,match='Factual AutoTube requires enabled source'):run()
    quote=service.test_estimate('main')
    assert not quote['within_budget'] and quote['readiness_errors']
    assert calls==[] and BudgetLedger(tmp_path).summary()['operation_count']==0
    assert not (workflow.directory/'topic.json').exists()


def test_direct_review_cannot_stamp_cached_acceptance_onto_changed_script(tmp_path,monkeypatch):
    _,_,_,workflow=configured(tmp_path)
    fixture_sources(workflow,monkeypatch)
    calls=response_transport(monkeypatch,Replies(reject=False))
    original=workflow.review('The boat returned to shore.')
    assert original['status']=='automated_review_passed' and len(calls)==2
    before=(workflow.directory/'quality_report.json').read_bytes()
    with pytest.raises(WorkflowError,match='review inputs changed'):
        workflow.review('A completely different and unsupported factual claim.')
    assert (workflow.directory/'quality_report.json').read_bytes()==before
    assert len(calls)==2


def test_direct_review_rejects_changed_source_bytes_and_unbound_legacy_cache(tmp_path,monkeypatch):
    _,_,_,workflow=configured(tmp_path)
    fixture_sources(workflow,monkeypatch);calls=response_transport(monkeypatch,Replies(reject=False))
    workflow.review('The boat returned to shore.')
    monkeypatch.setattr(workflow,'search',lambda *args,**kwargs:{'sources':[
        {'id':'S1','content':'Completely changed text.'},{'id':'S2','content':'Different evidence.'}]})
    with pytest.raises(WorkflowError,match='review source material changed'):
        workflow.review('The boat returned to shore.')
    assert len(calls)==2
    (workflow.directory/'review-input.json').unlink()
    with pytest.raises(WorkflowError,match='unbound legacy review'):
        workflow.review('The boat returned to shore.')
    assert len(calls)==2


def test_estimate_quotes_every_authorized_writer_and_review_attempt(tmp_path):
    service,config,_,_=configured(tmp_path,seconds=1800,count=30,retries=2,budget=100)
    quote=service.test_estimate('main')
    expected=generated_role_counts(config,StoryConfig.model_validate(config.production.story))
    rows={row['stage']:row for row in quote['editorial_stages']}
    assert rows['autotube_writer']['units']==expected['writer']
    assert rows['autotube_quality']['units']==3 and rows['autotube_researcher']['units']==3
    assert rows['autotube_research_search']['units']==1
    assert quote['editorial_reservation_usd']==pytest.approx(sum(row['estimated_usd'] for row in quote['editorial_stages']))
    assert BudgetLedger(tmp_path).summary()['operation_count']==0


def test_unchanged_repair_has_new_attempt_identity_and_stops_at_limit(tmp_path,monkeypatch):
    _,_,_,workflow=configured(tmp_path,retries=2)
    fixture_sources(workflow,monkeypatch);fixture=Replies();attempts=[]
    def respond(prompt):
        data=json.loads(prompt.split('\n',1)[1])
        if 'part_index' in data:
            attempts.append(data['creative_attempt'])
            return data['previous_script']['scenes'][data['scene_index']]
        return fixture(prompt)
    calls=response_transport(monkeypatch,respond)
    with pytest.raises(WorkflowError,match='repair limit exhausted'):workflow.generated_script()
    assert attempts==[1,2] and len(calls)==7
    assert fixture.quality_calls==1  # Identical rejected text is not resubmitted for a lucky score.
    assert not (workflow.directory/'direction.json').exists()
    assert [json.loads((workflow.directory/f'creative-{i:03d}/attempt.json').read_text())['status'] for i in range(3)]==['rejected']*3
    with pytest.raises(WorkflowError,match='repair limit exhausted'):workflow.generated_script()
    assert len(calls)==7


def test_partial_repair_resume_quotes_only_unfinished_parts_and_preserves_other_scenes(tmp_path,monkeypatch):
    service,config,episode,workflow=configured(tmp_path,seconds=300,count=3,review=True,tokens=768,budget=2)
    fixture_sources(workflow,monkeypatch)
    plan=writer_plan(config,StoryConfig.model_validate(config.production.story));calls=[];interrupted=False
    def run(role,prompt,*,stage=None):
        nonlocal interrupted
        novelty=novelty_reply(prompt)
        if novelty is not None:return novelty
        data=json.loads(prompt.split('\n',1)[1])
        if role=='editor':return {'title':'Harbor','topic_key':'the boat crosses a tide channel','angle':'fiction'}
        if role=='director':return {'scenes':[{'scene_index':i,'visual_query':f'Harbor {i}','motion':'A boat moves'} for i in range(3)]}
        if role=='researcher':return {'usable_source_ids':['S1'],'supported_points':[{'text':'Return','source_ids':['S1']}]}
        if role=='quality':
            revised='Corrected' in data['script']
            return {'accepted':revised,'issues':[] if revised else [{'message':'Repair middle scene only','scene_indices':[1]}]}
        if 'part_index' not in data:return {'title':'Harbor','scenes':[{'scene_index':i,'heading':f'Block {i}','summary':f'Event {i}','visual_query':'Sea'} for i in range(3)]}
        key=(data.get('creative_attempt',0),data['scene_index'],data['part_index'])
        if key==(1,1,1) and not interrupted:
            interrupted=True;raise GeminiDeferred('Wait before the next request',datetime.now(timezone.utc).timestamp()+60)
        calls.append(key)
        return {'heading':f"Block {key[1]}",'narration':f"{'Corrected' if key[0] else 'Original'} event {key[1]}.{key[2]} ends clearly.",'visual_query':'Sea'}
    monkeypatch.setattr(workflow.roles,'run',run)
    with pytest.raises(GeminiDeferred):workflow.generated_script()
    first=workflow.directory/'creative-001/writer-scene-002-part-001.json'
    digest=hashlib.sha256(first.read_bytes()).hexdigest()
    restarted=Workflow(service,episode,config,config.production);fixture_sources(restarted,monkeypatch);monkeypatch.setattr(restarted.roles,'run',run)
    result,_=restarted.generated_script()
    assert hashlib.sha256(first.read_bytes()).hexdigest()==digest
    quote=json.loads((workflow.directory/'creative-001/quote.json').read_text())
    assert next(row['calls'] for row in quote['roles'] if row['role']=='writer')==plan.parts_per_scene-1
    assert len(calls)==3*plan.parts_per_scene+plan.parts_per_scene and len(set(calls))==len(calls)
    assert result.scenes[0].narration.startswith('Original') and result.scenes[2].narration.startswith('Original')
    assert result.scenes[1].narration.startswith('Corrected')


def test_accepted_checkpoint_hash_and_frozen_input_cannot_be_changed_silently(tmp_path,monkeypatch):
    service,config,episode,workflow=configured(tmp_path,review=False)
    calls=response_transport(monkeypatch,Replies(reject=False))
    workflow.generated_script();count=len(calls)
    changed=config.model_copy(deep=True);changed.llm.model='different-model'
    with pytest.raises(WorkflowError,match='Frozen writer inputs changed'):
        Workflow(service,episode,changed,changed.production).generated_script()
    path=workflow.directory/'creative-000/candidate-script.json'
    data=json.loads(path.read_text());data['scenes'][0]['narration']='Replaced without approval.';path.write_text(json.dumps(data))
    with pytest.raises(WorkflowError,match='changed after review'):workflow.generated_script()
    assert len(calls)==count


def test_rejected_plot_gets_new_versioned_topic_before_any_direction_or_media(tmp_path,monkeypatch):
    service,config,episode,workflow=configured(tmp_path,review=False)
    service.courses.reserve_plot({'id':'older-episode','channel':'main'},
        {'topic_key':'an inventor repairs a broken clock'},'An inventor found a damaged clock and restored its missing gear.')
    fixture=Replies(reject=False)
    def respond(prompt):
        data=json.loads(prompt.split('\n',1)[1])
        if 'canonical_candidate' in data:
            revised='mountain bridge' in data['canonical_candidate']['summary_en']
            return {'distinct':revised,'covered_episode_ids':[row['episode_id'] for row in data['prior_plots']],'duplicate_episode_id':None if revised else 'older-episode','reason':'New causal events' if revised else 'Same repaired mechanism ending'}
        if 'topic_key,angle' in prompt and data.get('creative_attempt'):
            return {'title':'Across the valley','topic_key':'builder restores mountain bridge before approaching storm','angle':'A different causal sequence'}
        if prompt.startswith('Return ONLY JSON {title,scenes:') and data.get('repair_feedback'):
            return {'title':'Across the valley','scenes':[{'heading':f'Event {i}','narration':sentence} for i,sentence in enumerate([
                'A builder found the mountain bridge damaged after a storm.',
                'She crossed the valley by another route and delivered the missing supports.',
                'The villagers completed the crossing before the next storm arrived.'])]}
        return fixture(prompt)
    calls=response_transport(monkeypatch,respond)
    script,text=workflow.generated_script()
    assert script.title=='Across the valley' and 'mountain bridge' in text and len(calls)==9
    assert json.loads((workflow.directory/'creative-000/attempt.json').read_text())['kind']=='originality'
    assert json.loads((workflow.directory/'creative-001/attempt.json').read_text())['changed_scene_indices']==[0,1,2]
    assert json.loads((workflow.directory/'originality-semantic.json').read_text())['distinct'] is True
    with service.db() as db:
        assert 'mountain bridge' in db.execute('SELECT topic_key FROM story_reservations WHERE episode=?',(episode['id'],)).fetchone()[0]
    workflow.generated_script();assert len(calls)==9


@pytest.mark.integration
def test_accepted_repair_becomes_real_full_speech_and_captioned_mp4(tmp_path,monkeypatch):
    _,config,_,workflow=configured(tmp_path,seconds=6)
    fixture_sources(workflow,monkeypatch);calls=response_transport(monkeypatch,Replies())
    script,text=workflow.generated_script()
    settings=StoryConfig.model_validate(config.production.story|{'input_mode':'script','script_source':'generated','script_text':text,
        'story_blocks':[{'block_id':f'scene-{i+1:03d}','heading':scene.heading,'text':scene.narration,'visual_prompt':scene.visual_query,'motion_prompt':scene.motion_prompt} for i,scene in enumerate(script.scenes)]})
    result=run_story(settings,tmp_path/'rendered',JobContext(tmp_path,'writer-accepted',lambda _:None,lambda:False,lambda *_:None))
    assert result['plan']['original_script']==text and result['plan']['narration_script']==text
    captions=json.loads((tmp_path/'rendered/captions.json').read_text())['cues']
    assert ' '.join(c['text'] for c in captions)==' '.join(text.split())
    assert 'inland' not in text and all(scene.narration in text for scene in script.scenes)
    subprocess.run([ffmpeg(),'-v','error','-xerror','-i',str(tmp_path/'rendered/output.mp4'),'-map','0:v:0','-map','0:a:0','-f','null','-'],check=True,capture_output=True)
    assert result['paid_api_calls']==0 and len(calls)==10
    assert json.loads((tmp_path/'rendered/verification.json').read_text())['decoded'] is True
