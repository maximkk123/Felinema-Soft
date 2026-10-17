"""Finite numeric source-AE recipes; contract tests do not imply Adobe execution."""
from __future__ import annotations

import math


def vignette_mask(strength, width, height, duration):
    """Explicit feathered ellipse recipe, distinct from Native's cosine filter."""
    if (not all(math.isfinite(value) for value in (strength,width,height,duration))
            or not 0<=strength<=1 or min(width,height,duration)<=0):
        raise ValueError('Invalid AE vignette dimensions, strength or duration')
    if not strength:return None
    cx,cy=width/2,height/2;rx,ry=width*.43,height*.43
    k=4*(math.sqrt(2)-1)/3
    return {'recipe':'feathered_ellipse_vignette_v1','strength':strength,
            'start':0,'end':duration,'opacity':80*strength,'blend':'NORMAL',
            'vertices':[[cx,cy-ry],[cx+rx,cy],[cx,cy+ry],[cx-rx,cy]],
            'in_tangents':[[-k*rx,0],[0,-k*ry],[k*rx,0],[0,k*ry]],
            'out_tangents':[[k*rx,0],[0,k*ry],[-k*rx,0],[0,-k*ry]],
            'closed':True,'inverted':True,'feather':[min(width,height)*.16]*2,
            'mask_opacity':100,'mask_offset':0,
            'order':'above_source_and_flash_below_captions',
            'units':{'geometry':'output pixels','opacity':'percent','time':'composition seconds'},
            'difference_from_native':'inverted feathered ellipse; not cosine-luminance vignette'}


def _samples(start, end, fps, boundaries=()):
    """Include every output frame and exact phase boundaries, in composition time."""
    if not all(math.isfinite(x) for x in (start,end,fps)) or end<=start or fps<=0:
        raise ValueError('Invalid AE recipe time interval')
    values={start,end}
    values.update(frame/fps for frame in range(math.ceil(start*fps),math.ceil(end*fps)) if start<frame/fps<end)
    values.update(at for at in boundaries if start<at<end)
    return sorted(values)


def span_effects(effects, tag):
    if tag not in {'','accent','accent-flash'}:
        raise ValueError('Source AE has no recipe for span effect: '+tag)
    result=effects.model_dump()
    if effects.dynamic_accents and not tag.startswith('accent'):
        for name in ('zoom','shake','blur','glow','rgb_split'):result[name]=0
        result['motion_blur']=False
    result['flash']=bool(effects.flash and tag=='accent-flash')
    return result


def flash_keys(start,end,fps):
    times=_samples(start,end,fps)
    # Explicit ADD-white recipe, not a claim of pixel equality with Native's
    # luma eq brightness. The solid ends at the same span boundary.
    return {'times':times,'values':[70*math.exp(-30*(at-start)) for at in times],
            'unit':'percent','blend':'ADD','recipe':'additive_white_decay_v1'}


def caption_keys(cue,style,width,height,fps):
    if style.animation=='none' and style.exit_animation=='none':return None
    start,end=float(cue['start']),float(cue['end'])
    duration=end-start
    entry=min(max(.020,round(180/style.animation_speed)/1000),duration/3)
    exit_duration=entry if style.animation=='fade' else min(max(.020,round(150/style.animation_speed)/1000),duration/3)
    times=_samples(start,end,fps,(start+entry,end-exit_duration))
    scale=min(width,height)/1080
    initial=max(55,100-18*style.animation_intensity)
    opacity=[];scaling=[];offset=[]
    for at in times:
        progress=min(1,max(0,(at-start)/entry))
        alpha=progress if style.animation in {'fade','rise'} else 1
        if style.exit_animation=='fade':alpha*=min(1,max(0,(end-at)/exit_duration))
        size=initial+(100-initial)*progress**.65 if style.animation=='pop' else 100
        opacity.append(alpha*100)
        scaling.append([size,size])
        offset.append([0,36*scale*style.animation_intensity*(1-progress) if style.animation=='rise' else 0])
    return {'times':times,'opacity':opacity,'scale':scaling,'position_offset':offset,
            'entry':style.animation,'exit':style.exit_animation,'units':{'opacity':'percent','scale':'percent','position_offset':'pixels'},
            'recipe':'clean_phrase_transforms_v1'}
