"""v1 snapshot compatibility and actual long/short subtitle delivery overrides."""
import json
from pathlib import Path
from uuid import uuid4
import zipfile

import httpx
import pytest
from fastapi.testclient import TestClient

from autotube.config import Production
from autotube.models import StoryConfig
from autotube.service import AutoTubeService
from autotube.story import run_story, _completed_story_identity
from scripts.verify_content_languages import settings
from studio.creative_policies import assert_effective_snapshot, resolve_creative, resolve_layer
from studio.runtime import JobContext, atomic_json
from studio.story_subtitle_delivery import StorySubtitleDelivery
from test_story_subtitle_delivery_v7 import read, streams, hashes


def legacy():
    saved=read(Path(__file__).parent/'fixtures/creative-delivery-v1.json')
    return saved,StoryConfig.model_validate(saved['config'])


def test_literal_v1_snapshot_identity_survives_and_v2_binds_new_field():
    saved,config=legacy();before=config.creative_selection.snapshot.model_dump()
    assert_effective_snapshot(config)
    assert config.creative_selection.snapshot.version==1
    assert config.creative_selection.snapshot.model_dump()==before
    from studio.story_completion import legacy_identity
    assert legacy_identity(config)==saved['completion_identity']
    assert _completed_story_identity(config)==_completed_story_identity(StoryConfig.model_validate_json(config.model_dump_json()))
    tampered=config.model_copy(update={'visual_style':'Changed legacy style'})
    with pytest.raises(ValueError,match='Замороженный'):assert_effective_snapshot(tampered)
    selected=resolve_layer(config,{'values':{'subtitle_delivery':{'spoken':{'embed':True},'display':{'files':['vtt']},'default_track':'spoken'}}},source='output_profile:short')
    assert selected.creative_selection.snapshot.version==2
    assert selected.creative_selection.snapshot.values['subtitle_delivery']==selected.subtitle_delivery.model_dump()
    assert_effective_snapshot(selected)
    selected.subtitle_delivery.default_track='none'
    with pytest.raises(ValueError,match='Замороженный'):assert_effective_snapshot(selected)
    assert config.creative_selection.snapshot.model_dump()==before


def test_delivery_pins_cannot_be_weakened_by_output_layer():
    config=settings()
    config.subtitle_delivery=StorySubtitleDelivery(spoken={'embed':True},default_track='spoken')
    raw=config.model_dump();value=raw['subtitle_delivery']
    raw['creative_selection']={'policies':{'subtitle_delivery':{'mode':'pinned','value':value}}}
    config=resolve_creative(StoryConfig.model_validate(raw))
    with pytest.raises(ValueError,match='конфликт'):
        resolve_layer(config,{'values':{'subtitle_delivery':None},'policies':{'subtitle_delivery':{'mode':'pinned','value':None}}},source='output_profile:long')
    retained=resolve_layer(config,{'values':{'subtitle_delivery':None}},source='output_profile:long')
    assert retained.subtitle_delivery.model_dump()==value
    assert_effective_snapshot(retained)


@pytest.mark.integration
def test_v1_profile_file_is_not_overwritten_before_completed_replay(tmp_path,monkeypatch):
    from studio import creative_policies
    from autotube import story
    _,original=legacy()
    config=original.model_copy(deep=True)
    config.creative_selection.snapshot=None
    ctx=JobContext(tmp_path/'data','legacy-unfrozen',lambda _:None,lambda:False,lambda *_:None)
    output=tmp_path/'output'
    # Emulate only the historical finite resolver output. Actual speech, video,
    # completion hashes and restore validation remain the production pipeline.
    with monkeypatch.context() as before:
        before.setattr(creative_policies,'resolve_creative',lambda *_:original)
        run_story(config,output,ctx)
    saved={name:(output/name).read_bytes() for name in ['production.json','creative-profile.json','completion.json','output.mp4']}
    assert read(output/'creative-profile.json')['version']==1
    assert creative_policies.resolve_creative(config).creative_selection.snapshot.version==2
    def forbidden(*args,**kwargs):pytest.fail('Compatible completed v1 media must not be regenerated')
    monkeypatch.setattr(story,'_run_story_impl',forbidden)
    reused=run_story(config,output,ctx)
    assert reused['completed_result_reused'] and reused['paid_api_calls']==0
    assert saved=={name:(output/name).read_bytes() for name in saved}


