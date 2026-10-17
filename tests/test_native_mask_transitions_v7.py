"""Actual multi-frame mask compositing and conservative original-audio guards."""
from __future__ import annotations
import hashlib
import json
import os
from pathlib import Path
import subprocess
import numpy as np
from PIL import Image, ImageDraw
import pytest
from pydantic import ValidationError
from studio.models import ProjectConfig, MaskTransition
from studio.media import probe
from studio.render import execute, preflight
from studio.runtime import JobContext, ffmpeg


def frames(path):
    info=probe(path)
    raw=subprocess.check_output([ffmpeg(),'-hide_banner','-loglevel','error','-i',str(path),'-f','rawvideo','-pix_fmt','rgb24','-'])
    return np.frombuffer(raw,dtype=np.uint8).reshape(-1,info['height'],info['width'],3)


@pytest.fixture
def media(tmp_path,request):
    evidence=os.environ.get('FELINEMA_MASK_EVIDENCE')
    root=Path(evidence)/request.node.name if evidence else tmp_path
    root.mkdir(exist_ok=True,parents=True)
    assets={}
    for name,color,box in [('out','red','white'),('in','blue','yellow')]:
        pictures=[]
        for n in range(48):
            picture=Image.new('RGB',(640,360),color);draw=ImageDraw.Draw(picture)
            draw.rectangle((20+n*10,250,60+n*10,290),fill=box);pictures.append(picture.tobytes())
        video=root/(name+'.mp4')
        subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-y','-f','rawvideo','-pix_fmt','rgb24','-s','640x360','-r','24','-i','-',
                        '-f','lavfi','-i','sine=frequency=440:sample_rate=48000','-t','2','-c:v','libx264','-threads','2','-pix_fmt','yuv420p','-c:a','aac',str(video)],input=b''.join(pictures),check=True)
    mask=Image.new('L',(640,360),220);ImageDraw.Draw(mask).ellipse((180,40,460,320),fill=30);mask.save(root/'mask.png')
    alpha=Image.new('RGBA',(640,360),(240,10,10,220));ImageDraw.Draw(alpha).ellipse((180,40,460,320),fill=(0,0,0,30));alpha.save(root/'alpha.png')
    for name,path in [('out',root/'out.mp4'),('in',root/'in.mp4'),('mask',root/'mask.png'),('alpha',root/'alpha.png')]:
        info=probe(path);assets[name]=dict(id=name,path=str(path),name=path.name,category=info['type'],metadata=info,hash=hashlib.sha256(path.read_bytes()).hexdigest())
    ctx=JobContext(root/'data','author-mask',assets.get,lambda:False,lambda *args:None)
    config=ProjectConfig(clips=[{'asset_id':'out'},{'asset_id':'in'}],format='16:9',resolution=360,fps=24,quality='high',normalize=False,
                         transition='author_mask',transition_duration=.5,mask_transition={'asset_id':'mask'},source_volume=0,music_id='out',music_volume=.3)
    return root,assets,ctx,config


def error(a,b):return float(np.abs(a.astype(float)-b.astype(float)).mean())


