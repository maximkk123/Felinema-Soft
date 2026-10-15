"""Saved production recipes, finite admissibility and fixed job selections.

No paid requests. Live account/quality claims remain false even when a local
runtime probe or an explicit fake credential makes a contract admissible.
"""
import copy
import json

import pytest
from fastapi.testclient import TestClient

from autotube.models import StoryConfig
from autotube.story import demo_config,estimate_story
from autotube.config import LLMConfig
from studio.api import create_app
from studio.pipelines import (CATALOG,recipe,assess_pipeline,compare_pipelines,
    constraint_errors,resolve_pipeline,validate_pipeline_snapshot,duration_comparison)
from studio.providers import ProviderError


def cfg(**updates):
    value=demo_config().model_dump(mode='json')
    value.update(updates)
    if updates.get('story_blocks') and 'script_text' not in updates:value['script_text']='\n\n'.join(item['text'] for item in updates['story_blocks'])
    return StoryConfig.model_validate(value)


def flexible(**updates):
    return {'profile_id':'P6','mode':'cheapest','allowed_profiles':['P6','P7'],
            'constraints':{'allowed_motion':['procedural','camera'],'locked_stages':['text','image','tts'],'preserve_i2v_count':False}}|updates


def test_all_eight_recipes_preserve_permissions_content_and_independent_export():
    base=cfg(output_resolution='2160p',story_blocks=[{'block_id':'cat','text':'Кот нашёл дом.'},{'block_id':'sea','text':'Море шумит вдали.'}],generation_count=2)
    assert [item['id'] for item in CATALOG]==['P'+str(i) for i in range(1,9)]
    for item in CATALOG:
        candidate=recipe(base,item['id'])
        assert candidate.story_blocks==base.story_blocks
        assert candidate.script_text==base.script_text
        assert candidate.output_size()==base.output_size()
        assert candidate.paid_generation_approved is False
        assert candidate.max_video_budget_usd==base.max_video_budget_usd
        assert candidate.generation_policy==base.generation_policy
    mixed=recipe(base,'P8')
    assert mixed.animation_block_ids==['cat'] and mixed.animation_indices()=={0}
    camera=recipe(base,'P7')
    assert camera.animation_indices()==set()
    quote=estimate_story(camera)
    assert quote['generated_animation_seconds']==0 and next(stage for stage in quote['stages'] if stage['stage']=='animation')['estimated_usd']==0


def test_read_only_readiness_never_creates_ledger_or_claims_live_access(tmp_path):
    base=recipe(cfg(),'P7')
    unknown=assess_pipeline(base,tmp_path)
    assert not unknown['admissible'] and unknown['unknowns']
    ready=assess_pipeline(base,tmp_path,probe_runtime=True)
    assert ready['admissible'],ready
    assert not ready['account_access_verified'] and not ready['live_quality_verified']
    assert ready['resources']['local_runtime_seconds'] is None
    assert list(tmp_path.iterdir())==[]
    denied=assess_pipeline(cfg(image_provider='fal',paid_generation_approved=False),tmp_path,probe_runtime=True)
    assert not denied['admissible']
    assert any('разрешена' in text for text in denied['reasons'])
    assert list(tmp_path.iterdir())==[]


def test_locked_all_i2v_does_not_silently_become_camera_or_lower_quality():
    base=cfg(animation_provider='fal',image_provider='fal',animation_resolution='720p',animation_model='fal-ai/longcat-video/distilled/image-to-video/720p')
    reasons=constraint_errors(base,recipe(base,'P7'))
    assert any('Вид движения' in reason for reason in reasons)
    assert any('Число сцен' in reason for reason in reasons)
    assert any('закреплён' in reason for reason in reasons)
    lower=recipe(base,'P2')
    assert any('Нативное качество анимации' in reason for reason in constraint_errors(base,lower))


