"""Source/HTTP/budget contracts. Fixtures do not verify live semantic accuracy."""
import copy
import hashlib
import json
import httpx
import pytest
from autotube.models import StoryConfig
from autotube.openai_text import OpenAITextClient
from studio.cloud import ProviderClient,BudgetLedger,UnknownOutcome
from studio.runtime import JobContext,Paused
from studio.store import Store,Conflict
from studio.story_world_extraction import source_snapshot,validate_candidate,run_extraction,read_extraction,apply_decision,DecisionRequest,extraction_quote


def config(**patch):
    blocks=[{'block_id':'arrival','text':'Мара пришла в синем пальто. Мара держала ключ.','visual_prompt':'A coastal harbor.'},
            {'block_id':'change','text':'Мара надела красный плащ и оставила ключ на столе.','visual_prompt':'A shelter in rain.'},
            {'block_id':'last','text':'Мара вернулась в красном плаще. Ключ остался на столе.','visual_prompt':'A table by the harbor.'}]
    return StoryConfig(script_text='\n\n'.join(b['text'] for b in blocks),story_blocks=blocks,generation_count=3,
        text_provider='openai',openai_text={'model':'fixture-world-model','reservation_usd_per_call':.1},
        world_extraction={'mode':'review'},image_provider='demo',animation_provider='camera',animated_scene_count=0,
        thumbnail=False,image_size_mode='custom',image_width=320,image_height=320,output_resolution='480p',orientation='square',paid_generation_approved=True,**patch)


def source(cfg):return source_snapshot(cfg.script_text,[{'block_id':b.block_id,'narration':b.text} for b in cfg.story_blocks])


def evidence(text):return {'source_sha256':hashlib.sha256(text.encode()).hexdigest(),'start':0,'end':len(text),'quote':text}


def candidate(cfg):
    first=cfg.story_blocks[0].text;second=cfg.story_blocks[1].text
    fields=[('mara','/name'),('mara','/initial/clothing'),('key','/name'),('key','/initial/holder_id')]
    return {'world':{'entities':[{'kind':'character','entity_id':'mara','name':'Мара','initial':{'clothing':'синее пальто'}},
                                {'kind':'object','entity_id':'key','name':'ключ','initial':{'holder_id':'mara'}}],
        'scenes':[{'block_id':'arrival','visible_entity_ids':['mara','key']},
                  {'block_id':'change','visible_entity_ids':['mara','key'],'transitions':[
                      {'id':'cloak','entity_id':'mara','patch':{'clothing':'красный плащ'},'reason':'Переоделась','evidence':evidence(second)},
                      {'id':'table','entity_id':'key','patch':{'holder_id':None,'condition':'на столе'},'reason':'Оставила ключ','evidence':evidence(second)}]},
                  {'block_id':'last','visible_entity_ids':['mara','key']}]},
        'covered_block_ids':['arrival','change','last'],'field_evidence':[{'entity_id':entity,'field':field,'block_id':'arrival','evidence':evidence(first)} for entity,field in fields]}


@pytest.fixture
def setup(tmp_path,monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','offline-world-contract')
    def known_fixture_url(url):assert url=='https://api.openai.com/v1'
    monkeypatch.setattr('studio.cloud.validate_public_api_url',known_fixture_url)
    cfg=config();store=Store(tmp_path);job=store.enqueue({'mode':'story','config':cfg.model_dump(),'execution_context':{'publish_policy':'never','workspace_monthly_limit_usd':2}})
    store.claim_job();root=tmp_path/'jobs'/job['id'];root.mkdir()
    ctx=JobContext(tmp_path,job['id'],store.asset,lambda:False,lambda *_:None,job['execution_context'])
    return cfg,store,job,root,ctx


def call(setup,handler):
    cfg,store,job,root,ctx=setup
    client=ProviderClient(store.directory,job['id'],cfg.max_video_budget_usd,approved=cfg.paid_generation_approved,ctx=ctx,transport=httpx.MockTransport(handler))
    text=OpenAITextClient(cfg.openai_text,ctx,budget_usd=cfg.max_video_budget_usd,paid_approved=cfg.paid_generation_approved,provider_client=client)
    try:return run_extraction(cfg,cfg.script_text,[{'block_id':b.block_id,'narration':b.text} for b in cfg.story_blocks],root,ctx,text)
    finally:client.close()


def response(value):return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(value,ensure_ascii=False)}}]})


