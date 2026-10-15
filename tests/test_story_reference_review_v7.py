"""Reference profiles must track actual per-block generation inputs in C2.9."""
import copy
import hashlib
import json
from pathlib import Path

import pytest
from PIL import Image

from autotube.models import StoryConfig
from studio.runtime import atomic_json
from studio.story_reference_analysis import analyze_reference, file_hash
from studio.story_reference_models import ReferenceAnalysisRequest, ProfileApproval
from studio.story_reference_profiles import approve_profile, apply_scene_directives, compile_story_reference_directives
from studio.story_visual_review import source_binding, visual_review_report, _intents, _hash


@pytest.fixture
def profile_source(tmp_path):
    source=tmp_path/'reference.png'
    with Image.new('RGB',(80,60),'#304050') as image:
        for x in range(40):
            for y in range(60):image.putpixel((x,y),(210,220,230))
        image.save(source)
    report=analyze_reference(source,tmp_path,ReferenceAnalysisRequest(asset_id='reference',expected_sha256=file_hash(source),
        roles=['style','motion'],fields=['palette','lighting','object_motion']))
    rows=[{'field':'palette','value':'#304050 #D2DCE6','evidence_frame_ids':['frame-000']},
          {'field':'lighting','value':'Unselected warm lighting','evidence_frame_ids':['frame-000']},
          {'field':'object_motion','value':'Water ripples around the boat','evidence_frame_ids':['frame-000']}]
    first=approve_profile(tmp_path,ProfileApproval(analysis_id=report['id'],title='Version one',observations=rows))
    return report,rows,first


def bind(profile,fields=['palette'],scope=['one']):
    return {'profile_id':profile['id'],'revision':profile['revision'],'digest':profile['digest'],'fields':fields,'block_ids':scope}


def config_for(profile,*,motion=False):
    return StoryConfig(script_text='Мара открыла ворота.\n\nПутник остался у гавани.',generation_count=2,thumbnail=False,
        story_blocks=[{'block_id':'one','text':'Мара открыла ворота.','visual_prompt':'The harbor gate under a distant lighthouse.','motion_prompt':'The water ripples.'},
                      {'block_id':'two','text':'Путник остался у гавани.','visual_prompt':'A peaceful harbor.','motion_prompt':'A quiet current.'}],
        image_provider='demo',animation_provider='fal' if motion else 'camera',animated_scene_count=2 if motion else 0,
        image_size_mode='custom',image_width=320,image_height=320,output_resolution='480p',orientation='square',
        reference_profiles=[bind(profile,['object_motion'] if motion else ['palette'])])


def source_review(tmp_path,config):
    path=tmp_path/'cache'/'story'/'image'/'saved'/'image.png';path.parent.mkdir(parents=True,exist_ok=True)
    Image.new('RGB',(80,60),'#304050').save(path)
    value=config.model_dump(mode='json')
    for index,block in enumerate(value['story_blocks']):
        scene={'block_id':block['block_id'],'image':{'path':str(path),'sha256':file_hash(path)},'clips':[]}
        block['visual_review']=source_binding(tmp_path,'source-job',config,index,block,scene)
    return value


def changed_text(value):
    result=copy.deepcopy(value)
    result['story_blocks'][0]['text']='Мара закрыла ворота навсегда.'
    result['script_text']='\n\n'.join(block['text'] for block in result['story_blocks'])
    return result


def next_profile(tmp_path,profile_source,field=None,value=None,*,title='New title'):
    report,rows,_=profile_source
    rows=copy.deepcopy(rows)
    if field:
        next(row for row in rows if row['field']==field)['value']=value
    return approve_profile(tmp_path,ProfileApproval(analysis_id=report['id'],expected_revision=1,title=title,observations=rows))