@pytest.mark.integration
def test_mixed_channel_payloads_match_profiles_and_cache_only_media(tmp_path,monkeypatch):
    from autotube import story,illustrations,local_animation
    from autotube.novelty_catalog import connect
    def forbidden(*args,**kwargs):pytest.fail('This local delivery scenario must not generate or send network requests')
    monkeypatch.setattr(httpx.Client,'send',forbidden)
    monkeypatch.setattr(httpx.AsyncClient,'send',forbidden)
    service=AutoTubeService(tmp_path/'data',forbidden,lambda:[],lambda _:None)
    config=service.config();config.mode='live';config.editorial_review.enabled=False
    profiles={'short':{'values':{'subtitle_delivery':{'spoken':{'files':['vtt'],'embed':True},'display':{'files':[]},'default_track':'spoken'}}},
              'long':{'values':{'subtitle_delivery':{'spoken':{'files':['srt'],'embed':True},'display':{'files':['srt'],'embed':True},'default_track':'display'}}}}
    # The supplied multilingual excerpt has about four seconds of complete
    # speech; this test covers subtitle profiles/cache replay, not a ten-second minimum.
    production=Production(target_duration_seconds=1,story=settings().model_dump(),story_output_profiles=profiles)
    config.production=production;config.channels[0].production=production
    service.save_config(config.model_dump())
    rendered=[];receipts={};source_episode=None;owned_version=None
    try:
        for kind in ('short','long'):
            chosen=service._output_production(production,kind)
            quote=service.test_estimate('main',production=chosen,course=None)
            assert quote['estimated_usd']==0
            episode=service._insert_episode('main','manual:delivery-'+kind,kind,config,production)
            payload=service._payload(episode);effective=StoryConfig.model_validate(payload['config'])
            assert effective.subtitle_delivery.model_dump()==StorySubtitleDelivery.model_validate(profiles[kind]['values']['subtitle_delivery']).model_dump()
            assert quote['effective_story']['subtitle_delivery']==effective.subtitle_delivery.model_dump()
            assert effective.creative_selection.snapshot.version==2
            assert_effective_snapshot(effective)
            if kind=='long':
                effective.generation_policy='cache_only'
                monkeypatch.setattr(story,'_local_speech',forbidden)
                monkeypatch.setattr(illustrations,'render_illustration',forbidden)
                monkeypatch.setattr(local_animation,'procedural_animation',forbidden)
                monkeypatch.setattr('autotube.courses.reserve_story_plot',forbidden)
                # Profile routing creates a distinct queued episode. Its ID
                # cannot inherit another episode's owned originality receipt.
                with pytest.raises(ValueError,match='отсутствует originality'):
                    run_story(effective,tmp_path/'unowned-replay',JobContext(service.data_dir,'unowned-replay',lambda _:None,lambda:False,lambda *_:None))
                # Re-export the already rendered episode with the independently
                # resolved long delivery profile; this creates no new authority.
                effective=effective.model_copy(update={'episode_id':source_episode})
                assert_effective_snapshot(effective)
            output=tmp_path/kind
            result=run_story(effective,output,JobContext(service.data_dir,kind,lambda _:None,lambda:False,lambda *_:None))
            if kind=='short':
                source_episode=effective.episode_id
                with connect(service.data_dir) as db:
                    owned_version=db.execute("SELECT value FROM originality_state WHERE key='version'").fetchone()[0]
            else:
                assert read(output/'originality.json')['approval_scope']=='historical_assembly_only_no_new_owned_reservation'
                with connect(service.data_dir) as db:
                    assert db.execute("SELECT value FROM originality_state WHERE key='version'").fetchone()[0]==owned_version
                    assert [row[0] for row in db.execute('SELECT episode FROM story_reservations')]==[source_episode]
            rendered.append(result)
            tracks=[row for row in streams(output/'output.mp4') if row['codec_type']=='subtitle']
            assert len(tracks)==(1 if kind=='short' else 2)
            assert [row['disposition']['default'] for row in tracks]==([1] if kind=='short' else [0,1])
            receipts[kind]={'delivery':effective.subtitle_delivery.model_dump(),'snapshot_sha256':effective.creative_selection.snapshot.snapshot_sha256,'streams':tracks,'estimate_usd':quote['estimated_usd'],'cache_hits':result['cache_hits']}
        assert hashes(rendered[0])==hashes(rendered[1])
        assert rendered[1]['cache_hits']=={'audio':2,'images':2,'motion':2}
        assert service.config().channels[0].production.story_output_profiles==production.story_output_profiles
        atomic_json(tmp_path/'verification.json',{'scope':'short local technical fixtures for profile routing and historical re-export; not long-form content acceptance','profiles':receipts,'same_media_sha256':True,'paid_calls':0,'published':False})
    finally:service.close()