def decision(record,revision=0):return DecisionRequest(expected_revision=revision,expected_identity=record['identity'],expected_candidate_sha256=record['candidate_sha256'],expected_source_sha256=record['source']['sha256'],expected_baseline_world_sha256=record['binding']['baseline_world_sha256'],confirm=True)


def test_full_source_candidate_before_media_explicit_cas_and_same_job_recovery(setup,monkeypatch):
    cfg,store,job,root,ctx=setup;calls=[]
    def handle(req):
        calls.append(req);payload=json.loads(req.content);prompt=payload['messages'][0]['content']
        assert all(block.text in prompt for block in cfg.story_blocks)
        return response(candidate(cfg))
    with pytest.raises(Paused):call(setup,handle)
    assert len(calls)==1 and store.job(job['id'])['pause_requested']
    assert not list(root.glob('*.wav')) and not list(root.glob('*.mp4'))
    store.acknowledge_pause(job['id']);record=read_extraction(store.directory,job['id'])
    assert record['candidate']['covered_block_ids'][-1]=='last'
    bad=decision(record).model_copy(update={'expected_source_sha256':'0'*64})
    with pytest.raises(Conflict):apply_decision(store.directory,job['id'],bad)
    approved=apply_decision(store.directory,job['id'],decision(record))
    assert approved['decision']['kind']=='explicit_user_review'
    store.resume_job(job['id'],0);store.claim_job()
    monkeypatch.delenv('OPENAI_API_KEY');cfg.paid_generation_approved=False
    effective=call(setup,lambda _:pytest.fail('Approved recovery must not POST'))
    from studio.story_world import world_plan
    plan=world_plan(effective)
    assert plan['scenes'][-1]['rendered']['mara']['clothing']=='красный плащ'
    assert plan['scenes'][-1]['rendered']['key']['holder_id'] is None
    assert effective.script_text==cfg.script_text and len(store.jobs())==1
    assert BudgetLedger(store.directory).summary(job_id=job['id'])['total_accounted_usd']==pytest.approx(.1)


@pytest.mark.parametrize('damage',['last','initial','quote','reference','unknown','empty_scene'])
def test_invalid_or_partial_extraction_refused(damage):
    cfg=config();value=candidate(cfg)
    if damage=='last':value['covered_block_ids'].pop()
    if damage=='initial':value['field_evidence'].pop()
    if damage=='quote':value['field_evidence'][0]['evidence']['quote']='invented'
    if damage=='reference':value['world']['entities'][0]['references']=[{'id':'invented','asset_id':'unknown','sha256':'0'*64}]
    if damage=='unknown':value['unresolved']=['Does Mara mean another person?']
    if damage=='empty_scene':value['world']['scenes'].pop()
    with pytest.raises(ValueError):validate_candidate(cfg,source(cfg),value)


def test_unknown_outcome_never_resubmits_and_reserve_remains(setup):
    cfg,store,job,root,ctx=setup;calls=[]
    def handler(req):calls.append(req);raise httpx.ReadTimeout('unknown',request=req)
    with pytest.raises(UnknownOutcome):call(setup,handler)
    with pytest.raises(UnknownOutcome):call(setup,handler)
    assert len(calls)==1 and BudgetLedger(store.directory).summary(job_id=job['id'])['total_accounted_usd']==pytest.approx(.1)


def test_source_edit_cannot_approve_stale_candidate(setup):
    cfg,store,job,root,ctx=setup
    with pytest.raises(Paused):call(setup,lambda _:response(candidate(cfg)))
    store.acknowledge_pause(job['id']);record=read_extraction(store.directory,job['id'])
    changed=cfg.model_dump();changed['story_blocks'][-1]['text']+=' Конец.';changed['script_text']+=' Конец.'
    store.save_job_draft(job['id'],changed,0)
    with pytest.raises(Conflict,match='Сценарий'):apply_decision(store.directory,job['id'],decision(record,1))


def test_current_caps_and_no_heuristic_zero_cost_semantics(setup):
    cfg,store,job,root,ctx=setup
    cfg.world_extraction.max_cost_usd=.05
    with pytest.raises(ValueError,match='лимит'):call(setup,lambda _:pytest.fail('No POST over cap'))
    cfg.world_extraction.max_cost_usd=.5;cfg.max_video_budget_usd=.05
    with pytest.raises(Exception,match='Бюджет'):call(setup,lambda _:pytest.fail('No POST over whole-job cap'))
    cfg.text_provider='local_rules'
    assert extraction_quote(cfg)['errors']


