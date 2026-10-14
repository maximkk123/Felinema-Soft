from pathlib import Path
import json
import math
import subprocess
import pytest
from PIL import Image
from pydantic import ValidationError
from studio.models import ProjectConfig, Clip, Crop, Cue, SpeedPoint, Span
from studio.timeline import dimensions, elapsed, source_elapsed, source_to_output, output_to_source, build_timeline, remap_cues
from studio.runtime import JobContext, Cancelled, ffmpeg
from studio.media import probe
from studio.render import execute, preflight, prepared_config


def test_strict_models_migration_and_bounds():
    assert ProjectConfig(version=1,mode='banners').mode=='general'
    for value in (float('nan'),float('inf')):
        with pytest.raises(ValidationError): ProjectConfig(source_volume=value)
    with pytest.raises(ValidationError): ProjectConfig(made_up=True)
    with pytest.raises(ValidationError): Crop(x=.5,w=.6)
    with pytest.raises(ValidationError): Clip(asset_id='a',start=2,end=1)
    with pytest.raises(ValidationError): Clip(asset_id='a',speed_curve=[{'at':0,'speed':1},{'at':.7,'speed':2}])
    assert dimensions(2160,'16:9')==(3840,2160)
    assert dimensions(2160,'9:16')==(2160,3840)


def test_analytical_curve_inverse_and_subtitle_map():
    c=Clip(asset_id='a',end=10,speed_curve=[{'at':0,'speed':.5},{'at':.4,'speed':2},{'at':1,'speed':1}])
    for source in [0,.1,2,3.9,4,7,9.9,10]:
        assert source_elapsed(c,elapsed(c,source,10),10)==pytest.approx(source,abs=1e-9)
    span=Span(asset_id='a',src_in=3,src_out=13,out_in=2,out_out=2+elapsed(c,10,10),speed_curve=c.speed_curve)
    assert output_to_source(span,source_to_output(span,8))==pytest.approx(8)


@pytest.fixture
def media(tmp_path):
    source=tmp_path/'исходник.mp4'
    subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-y','-f','lavfi','-i','testsrc2=size=320x180:rate=24','-f','lavfi','-i','sine=frequency=330:sample_rate=48000','-t','2','-c:v','libx264','-threads','2','-pix_fmt','yuv420p','-c:a','aac',str(source)],check=True)
    image=tmp_path/'scene.png';Image.new('RGB',(640,360),'#becbaa').save(image)
    ad=tmp_path/'ad.png';Image.new('RGB',(150,100),'#e9b19b').save(ad)
    assets={}
    for ident,path in [('video',source),('image',image),('ad',ad)]:
        assets[ident]={'id':ident,'name':path.name,'path':str(path),'hash':ident,'category':probe(path)['type'],'metadata':probe(path)}
    ctx=JobContext(tmp_path/'data','editor-test',assets.get,lambda:False,lambda *args:None)
    return tmp_path,assets,ctx


def test_general_direct_export_does_not_mutate_cloud_profile(media):
    root,assets,ctx=media
    cfg=ProjectConfig(clips=[{'asset_id':'video','start':.2,'end':1.2}],format='16:9',resolution=360,fps=24,automation={'planner':'cloud','execution_mode':'cloud','approved':True},renderer={'engine':'after_effects'},subtitles={'enabled':True,'cues':[{'start':0,'end':.9,'text':'Привет, Felinema!'}]},overlays=[{'text':'Тест %: {без команд}','end':.8}])
    result=execute(cfg,'export',root/'output',ctx)
    assert (root/'output'/result['output']).is_file()
    assert result['verification']['width']==640
    assert result['verification']['height']==360
    assert cfg.renderer.engine=='after_effects' and cfg.automation.approved
    assert json.loads((root/'output/timeline.json').read_text(encoding='utf-8'))['config']['renderer']['engine']=='native'
    again=execute(cfg,'export',root/'again',ctx)
    assert again['verification']['render_performance']['cache_hits']==1


def test_plan_is_not_video_and_edited_plan_is_used(media):
    root,assets,ctx=media
    cfg=ProjectConfig(mode='edits',clips=[{'asset_id':'video'}],format='16:9',resolution=360,fps=24,automation={'target_duration':1})
    result=execute(cfg,'plan',root/'plan',ctx)
    assert 'output' not in result and result['plan']['clips']
    result['plan']['clips'][0]['start']=.5;result['plan']['clips'][0]['end']=1
    output=execute(cfg,'export',root/'export',ctx,result['plan'])
    assert output['verification']['duration']==pytest.approx(.5,abs=.065)
    timeline=json.loads((root/'export/timeline.json').read_text(encoding='utf-8'))
    assert timeline['spans'][0]['src_in']==.5


