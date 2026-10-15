"""Scene cards use real saved files and safe media boundaries, never mock readiness."""
import hashlib
from io import BytesIO
import json
from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from autotube.models import StoryBlock, StoryConfig
from studio.api import create_app
from studio.cloud import BudgetLedger
from studio.runtime import atomic_json
from studio.story_editor import scene_cards


def hashfile(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


@pytest.fixture
def project(tmp_path):
    app = create_app(tmp_path)
    store = app.state.store
    config = StoryConfig(script_text='First complete sentence. Second complete sentence.', generation_count=2,
                         seed=73).model_dump()
    job = store.enqueue({'mode': 'story', 'kind': 'automatic', 'config': config})
    root = tmp_path/'jobs'/job['id'];root.mkdir()
    image = tmp_path/'cache'/'story'/'image'/'test-key'/'image.png';image.parent.mkdir(parents=True)
    Image.new('RGB',(32,24),'#d47543').save(image)
    atomic_json(image.parent/'manifest.json',{'seed':191,'files':{'image.png':hashfile(image)}})
    rows = [dict(id=f'scene-{i+1:03d}',block_id=f'block-{i+1}',heading=f'Scene {i+1}',narration=text,
                 visual_prompt=f'Image {i+1}',motion_prompt='Move',duration=2.4,start=i*2.4,end=(i+1)*2.4,
                 image={'path':str(image),'sha256':hashfile(image),'width':32,'height':24,'cache_key':'test-key'},
                 voice={},clips=[],status='rendered',motion_validation_status='procedural_demo')
            for i,text in enumerate(['First complete sentence.','Second complete sentence.'])]
    atomic_json(root/'blocks.json',{'scenes':rows,'status':'rendered_and_decoded'})
    return app,job,root,image,rows


def test_cards_preserve_full_text_seeds_and_local_media_without_creating_ledger(project):
    app,job,root,image,rows=project
    report=scene_cards(app.state.data_dir,app.state.store,job['id'])
    assert [b['text'] for b in report['authored_blocks']]==[r['narration'] for r in rows]
    assert report['authored_blocks'][0]['image_seed']==191
    assert report['authored_blocks'][1]['motion_seed']==1073
    assert report['scenes'][0]['duration']==2.4
    assert str(app.state.data_dir) not in json.dumps(report)
    assert not (app.state.data_dir/'provider-ledger.sqlite3').exists()
    with TestClient(app) as client:
        response=client.get(report['scenes'][0]['image']['url'],headers={'Range':'bytes=0-15'})
        assert response.status_code==206
        assert response.content==image.read_bytes()[:16]


def test_saved_media_checksum_and_exact_block_boundary(project):
    app,job,root,image,rows=project
    with TestClient(app) as client:
        report=client.get(f"/api/story/jobs/{job['id']}/scenes").json()
        url=report['scenes'][0]['image']['url']
        image.write_bytes(b'changed, not original saved media')
        assert client.get(url).status_code==400
        assert client.get(url.replace('block-1','no-such-block')).status_code==404
        assert client.get(url.replace('/image/0','/image/1')).status_code==404
        assert client.get(url.replace('/image/0','/config/0')).status_code==404


def test_scene_record_cannot_expose_arbitrary_files(project,tmp_path):
    app,job,root,image,rows=project
    private=tmp_path/'private.png';private.write_bytes(b'private')
    rows[0]['image'].update(path=str(private),sha256=hashfile(private))
    atomic_json(root/'blocks.json',{'scenes':rows})
    with TestClient(app) as client:
        report=client.get(f"/api/story/jobs/{job['id']}/scenes").json()
        assert report['scenes'][0]['image'] is None
        assert client.get(f"/api/story/jobs/{job['id']}/scenes/block-1/media/image/0").status_code==400


def test_scene_record_cannot_follow_cache_symlink(project,tmp_path):
    app,job,root,image,rows=project
    private=tmp_path/'outside.png';image.rename(private);image.symlink_to(private)
    with TestClient(app) as client:
        assert client.get(f"/api/story/jobs/{job['id']}/scenes/block-1/media/image/0").status_code==400


def test_scene_cost_separates_reservations_from_confirmed_shared_costs(project):
    app,job,root,image,rows=project
    ledger=BudgetLedger(app.state.data_dir)
    operation,_=ledger.reserve(request_hash='one-image',job_id=job['id'],scene_id='scene-001',stage='image',provider='test',model='test',endpoint='test',amount_usd=.2,budget_usd=2)
    ledger.update(operation['operation_id'],status='downloaded',output_hash=hashfile(image))
    ledger.reserve(request_hash='script',job_id=job['id'],scene_id=None,stage='script',provider='test',model='test',endpoint='test',amount_usd=.1,budget_usd=2)
    report=scene_cards(app.state.data_dir,app.state.store,job['id'])
    assert report['scenes'][0]['cost']['confirmed_usd']==0
    assert report['scenes'][0]['cost']['unconfirmed_reserved_usd']==.2
    assert report['scenes'][1]['cost']['operation_count']==0 # same image is charged once
    assert report['unallocated_cost']['unconfirmed_reserved_usd']==.1
    assert report['cost']['billing_reconciled'] is False


def test_empty_failed_story_has_no_fake_ready_scene(project):
    app,job,root,image,rows=project
    (root/'blocks.json').unlink()
    app.state.store.finish_job(job['id'],'failed',error='Missing key')
    report=scene_cards(app.state.data_dir,app.state.store,job['id'])
    assert report['scenes']==[] and report['job_status']=='failed' and report['status']=='pending'


def test_cache_only_enqueue_does_not_require_paid_generation_price_or_key(tmp_path,monkeypatch):
    app=create_app(tmp_path)
    from autotube import story
    monkeypatch.setattr(story,'estimate_story',lambda *args,**kwargs:{'within_budget':False,'prices_verified':False})
    monkeypatch.setattr(story,'preflight_story',lambda config,**kwargs:{'ok':True,'errors':[],'warnings':[]})
    config=StoryConfig(script_text='Complete narration.',generation_count=1,generation_policy='cache_only').model_dump()
    with TestClient(app,headers={'X-Felinema':'1'}) as client:
        response=client.post('/api/story/run',json=config)
        assert response.status_code==200,response.text
        assert response.json()['config']['generation_policy']=='cache_only'
        config['generation_policy']='allow'
        assert client.post('/api/story/run',json=config).status_code==400


def test_block_revision_and_seed_are_strict_bounded_fields():
    block=StoryBlock(block_id='b',text='Full text.',image_asset_id='uploaded')
    assert block.image_revision==0 and block.motion_seed is None
    for patch in ({'image_revision':-1},{'motion_revision':1.2},{'image_seed':-1},{'clip_asset_id':''}):
        with pytest.raises(ValueError):
            StoryBlock(block_id='b',text='Full text.',**patch)


def test_batch_hold_is_reserved_budget_not_an_api_request(project):
    app,job,root,image,rows=project
    ledger=BudgetLedger(app.state.data_dir)
    ledger.reserve_batch(request_hash='manual-variants',job_id=job['id'],scene_id='scene-001',amount_usd=.4,budget_usd=2)
    report=scene_cards(app.state.data_dir,app.state.store,job['id'])
    cost=report['scenes'][0]['cost']
    assert cost['operation_count']==0
    assert cost['batch_hold_count']==1
    assert cost['batch_reserved_usd']==cost['unconfirmed_reserved_usd']==.4
    ledger.release_batch_credit('manual-variants',job_id=job['id'])
    cost=scene_cards(app.state.data_dir,app.state.store,job['id'])['scenes'][0]['cost']
    assert cost['batch_reserved_usd']==0 and cost['operation_count']==0


def test_story_caption_editor_restores_narration_time_without_hook(project):
    app,job,root,image,rows=project
    text=' '.join(row['narration'] for row in rows)
    atomic_json(root/'script.json',{'narration_script':text})
    original=[{'start':0,'end':2.4,'text':rows[0]['narration'],'words':[]},
              {'start':2.4,'end':4.8,'text':rows[1]['narration'],'words':[]}]
    shift=3
    shifted=[{'start':0,'end':shift,'text':'Explicit separate hook'}]+[{**cue,'start':cue['start']+shift,'end':cue['end']+shift} for cue in original]
    atomic_json(root/'subtitle_cues.json',{'text_source':'narration_script_plus_explicit_hook','cues':shifted})
    atomic_json(root/'hook.json',{'time_map':{'prefix_seconds':shift}})
    (root/'narration.wav').write_bytes(b'file-presence fixture; renderer audio tested separately')
    with TestClient(app) as client:
        response=client.get(f"/api/story/jobs/{job['id']}/captions")
        assert response.status_code==200,response.text
        report=response.json()
        assert [cue['text'] for cue in report['cues']]==[cue['text'] for cue in original]
        assert [value for cue in report['cues'] for value in (cue['start'],cue['end'])]==pytest.approx([0,2.4,2.4,4.8],abs=1e-10)
        assert all(cue['words']==[] for cue in report['cues'])
        assert report['time_basis']=='narration'
        assert report['hook_prefix_removed_seconds']==3
        assert report['audio_url'].endswith('/narration.wav')
        shifted.pop()
        atomic_json(root/'subtitle_cues.json',{'text_source':'narration_script_plus_explicit_hook','cues':shifted})
        rejected=client.get(f"/api/story/jobs/{job['id']}/captions")
        assert rejected.status_code==400 and 'полностью совпадать' in rejected.json()['detail']


def test_nested_autotube_cache_only_stops_before_editorial_episode_or_enqueue(tmp_path,monkeypatch):
    from autotube.service import AutoTubeService
    from autotube.workflows import Workflow
    calls=[]
    def forbidden(*args,**kwargs):
        calls.append('forbidden')
        raise AssertionError('cache-only must never enter AutoTube generation pipeline')
    app=create_app(tmp_path)
    monkeypatch.setattr(Workflow,'review',forbidden)
    monkeypatch.setattr(Workflow,'generated_script',forbidden)
    monkeypatch.setattr(AutoTubeService,'_insert_episode',forbidden)
    monkeypatch.setattr(AutoTubeService,'_dispatch',forbidden)
    monkeypatch.setattr(app.state.store,'enqueue',forbidden)
    with TestClient(app,headers={'X-Felinema':'1'}) as client:
        response=client.post('/api/autotube/story/start',json={'config':{'generation_policy':'cache_only'}})
        assert response.status_code==422,response.text
        assert 'не запускал' in response.json()['detail']
        assert client.get('/api/jobs').json()==[]
    assert calls==[]


def test_scene_cards_read_during_fresh_ledger_initialization(project):
    import sqlite3
    app,job,root,image,rows=project
    ledger=app.state.data_dir/'provider-ledger.sqlite3'
    sqlite3.connect(ledger).close() # real empty file before schema creation
    with TestClient(app) as client:
        response=client.get(f"/api/story/jobs/{job['id']}/scenes")
        assert response.status_code==200,response.text
        assert len(response.json()['scenes'])==2
        assert response.json()['cost']['operation_count']==0
    with sqlite3.connect(ledger) as db:
        assert db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()==[]


def test_caption_editor_keeps_spoken_timing_separate_from_translated_display(project):
    app,job,root,image,rows=project
    original_config={**job["config"],"language_profile":{"script_language":"ru","voice_locale":"en-US","subtitle_language":"ar","packaging_language":"de"}}
    with app.state.store.connection(write=True) as db:
        db.execute("UPDATE jobs SET config=? WHERE id=?",(json.dumps(original_config),job["id"]))
    atomic_json(root/"script.json",{"narration_script":"Исходный сценарий на другом языке."})
    spoken=[{"start":0,"end":2.4,"text":rows[0]["narration"]},{"start":2.4,"end":4.8,"text":rows[1]["narration"]}]
    displayed=[{**cue,"text":text} for cue,text in zip(spoken,["الجملة الأولى كاملة.","الجملة الثانية كاملة."])]
    atomic_json(root/"spoken-cues.json",{"cues":spoken,"language":"en-US"})
    atomic_json(root/"subtitle_cues.json",{"cues":displayed,"text_source":"narration_script"})
    (root/"narration.wav").write_bytes(b'presence fixture; multilingual rendered audio verified separately')
    with TestClient(app) as client:
        response=client.get(f"/api/story/jobs/{job['id']}/captions")
        assert response.status_code==200,response.text
        value=response.json()
        assert value["cues"]==spoken
        assert value["display_cues"]==displayed
        assert value["languages"]["voice_locale"]=="en-US"
        assert value["languages"]["subtitle_language"]=="ar"
        atomic_json(root/"spoken-cues.json",{"cues":spoken[:1]})
        assert client.get(f"/api/story/jobs/{job['id']}/captions").status_code==400