def test_selected_palette_change_plans_new_image_and_dependent_motion(tmp_path,profile_source):
    config=config_for(profile_source[2]);source=source_review(tmp_path,config);draft=changed_text(source)
    second=next_profile(tmp_path,profile_source,'palette','#111122 #DDEEFF')
    draft['reference_profiles']=[bind(second)]
    report=visual_review_report(draft,tmp_path)
    assert report['blocks'][0]['status']=='new_material_planned'
    assert not report['errors'] and report['semantic_ai_verified'] is False
    assert report['blocks'][1]['status']=='source_unchanged'


@pytest.mark.parametrize('changed_field',['lighting',None])
def test_unselected_field_revision_and_title_do_not_waive_retained_review(tmp_path,profile_source,changed_field):
    config=config_for(profile_source[2]);source=source_review(tmp_path,config);draft=changed_text(source)
    second=next_profile(tmp_path,profile_source,changed_field,'Unselected cold lighting')
    draft['reference_profiles']=[bind(second)]
    report=visual_review_report(draft,tmp_path)
    assert report['blocks'][0]['status']=='requires_review'
    assert report['blocks'][0]['retained']==['image','motion'] and report['errors']
    assert _intents(config,config.story_blocks[0],0,tmp_path)==_intents(StoryConfig.model_validate(source|{'reference_profiles':[bind(second)]}),config.story_blocks[0],0,tmp_path)


def test_selected_change_outside_block_scope_cannot_waive_review(tmp_path,profile_source):
    config=config_for(profile_source[2]);config.reference_profiles[0].block_ids=['two']
    draft=changed_text(source_review(tmp_path,config))
    second=next_profile(tmp_path,profile_source,'palette','#000000 #FFFFFF')
    draft['reference_profiles']=[bind(second,scope=['two'])]
    report=visual_review_report(draft,tmp_path)
    assert report['blocks'][0]['status']=='requires_review'
    assert report['blocks'][0]['retained']==['image','motion']


def test_motion_only_change_retains_image_review_without_retaining_motion(tmp_path,profile_source):
    config=config_for(profile_source[2],motion=True);draft=changed_text(source_review(tmp_path,config))
    second=next_profile(tmp_path,profile_source,'object_motion','The water freezes into still ice')
    draft['reference_profiles']=[bind(second,['object_motion'])]
    report=visual_review_report(draft,tmp_path)
    assert report['blocks'][0]['status']=='requires_review'
    assert report['blocks'][0]['retained']==['image']


def test_materialized_prompts_match_guard_and_do_not_mutate_authored_config(tmp_path,profile_source):
    config=config_for(profile_source[2]);before=config.model_dump(mode='json')
    resolved=compile_story_reference_directives(config,tmp_path)
    scenes=[{'block_id':block.block_id,'visual_prompt':block.visual_prompt,'motion_prompt':block.motion_prompt,'narration':block.text} for block in config.story_blocks]
    apply_scene_directives(scenes,resolved)
    for index,block in enumerate(config.story_blocks):
        intents=_intents(config,block,index,tmp_path)
        assert intents['image']['prompt']==scenes[index]['visual_prompt']
        assert scenes[index]['reference_base_visual_prompt']==block.visual_prompt
        assert scenes[index]['narration']==block.text
    assert config.model_dump(mode='json')==before


def test_pre_profile_intent_evidence_is_not_accepted_as_new_scheme(tmp_path,profile_source):
    config=config_for(profile_source[2]);draft=changed_text(source_review(tmp_path,config))
    source_id=draft['story_blocks'][0]['visual_review']['source_id']
    root=tmp_path/'cache'/'story'/'visual-review-sources'
    payload=json.loads((root/(source_id+'.json')).read_text())['payload']
    payload['intent_version']=2
    legacy=_hash(payload);atomic_json(root/(legacy+'.json'),{'payload':payload})
    draft['story_blocks'][0]['visual_review']={'source_id':legacy,'approved_for':None}
    report=visual_review_report(draft,tmp_path)
    assert report['blocks'][0]['status']=='source_unavailable' and report['errors']


