"""Executable source-AE mask contracts, explicitly not an Adobe rendering test."""
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import shutil

import pytest

from studio.ae_recipes import vignette_mask
from studio.after_effects import build_source_spec, source_capabilities
from test_ae_span_recipes_v7 import prepared, execute_jsx
from test_editor import media


@pytest.mark.parametrize('width,height',[(640,360),(1080,1920),(2160,2160),(3840,2160),(2160,3840)])
@pytest.mark.parametrize('strength',[.01,.5,1])
def test_vignette_geometry_is_closed_centered_elliptical_and_strength_is_effective(width,height,strength):
    recipe=vignette_mask(strength,width,height,4.3)
    assert recipe['opacity']==80*strength and recipe['feather']==[min(width,height)*.16]*2
    assert recipe['start']==0 and recipe['end']==4.3 and recipe['closed'] and recipe['inverted']
    # Independently sample the actual cubic control points. Incorrect tangent
    # signs, swapped dimensions or a rectangle fail normalized ellipse radius.
    points=recipe['vertices'];cx,cy=width/2,height/2
    for index,start in enumerate(points):
        following=(index+1)%4;end=points[following]
        control1=[start[i]+recipe['out_tangents'][index][i] for i in range(2)]
        control2=[end[i]+recipe['in_tangents'][following][i] for i in range(2)]
        for step in range(21):
            t=step/20
            xy=[(1-t)**3*start[i]+3*(1-t)**2*t*control1[i]+3*(1-t)*t*t*control2[i]+t**3*end[i] for i in range(2)]
            radius=math.hypot((xy[0]-cx)/(.43*width),(xy[1]-cy)/(.43*height))
            assert 1-1e-12<=radius<1.000273
            assert all(math.isfinite(value) for value in xy)
    assert recipe['order']=='above_source_and_flash_below_captions'
    assert 'not cosine' in recipe['difference_from_native']


def test_zero_strength_adds_no_layer_and_invalid_geometry_is_not_silently_fixed():
    assert vignette_mask(0,1920,1080,1) is None
    for values in ((-1,1920,1080,1),(1.01,1920,1080,1),(1,0,1080,1),(1,1920,1080,0),(float('nan'),1920,1080,1)):
        with pytest.raises(ValueError):vignette_mask(*values)


def vignette_spec(media,strength=.6):
    root,_,ctx=media
    config,_,timeline,before=prepared(media)
    config.effects.vignette=strength;timeline.config=config.model_dump()
    spec=build_source_spec(timeline,ctx,audio_path=before['audio'],prepared_path=before['prepared'],status_path=before['status'])
    assert spec['sources']==before['sources'] and spec['drop_plan']==before['drop_plan']
    assert spec['audio']==before['audio'] and spec['captions']==before['captions']
    for old,new in zip(before['layers'],spec['layers']):
        assert {k:v for k,v in old.items() if k!='effects'}=={k:v for k,v in new.items() if k!='effects'}
    return spec


def test_actual_jsx_creates_one_masked_solid_in_correct_stack_with_exact_source_media(media):
    root,_,_=media;spec=vignette_spec(media)
    trace,status=execute_jsx(root,spec)
    assert status['ok'] and not trace['adobe_executed'] and trace['saved']==[spec['prepared']]
    assert not Path(spec['prepared']).exists()
    comp=next(row for row in trace['comps'] if row['name']==spec['comp'])
    shade=next(row for row in comp['records'] if row['name']=='Felinema vignette')
    assert sum(row['name']=='Felinema vignette' for row in comp['records'])==1
    assert shade['color']==[0,0,0] and shade['blendingMode']=='normal'
    assert (shade['startTime'],shade['inPoint'],shade['outPoint'])==(0,0,spec['duration'])
    assert shade['props']['ADBE Opacity']['value']==48 and len(shade['masks'])==1
    index=comp['records'].index(shade)
    assert all(comp['records'].index(row)<index for row in comp['records'] if row['kind']=='text')
    assert all(comp['records'].index(row)>index for row in comp['records'] if row['name'].startswith('Felinema shot'))
    mask=shade['masks'][0];controls=mask['controls'];recipe=spec['vignette']
    assert mask['maskMode']=='add' and mask['inverted'] and not mask['rotoBezier']
    shape=controls['ADBE Mask Shape']['value']
    assert shape=={'vertices':recipe['vertices'],'inTangents':recipe['in_tangents'],'outTangents':recipe['out_tangents'],'closed':True}
    assert controls['ADBE Mask Feather']['value']==recipe['feather']
    assert controls['ADBE Mask Opacity']['value']==100 and controls['ADBE Mask Offset']['value']==0
    assert {row['path'] for row in trace['imports']}=={spec['sources'][0]['path'],spec['audio']}
    assert 'vignette' not in source_capabilities()['unsupported'] and not source_capabilities()['live_adobe_verified']
    destination=os.environ.get('FELINEMA_AE_VIGNETTE_EVIDENCE')
    if destination:
        folder=Path(destination);folder.mkdir(parents=True,exist_ok=True);evidence=copy.deepcopy(spec)
        for source in evidence['sources']:
            target=folder/('source'+Path(source['path']).suffix);shutil.copy2(source['path'],target);source['path']=str(target.resolve())
        shutil.copy2(spec['audio'],folder/'mix.wav')
        evidence.update(audio=str((folder/'mix.wav').resolve()),prepared=str((folder/'not-an-actual-project.aep').resolve()),status=str((folder/'contract-status.json').resolve()))
        execute_jsx(folder,evidence)
        (folder/'source-spec.json').write_text(json.dumps(evidence,ensure_ascii=False,indent=2)+'\n',encoding='utf-8')
        (folder/'verification.json').write_text(json.dumps({'adobe_executed':False,'aep_created':False,'actual_adobe_render':None,
            'scope':'synthetic API contract with actual procedural source media; no Adobe pixel/quality claim',
            'source_sha256':hashlib.sha256(Path(evidence['sources'][0]['path']).read_bytes()).hexdigest(),
            'audio_sha256':hashlib.sha256(Path(evidence['audio']).read_bytes()).hexdigest(),
            'mask_count':1,'correct_layer_order':True,'external_requests':0,'imported_font_remains_unsupported':True},indent=2)+'\n',encoding='utf-8')


@pytest.mark.parametrize('options,reason',[
    ({'noMask':True},'Cannot create vignette mask'),
    *[({'missingMaskProperty':name},'Missing vignette mask property') for name in ('ADBE Mask Shape','ADBE Mask Feather','ADBE Mask Opacity','ADBE Mask Offset')],
])
def test_missing_mask_controls_fail_before_project_save(media,options,reason):
    root,_,_=media;spec=vignette_spec(media)
    trace,status=execute_jsx(root,spec,**options)
    assert not status['ok'] and reason in status['message'] and not trace['saved']


def test_zero_vignette_uses_no_mask_capability(media):
    root,_,_=media;spec=vignette_spec(media,0)
    trace,status=execute_jsx(root,spec,noMask=True)
    assert status['ok'] and spec['vignette'] is None
    assert all(not row['masks'] for comp in trace['comps'] for row in comp['records'])
