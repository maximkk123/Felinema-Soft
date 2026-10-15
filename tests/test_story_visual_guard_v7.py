"""Actual local Story source/media review guards, with no semantic AI claim."""
import json
import hashlib

from fastapi import FastAPI
from fastapi.testclient import TestClient
import pytest

from autotube.models import StoryConfig
from autotube.story import run_story, _prepared_script_identity, preflight_story
from studio.runtime import JobContext
from studio.story_visual_review import source_binding, register_visual_review_api


@pytest.mark.integration
def test_story_requires_review_before_speech_then_reuses_confirmed_visuals(tmp_path,monkeypatch):
    from autotube import story,illustrations,local_animation
    data=tmp_path/'data'
    cfg=StoryConfig(language='en',voice='en',script_text='Mara opened the gate.\n\nThe harbor was quiet.',generation_count=2,
        story_blocks=[{'block_id':'gate','text':'Mara opened the gate.','visual_prompt':'A wooden harbor gate.'},
                      {'block_id':'harbor','text':'The harbor was quiet.','visual_prompt':'A harbor at dusk.'}],
        image_provider='demo',animation_provider='demo',output_resolution='480p',thumbnail=False)
    ctx=JobContext(data,'original',lambda _:None,lambda:False,lambda *_:None)
    original=run_story(cfg,data/'jobs/original',ctx)
    original_blocks=(data/'jobs/original/blocks.json').read_bytes()
    frozen=json.loads(original_blocks)['config_snapshot']
    snapshot=data/'jobs/original'/frozen['file']
    assert hashlib.sha256(snapshot.read_bytes()).hexdigest()==frozen['sha256']
    assert json.loads(snapshot.read_text())['script_text']==cfg.script_text
    # A same-job early failure overwrites the mutable production config while
    # the actual previous blocks and their source snapshot remain untouched.
    failed_draft=cfg.model_dump();failed_draft['story_blocks'][0]['text']='Mara closed the gate.'
    failed_draft['script_text']='\n\n'.join(block['text'] for block in failed_draft['story_blocks'])
    def early_failure(*_args,**_kwargs):raise RuntimeError('Interrupted before new speech or scenes')
    with monkeypatch.context() as patch:
        patch.setattr(story,'_prepare_script',early_failure)
        with pytest.raises(RuntimeError,match='Interrupted'):
            run_story(StoryConfig.model_validate(failed_draft),data/'jobs/original',ctx)
    assert (data/'jobs/original/blocks.json').read_bytes()==original_blocks
    assert json.loads((data/'jobs/original/production.json').read_text())['script_text']==failed_draft['script_text']
    assert json.loads(snapshot.read_text())['script_text']==cfg.script_text
    binding=source_binding(data,'original',cfg,0,cfg.story_blocks[0].model_dump(),original['plan']['scenes'][0])
    bound=cfg.model_dump();bound['story_blocks'][0]['visual_review']=binding
    assert _prepared_script_identity(cfg)==_prepared_script_identity(StoryConfig.model_validate(bound))
    bound['story_blocks'][0]['text']='Mara closed the gate.'
    bound['script_text']='\n\n'.join(block['text'] for block in bound['story_blocks'])
    edited=StoryConfig.model_validate(bound)
    assert any('ручная проверка' in error for error in preflight_story(edited,data_dir=data)['errors'])
    def forbidden(*_args,**_kwargs):raise AssertionError('Review must stop before preparation or new visual generation')
    with monkeypatch.context() as patch:
        patch.setattr(story,'_prepare_script',forbidden)
        with pytest.raises(ValueError,match='ручная проверка'):
            run_story(edited,data/'jobs/blocked',ctx)
        with pytest.raises(ValueError,match='ручная проверка'):
            run_story(edited.model_copy(update={'generation_policy':'cache_only'}),data/'jobs/blocked-cached',ctx)
    report=json.loads((data/'jobs/blocked/visual-review.json').read_text())
    assert report['blocks'][0]['status']=='requires_review' and not report['semantic_ai_verified']
    app=FastAPI();register_visual_review_api(app,data)
    response=TestClient(app).post('/api/story/visual-review',json={'config':bound,'block_id':'gate','confirm':True})
    assert response.status_code==200,response.text
    bound['story_blocks'][0]['visual_review']=response.json()['binding']
    approved=StoryConfig.model_validate(bound)
    assert _prepared_script_identity(approved)==_prepared_script_identity(edited)
    monkeypatch.setattr(illustrations,'render_illustration',forbidden)
    monkeypatch.setattr(local_animation,'procedural_animation',forbidden)
    completed=run_story(approved,data/'jobs/approved',ctx)
    assert completed['cache_hits']=={'audio':1,'images':2,'motion':2}
    assert completed['plan']['narration_script'].split()==bound['script_text'].split()
    assert [[s['image']['sha256'],s['clips'][0]['sha256']] for s in completed['plan']['scenes']]==[[s['image']['sha256'],s['clips'][0]['sha256']] for s in original['plan']['scenes']]
    assert json.loads((data/'jobs/approved/visual-review.json').read_text())['blocks'][0]['status']=='user_confirmed'