@pytest.mark.integration
def test_actual_scene_import_cache_only_and_selected_change_preserve_exact_inputs(tmp_path,profile_source,monkeypatch):
    from autotube import story,illustrations
    from studio.api import create_app
    from studio.worker import Worker
    from studio.story_editor import scene_cards
    from studio.runtime import JobContext
    config=config_for(profile_source[2]);app=create_app(tmp_path);store=app.state.store
    job=store.enqueue({'mode':'story','config':config.model_dump(mode='json')})
    worker=Worker(tmp_path);worker.execute_job(store.claim_job())
    source=store.job(job['id']);assert source['status']=='completed',source['error']
    cards=scene_cards(tmp_path,store,job['id'])
    for index,block in enumerate(cards['authored_blocks']):
        assert block['text']==config.story_blocks[index].text
        assert block['visual_prompt']==config.story_blocks[index].visual_prompt
        assert block['motion_prompt']==config.story_blocks[index].motion_prompt
    imported={**config.model_dump(mode='json'),'story_blocks':cards['authored_blocks']}
    def context(name):return JobContext(tmp_path,name,lambda _:None,lambda:False,lambda *_:None)
    def forbidden(*args,**kwargs):pytest.fail('A retained/cached profile must not synthesize new media')
    with monkeypatch.context() as patch:
        patch.setattr(story,'_local_speech',forbidden);patch.setattr(illustrations,'render_illustration',forbidden)
        cached=story.run_story(StoryConfig.model_validate(imported|{'generation_policy':'cache_only','subtitles':False}),tmp_path/'jobs/cached-import',context('cached-import'))
    assert cached['cache_hits']['audio']==cached['cache_hits']['images']==2
    assert [s['image']['sha256'] for s in cached['plan']['scenes']]==[s['image']['sha256'] for s in source['result']['plan']['scenes']]
    assert cached['plan']['scenes'][0]['visual_prompt'].count('Approved reference properties')==1
    # Revision two changes only an unselected property. It cannot excuse reuse
    # of the old explicit image after different narration.
    second=next_profile(tmp_path,profile_source,'lighting','Cold light, still unselected')
    stale=changed_text(imported);stale['reference_profiles']=[bind(second)]
    with monkeypatch.context() as patch:
        patch.setattr(story,'_prepare_script',forbidden)
        for policy in ('allow','cache_only'):
            with pytest.raises(ValueError,match='ручная проверка'):
                story.run_story(StoryConfig.model_validate(stale|{'generation_policy':policy}),tmp_path/'jobs'/('blocked-'+policy),context('blocked-'+policy))
    rows=copy.deepcopy(profile_source[1]);rows[0]['value']='#000000 #FFFFFF'
    third=approve_profile(tmp_path,ProfileApproval(analysis_id=profile_source[0]['id'],expected_revision=2,title='Actual selected new palette',observations=rows))
    fresh=changed_text(imported);fresh['reference_profiles']=[bind(third)]
    rendered=[];original=illustrations.render_illustration
    def tracking(*args,**kwargs):rendered.append(args[0]);return original(*args,**kwargs)
    monkeypatch.setattr(illustrations,'render_illustration',tracking)
    changed=story.run_story(StoryConfig.model_validate(fresh),tmp_path/'jobs/changed-profile',context('changed-profile'))
    assert len(rendered)==1 and changed['cache_hits']['audio']==1 and changed['cache_hits']['images']==1
    previous=source['result']['plan']['scenes'];current=changed['plan']['scenes']
    assert [s['source_narration'] for s in current]==[b['text'] for b in fresh['story_blocks']]
    assert current[0]['image']['sha256']!=previous[0]['image']['sha256']
    assert current[1]['image']['sha256']==previous[1]['image']['sha256']
    assert current[1]['voice']['sha256']==previous[1]['voice']['sha256']
    report=json.loads((tmp_path/'jobs/changed-profile/visual-review.json').read_text())
    assert report['blocks'][0]['status']=='new_material_planned'
    assert report['blocks'][0]['semantic_ai_verified'] is False
