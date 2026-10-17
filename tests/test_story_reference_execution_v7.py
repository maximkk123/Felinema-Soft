"""Actual cut/fade pixels and full Story PCM, without a paid provider or model."""
import copy
import json
import subprocess
import wave

import numpy as np
import pytest
from pydantic import ValidationError

from autotube.models import StoryBlock, StoryConfig
from autotube.story import run_story
from studio.runtime import JobContext, ffmpeg, ffprobe
from studio.story_reference_analysis import analyze_reference, file_hash
from studio.story_reference_models import ReferenceAnalysisRequest, ProfileApproval, StoryReferenceBinding
from studio.story_reference_profiles import approve_profile, compile_story_reference_directives, apply_scene_directives
from studio.story_reference_execution import block_shot_plan, preview_execution, render_shot_plan


@pytest.fixture
def measured(tmp_path):
    source=tmp_path/'rhythm-source.mp4'
    subprocess.run([ffmpeg(),'-v','error','-y','-f','lavfi','-i','color=red:s=96x64:r=24:d=0.5',
        '-f','lavfi','-i','color=blue:s=96x64:r=24:d=0.75','-f','lavfi','-i','color=green:s=96x64:r=24:d=0.5',
        '-f','lavfi','-i','sine=frequency=1234:duration=1.75',
        '-filter_complex','[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]','-map','[v]','-map','3:a','-c:a','aac','-c:v','libx264','-threads','1','-pix_fmt','yuv420p',str(source)],check=True)
    report=analyze_reference(source,tmp_path,ReferenceAnalysisRequest(asset_id='ref',expected_sha256=file_hash(source),
        end_seconds=1.75,roles=['rhythm'],fields=['rhythm','transitions'],max_frames=4,motion_windows=0))
    profile=approve_profile(tmp_path,ProfileApproval(analysis_id=report['id'],title='Measured rhythm',observations=report['observations']))
    binding=StoryReferenceBinding(profile_id=profile['id'],revision=1,digest=profile['digest'],fields=['rhythm'],execution={})
    return report,profile,binding


def config_for(binding):
    blocks=[StoryBlock(block_id='one',text='Мара вернулась к старому маяку у моря.'),StoryBlock(block_id='two',text='Огонь освещал тихую гавань и путь домой.')]
    return StoryConfig(script_text='\n\n'.join(b.text for b in blocks),story_blocks=blocks,generation_count=2,
        reference_profiles=[binding],animation_provider='camera',animated_scene_count=0,
        image_size_mode='custom',image_width=320,image_height=320,output_resolution='480p',orientation='square',thumbnail=False)


def accept(config,directory):
    report=preview_execution(config,directory)
    result=config.model_copy(deep=True)
    for binding,mapping in zip(result.reference_profiles,report['mappings']):
        binding.execution.accepted_mapping_digest=mapping['digest']
    return result


def test_legacy_binding_serialization_and_strict_typed_choice(measured):
    _,_,binding=measured
    legacy=binding.model_dump(exclude={'execution'})
    assert StoryReferenceBinding.model_validate(legacy).model_dump()==legacy
    with pytest.raises(ValidationError):
        StoryReferenceBinding.model_validate({**legacy,'execution':{'transition':'mask_wipe'}})
    with pytest.raises(ValidationError):
        StoryReferenceBinding.model_validate({**legacy,'execution':{'transition_seconds':float('nan')}})


