"""Rendered-pixel regression for a zoom control that used to be a static crop."""
import subprocess

import numpy as np
from PIL import Image,ImageDraw
import pytest

from studio import render
from studio.media import probe
from studio.models import ProjectConfig
from studio.render import execute
from studio.runtime import JobContext,ffmpeg


def frame(path,time):
    result=subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-ss',str(time),'-i',str(path),
                           '-frames:v','1','-f','rawvideo','-pix_fmt','rgb24','-threads','1','-'],
                          check=True,capture_output=True)
    return np.frombuffer(result.stdout,dtype=np.uint8).reshape((360,640,3)).astype(float)


@pytest.mark.parametrize('lossless', [False, True], ids=['production-h264', 'exact-lossless-frames'])
def test_zoom_has_visible_motion_returns_to_start_and_preserves_duration(tmp_path, monkeypatch, lossless):
    if lossless:
        codec = render._codec
        def lossless_codec(config, preview=False):
            args = codec(config, preview)
            args[args.index('-crf') + 1] = '0'
            return args
        # Run the complete production graph with only quantization disabled.
        # No rendering stage, timeline, motion filter or verification is mocked.
        monkeypatch.setattr(render, '_codec', lossless_codec)
    image=Image.new('RGB',(640,360),'#20242c');draw=ImageDraw.Draw(image)
    for x in range(0,640,40):draw.line((x,0,x,359),fill='#d8b15c',width=4)
    for y in range(0,360,40):draw.line((0,y,639,y),fill='#5cbbd8',width=4)
    draw.rectangle((430,100,470,140),fill='#fc2424')
    source=tmp_path/'grid.png';image.save(source)
    asset={'id':'grid','path':str(source),'name':'grid.png','metadata':probe(source),'hash':'source-grid'}
    ctx=JobContext(tmp_path/'data','zoom-motion',lambda _:asset,lambda:False,lambda *args:None)
    config=ProjectConfig(mode='edits',clips=[{'asset_id':'grid','end':1}],format='16:9',resolution=360,fps=24,
                         effects={'zoom':.25})
    result=execute(config,'export',tmp_path/'render',ctx)
    output=tmp_path/'render'/result['output']
    assert result['verification']['duration']==pytest.approx(1,abs=.065)
    start,middle,end=(frame(output,t) for t in (0,.5,23/24))
    # A true zoom moves the content relative to the frame over time. Compression
    # alone is insufficient to explain this substantial difference.
    assert np.abs(start-middle).mean()>8
    def red_geometry(value):
        y,x=np.where((value[:,:,0]>180)&(value[:,:,1]<80)&(value[:,:,2]<80))
        return len(x),(int(x.min()),int(y.min()),int(x.max()),int(y.max()))
    start_area,start_bounds=red_geometry(start)
    middle_area,middle_bounds=red_geometry(middle)
    end_area,end_bounds=red_geometry(end)
    assert middle_area>start_area*1.35
    assert middle_bounds!=start_bounds
    if lossless:
        # A changed endpoint anywhere in the full decoded frame is a failure.
        assert np.array_equal(start, end)
        assert end_bounds == start_bounds
        assert end_area == start_area
    else:
        # FFmpeg 6's lossy H.264 loses 29 threshold-red boundary pixels here
        # (1.75% area), although its CRF0 endpoints are byte-for-byte equal.
        # Permit one boundary pixel, at most one edge's worth of area; require
        # an intact 37x37 marker core and subpixel centroid return as well.
        assert max(abs(a-b) for a,b in zip(start_bounds,end_bounds)) <= 1
        edge = max(start_bounds[2]-start_bounds[0]+1, start_bounds[3]-start_bounds[1]+1)
        assert abs(end_area-start_area) <= edge
        centroids=[]
        for value in (start,end):
            mask=(value[:,:,0]>180)&(value[:,:,1]<80)&(value[:,:,2]<80)
            assert mask[102:139,432:469].all()
            y,x=np.where(mask)
            centroids.append((x.mean(),y.mean()))
        assert np.max(np.abs(np.array(centroids[0])-centroids[1])) <= .25