def test_finite_optimizer_prices_whole_production_not_one_stage(tmp_path):
    base=cfg(pipeline=flexible())
    def cost(candidate):
        quote=estimate_story(candidate,data_dir=tmp_path)
        # Simulates a full AutoTube workflow supplement, not the image price.
        return {'estimated_usd':.2 if candidate.pipeline.profile_id=='P7' else .8,'within_budget':True,'story':quote}
    report=compare_pipelines(base,tmp_path,probe_runtime=True,estimate_fn=cost)
    assert report['candidate_ids']==['P6','P7'] and report['selected_id']=='P7'
    resolved,report=resolve_pipeline(base,tmp_path,probe_runtime=True,estimate_fn=cost)
    assert resolved.animation_provider=='camera'
    assert resolved.pipeline.snapshot['estimated_usd']==.2
    assert not validate_pipeline_snapshot(resolved)
    changed=resolved.model_copy(update={'output_resolution':'1080p'})
    assert validate_pipeline_snapshot(changed)
    # Worker/technical retry uses its frozen stage choices, with no re-ranking.
    def forbidden(_):pytest.fail('A saved job was optimized again')
    frozen,_=resolve_pipeline(resolved,tmp_path,reuse_snapshot=True,estimate_fn=forbidden)
    assert frozen==resolved
    cache=changed.model_copy(update={'generation_policy':'cache_only'})
    assert resolve_pipeline(cache,tmp_path,estimate_fn=forbidden)[0]==cache


def test_actual_provider_key_or_runtime_is_required_not_adapter_presence(tmp_path,monkeypatch):
    base=cfg(image_provider='fal',paid_generation_approved=True)
    monkeypatch.setattr('studio.pipelines._credential_present',lambda *a,**k:False)
    blocked=assess_pipeline(base,tmp_path,probe_runtime=True)
    assert not blocked['admissible']
    image=next(item for item in blocked['stages'] if item['stage']=='image')
    assert image['adapter_supported'] and not image['credential_configured']
    local=recipe(cfg(),'P1')
    report=assess_pipeline(local,tmp_path,probe_runtime=False)
    assert not report['admissible']
    assert any('LLM' in reason or 'локальн' in reason for reason in report['reasons'])


def test_prepared_writer_requires_exact_covered_provider_and_permission(tmp_path,monkeypatch):
    profile=LLMConfig(model='writer-model',base_url='https://api.openai.com/v1',api_key_env='OPENAI_API_KEY')
    base=cfg(input_mode='idea',idea='A complete new story',text_provider='local_rules')
    quote={'estimated_usd':.2,'within_budget':True,'story':estimate_story(base),'editorial_stages':[
        {'stage':'autotube_writer','provider':'fal','model':'writer-model','units':1,'estimated_usd':.2,'price_verified':True}]}
    monkeypatch.setattr('studio.pipelines._credential_present',lambda *a,**k:True)
    monkeypatch.setattr('studio.cloud.validate_public_api_url',lambda value:value)
    wrong=assess_pipeline(base,tmp_path,probe_runtime=True,quote=quote,prepared_text_profile=profile,prepared_text_paid_approved=True)
    assert not wrong['admissible'] and any('не содержит' in reason for reason in wrong['reasons'])
    quote['editorial_stages'][0]['provider']='openai'
    denied=assess_pipeline(base,tmp_path,probe_runtime=True,quote=quote,prepared_text_profile=profile)
    assert not denied['admissible']
    ready=assess_pipeline(base,tmp_path,probe_runtime=True,quote=quote,prepared_text_profile=profile,prepared_text_paid_approved=True)
    assert ready['admissible'],ready
    assert ready['stages'][0]['content_state']=='not_yet_generated'
    assert not ready['account_access_verified']


def test_projection_compares_real_long_lengths_and_20plus_scenes_without_generating(tmp_path):
    base=cfg(pipeline=flexible(),generation_count=2)
    original=base.model_dump()
    rows=duration_comparison(base,tmp_path,profiles=['P7'])['scenarios']
    assert {(row['target_duration_seconds'],row['scene_count']) for row in rows}=={(seconds,count) for seconds in [300,600,1200,1800] for count in [20,30]}
    quotes=[row['report']['candidates'][0]['quote'] for row in rows]
    assert all(quote['generated_animation_seconds']==0 for quote in quotes)
    assert quotes[-1]['translation']['conservative_voice_characters']>quotes[0]['translation']['conservative_voice_characters']*5
    assert base.model_dump()==original and list(tmp_path.iterdir())==[]


