"""Real completed-media replay and exact legacy configuration binding."""
import copy
import hashlib
import json
from pathlib import Path
import shutil

import httpx
import pytest

from autotube.models import StoryConfig
from autotube.story import run_story, _completed_story_identity, _restore_completed_story, _hash
from scripts.verify_content_languages import settings
from studio.runtime import JobContext,atomic_json
from studio.story_completion import identity,legacy_identity,matches,VERSION


def read(path):return json.loads(path.read_text(encoding='utf-8'))
def sha(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def test_completion_numbers_are_stable_without_changing_paid_cache_hash():
    config=settings();loaded=StoryConfig.model_validate_json(config.model_dump_json())
    assert config.model_dump()==loaded.model_dump()
    assert legacy_identity(config)!=legacy_identity(loaded)
    assert identity(config)==identity(loaded)==_completed_story_identity(config)
    assert _hash({'value':1})!=_hash({'value':1.0})  # paid cache behavior is unchanged
    changed=loaded.model_copy(update={'clip_seconds':loaded.clip_seconds+.1})
    assert identity(config)!=identity(changed)
    operational=loaded.model_copy(update={'paid_generation_approved':True,'max_video_budget_usd':99,'generation_policy':'cache_only'})
    assert identity(config)==identity(operational)


def test_original_font_identity_is_distinct_from_requested_new_font():
    from types import SimpleNamespace
    config=settings();config.subtitle_style.font_asset='original-font'
    original=SimpleNamespace(identity='a'*64);replacement=SimpleNamespace(identity='b'*64)
    completion={'identity_version':VERSION,'identity':identity(config,original),'font_bundle_identity':original.identity}
    assert matches(config,completion,config.model_dump(),original)
    changed=config.model_copy(deep=True);changed.subtitle_style.font_asset='replacement-font'
    assert not matches(changed,completion,config.model_dump(),replacement)
    legacy={'identity':legacy_identity(config,original)}
    assert not matches(changed,legacy,config.model_dump(),replacement,original_font_identity=original.identity)
    with pytest.raises(ValueError,match='связана'):
        matches(config,{**completion,'font_bundle_identity':'c'*64},config.model_dump(),original)


@pytest.mark.integration
def test_actual_new_and_legacy_completion_reuse_and_proof_guards(tmp_path,monkeypatch):
    from autotube import story
    config=settings();root=tmp_path/'new';ctx=JobContext(tmp_path/'data','numeric',lambda _:None,lambda:False,lambda *_:None)
    run_story(config,root,ctx)
    completion=read(root/'completion.json');assert completion['identity_version']==VERSION
    names=['completion.json',completion['config_file'],'production.json','output.mp4','creative-profile.json']
    original={name:sha(root/name) for name in names}
    loaded=StoryConfig.model_validate_json(config.model_dump_json())
    def forbidden(*args,**kwargs):pytest.fail('Completed replay cannot generate or make HTTP calls')
    monkeypatch.setattr(story,'_run_story_impl',forbidden)
    monkeypatch.setattr(httpx.Client,'send',forbidden)
    monkeypatch.setattr(httpx.AsyncClient,'send',forbidden)
    result=run_story(loaded,root,ctx)
    assert result['completed_result_reused'] and result['paid_api_calls']==0
    assert original=={name:sha(root/name) for name in names}
    legacy=tmp_path/'legacy';shutil.copytree(root,legacy)
    receipt=copy.deepcopy(completion);receipt.pop('identity_version');receipt.pop('config_file');receipt['identity']=legacy_identity(config)
    atomic_json(legacy/'completion.json',receipt)
    assert receipt['identity']!=legacy_identity(loaded)
    before={name:sha(legacy/name) for name in ['completion.json','production.json','output.mp4']}
    result=run_story(loaded,legacy,ctx)
    assert result['completed_result_reused'] and result['paid_api_calls']==0
    assert before=={name:sha(legacy/name) for name in before}
    for damage in ['raw_config','numeric_spelling','unbound','unknown_version','v4_config_ref']:
        corrupted=tmp_path/damage;shutil.copytree(root if damage=='v4_config_ref' else legacy,corrupted)
        changed=read(corrupted/'completion.json')
        if damage=='raw_config':
            data=read(corrupted/'production.json');data['title']='Changed content';atomic_json(corrupted/'production.json',data)
        elif damage=='numeric_spelling':
            # Even an attacker recomputing the file checksum cannot claim this
            # normalized spelling was the original v3 hash input.
            atomic_json(corrupted/'production.json',loaded.model_dump())
            changed['files']['production.json']=sha(corrupted/'production.json')
        elif damage=='unbound':changed['files'].pop('production.json')
        elif damage=='unknown_version':changed['identity_version']='unsupported-future'
        else:changed['config_file']='../production.json'
        atomic_json(corrupted/'completion.json',changed)
        with pytest.raises(ValueError,match='Готовый результат'):run_story(loaded,corrupted,ctx)
    changed=loaded.model_copy(update={'title':'An explicitly different title'})
    assert _restore_completed_story(changed,root,ctx) is None
    atomic_json(tmp_path/'verification.json',{'canonical_identity':identity(config),'legacy_identity':legacy_identity(config),'legacy_loaded_identity':legacy_identity(loaded),'new_files':original,'old_files':before,'same_video_and_original_proof_bytes':True,'new_calls':0,'tamper_cases':5,'published':False})


@pytest.mark.integration
def test_actual_legacy_numeric_completion_native_zip(tmp_path):
    from studio.store import Store
    from studio.story_job_archives import ExportRequest,export_job,import_job_archive
    config=settings();store=Store(tmp_path/'source');job=store.enqueue({'mode':'story','config':config.model_dump()})
    root=store.directory/'jobs'/job['id'];root.mkdir(parents=True)
    atomic_json(root/'config.json',{'mode':'story','kind':'automatic','config':config.model_dump(),'execution_context':{}})
    result=run_story(config,root,JobContext(store.directory,job['id'],store.asset,lambda:False,lambda *_:None))
    completion=read(root/'completion.json');completion.pop('identity_version');completion.pop('config_file');completion['identity']=legacy_identity(config);atomic_json(root/'completion.json',completion)
    before=(root/'completion.json').read_bytes();store.finish_job(job['id'],'completed',result=result)
    archive=export_job(store,job['id'],ExportRequest())
    destination=Store(tmp_path/'destination')
    imported=import_job_archive(destination,store.directory/'cache/story-archives/exports'/(archive['archive_id']+'.zip'),expected_sha256=archive['sha256'],accept_external_history=True)
    assert imported['job']['status']=='completed'
    assert (root/'completion.json').read_bytes()==before
    assert sha(destination.directory/'jobs'/imported['job']['id']/'output.mp4')==sha(root/'output.mp4')
