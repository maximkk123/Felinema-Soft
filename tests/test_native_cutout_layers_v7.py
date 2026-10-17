"""Real FFmpeg composition, no provider or synthetic renderer acceptance."""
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
from studio.models import Overlay, ProjectConfig
from studio.overlay_layers import inspect_layer
from studio.render import execute, preflight
from studio.media import probe
from studio.runtime import JobContext, ffmpeg


def key(at, x=.1, y=.2, width=.25, opacity=1, easing='linear'):
    return dict(at=at,x=x,y=y,width=width,opacity=opacity,easing=easing)


@pytest.mark.parametrize('patch', [
    {'keyframes':[key(0)]}, {'keyframes':[key(.1),key(2)]},
    {'keyframes':[key(0),key(1),key(1),key(2)]},
    {'keyframes':[key(0),key(3)]}, {'keyframes':[key(0),key(2,x=.9)]},
    {'keyframes':[key(0),key(2,opacity=float('nan'))]},
    {'keyframes':[key(0,easing='sin(t)'),key(2)]},
    {'keyframes':[key(0),key(2)],'text':'ambiguous'},
    {'keyframes':[key(0),key(2)],'asset_id':None},
    {'keyframes':[key(0),key(2)],'animation':'pop'},
    {'role':'author_cutout','asset_id':None}, {'compositing':'anything'},
])
def test_invalid_contract_fails_before_render(patch):
    with pytest.raises(ValidationError): Overlay.model_validate({'asset_id':'image','end':2,**patch})


@pytest.fixture
def media(tmp_path):
    root=Path(os.environ.get('FELINEMA_CUTOUT_EVIDENCE',tmp_path))
    root.mkdir(parents=True,exist_ok=True)
    source=root/'black-tone.mp4'
    subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-y','-f','lavfi','-i','color=c=black:s=640x360:r=24','-f','lavfi','-i','sine=frequency=330:sample_rate=48000','-t','2.5','-c:v','libx264','-threads','2','-pix_fmt','yuv420p','-c:a','aac',str(source)],check=True)
    image=root/'author-cutout.png'
    picture=Image.new('RGBA',(200,200));draw=ImageDraw.Draw(picture)
    draw.ellipse((4,4,196,196),fill=(240,30,30,255))
    draw.ellipse((65,65,135,135),fill=(0,0,0,0));picture.save(image)
    assets={}
    for ident,path in [('source',source),('cutout',image)]:
        meta=probe(path)
        assets[ident]=dict(id=ident,name=path.name,path=str(path),hash=hashlib.sha256(path.read_bytes()).hexdigest(),category=meta['type'],metadata=meta)
    ctx=JobContext(root/'data','cutout-test',assets.get,lambda:False,lambda *args:None)
    return root,assets,ctx


def frame(path,at):
    meta=probe(path)
    raw=subprocess.check_output([ffmpeg(),'-hide_banner','-loglevel','error','-ss',str(at),'-i',str(path),'-frames:v','1','-f','rawvideo','-pix_fmt','rgb24','-'])
    return np.frombuffer(raw,dtype=np.uint8).reshape(meta['height'],meta['width'],3)


def red(a):return (a[:,:,0]>70)&(a[:,:,0].astype(float)>a[:,:,1]*2.)&(a[:,:,0].astype(float)>a[:,:,2]*2.)
def white(a):return np.all(a>200,axis=2)