def test_templates_are_versioned_cas_and_never_copy_paid_permission(tmp_path):
    app=create_app(tmp_path)
    with TestClient(app,headers={'X-Felinema':'1'}) as client:
        source=recipe(cfg(),'P7').model_dump(mode='json');source['paid_generation_approved']=True
        first=client.post('/api/story/pipeline-templates',json={'name':'Local camera','config':source})
        assert first.status_code==200,first.text
        record=first.json()
        assert 'paid_generation_approved' not in record['settings']
        request={'name':'Version 2','config':source,'template_id':record['id'],'expected_version':1}
        assert client.post('/api/story/pipeline-templates',json=request).json()['version']==2
        assert client.post('/api/story/pipeline-templates',json=request).status_code==409
        target=cfg(title='My existing title').model_dump(mode='json')
        result=client.post(f"/api/story/pipeline-templates/{record['id']}/1/apply",json={'config':target})
        assert result.status_code==200,result.text
        applied=result.json()['config']
        assert applied['animation_provider']=='camera' and applied['title']=='My existing title'
        assert applied['paid_generation_approved'] is False
        assert applied['pipeline']['template_version']==1
    with TestClient(create_app(tmp_path),headers={'X-Felinema':'1'}) as client:
        assert len(client.get('/api/story/pipeline-templates').json())==2


def test_ui_preview_explicit_apply_then_enqueue_persists_effective_profile(tmp_path):
    app=create_app(tmp_path)
    with TestClient(app,headers={'X-Felinema':'1'}) as client:
        response=client.post('/api/story/pipelines/preview',json={'config':cfg().model_dump(mode='json'),'profile_id':'P7','probe_runtime':True})
        assert response.status_code==200,response.text
        preview=response.json()
        assert not app.state.store.jobs()
        value=preview['config'];assert value['pipeline']['profile_id']=='P7'
        submitted=client.post('/api/story/run',json=value)
        assert submitted.status_code==200,submitted.text
        job=submitted.json()
        assert job['config']['animation_provider']=='camera'
        assert job['config']['pipeline']['snapshot']['selected_id']=='P7'
        assert job['execution_context']['pipeline_frozen']
        assert estimate_story(StoryConfig.model_validate(job['config']))['generated_animation_seconds']==0


def test_cheapest_selection_in_story_estimate_and_persisted_job(tmp_path):
    app=create_app(tmp_path)
    base=cfg(pipeline=flexible(allowed_profiles=['P7'])).model_dump(mode='json')
    with TestClient(app,headers={'X-Felinema':'1'}) as client:
        price=client.post('/api/story/estimate',json=base)
        assert price.status_code==200,price.text
        assert price.json()['pipeline_comparison']['selected_id']=='P7'
        job=client.post('/api/story/run',json=base)
        assert job.status_code==200,job.text
        saved=job.json()['config']
        assert saved['pipeline']['snapshot']['selected_id']=='P7'
        assert saved['animation_provider']=='camera' and saved['animated_scene_count']==0


def service_at(path):
    from autotube.service import AutoTubeService
    jobs={}
    def enqueue(payload):
        job=dict(payload,id=str(len(jobs)+1),status='queued',result=None);jobs[job['id']]=job;return job
    return AutoTubeService(path,enqueue,lambda:list(jobs.values()),jobs.get),jobs


