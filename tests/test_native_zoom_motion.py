"""Rendered-pixel regression for a zoom control that used to be a static crop."""
import subprocess

import numpy as np
from PIL import Image,ImageDraw
import pytest

from studio.media import probe
from studio.models import ProjectConfig
from studio.render import execute
from studio.runtime import JobContext,ffmpeg


def frame(path,time):
    result=subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-ss',str(time),'-i',str(path),
                           '-frames:v','1','-f','rawvideo','-pix_fmt','rgb24','-threads','1','-'],
                          check=True,capture_output=True)
    return np.frombuffer(result.stdout,dtype=np.uint8).reshape((360,640,3)).astype(float)


def test_zoom_has_visible_motion_returns_to_start_and_preserves_duration(tmp_path):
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
    # H.264 compression changes individual pixels even when the raw first and
    # last zoompan frames are identical. Require the actual marker to return
    # to its original bounds and area rather than testing encoder noise.
    assert end_bounds==start_bounds
    assert end_area==pytest.approx(start_area,rel=.01)