def test_explicit_acceptance_exact_scope_and_no_prompt_invalidation(measured,tmp_path):
    report,_,binding=measured;config=config_for(binding)
    with pytest.raises(ValueError,match='просмотрите'):
        compile_story_reference_directives(config,tmp_path)
    preview=preview_execution(config,tmp_path)
    assert preview['mappings'][0]['shot_lengths_seconds']==[.5,.75,.5]
    assert preview['unsupported'] and preview['conflicts']==[]
    config=accept(config,tmp_path);resolved=compile_story_reference_directives(config,tmp_path)
    scenes=[{'block_id':'one','visual_prompt':'New island','motion_prompt':'Moving grass','narration':'Complete words'}]
    apply_scene_directives(scenes,resolved)
    assert scenes[0]['motion_prompt']=='Moving grass' and scenes[0]['visual_prompt']=='New island'
    assert scenes[0]['reference_profile_application']['rhythm_execution']=='repeat_within_block'
    with pytest.raises(ValueError,match='просмотрите'):
        compile_story_reference_directives(config.model_copy(update={'fps':30}),tmp_path)
    with pytest.raises(ValueError,match='просмотрите'):
        scoped=config.model_copy(deep=True);scoped.reference_profiles[0].block_ids=['one']
        compile_story_reference_directives(scoped,tmp_path)


def test_quantized_repeat_and_last_shortened_diff_preserve_every_frame(measured,tmp_path):
    _,_,binding=measured;config=accept(config_for(binding),tmp_path)
    mapping=compile_story_reference_directives(config,tmp_path)[0]['execution']
    plan=block_shot_plan(mapping,'one',100)
    assert [s['frames'] for s in plan['shots']]==[12,18,12,12,18,12,12,4]
    assert sum(s['frames'] for s in plan['shots'])==100
    assert plan['diff']['additional_cycle_shots']==5 and plan['diff']['last_shortened']
    assert plan['diff']['speech_changes']==plan['diff']['block_timing_changes']==[]
    assert plan['diff']['original_blocks']==plan['diff']['result_blocks']==1
    with pytest.raises(ValueError,match='больше 64'):
        block_shot_plan(mapping,'one',10000)
    fractional=block_shot_plan({**mapping,'fps':30},'one',103)
    assert sum(s['frames'] for s in fractional['shots'])==103
    assert any(value!=0 for value in fractional['diff']['quantization_seconds'])
    assert all(abs(value)<=.5/30+1e-9 for value in fractional['diff']['quantization_seconds'])


def test_conflicting_profiles_and_user_edited_measurement_fail_before_generation(measured,tmp_path):
    report,profile,binding=measured;config=accept(config_for(binding),tmp_path)
    conflict=config.model_copy(deep=True);conflict.reference_profiles.append(copy.deepcopy(conflict.reference_profiles[0]))
    with pytest.raises(ValueError,match='конфликт'):
        compile_story_reference_directives(conflict,tmp_path)
    from studio.camera import CameraTransform
    with pytest.raises(ValueError,match='статичная'):
        preview_execution(config.model_copy(update={'camera':CameraTransform(enabled=True,preset='static')}),tmp_path)
    revised=approve_profile(tmp_path,ProfileApproval(analysis_id=report['id'],expected_revision=1,title='User rewrite',
        observations=[{**report['observations'][0],'value':'Very fast cuts'}]))
    changed=binding.model_copy(update={'revision':2,'digest':revised['digest']})
    with pytest.raises(ValueError,match='измеренного наблюдения'):
        preview_execution(config_for(changed),tmp_path)


def test_selected_unknown_transition_and_insufficient_handles_are_explicit(measured,tmp_path):
    report,_,binding=measured
    revised=approve_profile(tmp_path,ProfileApproval(analysis_id=report['id'],expected_revision=1,title='Unmeasured transition',
        observations=[*report['observations'],{'field':'transitions','value':'mask through moving water'}]))
    binding=binding.model_copy(update={'revision':2,'digest':revised['digest'],'fields':['rhythm','transitions']})
    with pytest.raises(ValueError,match='unsupported'):
        preview_execution(config_for(binding),tmp_path)
    binding.fields=['rhythm'];binding.execution.transition='crossfade';binding.execution.transition_seconds=.25
    config=accept(config_for(binding),tmp_path);mapping=compile_story_reference_directives(config,tmp_path)[0]['execution']
    with pytest.raises(ValueError,match='последний'):
        block_shot_plan(mapping,'one',31)
    binding.execution.transition_seconds=1
    with pytest.raises(ValueError,match='длиннее'):
        preview_execution(config_for(binding),tmp_path)
    binding.execution.transition_seconds=.001  # An internal unvalidated copy must also fail closed.
    with pytest.raises(ValueError,match='нуля кадров'):
        preview_execution(config_for(binding),tmp_path)
    with pytest.raises(ValueError,match='один кадр'):
        block_shot_plan({**mapping,'transition_frames':0},'one',31)


