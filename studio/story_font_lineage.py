"""Server-owned local authority for a font carried by a native Story archive."""
from __future__ import annotations

import json
from pathlib import Path
import re
import uuid

from .paths import contained_file
from .store import Store,Conflict,encoded
from .story_reference_archives import SHA,_json
from .story_reference_analysis import digest,file_hash
from .story_font_archives import checked_font,validate_font
from .story_reference_archives import Strict
from pydantic import Field,field_validator
from typing import Literal

KEY='story_archive_font'
LINEAGE_KEY='story_archive_font_lineage'


class FontOrigin(Strict):
    archive_sha256:str=Field(pattern=SHA)
    manifest_digest:str=Field(pattern=SHA)
    font_digest:str=Field(pattern=SHA)
    source_job_id:str=Field(pattern=r'^[a-f0-9]{32}$')
    local_job_id:str=Field(pattern=r'^[a-f0-9]{32}$')
    accepted_at:str=Field(min_length=20,max_length=64)
    authentication:Literal['external_history_not_authenticated']

    @field_validator('accepted_at')
    @classmethod
    def timezone(cls,value):
        from datetime import datetime
        if datetime.fromisoformat(value.replace('Z','+00:00')).tzinfo is None:raise ValueError('Font origin timestamp needs its original timezone')
        return value


def origin_history(intent):
    prior=[FontOrigin.model_validate(row).model_dump() for row in intent.get('font_history',[])]
    current=FontOrigin.model_validate({**{key:intent.get(key) for key in FontOrigin.model_fields},'font_digest':intent['font']['digest']}).model_dump()
    rows=[*prior,current]
    if len(rows)>50 or len({row['archive_sha256'] for row in rows})!=len(rows) or any(row['font_digest']!=current['font_digest'] for row in rows):
        raise ValueError('External font history is cyclic, too long or refers to another font closure')
    return rows


def validate_archive_history(history,source,font,documents):
    """Check historical consistency; external receipts never issue local authority."""
    from autotube.models import StoryConfig
    rows=[FontOrigin.model_validate(row).model_dump() for row in history]
    if len({row['archive_sha256'] for row in rows})!=len(rows) or any(row['font_digest']!=font.digest for row in rows):
        raise ValueError('External font history repeats an origin or refers to another font')
    context=source['execution_context'];binding=context.get(KEY);artifact=documents.get('font-archive-origin.json')
    if not binding:
        if rows or artifact is not None or context.get(LINEAGE_KEY):raise ValueError('Font origin has no source archive binding')
        return
    config=StoryConfig.model_validate(source['config'])
    if not isinstance(binding,dict) or set(binding)!={'version','digest','archive_sha256'} or binding['version']!=1 or binding['digest']!=font.digest or not rows or rows[-1]['archive_sha256']!=binding['archive_sha256']:
        raise ValueError('Completed font source is missing its exact external history')
    if {key:rows[-1][key] for key in ('archive_sha256','authentication','accepted_at')}!=context.get('story_archive_import'):
        raise ValueError('Font source acceptance differs from its external history')
    expected={'authentication':'external_history_not_authenticated',KEY:binding,'external_history':rows,
              'license_status':font.license_status,'current_permission':{'paid_generation':False,'publication':False}}
    if artifact!=expected:raise ValueError('Completed font source changed its external origin artifact')
    if config.generation_policy!='cache_only' or config.paid_generation_approved or config.budget_override_approved or context.get('publish_policy')!='never':
        raise ValueError('Font history cannot grant generation or publication authority')
    claim=context.get(LINEAGE_KEY)
    keys={'token','version','external_id','font_binding','child_config_sha256',*source_pins(source)}
    if not isinstance(claim,dict) or set(claim)!=keys or claim['version']!=1 or not re.fullmatch(r'[a-f0-9]{32}',str(claim['token'])):
        raise ValueError('Completed font source has no exact historical rebuild receipt')
    if claim['font_binding']!=binding or claim['child_config_sha256']!=config_pin(config) or claim['source_job_id']!=context.get('story_rebuild_source_job_id') or not re.fullmatch('story-rebuild:'+re.escape(str(claim['source_job_id']))+r':[a-f0-9-]{36}',str(claim['external_id'])):
        raise ValueError('Historical font receipt does not describe this completed source')
    if type(claim['source_revision']) is not int or claim['source_revision']<0 or any(not re.fullmatch(SHA,str(claim[key])) for key in ('source_config_sha256','source_execution_context_sha256')):
        raise ValueError('Invalid historical font receipt proof hashes')