def test_actual_mask_endpoints_motion_tail_progress_music_and_cache(media):
    root,assets,ctx,cfg=media
    first=execute(cfg,'export',root/'linear',ctx)
    a,b,out=frames(root/'out.mp4'),frames(root/'in.mp4'),frames(root/'linear/output.mp4')
    assert len(out)==84 #2+2-.5s,24fps
    assert error(out[0],a[0])<5
    assert error(out[36],a[36])<5 # first overlap pixel is fully outgoing
    assert error(out[47],b[11])<5 # last overlap pixel is fully incoming
    assert error(out[48],b[12])<5
    assert error(out[-1],b[-1])<5 # entire incoming tail survives
    # Low-valued ellipse reveals the blue clip before high-valued background.
    middle=out[41]
    assert middle[180,320,2]>220 and middle[180,320,0]<15
    assert middle[15,15,0]>220 and middle[15,15,2]<15
    cache={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (root/'data/cache/editor').glob('*.mp4')}
    cfg.mask_transition.progress='smoothstep';cfg.mask_transition.feather=.45
    second=execute(cfg,'export',root/'smooth',ctx)
    assert second['verification']['render_performance']['cache_hits']==2
    assert cache=={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (root/'data/cache/editor').glob('*.mp4')}
    alternative=frames(root/'smooth/output.mp4')
    assert error(out[39],alternative[39])>10
    assert error(out[-1],alternative[-1])<5
    audio=subprocess.check_output([ffmpeg(),'-hide_banner','-loglevel','error','-i',str(root/'linear/output.mp4'),'-vn','-f','f32le','-ac','1','-ar','8000','-'])
    values=np.frombuffer(audio,dtype='<f4')
    assert np.std(values[:4000])>.01 and np.std(values[-4000:])>.01
    report=json.loads((root/'linear/mask-transitions.json').read_text())
    assert report['source_sha256']==assets['mask']['hash'] and len(report['boundaries'])==1
    assert all(w['audio_guard']=='explicit_source_audio_disabled' for w in report['boundaries'][0]['windows'])
    assert first['verification']['actual_seconds']==pytest.approx(3.5,abs=.01)
    assert set(('full_decode','duration','resolution','H264_AAC','fps'))<=set(first['verification']['checks'])
    assert json.loads((root/'linear/execution.json').read_text())['cloud_requests']==0
    contact=Image.new('RGB',(640*3,360*2))
    for index,n in enumerate([36,39,41,44,47,83]):contact.paste(Image.fromarray(out[n]),((index%3)*640,(index//3)*360))
    contact.save(root/'transition-contact.png')
    (root/'pixel-verification.json').write_text(json.dumps({'frames':len(out),'first_endpoint_error':error(out[36],a[36]),'last_endpoint_error':error(out[47],b[11]),'tail_error':error(out[-1],b[-1]),'curve_feather_difference':error(out[39],alternative[39]),'source_cache_reused':True,'music_start_and_tail_nonzero':True},indent=2))


def test_nonzero_source_audio_rejected_before_segment_output(media):
    root,assets,ctx,cfg=media
    cfg.source_volume=1
    with pytest.raises(ValueError,match='ненулевой исходный звук'):
        execute(cfg,'export',root/'blocked',ctx)
    assert not list((root/'data/cache/editor').glob('*.mp4'))
    assert not (root/'blocked/output.mp4').exists()
    assert cfg.source_volume==1


@pytest.mark.parametrize('metadata_mismatch',[False,True])
def test_exact_silence_can_overlap_but_original_dialogue_outside_windows_survives(media,metadata_mismatch):
    root,assets,ctx,cfg=media
    for name in ('out','in'):
        path=root/(name+'-silence.mkv')
        # Voice-like tone is strictly away from both protected windows.
        subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-y','-i',assets[name]['path'],'-f','lavfi','-i',
                        "aevalsrc=if(between(t\\,0.65\\,1.25)\\,0.1*sin(2*PI*330*t)\\,0):s=48000:d=2",
                        '-map','0:v','-map','1:a','-c:v','copy','-c:a','pcm_s16le',str(path)],check=True)
        assets[name]={**assets[name],'path':str(path),'metadata':probe(path),'hash':hashlib.sha256(path.read_bytes()).hexdigest()}
    cfg.source_volume=1;cfg.music_id=None
    if metadata_mismatch:
        assets['out']['metadata']['has_audio']=False
        with pytest.raises(ValueError,match='аудиодорожке расходятся'):
            execute(cfg,'export',root/'mismatched-audio',ctx)
        assert not list((root/'data/cache/editor').glob('*.mp4'))
        assert not (root/'mismatched-audio/output.mp4').exists()
        assert cfg.source_volume==1 and assets['out']['metadata']['has_audio'] is False
        # A span connected only by a straight cut must not silently lose audio.
        assets['cut']={**assets['out'],'id':'cut','metadata':dict(assets['out']['metadata'])}
        assets['out']['metadata']['has_audio']=True
        cfg.clips=[{'asset_id':'cut','end':1},{'asset_id':'out','transition_before':'cut'},{'asset_id':'in'}]
        with pytest.raises(ValueError,match='аудиодорожке расходятся'):
            execute(cfg,'export',root/'mismatched-cut-audio',ctx)
        assert not list((root/'data/cache/editor').glob('*.mp4'))
        return
    result=execute(cfg,'export',root/'silent-overlap',ctx)
    report=json.loads((root/'silent-overlap/mask-transitions.json').read_text())
    assert all(w['audio_guard']=='decoded_exact_digital_silence' and w['decoded_samples']>0 for w in report['boundaries'][0]['windows'])
    assert not result['verification']['signal_checks']['audio_silent']
    audio=subprocess.check_output([ffmpeg(),'-hide_banner','-loglevel','error','-i',str(root/'silent-overlap/output.mp4'),'-vn','-f','f32le','-ac','1','-ar','8000','-'])
    values=np.frombuffer(audio,dtype='<f4')
    assert np.std(values[6400:8800])>.04 # outgoing preserved tone
    assert np.std(values[18400:20800])>.04 # incoming preserved tone after overlap


def test_actual_alpha_4k_and_mixed_cut_chain(media):
    root,assets,ctx,cfg=media
    cfg.clips=[{'asset_id':'out','end':.25},{'asset_id':'in','end':.25}]
    cfg.resolution=2160;cfg.quality='draft';cfg.transition_duration=.25
    cfg.mask_transition.asset_id='alpha';cfg.mask_transition.channel='alpha'
    result=execute(cfg,'export',root/'4k-alpha',ctx)
    assert (result['verification']['width'],result['verification']['height'])==(3840,2160)
    assert result['verification']['actual_seconds']==pytest.approx(10/24,abs=.02)
    cfg.resolution=360;cfg.clips=[{'asset_id':'out','end':1},{'asset_id':'in','end':1,'transition_before':'cut'},{'asset_id':'out','end':1}]
    result=execute(cfg,'export',root/'mixed-chain',ctx)
    assert result['verification']['actual_seconds']==pytest.approx(2.75,abs=.02)
    report=json.loads((root/'mixed-chain/mask-transitions.json').read_text())
    assert len(report['boundaries'])==1 and report['boundaries'][0]['incoming_span']==2
    cfg.clips[1].transition_before='inherit'
    execute(cfg,'export',root/'two-overlaps',ctx)
    complete=frames(root/'two-overlaps/output.mp4')
    assert len(complete)==60 and error(complete[-1],frames(root/'out.mp4')[23])<5
    report=json.loads((root/'two-overlaps/mask-transitions.json').read_text())
    assert len(report['boundaries'])==2


@pytest.mark.parametrize('patch',[{'channel':'command()'},{'progress':'sin(T)'},{'feather':float('nan')},{'feather':0},{'role':'automatic_silhouette'}])
def test_typed_mask_rejects_unimplemented_controls(patch):
    with pytest.raises(ValidationError):MaskTransition.model_validate(patch)


def test_source_ae_does_not_silently_ignore_authored_mask():
    from studio.after_effects import validate_source_config
    with pytest.raises(ValueError,match='переход'):
        validate_source_config(ProjectConfig(mode='edits',transition='author_mask',mask_transition={'asset_id':'mask'}))


def test_invalid_actual_mask_and_unsupported_combinations(media):
    root,assets,ctx,cfg=media
    path=Path(assets['mask']['path'])
    for image in [Image.new('L',(640,360),0),Image.new('L',(640,360),255),Image.new('RGB',(640,360),'red')]:
        image.save(path)
        assert not preflight(cfg,'export',ctx)['ok']
    image=Image.new('L',(640,360),0);ImageDraw.Draw(image).ellipse((10,10,100,100),fill=255)
    image.save(path,format='JPEG');assert not preflight(cfg,'export',ctx)['ok']
    image.save(path)
    cfg.hook.mode='auto';assert not preflight(cfg,'export',ctx)['ok']
    cfg.hook.mode='off';cfg.clips[0].speed=2;assert not preflight(cfg,'export',ctx)['ok']
    cfg.clips[0].speed=1;cfg.clips=[cfg.clips[0]]
    with pytest.raises(ValueError,match='два клипа'):execute(cfg,'export',root/'no-boundary',ctx)
