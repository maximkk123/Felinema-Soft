"""Real image identity/scoping checks; no network or AI generation occurs."""
import hashlib
import json
from pathlib import Path

from PIL import Image
import pytest

from autotube.config import Channel,Production
from autotube.models import StoryConfig
from autotube.service import AutoTubeService
from studio.runtime import JobContext
from studio.store import Store
from studio.visual_references import resolve_visual_references,references_for_scene,snapshot_reference_bindings,visual_reference_preflight,max_visual_references_per_scene


def assets_at(root):
    store=Store(root)
    for n,color in enumerate(['#703020','#205080','#208040']):
        path=root/f'ref-{n}.png';Image.new('RGB',(64,48),color).save(path)
        store.add_asset({'id':f'a{n}','name':f'Image {n}','path':str(path),'hash':hashlib.sha256(path.read_bytes()).hexdigest(),'category':'image','metadata':{'type':'image','width':64,'height':48}})
    return store


def context(root,store):
    return JobContext(root,'refs',store.asset,lambda:False,lambda *_:None)


def config(refs,**changes):
    return StoryConfig(image_provider='fal',image_model='fal-ai/nano-banana-pro',generation_count=2,visual_references=refs,**changes)


def test_real_reference_roles_scopes_versions_and_hashes(tmp_path):
    store=assets_at(tmp_path);ctx=context(tmp_path,store)
    cfg=config([{'asset_id':'a0','role':'style','version':2},{'asset_id':'a1','role':'character','label':'Fenix','version':4},{'asset_id':'a2','role':'location','block_ids':['scene-002']}],character_lock=True)
    resolved=resolve_visual_references(cfg,ctx)
    first=references_for_scene(resolved,'scene-001',True)
    second=references_for_scene(resolved,'scene-002',True)
    assert len(first['paths'])==2 and len(second['paths'])==3
    assert first['identity'][0]['version']==2 and first['identity'][1]['version']==4
    assert first['identity'][1]['sha256']==store.asset('a1')['hash']
    assert all(isinstance(path,Path) and path.is_file() for path in second['paths'])
    assert 'Character continuity is explicitly locked' in first['prompt']
    assert 'Reference image 3 (location' in second['prompt']
    assert all('path' not in item for item in first['identity'])
    changed=config([{'asset_id':'a0','role':'style','version':3}])
    assert references_for_scene(resolve_visual_references(changed,ctx),'scene-001')['identity']!=first['identity']


def test_changed_pinned_or_imported_bytes_block_before_execution(tmp_path):
    store=assets_at(tmp_path);ctx=context(tmp_path,store)
    bindings=snapshot_reference_bindings([{'asset_id':'a0','role':'character'}],store.asset)
    Image.new('RGB',(64,48),'#ffffff').save(store.asset('a0')['path'])
    with pytest.raises(ValueError,match='Pinned visual reference changed'):
        resolve_visual_references(config(bindings),ctx)
    with pytest.raises(ValueError,match='Imported reference bytes changed'):
        resolve_visual_references(config([{'asset_id':'a0'}]),ctx)


@pytest.mark.parametrize('provider,model',[('demo','fal-ai/nano-banana-pro'),('assets','fal-ai/nano-banana-pro'),('fal','fal-ai/flux/schnell')])
def test_unsupported_conditioning_is_not_silently_ignored(tmp_path,provider,model):
    store=assets_at(tmp_path)
    cfg=config([{'asset_id':'a0'}]).model_copy(update={'image_provider':provider,'image_model':model})
    with pytest.raises(ValueError,match='cannot receive visual references'):
        resolve_visual_references(cfg,context(tmp_path,store))


def test_character_lock_requires_character_and_every_scene_scope(tmp_path):
    store=assets_at(tmp_path);ctx=context(tmp_path,store)
    with pytest.raises(ValueError,match='explicitly selected character'):
        resolve_visual_references(config([{'asset_id':'a0'}],character_lock=True),ctx)
    with pytest.raises(ValueError,match='no applicable character reference.*scene-002'):
        resolve_visual_references(config([{'asset_id':'a0','role':'character','block_ids':['scene-001']}],character_lock=True),ctx)
    with pytest.raises(ValueError,match='no-characters mode'):
        resolve_visual_references(config([{'asset_id':'a0','role':'character'}],character_lock=True,character_mode='none'),ctx)
    with pytest.raises(ValueError,match='unknown story block'):
        resolve_visual_references(config([{'asset_id':'a0','block_ids':['scene-999']}]),ctx)