def test_actual_alpha_keys_occlusion_audio_and_cache(media):
    root,assets,ctx=media
    cfg=ProjectConfig(clips=[{'asset_id':'source','end':2.5}],format='16:9',resolution=360,fps=24,normalize=False,
        subtitles={'enabled':True,'size':140,'position':'center','outline':0,'shadow':0,'margin':0,'margin_horizontal':0,'max_words':20,'cues':[{'start':0,'end':2.5,'text':'MMMMMMMMMMMM'}]},
        overlays=[{'asset_id':'cutout','role':'author_cutout','start':.25,'end':2.25,'keyframes':[key(0,easing='smoothstep'),key(1,x=.3,y=.1,width=.4),key(2,x=.4,y=.2,width=.25,opacity=.2)]}])
    before=execute(cfg,'export',root/'below',ctx)
    source_cache={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (root/'data/cache/editor').glob('*.mp4')}
    cfg.overlays[0].compositing='after_subtitles'
    above=execute(cfg,'export',root/'above',ctx)
    assert above['verification']['render_performance']['cache_hits']==1
    assert source_cache=={p.name:hashlib.sha256(p.read_bytes()).hexdigest() for p in (root/'data/cache/editor').glob('*.mp4')}
    a,b=frame(root/'below/output.mp4',1.25),frame(root/'above/output.mp4',1.25)
    hidden=int(np.count_nonzero(white(a)&red(b)))
    hole=int(np.count_nonzero(white(b)[153:185,305:335]))
    outside=int(np.count_nonzero(white(b)[:,:180]))+int(np.count_nonzero(white(b)[:,460:]))
    assert hidden>150, hidden
    assert hole>50, hole
    assert outside>100, outside
    measurements=[]
    for at in [.25,.5,.75,1.25,1.75,2.125]:
        pixels=frame(root/'above/output.mp4',at);ys,xs=np.where(red(pixels))
        measurements.append(dict(at=at,x=float(xs.mean()),y=float(ys.mean()),width=int(xs.max()-xs.min()+1),red=float(pixels[ys,xs,0].mean())))
    assert measurements[3]['x']-measurements[0]['x']>160
    assert measurements[3]['width']-measurements[0]['width']>70
    # Smoothstep at 1/4 progresses 0.15625 (linear would be 0.25).
    expected_x=640*(.1+(.3-.1)*.15625)+640*(.25+(.4-.25)*.15625)/2
    assert measurements[1]['x']==pytest.approx(expected_x,abs=4)
    assert measurements[4]['red'] < measurements[3]['red']*.75
    assert not np.any(red(frame(root/'above/output.mp4',0)))
    assert not np.any(red(frame(root/'above/output.mp4',2.25)))
    raw=subprocess.check_output([ffmpeg(),'-hide_banner','-loglevel','error','-i',str(root/'above/output.mp4'),'-vn','-f','f32le','-ac','1','-ar','8000','-'])
    assert np.std(np.frombuffer(raw,dtype='<f4'))>.02
    manifest=json.loads((root/'above/overlay-layers.json').read_text())
    assert manifest['layers'][0]['source_sha256']==assets['cutout']['hash']
    assert manifest['layers'][0]['alpha_extrema']==[0,255]
    assert manifest['layers'][0]['compositing']=='after_subtitles'
    assert 'overlay-layers.json' in above['files']
    assert set(('full_decode','H264_AAC','resolution','fps','duration'))<=set(above['verification']['checks'])
    assert json.loads((root/'above/execution.json').read_text())['cloud_requests']==0
    Image.fromarray(a).save(root/'below-frame.png');Image.fromarray(b).save(root/'above-frame.png')
    (root/'measurements.json').write_text(json.dumps(dict(hidden_caption_pixels=hidden,hole_caption_pixels=hole,outside_caption_pixels=outside,motion=measurements,cache_reused=True,audio_present=True,verification=above['verification']),indent=2))


def test_real_bytes_and_bounds_reject_false_masks(media):
    root,assets,ctx=media
    overlay=Overlay(asset_id='cutout',role='author_cutout',end=2,keyframes=[key(0),key(2)])
    path=Path(assets['cutout']['path'])
    for mode,color in [('RGB','red'),('RGBA',(255,0,0,0)),('RGBA',(255,0,0,255))]:
        Image.new(mode,(200,200),color).save(path)
        cfg=ProjectConfig(clips=[{'asset_id':'source'}],overlays=[overlay])
        status=preflight(cfg,'export',ctx)
        assert not status['ok'] and 'PNG' in ' '.join(status['errors'])
    # A JPEG with a PNG extension and forged metadata cannot become a mask.
    Image.new('RGB',(200,200),'red').save(path,format='JPEG')
    with pytest.raises(ValueError,match='PNG'):inspect_layer(overlay,assets['cutout'],640,360)
    # Static PNG decoded successfully but doesn't fit vertically at this ratio.
    im=Image.new('RGBA',(200,800));ImageDraw.Draw(im).ellipse((20,20,180,780),fill='red');im.save(path)
    with pytest.raises(ValueError,match='нижнюю'):inspect_layer(overlay,assets['cutout'],640,360)
    im=Image.new('RGBA',(1,1000));im.putpixel((0,0),(240,30,30,255));im.save(path)
    tiny=Overlay(asset_id='cutout',role='author_cutout',end=2,keyframes=[key(0,width=.000001),key(2,width=.000001)])
    with pytest.raises(ValueError,match='нижнюю'):inspect_layer(tiny,assets['cutout'],640,360)
    with pytest.raises(Exception):inspect_layer(overlay,assets['source'],640,360)


