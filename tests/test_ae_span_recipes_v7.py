"""Source/media + executed JSX contract only; never a live Adobe acceptance."""
import copy
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest

from studio.ae_recipes import caption_keys
from studio.after_effects import build_source_spec,build_source_jsx,source_capabilities,validate_source_config
from studio.models import Cue,ProjectConfig,Subtitles
from studio.runtime import ffmpeg
from studio.timeline import apply_drop,build_timeline,output_to_source
from test_editor import media


def prepared(media):
    root,assets,ctx=media
    for asset in assets.values():asset['hash']=hashlib.sha256(Path(asset['path']).read_bytes()).hexdigest()
    config=ProjectConfig(mode='edits',format='16:9',resolution=360,fps=24,
        clips=[{'asset_id':'video','start':0,'end':2}],
        effects={'zoom':.12,'shake':.3,'blur':2,'glow':.4,'motion_blur':True,'dynamic_accents':True,'flash':True},
        edits={'drop':{'enabled':True,'beat_sync':'grid','placement':'manual','start':.5,'bpm':120}},
        subtitles={'enabled':True,'shadow':0,'animation':'rise','exit_animation':'fade',
                   'animation_speed':2,'animation_intensity':1.5})
    timeline=build_timeline(config,ctx.asset)
    timeline.cues=[Cue(start=.1,end=.4,text='Кавычки "; app.quit(); // — данные'),Cue(start=.8,end=1.8,text='Вторая реплика')]
    before=copy.deepcopy(timeline)
    timeline=apply_drop(timeline,config,ctx)
    audio=root/'mix.wav'
    subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-y','-i',assets['video']['path'],'-vn','-c:a','pcm_s16le',str(audio)],check=True)
    spec=build_source_spec(timeline,ctx,audio_path=audio,prepared_path=root/'not-an-actual-project.aep',status_path=root/'status.json')
    return config,before,timeline,spec


def execute_jsx(root,spec,**options):
    if not shutil.which('node'):pytest.skip('Node required for executable JSX contract')
    script=root/'source.jsx';trace=root/'trace.json'
    script.write_text(build_source_jsx(spec),encoding='utf-8')
    subprocess.run(['node',str(Path(__file__).parent/'fixtures/ae_source_runtime.cjs'),str(script),str(trace),json.dumps(options)],check=True,capture_output=True,text=True)
    return json.loads(trace.read_text()),json.loads(Path(spec['status']).read_text())


def test_drop_source_spec_keeps_original_intervals_provenance_and_selective_effects(media):
    config,before,timeline,spec=prepared(media)
    assert spec['schema']==2 and spec['drop_plan']==timeline.drop_plan
    assert not spec['adobe_execution_verified'] and not source_capabilities()['live_adobe_verified']
    assert timeline.final_duration==before.final_duration and timeline.cues==before.cues
    assert all(marker['kind']=='bpm_grid' for marker in spec['drop_plan'])
    assert spec['sources'][0]['sha256']==hashlib.sha256(Path(spec['sources'][0]['path']).read_bytes()).hexdigest()
    assert len(spec['layers'])==len(timeline.spans)>1
    active=inactive=flashes=0
    for row,span in zip(spec['layers'],timeline.spans):
        assert (row['start'],row['end'])==(span.out_in,span.out_out)
        assert row['effect_tag']==span.effect
        for at,value in zip(row['remap_times'],row['remap_values']):assert value==pytest.approx(output_to_source(span,span.out_in+at))
        if span.effect:
            active+=1;assert row['effects']['blur']==2 and row['effects']['motion_blur']
            assert max(row['zoom_multipliers'])>1
        else:
            inactive+=1;assert row['zoom_times']==[] and row['effects']['shake']==row['effects']['blur']==row['effects']['glow']==0
            assert not row['effects']['motion_blur']
        if row['flash_keys']:
            flashes+=1;keys=row['flash_keys'];assert span.effect=='accent-flash'
            assert keys['times'][0]==span.out_in and keys['times'][-1]==span.out_out
            assert keys['values'][0]==70 and keys['values'][-1]<keys['values'][0]
    assert active and inactive and flashes
    assert flashes==sum(marker['flash_allowed'] for marker in spec['drop_plan'])
    # Retain actual per-frame source mapping; no new film analysis is required.
    assert spec['layers'][0]['remap_values'][0]==0 and spec['layers'][-1]['remap_values'][-1]==2