def test_object_and_composition_have_distinct_conditioning_and_cache_identity(tmp_path):
    store=assets_at(tmp_path);ctx=context(tmp_path,store)
    cfg=config([{'asset_id':'a0','role':'object','label':'Brass astrolabe'}, {'asset_id':'a1','role':'composition','block_ids':['scene-002']}],character_mode='none')
    resolved=resolve_visual_references(cfg,ctx)
    first=references_for_scene(resolved,'scene-001')
    second=references_for_scene(resolved,'scene-002')
    assert len(first['paths'])==1 and len(second['paths'])==2
    assert 'object design, material, shape' in first['prompt']
    assert 'spatial layout, framing, camera angle' in second['prompt']
    assert 'do not copy object or character identity' in second['prompt']
    assert second['identity'][1]['role']=='composition'
    assert first['identity'][0]['role']=='object'
    changed=config([{'asset_id':'a0','role':'composition'}],character_mode='none')
    assert references_for_scene(resolve_visual_references(changed,ctx),'scene-001')['identity']!=first['identity']
    with pytest.raises(ValueError,match='cannot receive visual references'):
        resolve_visual_references(cfg.model_copy(update={'image_model':'fal-ai/flux/schnell'}),ctx)


def test_twenty_scoped_openai_bindings_are_checked_per_scene_not_per_profile(tmp_path):
    store=Store(tmp_path);refs=[]
    for index in range(20):
        path=tmp_path/f'ref-{index}.png';Image.new('RGB',(48,48),(index*10,40,120)).save(path)
        ident=f'ref-{index}'
        store.add_asset({'id':ident,'name':path.name,'path':str(path),'hash':hashlib.sha256(path.read_bytes()).hexdigest(),'category':'image','metadata':{'type':'image'}})
        refs.append({'asset_id':ident,'role':'object','block_ids':['scene-001' if index<10 else 'scene-002']})
    cfg=config(refs).model_copy(update={'image_provider':'openai'})
    assert visual_reference_preflight(cfg)==[] and max_visual_references_per_scene(cfg)==10
    resolved=resolve_visual_references(cfg,context(tmp_path,store))
    assert len(resolved)==20
    assert len(references_for_scene(resolved,'scene-001')['paths'])==10
    assert len(references_for_scene(resolved,'scene-002')['paths'])==10
    for ref in cfg.visual_references:ref.block_ids=[]
    assert '16 reference images per request' in visual_reference_preflight(cfg)[0]
    ctx=context(tmp_path,store)
    ctx.asset=lambda _:pytest.fail('Capability errors must precede reference asset lookup')
    with pytest.raises(ValueError,match='16 reference images per request'):resolve_visual_references(cfg,ctx)


def test_nano_edit_scope_requires_a_reference_for_each_block_before_assets(tmp_path):
    cfg=config([{'asset_id':'missing','block_ids':['scene-001']}]).model_copy(update={'image_model':'fal-ai/nano-banana-pro/edit'})
    ctx=JobContext(tmp_path,'preflight',lambda _:pytest.fail('No asset lookup before capability check'),lambda:False,lambda *_:None)
    with pytest.raises(ValueError,match='at least one reference.*scene-002'):resolve_visual_references(cfg,ctx)


def test_fal_reference_format_is_rejected_before_story_paid_stages(tmp_path):
    from studio.providers import ProviderError
    store=assets_at(tmp_path)
    path=tmp_path/'bad.gif';Image.new('RGB',(48,48),'blue').save(path)
    store.add_asset({'id':'gif','name':path.name,'path':str(path),'category':'image','hash':hashlib.sha256(path.read_bytes()).hexdigest(),'metadata':{'type':'image'}})
    cfg=config([{'asset_id':'a0'},{'asset_id':'gif'}])
    with pytest.raises(ProviderError,match='неподдерживаемый формат'):resolve_visual_references(cfg,context(tmp_path,store))


def test_channel_reference_snapshots_are_independent_and_started_jobs_immutable(tmp_path):
    store=assets_at(tmp_path)
    service=AutoTubeService(tmp_path,store.enqueue,store.jobs,store.job)
    current=service.config()
    current.channels=[Channel(id='one',production=Production(story=config([{'asset_id':'a0','role':'style'}]).model_dump())),Channel(id='two',production=Production(story=config([{'asset_id':'a1','role':'character'}]).model_dump()))]
    service.save_config(current.model_dump())
    snapshots=[]
    for channel in ['one','two']:
        effective,_=service.channel_config(channel)
        episode=service._insert_episode(channel,'test:reference-snapshot','custom',effective,effective.production)
        snapshots.append((episode,json.loads(episode['config'])['production']['story']['visual_references']))
    assert snapshots[0][1][0]['sha256']==store.asset('a0')['hash']
    assert snapshots[1][1][0]['sha256']==store.asset('a1')['hash']
    assert all(channel.production.story['visual_references'][0]['sha256'] is None for channel in service.config().channels)
    first=snapshots[0][0];service._update(first['id'],state='running',attempts=1)
    service.save_channel({'production':Production(story=config([{'asset_id':'a2','role':'location'}]).model_dump()).model_dump()},'one')
    Image.new('RGB',(64,48),'#aabbcc').save(store.asset('a2')['path'])
    effective,_=service.channel_config('one')
    resumed=service._insert_episode('one','test:reference-snapshot','custom',effective,effective.production)
    assert resumed['config']==first['config']
    assert service.config().channels[1].production.story['visual_references'][0]['asset_id']=='a1'
