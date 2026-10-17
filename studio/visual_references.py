"""Versioned visual conditioning with content identity and explicit scene scope.

This module validates and describes reference inputs. A model receiving an image
is evidence of conditioning, not a guarantee of identical character identity.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from PIL import Image


def _digest(path):
    value=hashlib.sha256()
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):value.update(block)
    return value.hexdigest()


def _resolve(bindings,asset_lookup):
    from autotube.models import VisualReference
    resolved=[];seen=set()
    for raw in bindings:
        ref=VisualReference.model_validate(raw.model_dump() if hasattr(raw,'model_dump') else raw)
        identity=(ref.asset_id,ref.role,tuple(sorted(ref.block_ids)))
        if identity in seen:raise ValueError('Duplicate visual reference role and scene scope; keep one version per binding')
        seen.add(identity)
        asset=asset_lookup(ref.asset_id)
        if not asset or asset.get('category')!='image':
            raise ValueError('Visual conditioning requires an imported image: '+ref.asset_id)
        path=Path(asset['path'])
        if not path.is_file():raise ValueError('Reference image is unavailable: '+ref.asset_id)
        if path.stat().st_size>64*1024*1024:raise ValueError('Reference image exceeds the supported 64 MiB transfer limit')
        try:
            with Image.open(path) as image:image.verify()
        except (OSError,ValueError,SyntaxError) as exc:
            raise ValueError('Reference is not a decodable image: '+ref.asset_id) from exc
        digest=_digest(path)
        if ref.sha256 and ref.sha256!=digest:
            raise ValueError('Pinned visual reference changed; re-import and explicitly select a new version: '+ref.asset_id)
        if asset.get('hash') and asset['hash']!=digest:
            raise ValueError('Imported reference bytes changed; re-import the image before production: '+ref.asset_id)
        resolved.append(ref.model_dump()|{'sha256':digest,'path':path})
    return resolved


def snapshot_reference_bindings(bindings,asset_lookup):
    """Pin immutable identities in a job snapshot without altering channel settings."""
    return [{key:value for key,value in item.items() if key!='path'} for item in _resolve(bindings,asset_lookup)]


def reference_counts_by_scene(config):
    known=[block.block_id for block in config.story_blocks] or [f'scene-{index+1:03d}' for index in range(config.generation_count)]
    return {block:sum(not ref.block_ids or block in ref.block_ids for ref in config.visual_references) for block in known}


def max_visual_references_per_scene(config):
    return max(reference_counts_by_scene(config).values(),default=0)


def visual_reference_preflight(config):
    """Configuration-only capabilities/scope check, safe before paid stages."""
    bindings=config.visual_references
    errors=[]
    if config.character_mode=='none' and any(ref.role=='character' for ref in bindings):
        errors.append('Character references are incompatible with the selected no-characters mode; remove those bindings explicitly')
    if config.character_lock:
        if config.character_mode=='none':errors.append('Character lock is incompatible with the selected no-characters mode')
        if not any(ref.role=='character' for ref in bindings):
            errors.append('Character lock requires an explicitly selected character reference image')
    fal_supported=config.image_provider=='fal' and config.image_model in {'fal-ai/nano-banana-pro','fal-ai/nano-banana-pro/edit'}
    openai_supported=config.image_provider=='openai'
    if bindings and not (fal_supported or openai_supported):
        errors.append('Selected image provider/model cannot receive visual references. Choose a supported Nano Banana Pro or GPT Image edit adapter or explicitly remove conditioning; references are never silently ignored.')
    counts=reference_counts_by_scene(config);known=set(counts)
    if openai_supported:
        excess=[block for block,count in counts.items() if count>16]
        if excess:errors.append('GPT Image supports at most 16 reference images per request; exceeded in blocks: '+', '.join(excess))
    if fal_supported and config.image_model.endswith('/edit'):
        missing=[block for block,count in counts.items() if count==0]
        if missing:errors.append('Nano Banana edit requires at least one reference for every requested block: '+', '.join(missing))
    for ref in bindings:
        if not set(ref.block_ids)<=known:
            errors.append('Reference scope contains an unknown story block: '+ref.asset_id)
    if config.character_lock:
        characters=[ref for ref in bindings if ref.role=='character']
        uncovered=[block for block in sorted(known) if not any(not ref.block_ids or block in ref.block_ids for ref in characters)]
        if uncovered:errors.append('Character lock has no applicable character reference for blocks: '+', '.join(uncovered))
    return errors


def resolve_visual_references(config,ctx):
    errors=visual_reference_preflight(config)
    if errors:raise ValueError(' '.join(errors))
    if not config.visual_references:return []
    resolved=_resolve(config.visual_references,ctx.asset)
    if config.image_provider=='openai':
        from .openai_images import _reference_files,image_allowance_scope_errors
        _reference_files([item['path'] for item in resolved])
        if config.openai_image.full_cost_allowance_confirmed and getattr(config,'generation_policy','allow')!='cache_only':
            errors=image_allowance_scope_errors(config.openai_image,width=config.image_size()[0],height=config.image_size()[1],reference_count=max_visual_references_per_scene(config),reference_sha256=[item['sha256'] for item in resolved])
            if errors:raise ValueError(' '.join(errors))
    if config.image_provider=='fal':
        from .fal_upload import validate_upload_image
        for item in resolved:validate_upload_image(item['path'])
    return resolved


def references_for_scene(resolved,block_id,character_lock=False):
    selected=[ref for ref in resolved if not ref['block_ids'] or block_id in ref['block_ids']]
    identity=[{key:value for key,value in ref.items() if key not in {'path','world_block_ids'}} for ref in selected]
    instructions=[]
    for index,ref in enumerate(selected,1):
        label=ref.get('label','').strip()
        instruction={
            'style':'Use the rendering style, palette, lighting and visual treatment; do not copy its exact scene or invent a recurring character.',
            'character':'Preserve this character appearance, proportions and clothing while following the new scene action.',
            'location':'Preserve recognizable geography, architecture and environmental continuity while following the new scene action.',
            'object':'Preserve the referenced object design, material, shape and identifying details. Place that object in the new scene; do not treat it as a character or copy unrelated surroundings.',
            'composition':'Use the spatial layout, framing, camera angle, subject placement and relative scale as a composition guide. Follow the requested story content; do not copy object or character identity from this reference.',
        }[ref['role']]
        if block_id in ref.get('world_block_ids',[]):
            instruction += ' The declared scene world state explicitly overrides clothing, age, injury, weather and object condition shown by an older reference. Preserve identifying traits while depicting these justified story changes.'
        if ref['role']=='character' and character_lock:
            instruction+=' Character continuity is explicitly locked: do not replace the selected character with a different person or species.'
        instructions.append(f'Reference image {index} ({ref["role"]}{": "+label if label else ""}, version {ref["version"]}): {instruction}')
    return {'paths':[ref['path'] for ref in selected],'identity':identity,
            'prompt':'\nVisual conditioning instructions:\n'+'\n'.join(instructions) if instructions else ''}
