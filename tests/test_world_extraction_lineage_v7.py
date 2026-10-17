"""Pinned parent approval, no copied generation grants and real cache rendering."""
import copy
import json
from uuid import uuid4
import httpx
import pytest
from fastapi.testclient import TestClient
from autotube.models import StoryConfig
from studio.api import create_app
from studio.cloud import ProviderClient,BudgetLedger
from studio.runtime import atomic_json,JobContext,Paused
from studio.store import Store,Conflict
from studio.story_world_extraction import run_extraction,read_extraction,apply_decision
from studio.story_world_lineage import KEY,issue_receipt,validate_lineage,validate_job_lineage
from studio.worker import Worker
from test_world_extraction_v7 import config,candidate,response,decision,call


@pytest.fixture
def approved(tmp_path,monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','offline-world-lineage-fixture')
    monkeypatch.setattr('studio.cloud.validate_public_api_url',lambda url:None)
    cfg=StoryConfig.model_validate(config().model_dump(mode='json'));store=Store(tmp_path)
    job=store.enqueue({'mode':'story','config':cfg.model_dump(mode='json'),'execution_context':{'publish_policy':'never'}});store.claim_job()
    root=tmp_path/'jobs'/job['id'];root.mkdir();ctx=JobContext(tmp_path,job['id'],store.asset,lambda:False,lambda *_:None,job['execution_context'])
    with pytest.raises(Paused):call((cfg,store,job,root,ctx),lambda _:response(candidate(cfg)))
    store.acknowledge_pause(job['id']);record=read_extraction(tmp_path,job['id']);apply_decision(tmp_path,job['id'],decision(record));store.finish_job(job['id'],'completed',result={})
    return cfg,store,store.job(job['id']),root


def child(approved):
    cfg,store,source,root=approved;draft=cfg.model_copy(update={'generation_policy':'cache_only','paid_generation_approved':False});external='story-rebuild:'+source['id']+':'+uuid4().hex
    receipt=issue_receipt(store.directory,source,draft,external)
    job=store.enqueue({'mode':'story','config':draft.model_dump(mode='json'),'external_id':external,'execution_context':{KEY:receipt,'story_rebuild_source_job_id':source['id'],'publish_policy':'never'}})
    return draft,job


@pytest.mark.parametrize('damage',['revision','decision','history','raw','candidate','context','config'])
def test_parent_changes_or_missing_proof_block_without_paid_request(approved,damage):
    cfg,store,source,root=approved;draft,job=child(approved)
    assert validate_lineage(store.directory,job,draft)['candidate']
    record=read_extraction(store.directory,source['id'])
    if damage=='revision':
        with store.connection(write=True) as db:db.execute('UPDATE jobs SET revision=revision+1 WHERE id=?',(source['id'],))
    elif damage=='config':
        changed=copy.deepcopy(source['config']);changed['title']='Changed frozen title'
        with store.connection(write=True) as db:db.execute('UPDATE jobs SET config=? WHERE id=?',(json.dumps(changed),source['id']))
    elif damage=='context':
        with store.connection(write=True) as db:db.execute('UPDATE jobs SET execution_context=? WHERE id=?',(json.dumps({'publish_policy':'never','channel_id':'changed-channel'}),source['id']))
    elif damage=='decision':record['decision']=None;record['status']='awaiting_review';atomic_json(root/'world-extraction.json',record)
    elif damage=='history':
        from studio.story_world_extraction import digest
        (root/'world-extraction-history'/(digest(record)+'.json')).unlink()
    elif damage=='raw':(root/record['response_file']).write_text('{}')
    else:record['candidate']['world']['entities'][0]['name']='Changed';atomic_json(root/'world-extraction.json',record)
    with pytest.raises((ValueError,Conflict)):validate_lineage(store.directory,job,draft)
    assert BudgetLedger(store.directory).summary(job_id=job['id'])['operation_count']==0


def test_public_context_cannot_forge_receipt_or_grant_generation(approved):
    cfg,store,source,root=approved;draft,job=child(approved)
    forged=store.enqueue({'mode':'story','config':draft.model_dump(mode='json'),'external_id':'forged-external','execution_context':job['execution_context']})
    with pytest.raises(Conflict,match='другому заданию'):validate_lineage(store.directory,forged,draft)
    with pytest.raises(Conflict,match='генерацию'):validate_lineage(store.directory,job,draft.model_copy(update={'generation_policy':'reuse','paid_generation_approved':True}))
    context={**job['execution_context'],KEY:{**job['execution_context'][KEY],'token':'unknown'}}
    bad=copy.deepcopy(job);bad['execution_context']=context
    with pytest.raises(Conflict,match='Неизвестное'):validate_lineage(store.directory,bad,draft)
    ctx=JobContext(store.directory,job['id'],store.asset,lambda:False,lambda *_:None,context)
    with pytest.raises(Conflict,match='Контекст'):validate_job_lineage(draft,ctx)


def test_semantic_source_edits_need_new_review_before_child_enqueue(approved):
    cfg,store,source,root=approved;changed=cfg.model_dump(mode='json');changed['story_blocks'][-1]['text']+=' Мара потеряла ключ.';changed['script_text']+=' Мара потеряла ключ.';changed.update(generation_policy='cache_only',paid_generation_approved=False)
    with pytest.raises(Conflict,match='Смысловые'):issue_receipt(store.directory,source,StoryConfig.model_validate(changed),'semantic-edit')
    assert len(store.jobs())==1


def test_route_receipt_idempotence_and_request_body_cannot_inject_context(approved):
    cfg,store,source,root=approved;api=TestClient(create_app(store.directory),headers={'X-Felinema':'1'});body={'config':cfg.model_dump(mode='json'),'request_id':str(uuid4())}
    first=api.post(f"/api/story/jobs/{source['id']}/rebuild",json=body);assert first.status_code==200,first.text
    second=api.post(f"/api/story/jobs/{source['id']}/rebuild",json=body);assert second.status_code==200,second.text
    assert first.json()['id']==second.json()['id'] and first.json()['execution_context'][KEY]==second.json()['execution_context'][KEY]
    bad=api.post(f"/api/story/jobs/{source['id']}/rebuild",json={**body,'execution_context':{KEY:{'token':'forged'}}});assert bad.status_code==422


def test_real_parent_child_and_grandchild_reuse_every_media_without_keys_or_new_model(tmp_path,monkeypatch):
    from studio import story_world_extraction
    from autotube import story,illustrations
    from studio.media import verify_video
    monkeypatch.setenv('OPENAI_API_KEY','offline-lineage-fixture');monkeypatch.setattr('studio.cloud.validate_public_api_url',lambda url:None)
    cfg=StoryConfig.model_validate(config().model_dump(mode='json'));store=Store(tmp_path);parent=store.enqueue({'mode':'story','config':cfg.model_dump(mode='json'),'execution_context':{'publish_policy':'never'}});calls=[]
    def handler(req):
        prompt=json.loads(req.content)['messages'][0]['content'];calls.append(prompt)
        return response(candidate(cfg) if prompt.startswith('Extract the world') else {'title':'Мара','description':'Fixture metadata.','tags':['история']})
    original=ProviderClient.__init__
    def init(self,*args,**kwargs):kwargs['transport']=httpx.MockTransport(handler);original(self,*args,**kwargs)
    monkeypatch.setattr(ProviderClient,'__init__',init)
    worker=Worker(tmp_path);worker.execute_job(store.claim_job());assert store.job(parent['id'])['status']=='paused'
    record=read_extraction(tmp_path,parent['id']);apply_decision(tmp_path,parent['id'],decision(record));store.resume_job(parent['id'],0);worker.execute_job(store.claim_job());parent=store.job(parent['id']);assert parent['status']=='completed',parent.get('error')
    before=len(calls);monkeypatch.delenv('OPENAI_API_KEY')
    def forbidden(*_,**__):pytest.fail('Cache-only lineage invoked a generator')
    monkeypatch.setattr(ProviderClient,'__init__',forbidden);monkeypatch.setattr(story,'_local_speech',forbidden);monkeypatch.setattr(illustrations,'render_illustration',forbidden)
    api=TestClient(create_app(tmp_path),headers={'X-Felinema':'1'});source=parent
    for index in range(2):
        draft=copy.deepcopy(source['config']);draft.update(output_resolution='720p',max_video_budget_usd=0,paid_generation_approved=True);draft['world_extraction']['max_cost_usd']=.01
        reply=api.post(f"/api/story/jobs/{source['id']}/rebuild",json={'config':draft,'request_id':str(uuid4())});assert reply.status_code==200,reply.text
        queued=reply.json();assert queued['config']['paid_generation_approved'] is False
        worker.execute_job(store.claim_job());completed=store.job(queued['id']);assert completed['status']=='completed',completed.get('error')
        assert completed['result']['cache_hits']=={'audio':3,'images':3,'motion':0}
        assert completed['result']['paid_api_calls']==0 and BudgetLedger(tmp_path).summary(job_id=queued['id'])['operation_count']==0
        world=read_extraction(tmp_path,queued['id']);assert world['decision']['kind']=='inherited_source_approval'
        assert world['candidate_sha256']==record['candidate_sha256'] and world['source']==record['source']
        assert verify_video(tmp_path/'jobs'/queued['id']/'output.mp4')['decoded']
        source=completed
    assert len(calls)==before
    # Revalidating an already completed child must still reject a revoked root
    # decision, rather than returning its completion without checking lineage.
    root=tmp_path/'jobs'/parent['id'];old=read_extraction(tmp_path,parent['id']);old['decision']=None;atomic_json(root/'world-extraction.json',old)
    ctx=JobContext(tmp_path,source['id'],store.asset,lambda:False,lambda *_:None,source['execution_context'])
    with pytest.raises(Conflict):story.run_story(StoryConfig.model_validate(source['config']),tmp_path/'jobs'/source['id'],ctx)


@pytest.mark.parametrize('permission',['expired','revoked','malformed'])
def test_expired_optional_source_decision_is_not_copied_even_with_valid_hashes(approved,permission):
    from studio.story_world_extraction import _save_record
    cfg,store,source,root=approved;record=read_extraction(store.directory,source['id'])
    record['decision'].update({'expires_at':'2000-01-01T00:00:00+00:00'} if permission=='expired' else {'revoked':True} if permission=='revoked' else {'expires_at':True})
    _save_record(root,record)
    with pytest.raises(Conflict):child(approved)
