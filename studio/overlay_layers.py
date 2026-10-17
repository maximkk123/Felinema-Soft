"""Bounded native image-layer curves and author-supplied alpha validation.

This does not infer a silhouette or track an object. All expressions originate in
validated numbers; easing belongs to the key at the beginning of each interval.
"""
from __future__ import annotations

import hashlib
import math
from pathlib import Path
from PIL import Image

CONTRACT = 'felinema-native-image-layer-v1'


def curve_expression(overlay, field: str, clock: str) -> str:
    if field not in ('x', 'y', 'width', 'opacity') or clock not in ('t', 'T', '(t-'+str(overlay.start)+')', '(T-'+str(overlay.start)+')'):
        raise ValueError('Unsupported layer expression field or clock')
    keys = overlay.keyframes
    if not keys:
        return str(getattr(overlay, field))
    expression = str(getattr(keys[-1], field))
    for left, right in reversed(list(zip(keys, keys[1:]))):
        start, stop = getattr(left, field), getattr(right, field)
        if left.easing == 'hold' or start == stop:
            segment = str(start)
        else:
            u = f'min(1,max(0,({clock}-{left.at})/{right.at-left.at}))'
            if left.easing == 'smoothstep':
                u = f'({u})*({u})*(3-2*({u}))'
            segment = f'({start}+({stop-start})*({u}))'
        expression = f'if(lt({clock},{right.at}),{segment},{expression})'
    return expression


def inspect_layer(overlay, asset: dict, width: int, height: int) -> dict:
    """Read actual bytes, never treat a metadata flag or extension as alpha proof."""
    path = Path(asset['path'])
    with Image.open(path) as source:
        if getattr(source, 'n_frames', 1) != 1:
            raise ValueError('Ключевой слой поддерживает только статическое изображение; анимация и tracking пока недоступны')
        source.load()
        source_width, source_height = source.size
        alpha = source.convert('RGBA').getchannel('A').getextrema()
        if overlay.role == 'author_cutout' and (source.format != 'PNG' or alpha[0] == alpha[1]):
            raise ValueError('Авторская маска требует настоящий PNG с непостоянной прозрачностью alpha; силуэт автоматически не определяется')
        # Every curve is a convex interpolation of its endpoints. Account for
        # the minimum two-pixel width and even-pixel scaling: tiny normalized
        # widths of very tall images must not silently become huge layers.
        for point in overlay.keyframes or [overlay]:
            scaled_width = max(2,point.width*width+1) if overlay.keyframes else max(2,round(width*point.width/2)*2)
            upper_height = scaled_width*source_height/source_width+1
            if point.y*height + upper_height > height+2:
                raise ValueError('Слой выходит за нижнюю границу кадра с учётом округления пикселей; уменьшите Y или ширину')
        return {'contract': CONTRACT, 'role': overlay.role,
                'source_sha256': hashlib.sha256(path.read_bytes()).hexdigest(),
                'source_format': source.format, 'source_width': source_width,
                'source_height': source_height, 'alpha_extrema': list(alpha),
                'alpha_verified': overlay.role == 'author_cutout',
                'compositing': overlay.compositing, 'start': overlay.start, 'end': overlay.end,
                'static_pose': {name: getattr(overlay, name) for name in ('x','y','width','opacity')},
                'keyframes': [key.model_dump() for key in overlay.keyframes]}


def image_filter(overlay, index: int, label: str, width: int, fps: int) -> str:
    """All four curves sample the composition frame grid, even off-frame starts."""
    alpha = curve_expression(overlay, 'opacity', '(T-'+str(overlay.start)+')')
    size = curve_expression(overlay, 'width', '(t-'+str(overlay.start)+')')
    first_frame = math.ceil(overlay.start*fps-1e-9)
    return (f'[{index}:v]settb=expr=1/{fps},setpts=PTS-STARTPTS+{first_frame},format=rgba,'
            f"geq=r='r(X,Y)':g='g(X,Y)':b='b(X,Y)':a='alpha(X,Y)*({alpha})',"
            f"scale=w='max(2,2*round({width}*({size})/2))':h=-2:eval=frame,"
            f'setsar=1[{label}]')


def placement_filter(overlay, background: str, layer: str, label: str, width: int, height: int) -> str:
    clock = '(t-'+str(overlay.start)+')'
    x, y = (curve_expression(overlay, field, clock) for field in ('x', 'y'))
    # Half-open interval avoids one extra frame at the final key. Legacy layers
    # retain their original inclusive enable expression in render._finish.
    return (f"[{background}][{layer}]overlay=x='{width}*({x})':y='{height}*({y})':"
            f"enable='gte(t,{overlay.start})*lt(t,{overlay.end})':eof_action=pass[{label}]")