def test_reaction_and_frozen_ad(media):
    root,assets,ctx=media
    cfg=ProjectConfig(clips=[{'asset_id':'video','end':1}],format='9:16',resolution=360,fps=24,banners={'template':'reaction','webcam_id':'video','gameplay_id':'video','ad':{'enabled':True,'asset_id':'ad','image_duration':.5,'at':.5}},subtitles={'enabled':True,'cues':[{'start':.2,'end':.8,'text':'Фраза до и после рекламы'}]})
    result=execute(cfg,'export',root/'reaction',ctx)
    assert result['verification']['duration']==pytest.approx(1.5,abs=.065)
    timeline=json.loads((root/'reaction/timeline.json').read_text(encoding='utf-8'))
    assert [(c['start'],c['end']) for c in timeline['cues']]==[(.2,.5),(1.,1.3)]


def test_faceless_own_assets_and_exact_duration_failure(media):
    root,assets,ctx=media
    cfg=ProjectConfig(mode='faceless',resolution=360,format='16:9',fps=24,faceless={'scenes':[{'image_id':'image','duration':.5,'text':'Новая история','motion':'zoom_in'}]},subtitles={'enabled':True})
    result=execute(cfg,'automatic',root/'faceless',ctx)
    assert result['verification']['duration']==pytest.approx(.5,abs=.065)
    cfg.faceless.duration_mode='exact';cfg.faceless.target_duration=5
    with pytest.raises(ValueError,match='Exact duration'):
        execute(cfg,'export',root/'bad',ctx)
    assert not (root/'bad/output.mp4').exists()


def test_4k_actual_encoded_dimensions(media):
    root,assets,ctx=media
    cfg=ProjectConfig(clips=[{'asset_id':'image','end':.125}],resolution=2160,format='16:9',fps=24,quality='draft',normalize=False)
    result=execute(cfg,'export',root/'4k',ctx)
    assert result['verification']['width']==3840 and result['verification']['height']==2160


def test_continuous_rejects_retiming(media):
    _,_,ctx=media
    cfg=ProjectConfig(mode='autocut',clips=[{'asset_id':'video','speed':2}])
    assert not preflight(cfg,'autocut',ctx)['ok']


def test_source_captions_follow_speed_and_ad(media):
    _,assets,_=media
    cfg=ProjectConfig(clips=[{'asset_id':'video','end':2,'speed':2}],banners={'ad':{'enabled':True,'asset_id':'ad','at':.5,'image_duration':1}})
    timeline=build_timeline(cfg,assets.get)
    cues=remap_cues([Cue(start=.4,end=1.6,text='Время',words=[{'start':.4,'end':.8,'text':'Время'}])],timeline,'source','video')
    assert cues[0].start==pytest.approx(.2)
    assert cues[-1].end==pytest.approx(1.8)
    assert cues[0].words[0].end==pytest.approx(.4)


def test_nonlinear_speed_curve_export_uses_same_duration(media):
    root,assets,ctx=media
    cfg=ProjectConfig(clips=[{'asset_id':'video','end':1,'speed_curve':[{'at':0,'speed':.5},{'at':1,'speed':2}]}],source_volume=0,format='16:9',resolution=360,fps=24)
    result=execute(cfg,'export',root/'speed',ctx)
    expected=math.log(4)/1.5
    assert result['verification']['duration']==pytest.approx(expected,abs=.065)


def test_transitions_and_music_pause(media):
    root,assets,ctx=media
    cfg=ProjectConfig(clips=[{'asset_id':'video','end':.8},{'asset_id':'video','start':1,'end':1.8}],format='16:9',resolution=360,fps=24,transition='fade',transition_duration=.2,music_id='video',source_volume=0,banners={'ad':{'enabled':True,'asset_id':'ad','image_duration':.5,'at':.5}})
    result=execute(cfg,'export',root/'music-ad',ctx)
    timeline=json.loads((root/'music-ad/timeline.json').read_text(encoding='utf-8'))
    assert result['verification']['duration']==pytest.approx(timeline['final_duration'],abs=.065)
    audio=subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-i',str(root/'music-ad/output.mp4'),'-ss','0.65','-t','0.2','-vn','-f','f32le','-ac','1','-ar','8000','-'],capture_output=True,check=True).stdout
    import numpy as np
    assert np.max(np.abs(np.frombuffer(audio,dtype='<f4')))<.01