def test_autotube_quote_and_execution_freeze_selected_pipeline_before_workflow(tmp_path,monkeypatch):
    service,jobs=service_at(tmp_path)
    config=service.config();channel=config.channels[0]
    raw=cfg(pipeline=flexible(allowed_profiles=['P7'])).model_dump(mode='json')
    channel.production.story=raw;channel.production.format='story'
    service.save_config(config.model_dump())
    estimate=service.test_estimate(channel.id)
    assert estimate['pipeline_comparison']['selected_id']=='P7'
    assert estimate['story']['generated_animation_seconds']==0
    job=service.start_story(channel.id,raw)
    assert job['config']['pipeline']['snapshot']['selected_id']=='P7'
    assert job['config']['animation_provider']=='camera'
    frozen=json.loads(service.episode(job['episode_id'])['config'])
    assert frozen['production']['story']['pipeline']['snapshot']['selected_id']=='P7'
    assert job['execution_context']['pipeline_frozen']
    # An already selected technical retry cannot recalculate a cheaper model.
    monkeypatch.setattr('studio.pipelines.compare_pipelines',lambda *a,**k:pytest.fail('retry reselected providers'))
    payload=service._payload(service.episode(job['episode_id']))
    assert payload['config']['pipeline']['snapshot']==job['config']['pipeline']['snapshot']


def test_channel_languages_resolved_once_without_erasing_episode_overrides(tmp_path):
    service,_=service_at(tmp_path)
    config=service.config();channel=config.channels[0]
    channel.language='ru'
    channel.language_profile.script_language='ru'
    channel.language_profile.voice_locale='en-GB'
    channel.language_profile.packaging_language='de'
    channel.production.story=cfg(language_profile={'subtitle_language':'fr'},voice='en-GB').model_dump(mode='json')
    episode=service._insert_episode(channel.id,'manual:language','custom',config,channel.production)
    saved=json.loads(episode['config'])['production']['story']['language_profile']
    assert saved=={'script_language':'ru','voice_locale':'en-GB','subtitle_language':'fr','packaging_language':'de'}
    channel.language_profile.packaging_language='es'
    assert json.loads(service.episode(episode['id'])['config'])['production']['story']['language_profile']==saved
    assert channel.production.story['language_profile']['script_language'] is None


def test_nested_faceless_persists_selected_story_pipeline(tmp_path):
    from studio.models import ProjectConfig
    app=create_app(tmp_path)
    story=cfg(pipeline=flexible(allowed_profiles=['P7'])).model_dump(mode='json')
    project=ProjectConfig(mode='faceless',faceless={'source_mode':'generated','story_config':story}).model_dump(mode='json')
    with TestClient(app,headers={'X-Felinema':'1'}) as client:
        response=client.post('/api/jobs',json={'mode':'faceless','config':project})
        assert response.status_code==200,response.text
        saved=response.json()
        assert saved['config']['faceless']['story_config']['animation_provider']=='camera'
        assert saved['config']['faceless']['story_config']['pipeline']['snapshot']['selected_id']=='P7'
        assert saved['execution_context']['pipeline_frozen']


def test_one_invalid_candidate_does_not_hide_valid_candidates(tmp_path):
    base=cfg(generation_count=1,pipeline=flexible(allowed_profiles=['P8','P7']))
    report=compare_pipelines(base,tmp_path,probe_runtime=True)
    assert report['selected_id']=='P7'
    invalid=next(row for row in report['candidates'] if row['id']=='P8')
    assert not invalid['admissible'] and invalid['quote'] is None


def test_monthly_unresolved_automatic_selection_is_not_false_known_zero(tmp_path):
    from studio.budget import video_estimate
    quote=video_estimate(cfg(pipeline=flexible(allowed_profiles=['P1'])).model_dump(),data_dir=tmp_path)
    assert not quote['prices_verified'] and not quote['within_budget']
    assert 'pipeline_capability_selection' in quote['unknown_components']