def test_partial_response_is_cached_and_not_repaid(setup):
    cfg,store,job,root,ctx=setup;calls=[];value=candidate(cfg);value['covered_block_ids'].pop()
    def handler(req):calls.append(req);return response(value)
    with pytest.raises(Paused,match='ВСЕ'):call(setup,handler)
    with pytest.raises(Paused,match='ВСЕ'):call(setup,handler)
    assert len(calls)==1 and read_extraction(store.directory,job['id'])['status']=='invalid_candidate'


def test_actual_worker_pauses_then_same_job_renders_full_espeak_ffmpeg_story(setup,monkeypatch):
    """Only model transport is synthetic; worker, speech, render and API are real."""
    import os
    import shutil
    from pathlib import Path
    from fastapi.testclient import TestClient
    from studio.api import create_app
    from studio.worker import Worker
    from studio.media import verify_video
    cfg,store,job,root,ctx=setup;calls=[]
    def handler(req):
        payload=json.loads(req.content);prompt=payload['messages'][0]['content'];calls.append(prompt)
        return response(candidate(cfg) if prompt.startswith('Extract the world') else {'title':'Мара и ключ','description':'Synthetic metadata contract for actual local rendering.','tags':['история']})
    actual=ProviderClient.__init__
    def client_init(self,*args,**kwargs):kwargs['transport']=httpx.MockTransport(handler);actual(self,*args,**kwargs)
    monkeypatch.setattr(ProviderClient,'__init__',client_init)
    worker=Worker(store.directory);worker.execute_job(store.job(job['id']))
    paused=store.job(job['id']);assert paused['status']=='paused',paused.get('error')
    assert not list(root.glob('*.wav')) and not list(root.glob('*.mp4'))
    api=TestClient(create_app(store.directory),headers={'X-Felinema':'1'})
    record=api.get(f"/api/story/jobs/{job['id']}/world/extraction").json()
    accepted=api.post(f"/api/story/jobs/{job['id']}/world/extraction/approve",json=decision(record).model_dump())
    assert accepted.status_code==200,accepted.text
    resumed=api.post(f"/api/story/jobs/{job['id']}/resume",json={'expected_revision':0})
    assert resumed.status_code==200,resumed.text
    worker.execute_job(store.claim_job())
    completed=store.job(job['id']);assert completed['status']=='completed',completed.get('error')
    rendered=json.loads((root/'blocks.json').read_text())
    assert [row['narration'] for row in rendered['scenes']]==[block.text for block in cfg.story_blocks]
    world=json.loads((root/'world-state.json').read_text())
    assert world['scenes'][-1]['rendered']['key']['condition']=='на столе'
    assert world['semantic_visual_review'] is False
    report=verify_video(root/'output.mp4')
    assert report['decoded'] and report['verified']
    assert len([prompt for prompt in calls if prompt.startswith('Extract the world')])==1
    assert len(store.jobs())==1 and completed['execution_context']==job['execution_context']
    # The original complete result remains reusable after financial permission
    # is withdrawn; no new metadata/world request may be bought.
    before=len(calls)
    from autotube.story import run_story
    persisted_cfg=StoryConfig.model_validate(completed['config'])
    cached_cfg=persisted_cfg.model_copy(update={'paid_generation_approved':False,'max_video_budget_usd':0,'world_extraction':cfg.world_extraction.model_copy(update={'max_cost_usd':.01})})
    monkeypatch.delenv('OPENAI_API_KEY')
    restored=run_story(cached_cfg,root,ctx)
    assert restored['completed_result_reused'] and len(calls)==before
    # A finished video alone cannot make its separately approved world portable.
    # Until the archive has an approval resolver, refuse before producing a ZIP.
    from studio.story_job_archives import export_job,ExportRequest
    proof_before=(root/'world-extraction.json').read_bytes()
    with pytest.raises(ValueError,match='Перенос подтверждения извлечённого мира'):
        export_job(store,job['id'],ExportRequest())
    assert (root/'world-extraction.json').read_bytes()==proof_before
    assert not (store.directory/'cache/story-archives/exports').exists()
    if dest:=os.environ.get('FELINEMA_WORLD_EVIDENCE_ROOT'):
        folder=Path(dest);folder.mkdir(parents=True,exist_ok=True)
        for name in ['output.mp4','world-state.json','world-extraction.json','script.json','blocks.json','verification.json']:
            if (root/name).exists():shutil.copyfile(root/name,folder/name)
        saved_world=json.loads((root/'world-extraction.json').read_text())
        shutil.copyfile(root/saved_world['response_file'],folder/saved_world['response_file'])
        shutil.copytree(root/'world-extraction-history',folder/'world-extraction-history',dirs_exist_ok=True)
        (folder/'result.json').write_text(json.dumps({'job_id':job['id'],'status':completed['status'],'same_job':True,'model_transport':'synthetic HTTP contract','real_voice':'eSpeak','real_render':'FFmpeg','decode_ok':True,'world_request_count':1,'all_blocks_spoken':True,'live_extraction_accuracy_verified':False,'visual_identity_verified':False},ensure_ascii=False,indent=2)+'\n')