def raw_frames(path):
    metadata=json.loads(subprocess.check_output([ffprobe(),'-v','error','-select_streams','v:0','-show_entries','stream=width,height','-of','json',str(path)]))['streams'][0]
    raw=subprocess.check_output([ffmpeg(),'-v','error','-i',str(path),'-f','rawvideo','-pix_fmt','rgb24','-'])
    return np.frombuffer(raw,dtype=np.uint8).reshape(-1,metadata['height'],metadata['width'],3)


def test_actual_cut_and_crossfade_pixels_have_exact_visual_handles(tmp_path):
    source=tmp_path/'new-material.mp4';frames=np.array([np.full((48,64,3),20+i*5,dtype=np.uint8) for i in range(36)])
    subprocess.run([ffmpeg(),'-v','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s','64x48','-r','12','-i','-',
        '-c:v','libx264','-crf','0','-threads','1','-pix_fmt','yuv420p',str(source)],input=frames.tobytes(),check=True)
    original=raw_frames(source);ctx=JobContext(tmp_path,'pixels',lambda _:None,lambda:False,lambda *_:None)
    outputs={}
    for transition in ('cut','crossfade'):
        mapping={'digest':transition,'fps':12,'shot_lengths_seconds':[1.,1.],'transition':transition,'transition_frames':3 if transition=='crossfade' else 0}
        plan=block_shot_plan(mapping,'block',30)
        output,receipt=render_shot_plan(plan,source_args=['-stream_loop','-1','-i',str(source)],
            source_identity={'sha256':file_hash(source)},filter_for_frames=lambda _: 'fps=12',cache=tmp_path/'cache',ctx=ctx)
        outputs[transition]=raw_frames(output)
        assert len(outputs[transition])==30 and receipt['metadata']['has_audio'] is False
        assert receipt['plan']['total_frames']==30
        _,cached=render_shot_plan(plan,source_args=['-stream_loop','-1','-i',str(source)],
            source_identity={'sha256':file_hash(source)},filter_for_frames=lambda _: 'fps=12',cache=tmp_path/'cache',ctx=ctx)
        assert cached['cached'] and cached['sha256']==receipt['sha256']
    for start in (12,24):
        assert np.abs(outputs['cut'][start].astype(float)-original[0]).mean()<2
        assert outputs['cut'][start-1].mean()-outputs['cut'][start].mean()>45
        assert outputs['crossfade'][start].mean()>outputs['cut'][start].mean()+45
        expected=(original[13].astype(float)*2+original[1])/3
        assert np.abs(outputs['crossfade'][start+1].astype(float)-expected).mean()<3
        assert np.abs(outputs['crossfade'][start+3].astype(float)-original[3]).mean()<3


