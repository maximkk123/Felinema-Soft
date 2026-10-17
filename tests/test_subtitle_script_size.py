"""Actual libass pixel regressions for automatic multilingual font fallback."""
import json
import re
import subprocess

import numpy as np
import pytest

from studio.models import Cue, Subtitles
from studio.runtime import ffmpeg
from studio.paths import resource_root
from studio.render import _quote_filter
from studio.subtitles import fallback_ass_scale, write_subtitles


def pixels(path, width=1280, height=720, *, expected_font=None):
    # Match actual preview/export: measurement and libass use the same bundled
    # fonts even on a clean OS without system-installed Noto families.
    fonts=resource_root()/'assets'/'fonts'
    result=subprocess.run([ffmpeg(),'-v','info','-f','lavfi','-i',f'color=black:s={width}x{height}:r=1:d=1',
        '-vf',f"ass=filename='{_quote_filter(path)}':fontsdir='{_quote_filter(fonts)}'", '-frames:v','1','-threads','1','-f','rawvideo','-pix_fmt','rgb24','-'],
        capture_output=True,check=True,timeout=30)
    diagnostic=result.stderr.decode('utf-8',errors='replace')
    if expected_font:
        selections=[line.split(' -> ',1)[1] for line in diagnostic.splitlines()
                    if f'fontselect: ({expected_font},' in line and ' -> ' in line]
        assert selections, diagnostic
        family=expected_font.replace(' ','').casefold()
        # A later fallback for punctuation (e.g. Hebrew's full stop) is valid;
        # the primary script font itself must resolve to the requested family.
        assert family in selections[0].replace(' ','').casefold(), diagnostic
        assert 'failed to find any fallback' not in diagnostic.casefold(), diagnostic
    image=np.frombuffer(result.stdout,dtype=np.uint8).reshape(height,width,3)
    y,x=np.nonzero(np.all(image>200,axis=2))
    assert len(x)>30,'Expected real readable glyphs, not only a successful FFmpeg exit'
    return x,y


@pytest.mark.parametrize('text',[
    'أرشدتها المنارة إلى البيت، حيث كان أصدقاؤها ينتظرونها.',
    '灯塔照亮了回家的路，朋友们正在门口等它。',
    'המגדלור האיר את הדרך הביתה.',
    'प्रकाश ने बिल्ली को घर का रास्ता दिखाया।',
])
def test_automatic_script_fallback_reaches_legible_visible_size(tmp_path,text):
    cue=Cue(start=0,end=3,text=text)
    write_subtitles([cue],Subtitles(size=42,animation='none',outline=0,shadow=0,max_words=30),tmp_path,1280,720)
    data=json.loads((tmp_path/'captions.json').read_text())
    assert data['cues'][0]['text']==text and not data['cues'][0]['words']
    assert data['renderer_cues'][0]['automatic_font_scale']>1
    x,y=pixels(tmp_path/'captions.ass',expected_font=data['renderer_cues'][0]['font'])
    assert y.max()-y.min()+1>=22
    assert x.min()>44 and x.max()<1236 and y.min()>590 and y.max()<690


def test_arabic_correction_improves_actual_visible_glyphs(tmp_path):
    write_subtitles([Cue(start=0,end=3,text='أرشدتها المنارة إلى البيت، حيث كان أصدقاؤها ينتظرونها.')],
                    Subtitles(size=42,animation='none',outline=0,shadow=0,max_words=30),tmp_path,1280,720)
    ass=tmp_path/'captions.ass'
    previous=tmp_path/'before.ass'
    previous.write_text(re.sub(r'\{\\fs[\d.]+\}','',ass.read_text()))
    _,before=pixels(previous,expected_font='Noto Sans Arabic');_,after=pixels(ass,expected_font='Noto Sans Arabic')
    assert (after.max()-after.min()+1)>(before.max()-before.min()+1)*1.5


def test_multiline_arabic_uses_visible_size_line_spacing_without_clipping(tmp_path):
    cue=Cue(start=0,end=3,text='أرشدتها المنارة إلى البيت حيث كان أصدقاؤها ينتظرونها قرب البحر.')
    config=Subtitles(size=68,animation='none',outline=0,shadow=0,max_words=30,max_lines=2)
    write_subtitles([cue],config,tmp_path,720,720)
    ass=(tmp_path/'captions.ass').read_text()
    positions=[float(value) for value in re.findall(r'\\pos\(360\.00,([\d.]+)\)',ass)]
    assert len(positions)==2 and 45<abs(positions[0]-positions[1])<60
    x,y=pixels(tmp_path/'captions.ass',720,720,expected_font='Noto Sans Arabic')
    assert x.min()>24 and x.max()<696 and y.min()>550 and y.max()<690
    # Two distinct text bands, not overlapping glyphs or enlarged font-cell gaps.
    rows=sorted(set(y));groups=1+sum(b-a>2 for a,b in zip(rows,rows[1:]))
    assert groups==2


def test_explicit_and_imported_font_sizing_is_preserved(tmp_path):
    assert fallback_ass_scale('Noto Sans Arabic','Noto Sans Arabic')==1
    assert fallback_ass_scale('Custom Imported Font','DejaVu Sans')==1
    assert fallback_ass_scale('DejaVu Sans','DejaVu Sans')==1
    write_subtitles([Cue(start=0,end=3,text='الصوت الأصلي')],Subtitles(font='Noto Sans Arabic',size=42),tmp_path,1280,720)
    data=json.loads((tmp_path/'captions.json').read_text())
    assert data['renderer_cues'][0]['automatic_font_scale']==1