def test_crash_after_response_recovers_keyless_without_repay(setup,monkeypatch):
    import studio.story_world_extraction as extraction
    cfg,store,job,root,ctx=setup;calls=[]
    actual=extraction.validate_candidate
    monkeypatch.setattr(extraction,'validate_candidate',lambda *args:(_ for _ in ()).throw(RuntimeError('crash after response')))
    def handle(req):calls.append(req);return response(candidate(cfg))
    with pytest.raises(RuntimeError,match='crash'):call(setup,handle)
    monkeypatch.setattr(extraction,'validate_candidate',actual);monkeypatch.delenv('OPENAI_API_KEY');cfg.paid_generation_approved=False
    with pytest.raises(Paused):call(setup,lambda _:pytest.fail('Cached paid response must not POST'))
    assert len(calls)==1 and read_extraction(store.directory,job['id'])['status']=='awaiting_review'


def test_upfront_source_bound_refuses_without_truncation_or_payment(setup):
    cfg,store,job,root,ctx=setup;cfg.world_extraction.max_source_characters=100
    with pytest.raises(ValueError,match='Полный сценарий'):call(setup,lambda _:pytest.fail('Never submit truncated source'))
    assert BudgetLedger(store.directory).summary(job_id=job['id'])['operation_count']==0


def test_invalid_candidate_can_be_repaired_on_pause_without_second_request(setup):
    from studio.story_world_extraction import CandidateEditRequest
    cfg,store,job,root,ctx=setup;broken=candidate(cfg);broken['covered_block_ids'].pop()
    with pytest.raises(Paused):call(setup,lambda _:response(broken))
    store.acknowledge_pause(job['id']);record=read_extraction(store.directory,job['id'])
    fixed=apply_decision(store.directory,job['id'],CandidateEditRequest(expected_revision=0,expected_identity=record['identity'],expected_candidate_sha256=None,candidate=candidate(cfg)),candidate_edit=True)
    assert fixed['status']=='awaiting_review' and fixed['error'] is None
    apply_decision(store.directory,job['id'],decision(fixed))
    store.resume_job(job['id'],0);store.claim_job()
    call(setup,lambda _:pytest.fail('Manual repair cannot trigger a second charge'))
    history=[json.loads(path.read_text()) for path in (root/'world-extraction-history').glob('*.json')]
    assert {'invalid_candidate','awaiting_review','approved'} <= {item['status'] for item in history}
    assert BudgetLedger(store.directory).summary(job_id=job['id'])['operation_count']==1


def test_corrupt_raw_response_is_not_silently_regenerated(setup):
    cfg,store,job,root,ctx=setup
    with pytest.raises(Paused):call(setup,lambda _:response(candidate(cfg)))
    record=read_extraction(store.directory,job['id']);(root/record['response_file']).write_text('{}')
    with pytest.raises(ValueError,match='ответ модели'):call(setup,lambda _:pytest.fail('Corruption must not buy a replacement'))