@pytest.mark.parametrize('provider',['camera','demo'])
def test_actual_story_repeated_rhythm_preserves_full_pcm_words_and_generation_cache(measured,tmp_path,monkeypatch,provider):
    _,_,binding=measured;config=config_for(binding);baseline=config.model_copy(update={'reference_profiles':[]})
    if provider=='demo':
        config=config.model_copy(update={'animation_provider':'demo','animated_scene_count':2,'animation_resolution':'160p','clip_seconds':3})
        baseline=config.model_copy(update={'reference_profiles':[]})
    context=lambda name:JobContext(tmp_path,name,lambda _:None,lambda:False,lambda *_:None)
    original=run_story(baseline,tmp_path/'original',context('original'))
    original_scenes=original['plan']['scenes'];voice_sha=file_hash(tmp_path/'original/narration.wav')
    import autotube.illustrations
    monkeypatch.setattr(autotube.illustrations,'render_illustration',lambda *a,**k:pytest.fail('Ready image must be reused'))
    import autotube.local_animation
    monkeypatch.setattr(autotube.local_animation,'procedural_animation',lambda *a,**k:pytest.fail('Ready motion must be reused'))
    from studio.story_reference_analysis import _Session
    monkeypatch.setattr(_Session,'run',lambda *a,**k:pytest.fail('Reference must not be analysed again'))
    for transition in ('cut','crossfade'):
        config.reference_profiles[0].execution.transition=transition
        config.reference_profiles[0].execution.transition_seconds=.05
        accepted=accept(config,tmp_path).model_copy(update={'generation_policy':'cache_only'})
        result=run_story(accepted,tmp_path/transition,context(transition))
        assert file_hash(tmp_path/transition/'narration.wav')==voice_sha
        assert [s['source_narration'] for s in result['plan']['scenes']]==[b.text for b in config.story_blocks]
        assert [s['image']['sha256'] for s in result['plan']['scenes']]==[s['image']['sha256'] for s in original_scenes]
        assert [[c['sha256'] for c in s['clips']] for s in result['plan']['scenes']]==[[c['sha256'] for c in s['clips']] for s in original_scenes]
        assert result['cache_hits']['audio']==result['cache_hits']['images']==2
        assert result['duration']==original['duration']
        for scene in result['plan']['scenes']:
            receipt=scene['reference_execution'];plan=receipt['plan']
            assert len(plan['shots'])>1 and receipt['new_generation_calls']==0
            assert abs(plan['duration_seconds']-(scene['render_end']-scene['render_start']))<1e-9
        with wave.open(str(tmp_path/transition/'narration.wav')) as audio:
            assert audio.getnframes()>48000
    rebuilt=run_story(accepted,tmp_path/'replay',context('replay'))
    assert all(s['reference_execution']['cached'] for s in rebuilt['plan']['scenes'])
    assert file_hash(tmp_path/'replay/narration.wav')==voice_sha


def test_imported_profile_keeps_explicit_rhythm_and_runs_without_source_video(measured, tmp_path, monkeypatch):
    """The combined archive/execution contract must preserve the accepted plan."""
    from studio.store import Store
    from studio.story_reference_archives import ArchiveRequest, export_archive, import_archive, profile_origin
    _, profile, binding = measured
    config = config_for(binding)
    config.reference_profiles[0].execution.transition = 'crossfade'
    config.reference_profiles[0].execution.transition_seconds = .05
    config = accept(config, tmp_path)
    before = compile_story_reference_directives(config, tmp_path)[0]['execution']
    exported = export_archive(tmp_path, Store(tmp_path), ArchiveRequest(bindings=config.reference_profiles))
    archive = tmp_path/'cache/reference-archives/exports'/(exported['archive_id']+'.zip')
    destination = tmp_path/'fresh'; store = Store(destination)
    imported = import_archive(destination, store, archive, expected_sha256=exported['sha256'], accept_external_history=True)
    assert store.assets() == []  # Original reference video/audio were not transported.
    assert profile_origin(destination, profile['id'])[0]['authentication'] == 'external_history_not_authenticated'
    config = StoryConfig.model_validate(config.model_dump() | {'reference_profiles': imported['bindings']})
    assert compile_story_reference_directives(config, destination)[0]['execution'] == before
    from studio.story_reference_analysis import _Session
    monkeypatch.setattr(_Session, 'run', lambda *a, **k: pytest.fail('Imported measurements must not be regenerated'))
    context = lambda name: JobContext(destination, name, lambda _: None, lambda: False, lambda *_: None)
    first = run_story(config, destination/'first', context('first'))
    repeated = run_story(config.model_copy(update={'generation_policy': 'cache_only'}), destination/'repeat', context('repeat'))
    assert first['duration'] == repeated['duration']
    assert [scene['source_narration'] for scene in first['plan']['scenes']] == [block.text for block in config.story_blocks]
    assert repeated['cache_hits']['images'] == repeated['cache_hits']['audio'] == 2
    assert file_hash(destination/'first/narration.wav') == file_hash(destination/'repeat/narration.wav')
    for scene in repeated['plan']['scenes']:
        execution = scene['reference_execution']
        assert execution['cached'] and execution['plan']['mapping_digest'] == before['digest']
        assert execution['plan']['transition'] == 'crossfade'
        assert execution['source_audio_used'] is False and execution['source_media_inserted'] is False
    subprocess.run([ffmpeg(), '-v', 'error', '-xerror', '-i', str(destination/'repeat/output.mp4'), '-f', 'null', '-'], check=True, capture_output=True)


