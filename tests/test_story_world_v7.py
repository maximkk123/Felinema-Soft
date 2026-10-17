"""Authored continuity, exact evidence, actual conditioning and selective reuse.

HTTP responses below are fixtures, never visual-identity acceptance of an AI.
"""
import copy
import hashlib
import json
from pathlib import Path

import pytest

from autotube.models import StoryConfig
from studio.story_world import world_plan, effective_world_config, apply_world_scenes


def config():
    blocks=[{'block_id':'arrival','text':'Мара вошла в гавань в синем пальто.','visual_prompt':'A quiet harbor.'},
            {'block_id':'storm','text':'Мара надела красный плащ после дождя.','visual_prompt':'A shelter by the water.'}]
    source=blocks[1]['text']
    return StoryConfig(script_text='\n\n'.join(b['text'] for b in blocks),story_blocks=blocks,generation_count=2,
        image_provider='demo',animation_provider='camera',animated_scene_count=0,thumbnail=False,
        image_size_mode='custom',image_width=320,image_height=320,output_resolution='480p',orientation='square',
        world_state={'entities':[{'kind':'character','entity_id':'mara','name':'Мара','traits':{'appearance':'dark hair'},'initial':{'clothing':'blue coat','location_id':'harbor'}},
                                 {'kind':'location','entity_id':'harbor','name':'Гавань','traits':{'architecture':'stone lighthouse'},'initial':{'time_of_day':'dawn'}},
                                 {'kind':'object','entity_id':'key','name':'Ключ','traits':{'material':'brass'},'initial':{'holder_id':'mara'}}],
                     'scenes':[{'block_id':'arrival','visible_entity_ids':['mara','key']},
                               {'block_id':'storm','visible_entity_ids':['mara'],'transitions':[{'id':'red-cloak','entity_id':'mara','patch':{'clothing':'red cloak'},'reason':'Переоделась после дождя','evidence':{'source_sha256':hashlib.sha256(source.encode()).hexdigest(),'start':0,'end':len(source),'quote':source}}]}]})


def test_state_survives_snapshot_and_unseen_objects_persist_without_forcing_visibility():
    original=config();before=original.model_dump(mode='json');cfg=StoryConfig.model_validate(json.loads(json.dumps(before)))
    report=world_plan(cfg);one,two=report['scenes']
    assert one['rendered']['mara']['clothing']=='blue coat' and two['rendered']['mara']['clothing']=='red cloak'
    assert two['entry']['key']==two['exit']['key']=={'holder_id':'mara'}
    assert not any(card['entity_id']=='key' for card in two['properties']['entities'])
    harbor=next(card for card in two['properties']['entities'] if card['entity_id']=='harbor')
    assert harbor['visible'] is False and harbor['traits']['architecture']=='stone lighthouse'
    assert report['semantic_visual_review'] is False and report['paid_calls']==0
    assert original.model_dump(mode='json')==before


def test_after_scene_and_explicit_null_survive_roundtrip():
    raw=config().model_dump(mode='json');event=raw['world_state']['scenes'][1]['transitions'][0]
    event['moment']='after_scene';event['entity_id']='key';event['patch']={'holder_id':None,'location_id':'harbor'}
    report=world_plan(StoryConfig.model_validate(json.loads(json.dumps(raw))))
    two=report['scenes'][1]
    assert two['rendered']['key']=={'holder_id':'mara'}
    assert two['exit']['key']=={'holder_id':None,'location_id':'harbor'}
    assert two['exit']['mara']['clothing']=='blue coat'


@pytest.mark.parametrize('corruption',['source','span','overspan','quote','missing_entity','bad_kind','unavailable','no_change','adapted'])
def test_invalid_transition_or_source_fails_before_production(corruption):
    raw=config().model_dump(mode='json');world=raw['world_state'];event=world['scenes'][1]['transitions'][0]
    if corruption=='source':event['evidence']['source_sha256']='0'*64
    if corruption=='span':event['evidence']['end']-=1
    if corruption=='overspan':event['evidence']['end']+=1000
    if corruption=='quote':event['evidence']['quote']='другая цитата'
    if corruption=='missing_entity':event['entity_id']='unknown'
    if corruption=='bad_kind':event['patch']={'holder_id':'mara'}
    if corruption=='unavailable':event['patch']={'available':False}
    if corruption=='no_change':event['patch']={'clothing':'blue coat'}
    if corruption=='adapted':raw['adapt_script']=True
    from autotube.story import preflight_story
    if corruption=='adapted':
        with pytest.raises(ValueError,match='без автоматической переписи'):StoryConfig.model_validate(raw)
        return
    cfg=StoryConfig.model_validate(raw)
    with pytest.raises(ValueError):world_plan(cfg)
    assert preflight_story(cfg)['ok'] is False