def test_autocut_separate_outputs_and_no_random_padding(media):
    root,assets,ctx=media
    source=root/'scenes.mp4'
    command=[ffmpeg(),'-hide_banner','-loglevel','error','-y']
    for color in ('black','white','black','white'):
        command+=['-f','lavfi','-i',f'color=c={color}:s=320x180:r=24:d=1']
    command+=['-filter_complex','[0:v][1:v][2:v][3:v]concat=n=4:v=1:a=0[v]','-map','[v]','-c:v','libx264','-threads','2',str(source)]
    subprocess.run(command,check=True)
    assets['scenes']={'id':'scenes','name':source.name,'path':str(source),'hash':'scenes','category':'video','metadata':probe(source)}
    cfg=ProjectConfig(mode='autocut',clips=[{'asset_id':'scenes'}],format='16:9',resolution=360,fps=24,autocut={'count':5,'min_duration':.8,'max_duration':1.2})
    result=execute(cfg,'autocut',root/'continuous',ctx)
    assert 1<len(result['outputs'])<5
    intervals=[]
    for item in result['outputs']:
        path=root/'continuous'/item['filename'];assert path.is_file()
        check=json.loads((path.parent/'verification.json').read_text(encoding='utf-8'))
        interval=check['continuous_source_interval'];intervals.append((interval['start'],interval['end']))
    assert len(set(intervals))==len(intervals)
    cfg.autocut.selection='montage';cfg.autocut.max_duration=2.2;cfg.autocut.min_duration=1.8;cfg.autocut.count=2
    result=execute(cfg,'autocut',root/'montage',ctx)
    assert len(result['outputs'])==2
    all_spans=[]
    for item in result['outputs']:
        path=root/'montage'/item['filename'];timeline=json.loads((path.parent/'timeline.json').read_text(encoding='utf-8'))
        assert len(timeline['spans'])>=2
        all_spans.extend((s['src_in'],s['src_out']) for s in timeline['spans'])
    assert len(set(all_spans))==len(all_spans)


def test_cancel_does_not_publish_output(media):
    root,assets,_=media
    ctx=JobContext(root/'cancel-data','cancelled',assets.get,lambda:True,lambda *args:None)
    cfg=ProjectConfig(clips=[{'asset_id':'video','end':1}],resolution=360)
    with pytest.raises(Cancelled): execute(cfg,'export',root/'cancel',ctx)
    assert not (root/'cancel/output.mp4').exists()


def test_drop_impact_and_kinetic_cyrillic(media):
    root,assets,ctx=media
    cfg=ProjectConfig(mode='edits',clips=[{'asset_id':'video','end':1}],resolution=360,format='16:9',fps=24,source_volume=0,edits={'drop':{'enabled':True,'beat_sync':'grid','bpm':120}},effects={'speed_ramp':'impact','dynamic_accents':True,'flash':True,'zoom':.1,'glow':.15},subtitles={'enabled':True,'animation':'letters','cues':[{'start':0,'end':.9,'text':'При́вет, кот!'}]})
    result=execute(cfg,'export',root/'drop',ctx)
    assert result['verification']['duration']==pytest.approx(1,abs=.065)
    drop=json.loads((root/'drop/drop_plan.json').read_text(encoding='utf-8'))
    assert drop['markers'] and all(m['kind']=='bpm_grid' for m in drop['markers'])
    timeline=json.loads((root/'drop/timeline.json').read_text(encoding='utf-8'))
    assert len(timeline['spans'])>1
    assert all(a['out_out']==pytest.approx(b['out_in']) for a,b in zip(timeline['spans'],timeline['spans'][1:]))


def test_pause_removal_retains_words_and_remaps_captions(media):
    root,assets,ctx=media
    # The gap is actually silent; timestamps alone must never authorize a cut.
    quiet=root/'measured-silence.mp4'
    subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-y','-i',assets['video']['path'],'-af',"volume=enable='between(t,0.4,1.6)':volume=0",'-c:v','copy','-c:a','aac',str(quiet)],check=True)
    assets['video'].update(path=str(quiet),hash='quiet',metadata=probe(quiet))
    cfg=ProjectConfig(mode='edits',clips=[{'asset_id':'video','end':2}],resolution=360,format='16:9',fps=24,edits={'remove_pauses':True,'pause_threshold':.5,'pause_padding':.05},subtitles={'enabled':True,'cue_timing':'source','cue_asset_id':'video','cues':[{'start':.1,'end':1.9,'text':'Первая вторая','words':[{'start':.1,'end':.4,'text':'Первая'},{'start':1.6,'end':1.9,'text':'вторая'}]}]})
    result=execute(cfg,'export',root/'pauses',ctx)
    assert result['verification']['duration']==pytest.approx(.94,abs=.085)
    timeline=json.loads((root/'pauses/timeline.json').read_text(encoding='utf-8'))
    assert len(timeline['spans'])==2
    assert timeline['spans'][0]['src_out']>=.4
    assert timeline['spans'][1]['src_in']<=1.6
    assert timeline['cues'][-1]['words'][-1]['end']<1.05


