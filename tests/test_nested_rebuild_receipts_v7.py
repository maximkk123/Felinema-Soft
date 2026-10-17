"""Nested media assembly preserves source bindings through both receipt hooks."""
from copy import deepcopy
from uuid import uuid4
import pytest
from fastapi.testclient import TestClient
from autotube.models import StoryConfig
from studio.api import create_app
from studio.story_editor import story_config
from studio.store import Conflict
from test_story_rebuild_v7 import configuration


@pytest.mark.parametrize('mode',['story','faceless'])
def test_both_receipt_guards_receive_typed_executed_story_and_full_original_parent(tmp_path,monkeypatch,mode):
    app=create_app(tmp_path);store=app.state.store;raw=configuration(mode)
    context={'channel_id':'original-channel','autotube_episode_id':'original-episode','network_snapshot':{'profile_id':'retained'},'publish_policy':'scheduled'}
    source=store.enqueue({'mode':mode,'config':raw,'execution_context':context});store.finish_job(source['id'],'completed',result={})
    seen=[]
    def hook(directory,parent,config,external_id):
        assert isinstance(config,StoryConfig) and config.mode==mode
        assert config.channel_id=='original-channel' and config.episode_id=='original-episode'
        assert config.generation_policy=='cache_only' and config.paid_generation_approved is False
        assert parent['config']==raw and parent['execution_context']==context and parent['id']==source['id']
        assert external_id.startswith('story-rebuild:'+source['id']+':')
        seen.append(config.model_dump(mode='json'));return None
    monkeypatch.setattr('studio.story_world_lineage.issue_receipt',hook)
    monkeypatch.setattr('studio.story_factual_archives.issue_lineage',hook)
    monkeypatch.setattr('autotube.story.preflight_story',lambda *a,**k:{'ok':True,'errors':[],'warnings':[]})
    draft=deepcopy(story_config(source));draft.update(paid_generation_approved=True,channel_id='injected',episode_id='injected')
    api=TestClient(app,headers={'X-Felinema':'1'});result=api.post(f"/api/story/jobs/{source['id']}/rebuild",json={'config':draft,'request_id':str(uuid4())})
    assert result.status_code==200,result.text
    assert len(seen)==2 and seen[0]==seen[1]
    child=result.json();assert child['execution_context']=={**context,'publish_policy':'never','story_rebuild_source_job_id':source['id']}
    if mode=='faceless':
        assert set(child['config'])==set(raw)
        for key,value in raw.items():
            if key!='faceless':assert child['config'][key]==value
    assert store.job(source['id'])['config']==raw


@pytest.mark.parametrize('which',['world','factual'])
def test_nested_receipt_rejection_still_blocks_enqueue_without_fallback(tmp_path,monkeypatch,which):
    app=create_app(tmp_path);store=app.state.store;source=store.enqueue({'mode':'faceless','config':configuration('faceless')});store.finish_job(source['id'],'completed',result={})
    def refuse(*args,**kwargs):raise Conflict('Pinned source proof changed')
    module='studio.story_world_lineage.issue_receipt' if which=='world' else 'studio.story_factual_archives.issue_lineage'
    monkeypatch.setattr(module,refuse)
    api=TestClient(app,headers={'X-Felinema':'1'});reply=api.post(f"/api/story/jobs/{source['id']}/rebuild",json={'config':story_config(source),'request_id':str(uuid4())})
    assert reply.status_code==409 and 'Pinned source proof changed' in reply.text
    assert len(store.jobs())==1