def test_unicode_evidence_rejects_python_slice_clamping():
    raw=config().model_dump(mode='json');source='🌧️ '+raw['story_blocks'][1]['text'];raw['story_blocks'][1]['text']=source
    raw['script_text']='\n\n'.join(block['text'] for block in raw['story_blocks'])
    proof=raw['world_state']['scenes'][1]['transitions'][0]['evidence']
    proof.update(source_sha256=hashlib.sha256(source.encode()).hexdigest(),start=0,end=len(source)+1,quote=source)
    with pytest.raises(ValueError,match='Цитата перехода'):world_plan(StoryConfig.model_validate(raw))
    proof['end']=len(source)
    assert world_plan(StoryConfig.model_validate(raw))['scenes'][1]['rendered']['mara']['clothing']=='red cloak'


def test_card_and_world_revision_metadata_do_not_change_actual_scene_properties():
    cfg=config();before=world_plan(cfg)
    raw=cfg.model_dump(mode='json');raw['world_state']['version']=12;raw['world_state']['entities'][0]['version']=9
    after=world_plan(StoryConfig.model_validate(raw))
    assert [s['properties_sha256'] for s in before['scenes']]==[s['properties_sha256'] for s in after['scenes']]
    scenes=[{'block_id':b.block_id,'narration':b.text,'visual_prompt':b.visual_prompt,'motion_prompt':'Water ripples.'} for b in cfg.story_blocks]
    apply_world_scenes(cfg,scenes)
    from studio.story_visual_review import _intents
    for i,block in enumerate(cfg.story_blocks):
        assert scenes[i]['visual_prompt']==_intents(cfg,block,i,None)['image']['prompt']
        assert scenes[i]['reference_base_visual_prompt']==block.visual_prompt
        assert scenes[i]['narration']==block.text


def test_actual_reference_bytes_are_pinned_before_any_voice_and_all_scene_prices_include_them(tmp_path,monkeypatch):
    from PIL import Image
    from studio.runtime import JobContext
    from autotube import story
    reference=tmp_path/'mara.png';Image.new('RGB',(256,256),'#345678').save(reference)
    digest=hashlib.sha256(reference.read_bytes()).hexdigest()
    raw=config().model_dump(mode='json');raw['image_provider']='fal';raw['image_model']='fal-ai/nano-banana-pro'
    raw['world_state']['entities'][0]['references']=[{'id':'portrait','asset_id':'mara','sha256':digest,'version':2}]
    cfg=StoryConfig.model_validate(raw);effective=effective_world_config(cfg)
    assert cfg.visual_references==[] and len(effective.visual_references)==1
    assert effective.visual_references[0].block_ids==['arrival','storm']
    from studio.visual_references import reference_counts_by_scene
    assert reference_counts_by_scene(effective)=={'arrival':1,'storm':1}
    from autotube.story_budget import estimate_story
    assert estimate_story(cfg)==estimate_story(effective)
    Image.new('RGB',(256,256),'#abcdef').save(reference)
    ctx=JobContext(tmp_path,'changed-reference',lambda _:{'category':'image','path':str(reference),'hash':digest},lambda:False,lambda *_:None)
    def forbidden(*_args,**_kwargs):pytest.fail('Stale world reference reached speech/preparation')
    monkeypatch.setattr(story,'_prepare_script',forbidden)
    with pytest.raises(ValueError,match='Pinned visual reference changed'):
        story.run_story(cfg,tmp_path/'render',ctx)


def test_unpinned_manual_alias_cannot_suppress_pinned_world_digest():
    raw=config().model_dump(mode='json');raw['image_provider']='openai'
    raw['visual_references']=[{'asset_id':'portrait','role':'character'}]
    raw['world_state']['entities'][0]['references']=[{'id':'face','asset_id':'portrait','sha256':'a'*64}]
    cfg=StoryConfig.model_validate(raw);effective=effective_world_config(cfg)
    assert cfg.visual_references[0].sha256 is None
    assert len(effective.visual_references)==1 and effective.visual_references[0].sha256=='a'*64
    raw['visual_references'][0]['sha256']='b'*64
    with pytest.raises(ValueError,match='разные SHA'):effective_world_config(StoryConfig.model_validate(raw))