def origin_artifact(config,ctx):
    row,_,_,intent=load_font(config,ctx)
    return {'authentication':'external_history_not_authenticated',KEY:ctx.execution_context[KEY],
            'external_history':origin_history(intent),'license_status':row.license_status,
            'current_permission':{'paid_generation':False,'publication':False}}


def config_pin(config):
    return digest(json.loads(config.model_dump_json()))


def source_pins(job):
    return {'source_job_id':job['id'],'source_revision':job['revision'],
            'source_config_sha256':digest(job['config']),
            'source_execution_context_sha256':digest(job.get('execution_context',{}))}


def _binding(config,ctx):
    value=ctx.execution_context.get(KEY)
    if not isinstance(value,dict) or set(value)!={'version','archive_sha256','digest'} or value['version']!=1 or any(not re.fullmatch(SHA,str(value[key])) for key in ('archive_sha256','digest')):
        raise ValueError('Invalid local archive font binding')
    if config.generation_policy!='cache_only' or config.paid_generation_approved or config.budget_override_approved or ctx.execution_context.get('publish_policy')!='never':
        raise ValueError('Imported Story font permits only local cache-only replay without payment or publication')
    return value


def _validate_receipt(store,job,parent,config):
    claim=job.get('execution_context',{}).get(LINEAGE_KEY)
    if not isinstance(claim,dict) or not re.fullmatch(r'[a-f0-9]{32}',str(claim.get('token',''))):
        raise Conflict('Imported font child lacks its server-issued local receipt')
    with store.connection() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='story_font_lineage'").fetchone():
            raise Conflict('Local font lineage receipts are missing')
        row=db.execute('SELECT receipt_json FROM story_font_lineage WHERE token=?',(claim['token'],)).fetchone()
    if not row:raise Conflict('Unknown local font lineage receipt')
    saved=_json(row['receipt_json'])
    if claim!={'token':claim['token'],**saved} or job.get('external_id')!=saved['external_id'] or source_pins(parent)!={key:saved.get(key) for key in source_pins(parent)} or saved.get('child_config_sha256')!=config_pin(config):
        raise Conflict('Local font receipt belongs to a different or changed job')
    if saved.get('font_binding')!=job['execution_context'].get(KEY):raise Conflict('Local font receipt proof binding changed')


def load_font(config,ctx):
    """Resolve only the accepted original font ID to its verified local asset."""
    from autotube.models import StoryConfig
    binding=_binding(config,ctx);directory=Path(ctx.data_dir);store=Store(directory)
    intent=_json(contained_file(directory/'cache/story-archives/imports',binding['archive_sha256']+'.json').read_bytes())
    mapping=intent.get('font')
    if not isinstance(mapping,dict) or set(mapping)!={'digest','original_asset_id','local_asset_id','source_sha256'} or mapping['digest']!=binding['digest'] or intent.get('archive_sha256')!=binding['archive_sha256'] or intent.get('authentication')!='external_history_not_authenticated':
        raise ValueError('Imported font lacks its exact locally accepted mapping')
    origin_history(intent)
    if not config.subtitle_style or config.subtitle_style.font_asset!=mapping['original_asset_id']:
        raise ValueError('The archived font mapping does not describe the selected original font ID')
    job=store.job(ctx.job_id);visited=set()
    if ctx.execution_context.get(KEY)!=job['execution_context'].get(KEY) or ctx.execution_context.get(LINEAGE_KEY)!=job['execution_context'].get(LINEAGE_KEY):
        raise ValueError('Runtime font binding differs from its persisted local job')
    while True:
        if job['id'] in visited or len(visited)>=50:raise ValueError('Invalid local font rebuild lineage')
        visited.add(job['id']);context=job['execution_context']
        if context.get(KEY)!=binding or context.get('publish_policy')!='never':raise ValueError('Local font binding belongs to another archive')
        if job['id']==intent.get('local_job_id'):break
        parent_id=context.get('story_rebuild_source_job_id')
        if not parent_id:raise ValueError('Imported font child has no locally issued parent link')
        parent=store.job(parent_id)
        _validate_receipt(store,job,parent,config if job['id']==ctx.job_id else StoryConfig.model_validate(job['config']))
        job=parent
    if job.get('external_id')!='story-archive:'+binding['archive_sha256'] or _json(contained_file(directory/'jobs'/job['id'],'archive-import.json').read_bytes())!=intent:
        raise ValueError('Imported font root differs from its accepted local origin')
    root=contained_file(directory/'cache/story-fonts',binding['digest']+'/manifest.json').parent
    row=checked_font(_json((root/'manifest.json').read_bytes()))
    if row.digest!=binding['digest'] or row.original_asset_id!=mapping['original_asset_id'] or row.source.sha256!=mapping['source_sha256']:
        raise ValueError('Archived font proof differs from the accepted local mapping')
    from .story_font_archives import read_origins
    origins=read_origins(contained_file(root,'external-origins.json'))
    if {key:intent[key] for key in ('archive_sha256','authentication','accepted_at')} not in origins:
        raise ValueError('Archived font proof has no external origin')
    asset=store.asset(mapping['local_asset_id']);assets=(directory/'assets').absolute()
    try:relative=Path(asset['path']).absolute().relative_to(assets).as_posix()
    except ValueError:raise ValueError('Mapped font asset escaped the local asset library') from None
    path=contained_file(assets,relative)
    if asset.get('hash')!=row.source.sha256 or asset.get('category')!='font' or asset.get('metadata',{}).get('type')!='font' or file_hash(path)!=row.source.sha256:
        raise ValueError('Mapped local font asset was changed or replaced')
    licenses={name:contained_file(root,'licenses/'+name) for name in row.license_files}
    bundle=validate_font(row,path,licenses,config.subtitle_style,directory)
    return row,bundle,asset,intent