@pytest.mark.parametrize('animation',['none','fade','pop','rise'])
@pytest.mark.parametrize('duration',[.001,.04,1.0])
def test_caption_parameters_produce_finite_bounded_keys_without_changing_words(animation,duration):
    cue={'start':2,'end':2+duration,'text':'Exact unmodified phrase'}
    style=Subtitles(animation=animation,exit_animation='fade',shadow=0)
    keys=caption_keys(cue,style,1920,1080,60)
    assert keys['times']==sorted(set(keys['times']))
    assert keys['times'][0]==2 and keys['times'][-1]==2+duration
    assert len(keys['times'])==len(keys['opacity'])==len(keys['scale'])==len(keys['position_offset'])
    assert all(0<=value<=100 for value in keys['opacity']) and keys['opacity'][-1]==0
    if animation in {'fade','rise'}:assert keys['opacity'][0]==0
    if animation=='pop':assert keys['scale'][0]==[82,82] and keys['scale'][-1]==[100,100]
    if animation=='rise':assert keys['position_offset'][0]==[0,36] and keys['position_offset'][-1]==[0,0]
    assert cue['text']=='Exact unmodified phrase'


def test_caption_strength_and_speed_change_keys_and_static_remains_static():
    cue={'start':0,'end':2,'text':'Caption'}
    assert caption_keys(cue,Subtitles(),1920,1080,24) is None
    first=Subtitles(animation='pop',animation_speed=1,animation_intensity=1)
    stronger=first.model_copy(update={'animation_speed':2,'animation_intensity':2})
    a=caption_keys(cue,first,1920,1080,24);b=caption_keys(cue,stronger,1920,1080,24)
    assert a['times']!=b['times'] and b['scale'][0][0]<a['scale'][0][0]
    assert a['scale'][-1]==b['scale'][-1]==[100,100]


def test_off_frame_caption_keys_include_composition_frames_and_exact_boundaries():
    keys=caption_keys({'start':.01,'end':.2},Subtitles(animation='pop',shadow=0),1920,1080,30)
    assert keys['times'][0]==.01 and keys['times'][-1]==.2
    assert all(frame/30 in keys['times'] for frame in range(1,6))
    assert .01+1/30 not in keys['times']


def test_jsx_executes_expected_layer_keys_imports_and_text_without_adobe(media):
    root,_,_=media;_,_,_,spec=prepared(media)
    trace,status=execute_jsx(root,spec)
    assert status['ok'] and not trace['adobe_executed'] and trace['quit']
    assert trace['saved']==[spec['prepared']] and not Path(spec['prepared']).exists()
    assert {row['path'] for row in trace['imports']}=={spec['sources'][0]['path'],spec['audio']}
    comp=next(row for row in trace['comps'] if row['name']=='FELINEMA_RENDER')
    assert (comp['width'],comp['height'],comp['fps'],comp['duration'])==(640,360,24,2)
    shots={row['name']:row for row in comp['records'] if row['kind']=='footage' and row['source'].get('comp')}
    for item in spec['layers']:
        layer=shots[item['name']]
        assert (layer['startTime'],layer['inPoint'],layer['outPoint'])==(item['start'],item['start'],item['end'])
        assert layer['motionBlur']==item['effects']['motion_blur']
        assert bool(layer['effects'])==bool(item['effect_tag'])
        assert len(layer['props']['ADBE Scale']['keys'])==len(item['zoom_times'])
    flashes=[row for row in comp['records'] if row['kind']=='solid']
    for row in flashes:
        expected=next(item for item in spec['layers'] if row['name']==item['name']+' DROP flash')
        assert row['blendingMode']=='add' and row['color']==[1,1,1]
        assert [key['time'] for key in row['props']['ADBE Opacity']['keys']]==expected['flash_keys']['times']
        assert [key['value'] for key in row['props']['ADBE Opacity']['keys']]==expected['flash_keys']['values']
    captions=list(reversed([row for row in comp['records'] if row['kind']=='text']))
    assert [row['content'] for row in captions]==[cue['text'] for cue in spec['captions']]
    for row,cue in zip(captions,spec['captions']):
        assert row['text']['value']['font']=='DejaVuSans'
        assert [key['value'] for key in row['props']['ADBE Opacity']['keys']]==cue['transform_keys']['opacity']
        assert row['props']['ADBE Position']['keys'][0]['value'][1]>row['props']['ADBE Position']['keys'][-1]['value'][1]
    destination=os.environ.get('FELINEMA_AE_RECIPE_EVIDENCE')
    if destination:
        folder=Path(destination);folder.mkdir(parents=True,exist_ok=True)
        evidence=copy.deepcopy(spec)
        for source in evidence['sources']:
            target=folder/('source'+Path(source['path']).suffix);shutil.copy2(source['path'],target)
            source['path']=str(target.resolve())
        shutil.copy2(spec['audio'],folder/'mix.wav')
        evidence.update(audio=str((folder/'mix.wav').resolve()),prepared=str((folder/'not-an-actual-project.aep').resolve()),status=str((folder/'contract-status.json').resolve()))
        trace,status=execute_jsx(folder,evidence)
        (folder/'source-spec.json').write_text(json.dumps(evidence,indent=2,ensure_ascii=False)+'\n',encoding='utf-8')
        (folder/'verification.json').write_text(json.dumps({'adobe_executed':False,'scope':'executed synthetic Adobe API contract; procedural source media',
            'source_sha256':evidence['sources'][0]['sha256'],'audio_sha256':hashlib.sha256((folder/'mix.wav').read_bytes()).hexdigest(),
            'source_layers':len(evidence['layers']),'accent_layers':sum(bool(item['effect_tag']) for item in evidence['layers']),
            'flash_layers':len(flashes),'caption_texts':[cue['text'] for cue in evidence['captions']],
            'aep_created':False,'actual_adobe_render':None,'external_requests':0},indent=2,ensure_ascii=False)+'\n',encoding='utf-8')


