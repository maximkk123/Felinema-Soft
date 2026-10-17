"""Portable C2.9 source projections, explicitly without human approval.

The original source ID remains in immutable configurations. Its normalized
projection has its own digest; neither that digest nor import acceptance is a
human or semantic assessment. Foreign filesystem paths are never retained.
"""
from __future__ import annotations

from pathlib import Path
from typing import Literal
from pydantic import Field
from .paths import contained_file
from .runtime import atomic_json
from .store import Conflict
from .story_reference_archives import Strict,Blob,SHA,_json,_copy_new,MAX_MANIFEST
from .story_reference_analysis import digest,file_hash


class VisualMedia(Blob):
    suffix:str=Field(pattern=r'^\.(?:png|jpg|jpeg|webp|mp4)$')


class VisualSource(Strict):
    version:Literal[1]=1
    authentication:Literal['external_history_not_authenticated']='external_history_not_authenticated'
    source_id:str=Field(pattern=SHA)
    intent_version:int=Field(strict=True)
    source_job_id:str=Field(pattern=r'^[a-f0-9]{32}$')
    block_id:str=Field(min_length=1,max_length=80)
    context_sha256:str=Field(pattern=SHA)
    text_sha256:str=Field(pattern=SHA)
    intents:dict
    image:VisualMedia
    clips:list[VisualMedia]=Field(max_length=10000)
    digest:str=Field(pattern=SHA)


def _checked(value):
    from .story_visual_review import INTENT_VERSION
    row=value if isinstance(value,VisualSource) else VisualSource.model_validate(value)
    body=row.model_dump()
    if row.intent_version!=INTENT_VERSION or digest({key:part for key,part in body.items() if key!='digest'})!=row.digest:
        raise ValueError('Portable C2.9 source projection digest/version changed')
    if set(row.intents)!={'image','motion'} or not all(isinstance(part,dict) for part in row.intents.values()):
        raise ValueError('Portable C2.9 source intents are incomplete')
    if row.image.suffix=='.mp4' or any(part.suffix!='.mp4' for part in row.clips):
        raise ValueError('Portable C2.9 image/clip type differs')
    from .story_job_archives import _check_tokens
    _check_tokens(body,set())
    return row


def _root(directory):
    return Path(directory)/'cache/story/visual-review-external'


def external_source(directory,ident):
    path=contained_file(_root(directory),ident+'.json')
    if path.stat().st_size>MAX_MANIFEST:raise ValueError('Portable C2.9 source is too large')
    saved=_json(path.read_bytes())
    if set(saved)!={'source','origin'} or set(saved['origin'])!={'archive_sha256','authentication','accepted_at'} or saved['origin'].get('authentication')!='external_history_not_authenticated':
        raise ValueError('Portable C2.9 source has no external origin')
    row=_checked(saved['source'])
    if row.source_id!=ident:raise ValueError('Portable C2.9 source ID changed')
    import re
    origin=saved['origin']
    if not re.fullmatch(SHA,str(origin['archive_sha256'])):raise ValueError('Portable C2.9 origin is invalid')
    intent=contained_file(Path(directory)/'cache/story-archives/imports',origin['archive_sha256']+'.json')
    receipt=_json(intent.read_bytes())
    if {key:receipt.get(key) for key in origin}!=origin or receipt.get('visual_sources',{}).get(ident)!=row.digest:
        raise ValueError('Portable C2.9 projection differs from its local import receipt')
    return row


def _media_path(directory,row):
    path=contained_file(_root(directory),'blobs/'+row.sha256+row.suffix)
    if path.stat().st_size!=row.bytes or file_hash(path)!=row.sha256:raise ValueError('Portable C2.9 source media changed')
    return path


def load_source(directory,ident):
    """Native proofs always use the original strict hash validator."""
    from .story_visual_review import _load
    native=Path(directory)/'cache/story/visual-review-sources'/(ident+'.json')
    if native.exists():return _load(directory,'visual-review-sources',ident)
    row=external_source(directory,ident)
    def ref(part):return {'path':str(_media_path(directory,part)),'sha256':part.sha256}
    return {'version':1,'intent_version':row.intent_version,'source_job_id':row.source_job_id,'block_id':row.block_id,
            'context_sha256':row.context_sha256,'text_sha256':row.text_sha256,'intents':row.intents,
            'media':{'image':ref(row.image),'clips':[ref(part) for part in row.clips]}}


def collect_sources(directory,config):
    from .story_editor import _path
    result=[];blobs={};seen=set()
    for block in config.story_blocks:
        binding=block.visual_review
        if not binding:continue
        if binding.approved_for:raise ValueError('Portable C2.9 human approval is not supported')
        if binding.source_id in seen:raise ValueError('Portable C2.9 source is bound to multiple blocks')
        seen.add(binding.source_id)
        source=load_source(directory,binding.source_id)
        if source['block_id']!=block.block_id:raise ValueError('Portable C2.9 source belongs to another block')
        def media(ref):
            path=_path(Path(directory),Path(directory)/'jobs'/source['source_job_id'],ref,verify_hash=True)
            blobs[ref['sha256']]=path
            return {'sha256':ref['sha256'],'bytes':path.stat().st_size,'suffix':path.suffix.lower()}
        row={'version':1,'authentication':'external_history_not_authenticated','source_id':binding.source_id,
             **{key:source[key] for key in ('intent_version','source_job_id','block_id','context_sha256','text_sha256','intents')},
             'image':media(source['media']['image']),'clips':[media(ref) for ref in source['media']['clips']]}
        row['digest']=digest(row);result.append(_checked(row))
    return result,blobs


def validate_sources(config,rows):
    bindings={block.visual_review.source_id:block for block in config.story_blocks if block.visual_review}
    if len({row.source_id for row in rows})!=len(rows) or set(bindings)!={row.source_id for row in rows}:
        raise ValueError('Portable C2.9 source closure is missing, repeated or foreign')
    for row in rows:
        row=_checked(row);block=bindings[row.source_id]
        if block.visual_review.approved_for or block.block_id!=row.block_id:raise ValueError('Portable C2.9 closure cannot confer human approval')


def preflight_sources(directory,rows):
    for row in rows:
        target=contained_file(_root(directory),row.source_id+'.json',required=False)
        if target.exists() and external_source(directory,row.source_id)!=row:raise Conflict('Existing portable C2.9 source differs; it was not overwritten')
        for part in (row.image,*row.clips):
            path=contained_file(_root(directory),'blobs/'+part.sha256+part.suffix,required=False)
            if path.exists() and (path.stat().st_size!=part.bytes or file_hash(path)!=part.sha256):raise Conflict('Existing portable C2.9 source media changed')


def install_sources(directory,rows,blobs,origin):
    preflight_sources(directory,rows)
    for row in rows:
        for part in (row.image,*row.clips):
            path=contained_file(_root(directory),'blobs/'+part.sha256+part.suffix,required=False)
            path.parent.mkdir(parents=True,exist_ok=True)
            if not path.exists():_copy_new(blobs[part.sha256],path)
        target=contained_file(_root(directory),row.source_id+'.json',required=False)
        # Proof and origin become visible together, only after all media exists.
        if not target.exists():atomic_json(target,{'source':row.model_dump(),'origin':origin})