def test_reconcile_keeps_actual_packaging_and_audio_languages(tmp_path,monkeypatch):
    service,jobs=service_at(tmp_path)
    config=service.config();channel=config.channels[0]
    episode=service._insert_episode(channel.id,'manual:metadata','long',config,channel.production)
    job_dir=tmp_path/'jobs'/'local-job';job_dir.mkdir(parents=True)
    (job_dir/'video.mp4').write_bytes(b'unit-test-only-probe-replaced')
    (job_dir/'timeline.json').write_text(json.dumps({'scene_timings':[{'start':0,'heading':'Original'},{'start':12,'heading':'Original 2'},{'start':24,'heading':'Original 3'}]}))
    (job_dir/'metadata.json').write_text(json.dumps({'language':'de','audio_language':'en-GB','title':'Deutscher Titel','description':'Deutsche Beschreibung','tags':['Katze'],
        'chapters':[{'start':0,'title':'Anfang'},{'start':12,'title':'Mitte'},{'start':24,'title':'Ende'}]}))
    jobs['local-job']={'id':'local-job','status':'completed','mode':'story','config':{'language':'ru'},'result':{'output':'video.mp4'}}
    service._update(episode['id'],job_id='local-job',state='running')
    monkeypatch.setattr('studio.media.probe',lambda _: {'duration':40,'has_audio':True})
    service.reconcile()
    saved=service.episode(episode['id']);assert saved['state']=='ready',saved['error']
    metadata=json.loads(saved['metadata'])
    assert metadata['language']=='de' and metadata['audio_language']=='en-GB'
    assert metadata['title']=='Deutscher Titel' and metadata['tags']==['Katze']
    assert [item['title'] for item in metadata['chapters']]==['Anfang','Mitte','Ende']


def test_named_profile_cannot_be_only_a_label_after_stage_changes(tmp_path):
    value=recipe(cfg(),'P7').model_dump(mode='json')
    value.update(animation_provider='fal',animated_scene_count=None,animation_block_ids=None)
    changed=StoryConfig.model_validate(value)
    with pytest.raises(ProviderError,match='P6'):resolve_pipeline(changed,tmp_path)
    assert validate_pipeline_snapshot(changed)
    value['pipeline']['profile_id']='P6'
    resolved,_=resolve_pipeline(value,tmp_path)
    assert resolved.animation_provider=='fal' and resolved.pipeline.profile_id=='P6'


def test_named_recipe_clears_old_custom_template_provenance():
    source=cfg(pipeline={'template_id':'template-old','template_version':3})
    result=recipe(source,'P7')
    assert result.pipeline.template_id is None and result.pipeline.template_version is None
    assert recipe(source,'P6').pipeline.template_id=='template-old'


def test_channel_monthly_forecast_uses_frozen_full_quote_choice(tmp_path):
    service,_=service_at(tmp_path);config=service.config();channel=config.channels[0]
    channel.production.story=cfg(pipeline=flexible(allowed_profiles=['P7'])).model_dump(mode='json')
    channel.production.format='story';service.save_config(config.model_dump())
    result=service.channel_forecast(channel.id)
    assert result['forecast']['prices_known']
    assert all(plan['config']['animation_provider']=='camera' for plan in result['scenario']['channels'][0]['formats'])
    assert all(plan['config']['pipeline']['snapshot']['selected_id']=='P7' for plan in result['scenario']['channels'][0]['formats'])


def test_approved_fallbacks_remain_available_and_get_honest_new_snapshot(tmp_path,monkeypatch):
    service,_=service_at(tmp_path);config,channel=service.channel_config('main')
    channel.budget.economy_policy='approved_fallbacks'
    channel.budget.approved_fallbacks=[{'id':'chosen-demo-images','changes':{'image_provider':'demo'}}]
    production=config.production.model_copy(deep=True)
    production.story=recipe(cfg(),'P4').model_dump(mode='json')
    def quote(channel_id,production=None,**kwargs):
        price=.2 if production.story['image_provider']=='demo' else 5
        return {'estimated_usd':price,'within_budget':price<2,'requires_paid_approval':True}
    monkeypatch.setattr(service,'test_estimate',quote)
    selected,_,fallback=service._economy_preflight(channel,production,config_override=config)
    assert fallback=='chosen-demo-images'
    assert selected.story['pipeline']['profile_id']=='P6'
    assert selected.story['pipeline']['snapshot']['approved_fallback_id']==fallback
    assert not validate_pipeline_snapshot(selected.story)