@pytest.mark.parametrize('options,reason',[
    ({'occupied':True},'existing project preserved'),({'noFonts':True},'Missing caption font'),
    ({'effects':[]},'Missing effect matchName'),({'missingParameter':'ADBE Glo2-0004'},'Missing effect parameter'),
    ({'oversizeText':True},'Caption exceeds Adobe safe area'),
])
def test_jsx_diagnostics_do_not_save_success_for_unsupported_runtime(media,options,reason):
    root,_,_=media;_,_,_,spec=prepared(media)
    trace,status=execute_jsx(root,spec,**options)
    assert not status['ok'] and reason in status['message'] and trace['saved']==[]
    assert trace['quit'] is not bool(options.get('occupied'))


def test_unmapped_operations_and_orphan_accent_are_still_blocked(media):
    root,_,ctx=media;config,_,timeline,spec=prepared(media)
    for change in ({'lut_id':'lut'},{'rgb_split':.3},{'grain':.2},{'vignette':.3},{'contrast':1.2}):
        changed=config.model_copy(deep=True);changed.effects=changed.effects.model_copy(update=change)
        with pytest.raises(ValueError,match='не поддерживает'):validate_source_config(changed)
    timeline.drop_plan=[]
    with pytest.raises(ValueError,match='matching measured timeline marker'):
        build_source_spec(timeline,ctx,audio_path=spec['audio'],prepared_path=root/'x.aep',status_path=root/'x.json')


def test_subframe_span_does_not_create_transform_key_after_its_outpoint(media):
    root,_,ctx=media
    config=ProjectConfig(mode='edits',clips=[{'asset_id':'video','end':1}],effects={'zoom':.2})
    timeline=build_timeline(config,ctx.asset)
    # The source-spec contract accepts a supplied measured timeline. The normal
    # timeline builder quantizes complete clips, so supply its short tail here.
    timeline.spans[0].src_out=timeline.spans[0].out_out=.02
    timeline.content_duration=timeline.final_duration=.02
    spec=build_source_spec(timeline,ctx,audio_path=root/'mix.wav',prepared_path=root/'x.aep',status_path=root/'status.json')
    layer=spec['layers'][-1]
    assert layer['duration']<1/config.fps
    assert layer['zoom_times'][0]==layer['start'] and layer['zoom_times'][-1]<=layer['end']


def test_drop_marker_rounded_to_final_frame_is_retained_without_a_flash(media):
    root,_,ctx=media
    config=ProjectConfig(mode='edits',fps=24,clips=[{'asset_id':'video','end':2}],effects={'dynamic_accents':True,'flash':True},
        edits={'drop':{'enabled':True,'beat_sync':'grid','placement':'manual','start':1.99}})
    timeline=apply_drop(build_timeline(config,ctx.asset),config,ctx)
    assert timeline.drop_plan[0]['time']==timeline.final_duration
    spec=build_source_spec(timeline,ctx,audio_path=root/'mix.wav',prepared_path=root/'x.aep',status_path=root/'status.json')
    assert spec['drop_plan']==timeline.drop_plan and not any(layer['flash_keys'] for layer in spec['layers'])


def test_actual_auto_subtitle_selection_cannot_silently_become_a_simple_ae_recipe(media,monkeypatch):
    from studio.after_effects import RendererSettings,render_source_configured
    root,assets,ctx=media;config,_,timeline,_=prepared(media)
    config.subtitles.selection_mode='auto';config.subtitles.allowed_families=['animated']
    timeline.config=config.model_dump()
    monkeypatch.setattr(ctx,'run',lambda *a,**k:pytest.fail('No Adobe or media process before resolved unsupported style is rejected'))
    with pytest.raises(ValueError,match='кинетический стиль субтитров'):
        render_source_configured(RendererSettings(),assets['video']['path'],timeline,root/'auto',ctx)
    actual=json.loads((root/'auto/after-effects/source-captions/captions.json').read_text())
    assert actual['style']['preset']!='clean' and actual['style_selection']['mode']=='auto'