def test_continuing_gameplay_ad_renders(media):
    root,assets,ctx=media
    cfg=ProjectConfig(clips=[{'asset_id':'video','end':1}],resolution=360,format='16:9',fps=24,banners={'template':'simple','gameplay_id':'video','gameplay_volume':.1,'ad':{'enabled':True,'asset_id':'ad','image_duration':.5,'at':.5,'gameplay':'continue'}})
    result=execute(cfg,'export',root/'continued',ctx)
    assert result['verification']['duration']==pytest.approx(1.5,abs=.065)


def test_style_preserves_media_budget_text_and_resolution():
    from studio.editor_api import apply_style,style_profiles
    cfg=ProjectConfig(mode='edits',resolution=2160,format='16:9',clips=[{'asset_id':'keep'}],automation={'budget_usd':1.23,'target_duration':33},subtitles={'enabled':False,'cues':[{'start':0,'end':1,'text':'Не изменять!'}]})
    for profile in style_profiles():
        changed=apply_style(cfg,profile['id'])
        assert changed.clips==cfg.clips and changed.resolution==2160 and changed.format=='16:9'
        assert changed.subtitles.cues==cfg.subtitles.cues and not changed.subtitles.enabled
        assert changed.automation.budget_usd==1.23 and changed.automation.target_duration==33


def test_subtitle_preview_actual_ass_png(tmp_path):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from studio.editor_api import create_router
    import base64,io
    class Store:
        def asset(self,ident):return None
    app=FastAPI();app.include_router(create_router(tmp_path,Store(),lambda p:p))
    response=TestClient(app).post('/api/subtitles/preview',json={'text':'Привет, мир!','config':{'animation':'pop'},'format':'16:9'})
    assert response.status_code==200,response.text
    data=base64.b64decode(response.json()['image'].split(',',1)[1])
    with Image.open(io.BytesIO(data)) as image:
        assert image.size==(640,360)
        assert len(image.getcolors(maxcolors=1000000))>1


def test_face_tracking_no_face_stays_inside_manual_crop(media):
    pytest.importorskip('cv2')
    root,assets,ctx=media
    from studio.analysis import face_track
    clip=Clip(asset_id='video',end=.5,crop={'x':.1,'y':.1,'w':.8,'h':.8})
    track=face_track(assets['video'],clip,9/16,.5,ctx)
    assert all(0<=x<=1-track['crop_width_ratio']+1e-9 for t,x in track['points'])
    cfg=ProjectConfig(clips=[clip],resolution=360,format='9:16',fps=24,edits={'face_tracking':True})
    result=execute(cfg,'export',root/'face',ctx)
    assert result['verification']['width']==360 and result['verification']['height']==640


def test_offline_profile_blocks_cloud_before_plan_submission(media):
    root,assets,ctx=media
    cfg=ProjectConfig(mode='edits',clips=[{'asset_id':'video'}],automation={'planner':'cloud','execution_mode':'local','model':'gpt-4.1-mini','approved':True,'budget_usd':2})
    with pytest.raises(ValueError,match='Локальный профиль'):
        execute(cfg,'automatic',root/'cloud-blocked',ctx)
    assert not (root/'cloud-blocked/plan.json').exists()


def test_faceless_free_flite_measures_voice_before_images(media):
    root,assets,ctx=media
    cfg=ProjectConfig(mode='faceless',resolution=360,format='16:9',fps=24,faceless={'language':'en','voice_mode':'flite','script':'A small cat finds a quiet home.','scenes':[{'image_id':'image','motion':'none'}]},subtitles={'enabled':True})
    from studio.render import _ffmpeg_has_filter
    if not _ffmpeg_has_filter(ffmpeg(),'flite'):
        with pytest.raises(ValueError,match='Flite'):execute(cfg,'automatic',root/'flite',ctx)
        assert not (root/'flite/output.mp4').exists()
        return
    result=execute(cfg,'automatic',root/'flite',ctx)
    assert result['verification']['has_audio'] and result['verification']['duration']>1
    assert 'Flite' in result['warnings'][0]
    timeline=json.loads((root/'flite/timeline.json').read_text(encoding='utf-8'))
    assert timeline['cues'][0]['text']=='A small cat finds a quiet home.'
