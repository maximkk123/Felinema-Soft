"""Independent review regressions across estimator, selection and feasibility."""
import hashlib
import json

import pytest
from PIL import Image

from autotube.models import StoryConfig
from autotube.service import AutoTubeService
from autotube.story import demo_config
from autotube.course_feasibility import assess_course
from studio.pipelines import resolve_pipeline,validate_pipeline_snapshot
from studio.providers import ProviderError
from studio.store import Store


def selection():return {'mode':'cheapest','allowed_profiles':['P7'],'constraints':{'allowed_motion':['camera','i2v_all'],'preserve_i2v_count':False,'locked_stages':['text','image','tts']}}


def service_at(path):return AutoTubeService(path,lambda payload:dict(payload,id='job'),lambda:[],lambda _:None)


def test_course_feasibility_checks_selected_effective_motion_not_original(tmp_path):
    store=Store(tmp_path)
    image=tmp_path/'own.png';Image.new('RGB',(512,288),'#283f5a').save(image)
    store.add_asset({'id':'own','name':'own.png','path':str(image),'category':'image','hash':hashlib.sha256(image.read_bytes()).hexdigest(),'metadata':{'width':512,'height':288}})
    service=service_at(tmp_path);config=service.config();channel=config.channels[0]
    source=demo_config().model_dump()
    source.update(text_provider='local_rules',image_provider='assets',image_asset_ids=['own']*4,animation_provider='fal',pipeline=selection())
    channel.production.story=source;channel.production.format='story'
    service.save_config(config.model_dump())
    quote=service.test_estimate(channel.id)
    assert quote['effective_story']['animation_provider']=='camera'
    assert quote['story']['generated_animation_seconds']==0
    assert quote['effective_story']['paid_generation_approved'] is False
    assert quote['effective_story']['generation_count']==4
    facts=assess_course(service,channel.id,{'media_origin':'provided','object_motion_required':True})
    assert not facts['admissible'],facts
    assert any('каждой сцены' in reason for reason in facts['reasons'])
    assert facts['motion']=='camera'


def test_frozen_snapshot_cannot_ignore_changed_motion_constraint(tmp_path):
    source=demo_config().model_dump();source['pipeline']=selection()
    frozen,_=resolve_pipeline(source,tmp_path)
    changed=frozen.model_dump();changed['pipeline']['constraints']['allowed_motion']=['i2v_all']
    config=StoryConfig.model_validate(changed)
    assert validate_pipeline_snapshot(config)
    with pytest.raises(ProviderError):resolve_pipeline(config,tmp_path,reuse_snapshot=True)


def test_frozen_snapshot_cannot_ignore_removed_allowed_profile(tmp_path):
    source=demo_config().model_dump();source['pipeline']=selection()
    frozen,_=resolve_pipeline(source,tmp_path)
    changed=frozen.model_dump();changed['pipeline']['allowed_profiles']=['P1']
    config=StoryConfig.model_validate(changed)
    assert validate_pipeline_snapshot(config)
    with pytest.raises(ProviderError):resolve_pipeline(config,tmp_path,reuse_snapshot=True)


def test_old_snapshot_requires_explicit_refresh_but_cache_only_stays_local(tmp_path):
    source=demo_config().model_dump();source['pipeline']=selection()
    frozen,_=resolve_pipeline(source,tmp_path)
    old=frozen.model_dump();old['pipeline']['snapshot'].pop('policy_sha256')
    with pytest.raises(ProviderError,match='явно обновите'):resolve_pipeline(old,tmp_path,reuse_snapshot=True)
    cached=StoryConfig.model_validate(old).model_copy(update={'generation_policy':'cache_only'})
    assert resolve_pipeline(cached,tmp_path,reuse_snapshot=True)[0].generation_policy=='cache_only'
    assert not cached.paid_generation_approved


def test_absolute_minimum_is_checked_even_if_policy_hash_was_rebuilt(tmp_path):
    from studio.pipelines import _policy_hash
    source=demo_config().model_dump();source['pipeline']=selection()
    frozen,_=resolve_pipeline(source,tmp_path)
    changed=frozen.model_dump();changed['pipeline']['constraints']['min_export_pixels']=3840*2160
    changed['pipeline']['snapshot']['policy_sha256']=_policy_hash(changed)
    with pytest.raises(ProviderError,match='ниже заданного минимума'):resolve_pipeline(changed,tmp_path,reuse_snapshot=True)