def prepare_story_font(config,ctx):
    from .subtitle_fonts import prepare_imported_font
    context=getattr(ctx,'execution_context',{}) or {}
    if context.get(KEY):return load_font(config,ctx)[1]
    if context.get(LINEAGE_KEY):raise ValueError('Font lineage receipt has no archived font binding')
    return prepare_imported_font(config.subtitle_style,ctx)


def issue_receipt(directory,source,config,external_id):
    if not source.get('execution_context',{}).get(KEY):return None
    from autotube.models import StoryConfig
    from .job_revisions import _edit_lock
    from .runtime import JobContext
    store=Store(directory)
    with _edit_lock(Path(directory)/'jobs'/source['id']):
        current=store.job(source['id'])
        if source_pins(current)!=source_pins(source) or current['status'] in {'queued','running'}:
            raise Conflict('Font source changed before the rebuild could be queued')
        original=StoryConfig.model_validate(current['config'])
        ctx=JobContext(Path(directory),current['id'],store.asset,lambda:False,lambda *_:None,execution_context=current['execution_context'])
        row,_,_,_=load_font(original,ctx)
        if not config.subtitle_style or config.subtitle_style.font_asset!=row.original_asset_id:
            raise ValueError('Create a separate local project to replace an archived source font ID')
        if config.generation_policy!='cache_only' or config.paid_generation_approved or config.budget_override_approved:
            raise ValueError('Imported font rebuild cannot grant paid generation')
        receipt={'version':1,'external_id':external_id,'font_binding':current['execution_context'][KEY],
                 'child_config_sha256':config_pin(config),**source_pins(current)}
        with store.connection(write=True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS story_font_lineage(token TEXT PRIMARY KEY,external_id TEXT NOT NULL UNIQUE,receipt_json TEXT NOT NULL)')
            saved=db.execute('SELECT token,receipt_json FROM story_font_lineage WHERE external_id=?',(external_id,)).fetchone()
            if saved:
                if _json(saved['receipt_json'])!=receipt:raise Conflict('Font rebuild request ID was reused for a different recipe')
                token=saved['token']
            else:
                token=uuid.uuid4().hex
                db.execute('INSERT INTO story_font_lineage VALUES(?,?,?)',(token,external_id,encoded(receipt)))
        return {'token':token,**receipt}


def preview_font(style,directory,store,job_id=None):
    """Job-bound preview; no global alias is guessed for a foreign asset ID."""
    from autotube.models import StoryConfig
    from .runtime import JobContext
    from .subtitle_fonts import prepare_imported_font
    if not job_id:return prepare_imported_font(style,JobContext(directory,'subtitle-preview',store.asset,lambda:False,lambda *_:None))
    job=store.job(job_id)
    if job['mode']!='story':raise ValueError('Font preview requires a Story job')
    config=StoryConfig.model_validate(job['config'])
    if job['execution_context'].get(KEY) and style.font_asset==config.subtitle_style.font_asset:
        ctx=JobContext(directory,job_id,store.asset,lambda:False,lambda *_:None,execution_context=job['execution_context'])
        return load_font(config,ctx)[1]
    return prepare_imported_font(style,JobContext(directory,'subtitle-preview',store.asset,lambda:False,lambda *_:None))