def test_lower_current_limits_and_revoked_permission_do_not_invalidate_saved_candidate(setup,monkeypatch):
    cfg,store,job,root,ctx=setup
    with pytest.raises(Paused):call(setup,lambda _:response(candidate(cfg)))
    store.acknowledge_pause(job['id']);record=read_extraction(store.directory,job['id'])
    apply_decision(store.directory,job['id'],decision(record));store.resume_job(job['id'],0);store.claim_job()
    cfg.world_extraction.max_cost_usd=.01;cfg.max_video_budget_usd=0;cfg.paid_generation_approved=False
    monkeypatch.delenv('OPENAI_API_KEY')
    assert call(setup,lambda _:pytest.fail('Changing finance must not repurchase existing data')).world_state.entities


def test_authored_properties_and_first_visible_state_are_not_silently_rewritten():
    cfg=config();value=candidate(cfg)
    from studio.story_world import StoryWorld
    cfg.world_state=StoryWorld.model_validate({'entities':[{'entity_id':'mara','kind':'character','name':'Мара','initial':{'clothing':'синее пальто'}}]})
    value['world']['entities'][0]['initial']['clothing']='плащ'
    with pytest.raises(ValueError,match='авторские начальные'):validate_candidate(cfg,source(cfg),value)
    cfg=config();value=candidate(cfg)
    value['field_evidence'][1].update(block_id='last',evidence=evidence(cfg.story_blocks[-1].text))
    with pytest.raises(ValueError,match='будущий блок'):validate_candidate(cfg,source(cfg),value)


def test_twenty_blocks_complete_coverage_includes_last_state(setup):
    from autotube.models import StoryBlock
    cfg,store,job,root,ctx=setup
    cfg.story_blocks.extend(StoryBlock(block_id=f'after-{index}',text=f'Позднее {index} Мара сидела в красном плаще. Ключ оставался на столе.') for index in range(4,21))
    cfg=StoryConfig.model_validate({**cfg.model_dump(),'generation_count':20,'script_text':'\n\n'.join(block.text for block in cfg.story_blocks)})
    setup=(cfg,store,job,root,ctx)
    value=candidate(cfg);value['world']['scenes'].extend({'block_id':block.block_id,'visible_entity_ids':['mara','key']} for block in cfg.story_blocks[3:]);value['covered_block_ids']=[block.block_id for block in cfg.story_blocks]
    def handler(req):
        prompt=json.loads(req.content)['messages'][0]['content']
        assert all(block.text in prompt for block in cfg.story_blocks)
        return response(value)
    with pytest.raises(Paused):call(setup,handler)
    record=read_extraction(store.directory,job['id'])
    assert record['candidate']['covered_block_ids'][-1]=='after-20'
    from studio.story_world_extraction import compiled_config
    from studio.story_world import world_plan
    plan=world_plan(compiled_config(cfg,record['source'],validate_candidate(cfg,record['source'],record['candidate'])[0].world))
    assert len(plan['scenes'])==20 and plan['scenes'][-1]['rendered']['mara']['clothing']=='красный плащ'