@pytest.mark.integration
def test_real_render_and_changed_state_reuse_all_voice_but_only_unaffected_image(tmp_path,monkeypatch):
    from autotube import story,illustrations
    from studio.runtime import JobContext
    from studio.media import probe
    cfg=config().model_copy(update={'animation_provider':'demo','animated_scene_count':2,'clip_seconds':3});captured=[];original=illustrations.render_illustration
    def track(*args,**kwargs):captured.append(args[0]);return original(*args,**kwargs)
    monkeypatch.setattr(illustrations,'render_illustration',track)
    def context(name):return JobContext(tmp_path,name,lambda _:None,lambda:False,lambda *_:None)
    result=story.run_story(cfg,tmp_path/'jobs/first',context('first'))
    media=probe(tmp_path/'jobs/first/output.mp4');assert media['has_audio'] and media['duration']>3
    assert len(captured)==2 and 'blue coat' in captured[0] and 'red cloak' in captured[1]
    assert [row['source_narration'] for row in result['plan']['scenes']]==[b.text for b in cfg.story_blocks]
    report=json.loads((tmp_path/'jobs/first/world-state.json').read_text());assert not report['semantic_visual_review']
    raw=cfg.model_dump(mode='json');raw['world_state']['scenes'][1]['transitions'][0]['patch']['clothing']='crimson cloak'
    new=StoryConfig.model_validate(raw);captured.clear()
    changed=story.run_story(new,tmp_path/'jobs/changed',context('changed'))
    assert changed['cache_hits']['audio']==2 and changed['cache_hits']['images']==1
    assert changed['cache_hits']['motion']==1
    assert len(captured)==1 and 'crimson cloak' in captured[0]
    oldscenes=result['plan']['scenes'];newscenes=changed['plan']['scenes']
    assert [s['voice']['sha256'] for s in oldscenes]==[s['voice']['sha256'] for s in newscenes]
    assert oldscenes[0]['image']['sha256']==newscenes[0]['image']['sha256']
    assert oldscenes[1]['image']['cache_key']!=newscenes[1]['image']['cache_key']
    def forbidden(*_args,**_kwargs):pytest.fail('cache_only generated media')
    monkeypatch.setattr(illustrations,'render_illustration',forbidden);monkeypatch.setattr(story,'_local_speech',forbidden)
    rebuilt=story.run_story(new.model_copy(update={'generation_policy':'cache_only','subtitles':False}),tmp_path/'jobs/rebuilt',context('rebuilt'))
    assert rebuilt['cache_hits']['audio']==rebuilt['cache_hits']['images']==2
    assert rebuilt['cache_hits']['motion']==2
    assert probe(tmp_path/'jobs/rebuilt/output.mp4')['has_audio']


@pytest.mark.integration
def test_world_portrait_reaches_real_edit_request_with_scene_state_and_no_invented_lock(tmp_path,monkeypatch):
    import base64
    import io
    from datetime import datetime,timezone
    import httpx
    from PIL import Image
    import studio.openai_images as adapter
    from autotube.story import run_story
    from studio.runtime import JobContext
    from studio.media import probe
    monkeypatch.setenv('OPENAI_API_KEY','offline-world-fixture')
    reference=tmp_path/'portrait.png';Image.new('RGB',(256,256),'#6789ab').save(reference)
    digest=hashlib.sha256(reference.read_bytes()).hexdigest();calls=[]
    def transport(request):
        assert request.url=='https://api.openai.com/v1/images/edits'
        assert reference.read_bytes() in request.content
        assert b'Declared scene world state' in request.content and b'stone lighthouse' in request.content
        assert b'blue coat' in request.content if not calls else b'red cloak' in request.content
        assert b'face_lock' not in request.content and b'character_lock' not in request.content
        calls.append(request)
        data=io.BytesIO();Image.new('RGB',(256,256),'#345678' if len(calls)==1 else '#ab3456').save(data,format='PNG')
        return httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(data.getvalue()).decode()}]})
    actual=adapter.generate_openai_image
    monkeypatch.setattr(adapter,'generate_openai_image',lambda *args,**kw:actual(*args,**kw,transport=httpx.MockTransport(transport)))
    raw=config().model_dump(mode='json');raw.update(image_provider='openai',text_provider='local_rules',paid_generation_approved=True,image_width=256,image_height=256,
        openai_image={'request_cost_usd':.1,'full_cost_allowance_confirmed':True,'price_verified_at':datetime.now(timezone.utc).isoformat()})
    raw['world_state']['entities'][0]['references']=[{'id':'portrait','asset_id':'portrait','sha256':digest}]
    cfg=StoryConfig.model_validate(raw)
    cfg.openai_image.allowance_scope=adapter.image_allowance_scope(cfg.openai_image,width=256,height=256,reference_sha256=[digest],max_reference_count=1)
    ctx=JobContext(tmp_path,'world-reference',lambda _:{'id':'portrait','category':'image','path':str(reference),'hash':digest},lambda:False,lambda *_:None)
    result=run_story(cfg,tmp_path/'output',ctx)
    assert len(calls)==2 and probe(tmp_path/'output/output.mp4')['has_audio']
    assert all(scene['image']['reference_conditioning_applied'] for scene in result['plan']['scenes'])
    assert all(scene['image']['actual_provider']['reference_sha256']==[digest] for scene in result['plan']['scenes'])
    assert json.loads((tmp_path/'output/world-state.json').read_text())['semantic_visual_review'] is False


def test_preview_api_rejects_changed_provenance_without_generation(tmp_path):
    from fastapi.testclient import TestClient
    from studio.api import create_app
    client=TestClient(create_app(tmp_path));payload=config().model_dump(mode='json')
    response=client.post('/api/story/world/preview',json=payload,headers={'X-Felinema':'1'})
    assert response.status_code==200,response.text
    assert response.json()['reference_bytes_checked'] and response.json()['paid_calls']==0
    payload['world_state']['scenes'][1]['transitions'][0]['evidence']['start']=1
    rejected=client.post('/api/story/world/preview',json=payload,headers={'X-Felinema':'1'})
    assert rejected.status_code==400,rejected.text
    assert not list(tmp_path.rglob('output.mp4'))