def test_hold_4k_actual_and_no_source_cache_invalidation(media):
    root,assets,ctx=media
    cfg=ProjectConfig(clips=[{'asset_id':'source','end':.5}],format='16:9',resolution=2160,fps=24,quality='draft',normalize=False,
        overlays=[{'asset_id':'cutout','role':'author_cutout','end':.5,'keyframes':[key(0,x=.1,y=.2,width=.1,easing='hold'),key(.25,x=.6,y=.2,width=.1),key(.5,x=.6,y=.2,width=.1)]}])
    result=execute(cfg,'export',root/'4k-hold',ctx)
    assert (result['verification']['width'],result['verification']['height'])==(3840,2160)
    early,late=frame(root/'4k-hold/output.mp4',.125),frame(root/'4k-hold/output.mp4',.25)
    assert np.where(red(early))[1].mean()==pytest.approx(3840*.15,abs=5)
    assert np.where(red(late))[1].mean()==pytest.approx(3840*.65,abs=5)


def test_off_frame_interval_curves_share_composition_grid(media):
    root,assets,ctx=media
    cfg=ProjectConfig(clips=[{'asset_id':'source','end':1}],format='16:9',resolution=360,fps=24,normalize=False,
        overlays=[{'asset_id':'cutout','role':'author_cutout','start':.26,'end':.78,
            'keyframes':[key(0,x=.1,y=.1,width=.1),key(.52,x=.4,y=.1,width=.4,opacity=.4)]}])
    execute(cfg,'export',root/'off-frame',ctx)
    path=root/'off-frame/output.mp4'
    def at_frame(n):
        raw=subprocess.check_output([ffmpeg(),'-hide_banner','-loglevel','error','-i',str(path),'-vf',f'select=eq(n\\,{n})','-frames:v','1','-f','rawvideo','-pix_fmt','rgb24','-'])
        return np.frombuffer(raw,dtype=np.uint8).reshape(360,640,3)
    assert not red(at_frame(6)).any()
    assert not red(at_frame(19)).any()
    for n in (7,12,18):
        pixels=at_frame(n);ys,xs=np.where(red(pixels))
        u=(n/24-.26)/.52;scale=.1+.3*u
        assert xs.mean()==pytest.approx(640*scale*1.5,abs=3)
        assert xs.max()-xs.min()+1==pytest.approx(640*scale*.96,abs=5)
        # RGB alpha on a black background. Ignore antialiased edges.
        assert np.percentile(pixels[ys,xs,0],75)==pytest.approx(240*(1-.6*u),abs=10)


def test_plain_retry_does_not_reuse_old_mask_report(media):
    root,assets,ctx=media
    cfg=ProjectConfig(clips=[{'asset_id':'source','end':.125}],format='16:9',resolution=360,fps=24,normalize=False,
        overlays=[{'asset_id':'cutout','role':'author_cutout','end':.125}])
    execute(cfg,'export',root/'retry',ctx)
    assert (root/'retry/overlay-layers.json').is_file()
    cfg.overlays=[]
    result=execute(cfg,'export',root/'retry',ctx)
    assert result['verification']['render_performance']['cache_hits']==1
    assert not (root/'retry/overlay-layers.json').exists()
    assert 'overlay-layers.json' not in result['files']