@pytest.mark.parametrize('mode',['idea','adapt'])
def test_generated_prepared_script_world_same_job_render_keeps_original_and_duration_guard(tmp_path,monkeypatch,mode):
    from studio.worker import Worker
    from autotube.story import split_script,_validate_generated_duration
    monkeypatch.setenv('OPENAI_API_KEY','offline-world-contract')
    monkeypatch.setattr('studio.cloud.validate_public_api_url',lambda url:None)
    initial=config().model_dump();original=initial['script_text'];initial.update(story_blocks=[],input_mode='idea' if mode=='idea' else 'script',adapt_script=mode=='adapt',idea='Мара, плащ и ключ',target_duration_seconds=9,duration_mode='range',duration_min_seconds=1,duration_max_seconds=30)
    cfg=StoryConfig.model_validate(initial);store=Store(tmp_path);job=store.enqueue({'mode':'story','config':cfg.model_dump(),'execution_context':{'publish_policy':'never','workspace_monthly_limit_usd':2}});root=tmp_path/'jobs'/job['id'];calls=[]
    generated=original+' Наконец Мара спокойно уснула. История завершилась.'
    def handler(req):
        prompt=json.loads(req.content)['messages'][0]['content'];calls.append(prompt)
        if prompt.startswith('Return JSON {title:string,parts:'):return response({'title':'Мара','parts':[{'heading':'Конец','plot':generated}]})
        if prompt.startswith(('Write only narration','Adapt the provided story')):return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':generated}}]})
        if prompt.startswith('Return JSON {scenes:'):
            batch=json.loads(prompt.split('. Narration=',1)[1])
            return response({'scenes':[{'id':row['id'],'end_quote':' '.join(row['narration'].split()[-7:]),'heading':'Мара','visual_prompt':'Quiet harbor.','motion_prompt':'Soft light.'} for row in batch]})
        if prompt.startswith('Extract the world'):
            data=json.loads(prompt.split('\n')[-1]);blocks=data['source']['blocks'];value=candidate(config())
            names=dict(zip(['arrival','change','last'],[row['block_id'] for row in blocks]))
            for row in value['world']['scenes']:
                old=row['block_id'];row['block_id']=names[old]
                for event in row.get('transitions',[]):event['evidence']=evidence(blocks[1]['text'])
            for proof in value['field_evidence']:proof.update(block_id=blocks[0]['block_id'],evidence=evidence(blocks[0]['text']))
            value['covered_block_ids']=[row['block_id'] for row in blocks]
            return response(value)
        return response({'title':'Мара','description':'Fixture metadata','tags':['история']})
    actual=ProviderClient.__init__
    def client_init(self,*args,**kwargs):kwargs['transport']=httpx.MockTransport(handler);actual(self,*args,**kwargs)
    monkeypatch.setattr(ProviderClient,'__init__',client_init)
    worker=Worker(tmp_path);worker.execute_job(store.claim_job());paused=store.job(job['id']);assert paused['status']=='paused',paused.get('error')
    record=read_extraction(tmp_path,job['id']);assert record['source']['narration']==generated
    assert ''.join(row['text'] for row in record['source']['blocks'])==generated
    assert record['source']['prepared_script_cache_key']
    before=len(calls);apply_decision(tmp_path,job['id'],decision(record));store.resume_job(job['id'],0);worker.execute_job(store.claim_job())
    completed=store.job(job['id']);assert completed['status']=='completed',completed.get('error')
    assert completed['config']==cfg.model_dump(mode='json') and completed['config']['script_text']==original
    assert not any(prompt.startswith(('Extract the world','Write only narration','Adapt the provided story','Return JSON {scenes:','Return JSON {title:string,parts:')) for prompt in calls[before:])
    compiled=StoryConfig.model_validate(json.loads((root/'world-compiled-config.json').read_text()))
    assert compiled.script_source=='generated'
    with pytest.raises(ValueError,match='допустимый измеренный диапазон'):_validate_generated_duration(compiled,100)
    from studio.media import verify_video
    assert verify_video(root/'output.mp4')['decoded']
    import os,shutil
    from pathlib import Path
    if dest:=os.environ.get('FELINEMA_WORLD_EVIDENCE_ROOT'):
        folder=Path(dest)/mode;folder.mkdir(parents=True,exist_ok=True)
        for name in ['output.mp4','script.json','world-extraction.json','world-state.json','world-compiled-config.json','verification.json']:
            shutil.copyfile(root/name,folder/name)
        saved_world=json.loads((root/'world-extraction.json').read_text())
        shutil.copyfile(root/saved_world['response_file'],folder/saved_world['response_file'])
        shutil.copytree(root/'world-extraction-history',folder/'world-extraction-history',dirs_exist_ok=True)
        (folder/'result.json').write_text(json.dumps({'job_id':job['id'],'mode':mode,'original_config_unchanged':completed['config']==cfg.model_dump(mode='json'),'same_job':True,'prepared_script_reused_on_resume':True,'all_prepared_words_preserved':True,'generated_duration_guard_verified':True,'model_transport':'synthetic HTTP contract','real_voice':'eSpeak','real_render':'FFmpeg','live_semantic_accuracy_verified':False,'visual_identity_verified':False},ensure_ascii=False,indent=2)+'\n')


def test_estimate_accounts_once_for_extraction_and_rest_of_same_job():
    from autotube.story_budget import estimate_story
    cfg=config();enabled=estimate_story(cfg);disabled=estimate_story(cfg.model_copy(update={'world_extraction':cfg.world_extraction.model_copy(update={'mode':'off'})}))
    stage=[row for row in enabled['stages'] if row['stage']=='world_extract'];assert len(stage)==1
    assert stage[0]['units']==1 and stage[0]['estimated_usd']==pytest.approx(.1)
    assert enabled['total']>disabled['total'] and enabled['text_requires_key']=='openai'
    assert {row['stage']:row for row in enabled['stages'] if row['stage']!='world_extract'}=={row['stage']:row for row in disabled['stages']}