def test_completed_story_transfer_preserves_rhythm_montage_and_all_native_media(measured, tmp_path, monkeypatch):
    from studio.store import Store
    from studio.runtime import atomic_json
    from studio.story_job_archives import ExportRequest, export_job, import_job_archive
    _, _, binding = measured
    config = config_for(binding)
    config.reference_profiles[0].execution.transition = 'crossfade'
    config.reference_profiles[0].execution.transition_seconds = .05
    config = accept(config, tmp_path)
    source = Store(tmp_path)
    job = source.enqueue({'mode': 'story', 'config': config.model_dump()})
    config = StoryConfig.model_validate(job['config'])
    root = tmp_path/'jobs'/job['id']; root.mkdir(parents=True)
    atomic_json(root/'config.json', {'mode': 'story', 'kind': 'automatic', 'config': config.model_dump(), 'execution_context': {}})
    first = run_story(config, root, JobContext(tmp_path, job['id'], source.asset, lambda: False, lambda *_: None))
    source.finish_job(job['id'], 'completed', result=first)
    exported = export_job(source, job['id'], ExportRequest())
    path = tmp_path/'cache/story-archives/exports'/(exported['archive_id']+'.zip')
    target = Store(tmp_path/'fresh')
    imported = import_job_archive(target, path, expected_sha256=exported['sha256'], accept_external_history=True)['job']
    assert target.assets() == []
    from fastapi.testclient import TestClient
    from studio.api import create_app
    from uuid import uuid4
    with TestClient(create_app(target.directory), headers={'X-Felinema': '1'}) as client:
        response = client.post('/api/story/jobs/'+imported['id']+'/rebuild', json={
            'config': imported['config'], 'request_id': str(uuid4())})
    assert response.status_code == 200, response.text
    queued = response.json()
    def forbidden(*a, **k):
        pytest.fail('Portable rhythm rebuild must use the original native materials')
    monkeypatch.setattr('autotube.story._local_speech', forbidden)
    monkeypatch.setattr('autotube.illustrations.render_illustration', forbidden)
    monkeypatch.setattr('studio.story_reference_analysis._Session.run', forbidden)
    output = target.directory/'jobs'/queued['id']
    rebuilt = run_story(StoryConfig.model_validate(queued['config']), output,
        JobContext(target.directory, queued['id'], target.asset, lambda: False, lambda *_: None))
    assert rebuilt['duration'] == first['duration']
    assert file_hash(output/'narration.wav') == file_hash(root/'narration.wav')
    assert rebuilt['cache_hits']['audio'] == rebuilt['cache_hits']['images'] == 2
    for before, after in zip(first['plan']['scenes'], rebuilt['plan']['scenes']):
        assert after['source_narration'] == before['source_narration']
        assert after['reference_execution']['cached']
        assert after['reference_execution']['sha256'] == before['reference_execution']['sha256']
        assert after['reference_execution']['plan']['transition'] == 'crossfade'
        assert after['image']['sha256'] == before['image']['sha256']
    subprocess.run([ffmpeg(), '-v', 'error', '-xerror', '-i', str(output/'output.mp4'),
                    '-map', '0:v:0', '-map', '0:a:0', '-f', 'null', '-'], check=True, capture_output=True)