@pytest.mark.integration
def test_v1_completed_zip_retains_original_snapshot_and_rebuilds_as_explicit_v2(tmp_path,monkeypatch):
    from studio.api import create_app
    from studio.store import Store
    from studio.story_job_archives import ExportRequest,export_job,import_job_archive
    _,config=legacy()
    store=Store(tmp_path/'source');job=store.enqueue({'mode':'story','config':config.model_dump()})
    root=store.directory/'jobs'/job['id'];root.mkdir(parents=True)
    atomic_json(root/'config.json',{'mode':'story','kind':'automatic','config':config.model_dump(),'execution_context':{}})
    ctx=JobContext(store.directory,job['id'],store.asset,lambda:False,lambda *_:None)
    initial=run_story(config,root,ctx);store.finish_job(job['id'],'completed',result=initial)
    original_completion=(root/'completion.json').read_bytes()
    original_snapshot=config.creative_selection.snapshot.model_dump()
    assert run_story(config,root,ctx)['completed_result_reused']
    assert (root/'completion.json').read_bytes()==original_completion
    exported=export_job(store,job['id'],ExportRequest())
    archive=store.directory/'cache/story-archives/exports'/(exported['archive_id']+'.zip')
    with zipfile.ZipFile(archive) as bundle:
        frozen=json.loads(bundle.read('revision-config.json'))
        assert frozen['config']['creative_selection']['snapshot']==original_snapshot
    def forbidden(*args,**kwargs):pytest.fail('Legacy ZIP replay cannot request new media')
    monkeypatch.setattr('autotube.story._local_speech',forbidden)
    monkeypatch.setattr('autotube.illustrations.render_illustration',forbidden)
    monkeypatch.setattr('autotube.local_animation.procedural_animation',forbidden)
    app=create_app(tmp_path/'destination');destination=app.state.store
    imported=import_job_archive(destination,archive,expected_sha256=exported['sha256'],accept_external_history=True)['job']
    assert imported['config']['creative_selection']['snapshot']==original_snapshot
    evidence=destination.directory/'jobs'/imported['id']/'archive-evidence/revision-config.json'
    before=evidence.read_bytes()
    client=TestClient(app,headers={'X-Felinema':'1'})
    response=client.post(f'/api/story/jobs/{imported["id"]}/rebuild',json={'config':imported['config'],'request_id':str(uuid4())})
    assert response.status_code==200,response.text
    rebuilt=response.json();selected=StoryConfig.model_validate(rebuilt['config'])
    assert selected.creative_selection.snapshot.version==2
    result=run_story(selected,destination.directory/'jobs'/rebuilt['id'],JobContext(destination.directory,rebuilt['id'],destination.asset,lambda:False,lambda *_:None))
    assert result['cache_hits']=={'audio':2,'images':2,'motion':2} and hashes(result)==hashes(initial)
    assert evidence.read_bytes()==before and (root/'completion.json').read_bytes()==original_completion