def test_local_model_output_bound_is_sent_and_part_of_cache(tmp_path,monkeypatch):
    from autotube.story import _LocalTextClient
    from studio.story_world_extraction import WorldExtractionConfig
    cfg=config().model_copy(update={'text_provider':'local_model','local_text_model':'fixture-local-model'});calls=[]
    ctx=JobContext(tmp_path,'local-model',lambda _:None,lambda:False,lambda *_:None)
    def semantic(prompt,**kwargs):calls.append(kwargs);return {'entities':[]}
    monkeypatch.setattr('studio.cloud.semantic_json',semantic)
    client=_LocalTextClient(cfg,ctx)
    client.generate_text('bounded full source','unused',stage='world_extract:test',max_output_tokens=2048)
    client.generate_text('bounded full source','unused',stage='world_extract:test',max_output_tokens=2048)
    client.generate_text('bounded full source','unused',stage='world_extract:test',max_output_tokens=4096)
    assert [call['max_output_tokens'] for call in calls]==[2048,4096]
    cfg.world_extraction=WorldExtractionConfig(mode='review',max_output_tokens=16384)
    assert '8192' in ' '.join(extraction_quote(cfg)['errors'])


@pytest.mark.parametrize('lose_response',[False,True])
def test_actual_loopback_http_receipt_and_unknown_no_duplicate(setup,lose_response):
    """An actual TCP HTTP fixture receives bytes; it is never a live model."""
    from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
    from threading import Thread
    cfg,store,job,root,ctx=setup;received=[]
    class Fixture(BaseHTTPRequestHandler):
        def log_message(self,*_):pass
        def do_POST(self):
            body=self.rfile.read(int(self.headers['Content-Length']));received.append(json.loads(body))
            assert self.path=='/chat/completions'
            if lose_response:
                self.close_connection=True
                return
            value={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(candidate(cfg),ensure_ascii=False)}}]}
            data=json.dumps(value).encode();self.send_response(200);self.send_header('Content-Type','application/json');self.send_header('Content-Length',str(len(data)));self.end_headers();self.wfile.write(data)
    server=ThreadingHTTPServer(('127.0.0.1',0),Fixture);thread=Thread(target=server.serve_forever,daemon=True);thread.start()
    # Only the address is redirected in the fixture. Production's serialized
    # request traverses a real HTTP socket and the ordinary response parser.
    def wire(req):
        return httpx.post(f'http://127.0.0.1:{server.server_port}/chat/completions',content=req.content,headers={'Content-Type':'application/json'},timeout=2,trust_env=False)
    try:
        if lose_response:
            with pytest.raises(UnknownOutcome):call(setup,wire)
            with pytest.raises(UnknownOutcome):call(setup,wire)
        else:
            with pytest.raises(Paused):call(setup,wire)
            with pytest.raises(Paused):call(setup,lambda _:pytest.fail('Saved response is already complete'))
        assert len(received)==1
        assert received[0]['max_tokens']==8192
        assert cfg.story_blocks[-1].text in received[0]['messages'][0]['content']
        assert BudgetLedger(store.directory).summary(job_id=job['id'])['total_accounted_usd']==pytest.approx(.1)
    finally:server.shutdown();server.server_close();thread.join(timeout=2)


def test_disabled_extraction_preserves_preexisting_completed_recipe_identity():
    from types import SimpleNamespace
    from autotube.story import _completed_story_identity
    cfg=config().model_copy(update={'world_extraction':config().world_extraction.model_copy(update={'mode':'off'})})
    legacy=SimpleNamespace(
        model_dump=lambda **kwargs:{key:value for key,value in cfg.model_dump(**kwargs).items() if key!='world_extraction'},
        model_dump_json=lambda:cfg.model_dump_json(exclude={'world_extraction'}))
    from studio.story_completion import legacy_identity
    assert legacy_identity(cfg)==legacy_identity(legacy)
    assert _completed_story_identity(cfg)==_completed_story_identity(legacy)
    modified=cfg.model_copy(update={'world_extraction':cfg.world_extraction.model_copy(update={'max_cost_usd':10,'max_source_characters':60000})})
    assert _completed_story_identity(modified)==_completed_story_identity(legacy)
