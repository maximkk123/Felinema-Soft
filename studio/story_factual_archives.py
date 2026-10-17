"""Immutable factual proof closure for native Story revision ZIPs.

An accepted external archive is an attributed history, never current spending,
publication, model authorship or human-review authority. Replay uses the ordinary
validators and refuses missing checkpoints before any provider can be called.
"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Literal

from pydantic import Field,field_validator

from .paths import contained_file
from .story_reference_archives import Strict,Blob,SHA,MAX_MANIFEST,_json
from .story_reference_analysis import file_hash
from autotube.factual import digest
from autotube.workflows import Workflow

BASE_FILES={'review-input.json','researcher.json','quality.json','claim-ledger.json','quality_report.json','factual-render-binding.json',
            'final-spoken/input.json','final-spoken/review-input.json','final-spoken/researcher.json','final-spoken/quality.json',
            'final-spoken/claim-ledger.json','final-spoken/quality_report.json','final-spoken/accepted.json'}
PUBLISHER_FILES={'final-preparation/publisher-request.json','final-preparation/publisher.json','final-preparation/publisher-proof.json'}
LINEAGE_KEY='sealed_factual_lineage'
DISPATCH_FIELDS={'channel_id','autotube_episode_id','media_reuse_policy','channel_daily_limit_usd','channel_monthly_limit_usd',
                 'channel_timezone','workspace_monthly_limit_usd','course_snapshot','network_snapshot'}


class FactualOrigin(Strict):
    archive_sha256:str=Field(pattern=SHA)
    manifest_digest:str=Field(pattern=SHA)
    factual_digest:str=Field(pattern=SHA)
    source_job_id:str=Field(pattern=r'^[a-f0-9]{32}$')
    local_job_id:str=Field(pattern=r'^[a-f0-9]{32}$')
    accepted_at:str=Field(min_length=20,max_length=64)
    authentication:Literal['external_history_not_authenticated']

    @field_validator('accepted_at')
    @classmethod
    def timezone(cls,value):
        from datetime import datetime
        if datetime.fromisoformat(value.replace('Z','+00:00')).tzinfo is None:raise ValueError('External acceptance needs its original timezone')
        return value


def origin_history(intent):
    prior=[FactualOrigin.model_validate(row).model_dump() for row in intent.get('factual_history',[])]
    current=FactualOrigin.model_validate({key:intent.get(key) for key in FactualOrigin.model_fields}).model_dump()
    result=[*prior,current]
    if len(result)>50 or len({row['archive_sha256'] for row in result})!=len(result) or any(row['factual_digest']!=current['factual_digest'] for row in result):
        raise ValueError('External factual origin history is cyclic, too long or refers to another proof')
    return result


def validate_archive_history(history,source,closure,documents):
    """Foreign receipts describe external history; they never install local authority."""
    from autotube.models import StoryConfig
    from autotube.factual_spoken import preparation_identity
    import re
    rows=[row.model_dump() if isinstance(row,FactualOrigin) else FactualOrigin.model_validate(row).model_dump() for row in history]
    if len({row['archive_sha256'] for row in rows})!=len(rows) or any(row['factual_digest']!=closure.digest for row in rows):
        raise ValueError('External factual history repeats an origin or refers to different proof')
    context=source['execution_context'];sealed=context.get('sealed_factual');artifact=documents.get('factual-archive-origin.json')
    if not sealed:
        if rows or artifact is not None or context.get(LINEAGE_KEY):raise ValueError('Factual external history has no sealed source binding')
        return
    if not isinstance(sealed,dict) or set(sealed)!={'version','digest','archive_sha256'} or sealed['version']!=1 or sealed['digest']!=closure.digest or not rows or rows[-1]['archive_sha256']!=sealed['archive_sha256']:
        raise ValueError('Sealed source is missing its exact external origin history')
    if {key:rows[-1][key] for key in ('archive_sha256','authentication','accepted_at')}!=context.get('story_archive_import'):
        raise ValueError('Sealed source acceptance differs from its external history')
    if not artifact or artifact.get('sealed_factual')!=sealed or artifact.get('authentication')!='external_history_not_authenticated':
        raise ValueError('Completed factual source is missing its external origin artifact')
    if artifact.get('external_history',rows if len(rows)==1 else None)!=rows:
        raise ValueError('Completed factual source changed its prior external history')
    settings=StoryConfig.model_validate(source['config'])
    if settings.generation_policy!='cache_only' or settings.paid_generation_approved or settings.budget_override_approved or context.get('publish_policy')!='never':
        raise ValueError('Sealed source history cannot grant generation or publication authority')
    claim=context.get(LINEAGE_KEY)
    keys={'token','version','external_id','child_preparation_sha256','source_job_id','source_revision','source_config_sha256','source_execution_context_sha256'}
    if not isinstance(claim,dict) or set(claim)!=keys or claim['version']!=1 or not re.fullmatch(r'[a-f0-9]{32}',str(claim['token'])):
        raise ValueError('Completed sealed source has no exact historical rebuild receipt')
    if claim['source_job_id']!=context.get('story_rebuild_source_job_id') or not re.fullmatch('story-rebuild:'+re.escape(claim['source_job_id'])+r':[a-f0-9-]{36}',str(claim['external_id'])) or claim['child_preparation_sha256']!=preparation_identity(settings):
        raise ValueError('Historical rebuild receipt does not describe this completed source')
    if type(claim['source_revision']) is not int or claim['source_revision']<0 or any(not re.fullmatch(SHA,str(claim[key])) for key in ('source_config_sha256','source_execution_context_sha256')):
        raise ValueError('Invalid historical rebuild receipt proof hashes')


class FrozenEpisode(Strict):
    id:str=Field(pattern=r'^[a-f0-9]{32}$')
    channel:str=Field(min_length=1,max_length=200)
    kind:str=Field(min_length=1,max_length=80)
    format:Literal['story']
    config:dict
    metadata:dict


class FactualClosure(Strict):
    version:Literal[1]=1
    authentication:Literal['external_history_not_authenticated']='external_history_not_authenticated'
    episode:FrozenEpisode
    files:dict[str,Blob]
    assets:dict[str,Blob]=Field(default_factory=dict)
    digest:str=Field(pattern=SHA)


def closure_digest(value):
    return digest({key:item for key,item in value.items() if key!='digest'})


class SealedWorkflow(Workflow):
    """No RoleRunner or AutoTubeService is initialized for external replay."""
    def __init__(self,closure,directory,data_dir,ctx,asset_paths):
        from autotube.config import AutoTubeConfig,Production
        self.closure=closure;self.directory=Path(directory)
        self.episode=closure.episode.model_dump();self.episode['config']=json.dumps(self.episode['config'],ensure_ascii=False)
        self.config=AutoTubeConfig.model_validate(closure.episode.config['config'])
        self.production=Production.model_validate(closure.episode.config['production'])
        self.service=SimpleNamespace(data_dir=Path(data_dir))
        self.context=ctx;self.roles=SimpleNamespace(ctx=ctx)
        self.asset_paths=asset_paths
        self.source_asset_resolver=self._asset

    def _read(self,name):
        if name not in self.closure.files:raise ValueError('Sealed factual replay is missing a required checkpoint: '+name)
        path=contained_file(self.directory,name)
        row=self.closure.files[name]
        if path.stat().st_size!=row.bytes or file_hash(path)!=row.sha256:
            raise ValueError('Immutable factual proof changed: '+name)
        if row.bytes>MAX_MANIFEST:raise ValueError('Factual proof document exceeds the JSON limit')
        return _json(path.read_bytes())

    def _asset(self,ident):
        if ident not in self.closure.assets or ident not in self.asset_paths:
            raise ValueError('Sealed factual source bytes are missing: '+ident)
        path=self.asset_paths[ident];row=self.closure.assets[ident]
        if Path(path).stat().st_size!=row.bytes or file_hash(path)!=row.sha256:
            raise ValueError('Sealed factual source bytes changed: '+ident)
        return {'path':str(path),'hash':row.sha256}

    def _write(self,name,value):
        if self._read(name)!=value:raise ValueError('Sealed factual checkpoint differs; create a new local review revision: '+name)
        return value

    def call(self,role,prompt,checkpoint):
        return self._read(checkpoint)

    def search(self,query,checkpoint='research-sources.json'):
        return self._read(checkpoint)


def _required(closure,story):
    from autotube.config import AutoTubeConfig,Production,effective_llm_config
    frozen=closure.episode.config
    if not {'config','production'}<=set(frozen):raise ValueError('Incomplete frozen factual configuration')
    config=AutoTubeConfig.model_validate(frozen['config']);production=Production.model_validate(frozen['production'])
    if production.fiction or production.format!='story' or config.mode!='live':raise ValueError('This sealed closure requires a factual Story workflow')
    if frozen.get('course'):raise ValueError('Sealed factual approved-course projection requires an explicit migration; no course proof is dropped')
    required=set(BASE_FILES)
    if production.factual.source_mode=='search':required.add('research-sources.json')
    if story.script_source=='generated':required.add('script.json')
    # Exact v1/v2 distinction is validated against the immutable binding below.
    if set(closure.files)&PUBLISHER_FILES:required|=PUBLISHER_FILES
    if set(closure.files)!=required:raise ValueError('Unknown or incomplete immutable factual proof closure')
    expected={source.asset_id:source.asset_sha256 for source in production.factual.sources if source.asset_id}
    if {ident:row.sha256 for ident,row in closure.assets.items()}!=expected:raise ValueError('Factual source asset closure is incomplete or contains unrelated bytes')
    return config,production,effective_llm_config(config,'publisher')


def validate_closure(closure,documents_root,asset_paths,story,data_dir,ctx=None):
    """Re-run native source/original/final/publisher validators without writes."""
    raw=closure.model_dump()
    if closure_digest(raw)!=closure.digest:raise ValueError('Factual closure digest does not match')
    config,production,publisher=_required(closure,story)
    view=SealedWorkflow(closure,documents_root,data_dir,ctx,asset_paths)
    docs={name:view._read(name) for name in closure.files}
    from .story_job_archives import _check_tokens
    for document in docs.values():_check_tokens(document,set())
    from autotube.factual_spoken import preparation_identity,verify_publication_metadata
    binding=docs['factual-render-binding.json'];original=docs['quality_report.json']
    if binding.get('version') not in {1,2} or binding.get('episode_id')!=closure.episode.id or binding.get('channel_id')!=closure.episode.channel:
        raise ValueError('Factual render binding belongs to another source episode')
    if (digest(original)!=binding.get('original_review_sha256') or digest(story.script_text)!=binding.get('original_script_sha256') or
        original.get('sources_sha256')!=binding.get('sources_sha256') or preparation_identity(story)!=binding.get('preparation_sha256')):
        raise ValueError('Factual source configuration or original evidence changed')
    needs_publisher=binding['version']>=2 and bool(publisher.model)
    if bool(set(closure.files)&PUBLISHER_FILES)!=needs_publisher:raise ValueError('Factual publisher closure disagrees with the frozen binding policy')
    view._require_factual_review()
    if 'script.json' in docs:scenes=docs['script.json']['scenes']
    else:scenes=[{'narration':block.text,'heading':block.heading} for block in story.story_blocks] if story.story_blocks else None
    checked=view.review(story.script_text,scenes=scenes)
    if checked!=original:raise ValueError('Original factual report differs from the immutable review inputs')
    accepted=docs['final-spoken/accepted.json'];payload=docs['final-spoken/input.json']
    if digest(payload['input'])!=payload['input_sha256'] or payload['input_sha256']!=accepted['input_sha256']:
        raise ValueError('Final factual input digest changed')
    if payload['input']['original_review_sha256']!=digest(original) or payload['input']['sources_sha256']!=original['sources_sha256']:
        raise ValueError('Final factual proof refers to different original sources')
    rows=payload['input']['segments']
    for row in rows:
        for field in ('source','display','synthesis'):
            if digest(row[field+'_text'])!=row[field+'_sha256']:raise ValueError('Final factual text span digest changed')
    if digest('\n\n'.join(row['synthesis_text'] for row in rows if row['voiced']))!=accepted['spoken_sha256']:
        raise ValueError('Accepted factual spoken text changed')
    packaging=payload['input'].get('packaging')
    context={'original_review':original,'provenance':payload['input'],'input_sha256':payload['input_sha256'],
             'media_job_id':'sealed-validation','cache_only':True,'publisher_required':bool(packaging and packaging.get('publisher'))}
    view._final_spoken_context=context
    checked=view.review('\n\n'.join(row['synthesis_text'] for row in rows),prefix='final-spoken/',
                        scenes=[{'narration':row['synthesis_text'],'segment_id':row['id'],'block_id':row['block_id'],'kind':row['kind']} for row in rows],final_spoken=context)
    if digest(checked)!=accepted['review_sha256']:raise ValueError('Final accepted factual review changed')
    if needs_publisher:
        request=docs['final-preparation/publisher-request.json'];response=docs['final-preparation/publisher.json'];proof=docs['final-preparation/publisher-proof.json']
        if digest(request)!=proof['request_sha256'] or digest(response)!=proof['response_sha256'] or response!=proof['response'] or packaging['publisher']!=proof:
            raise ValueError('Factual publisher request/response proof changed')
        if request['original_review']!=original or request['sources_sha256']!=original['sources_sha256'] or request['preparation_sha256']!=preparation_identity(story):
            raise ValueError('Factual publisher proof belongs to different sources')
    metadata=closure.episode.metadata
    if view.evidence_metadata(metadata)!=metadata:raise ValueError('Original exported factual metadata is not preserved')
    verify_publication_metadata(metadata)
    return view,original


def validate_dispatch_context(context,closure):
    """Historical native dispatch authority is verified, then never activated."""
    present=set(context)&DISPATCH_FIELDS
    if not present:return  # Earlier native _payload-only jobs remain readable.
    frozen=closure.episode.config;channel=frozen.get('channel_profile')
    if present!=DISPATCH_FIELDS or not isinstance(channel,dict):
        raise ValueError('Incomplete historical AutoTube dispatch context')
    expected={'channel_id':channel['id'],'autotube_episode_id':closure.episode.id,
              'media_reuse_policy':channel.get('media_reuse_policy','unused_intervals'),
              'channel_daily_limit_usd':channel['budget']['daily_limit_usd'],
              'channel_monthly_limit_usd':channel['budget']['monthly_limit_usd'],
              'channel_timezone':channel['timezone'],'workspace_monthly_limit_usd':frozen['config']['budget']['monthly_limit_usd'],
              'course_snapshot':frozen.get('course'),'network_snapshot':frozen.get('network_profile'),
              'publish_policy':frozen.get('publish_policy','never')}
    actual={key:context.get(key) for key in expected}
    if channel['id']!=closure.episode.channel or digest(actual)!=digest(expected):
        raise ValueError('Historical AutoTube dispatch context differs from its frozen episode/channel snapshot')


def collect_closure(store,job,story):
    """Read one completed episode and its exact proof; never export scheduler DB."""
    if job['execution_context'].get('sealed_factual'):
        from .runtime import JobContext
        view,_=load_sealed_workflow(story,JobContext(store.directory,job['id'],store.asset,lambda:False,lambda *_:None,execution_context=job['execution_context']))
        blobs={row.sha256:contained_file(view.directory,name) for name,row in view.closure.files.items()}
        blobs.update({row.sha256:view.asset_paths[ident] for ident,row in view.closure.assets.items()})
        return view.closure,blobs,view.external_history
    from autotube.service import AutoTubeService
    binding=job['execution_context']['factual_review']
    service=AutoTubeService(store.directory,lambda _:None,lambda:[],lambda _:None)
    episode=service.episode(binding['episode_id'])
    if episode['job_id']!=job['id'] or episode['state'] not in {'ready','published'} or not episode.get('metadata'):
        raise ValueError('Factual export requires the completed original episode and finalized metadata')
    selected={key:episode[key] for key in ('id','channel','kind','format')}
    selected['config']=_json(episode['config']);selected['metadata']=_json(episode['metadata'])
    from autotube.config import AutoTubeConfig,Production,effective_llm_config
    production=Production.model_validate(selected['config']['production'])
    config=AutoTubeConfig.model_validate(selected['config']['config'])
    names=set(BASE_FILES)
    if production.factual.source_mode=='search':names.add('research-sources.json')
    if story.script_source=='generated':names.add('script.json')
    if binding['version']>=2 and effective_llm_config(config,'publisher').model:names|=PUBLISHER_FILES
    folder=service.directory/'episodes'/episode['id'];files={};blobs={}
    for name in sorted(names):
        path=contained_file(folder,name)
        if path.stat().st_size>MAX_MANIFEST:raise ValueError('Factual document exceeds JSON limit')
        sha=file_hash(path);files[name]={'sha256':sha,'bytes':path.stat().st_size};blobs[sha]=path
    assets={};asset_paths={}
    for source in production.factual.sources:
        if not source.asset_id:continue
        asset=store.asset(source.asset_id)
        relative=Path(asset['path']).absolute().relative_to((store.directory/'assets').absolute()).as_posix()
        path=contained_file(store.directory/'assets',relative)
        if file_hash(path)!=source.asset_sha256:raise ValueError('Actual factual source bytes changed')
        assets[source.asset_id]={'sha256':source.asset_sha256,'bytes':path.stat().st_size};blobs[source.asset_sha256]=path;asset_paths[source.asset_id]=path
    value={'version':1,'authentication':'external_history_not_authenticated','episode':selected,'files':files,'assets':assets}
    value['digest']=closure_digest(value);closure=FactualClosure.model_validate(value)
    validate_closure(closure,folder,asset_paths,story,store.directory)
    validate_dispatch_context(job['execution_context'],closure)
    if _json((folder/'factual-render-binding.json').read_bytes())!=binding:raise ValueError('Factual execution context differs from the original binding')
    return closure,blobs,[]


def preflight_closure(directory,closure):
    """Validate existing immutable material before any import is promoted."""
    from .store import Conflict
    root=Path(directory)/'cache/story-factual'/closure.digest
    root.mkdir(parents=True,exist_ok=True)
    expected=closure.model_dump()
    manifest=contained_file(root,'manifest.json',required=False)
    if manifest.exists() and _json(manifest.read_bytes())!=expected:raise Conflict('Existing sealed factual manifest differs')
    locations={**{'documents/'+name:row for name,row in closure.files.items()},**{'assets/'+row.sha256:row for row in closure.assets.values()}}
    for name,row in locations.items():
        target=contained_file(root,name,required=False)
        if target.exists() and (target.stat().st_size!=row.bytes or file_hash(target)!=row.sha256):
            raise Conflict('Existing sealed factual evidence changed; it was not overwritten: '+name)
    return root,expected,manifest,locations


def install_closure(directory,closure,blobs,origin):
    """Publish origin first; immutable bytes are never replaced on retry."""
    from .runtime import atomic_json
    from .story_reference_archives import _copy_new
    root,expected,manifest,locations=preflight_closure(directory,closure)
    receipt=contained_file(root,'external-origins.json',required=False)
    origins=_json(receipt.read_bytes()) if receipt.exists() else []
    if origin not in origins:origins.append(origin)
    atomic_json(receipt,origins)
    for name,row in locations.items():
        target=contained_file(root,name,required=False);target.parent.mkdir(parents=True,exist_ok=True)
        if not target.exists():_copy_new(blobs[row.sha256],target)
    if not manifest.exists():atomic_json(manifest,expected)


def _lineage_pins(job):
    return {'source_job_id':job['id'],'source_revision':job['revision'],
            'source_config_sha256':digest(job['config']),
            'source_execution_context_sha256':digest(job.get('execution_context') or {})}


def issue_lineage(directory,source,config,external_id):
    """Only the native rebuild route issues receipts; public context is not authority."""
    if not source.get('execution_context',{}).get('sealed_factual'):return None
    from uuid import uuid4
    from .job_revisions import _edit_lock
    from .store import Store,Conflict
    from .runtime import JobContext
    store=Store(directory)
    with _edit_lock(Path(directory)/'jobs'/source['id']):
        current=store.job(source['id'])
        if current['status'] in {'queued','running'} or _lineage_pins(current)!=_lineage_pins(source):
            raise Conflict('Sealed factual source changed while preparing a local rebuild')
        context=current['execution_context']
        load_sealed_workflow(config,JobContext(Path(directory),current['id'],store.asset,lambda:False,lambda *_:None,execution_context=context))
        from autotube.factual_spoken import preparation_identity
        receipt={'version':1,'external_id':external_id,'child_preparation_sha256':preparation_identity(config),**_lineage_pins(current)}
        with store.connection(write=True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS story_factual_lineage(token TEXT PRIMARY KEY,external_id TEXT UNIQUE NOT NULL,receipt_json TEXT NOT NULL)')
            prior=db.execute('SELECT token,receipt_json FROM story_factual_lineage WHERE external_id=?',(external_id,)).fetchone()
            if prior:
                if _json(prior['receipt_json'])!=receipt:raise Conflict('This rebuild request is already bound to different factual source history')
                token=prior['token']
            else:
                token=uuid4().hex
                db.execute('INSERT INTO story_factual_lineage VALUES(?,?,?)',(token,external_id,json.dumps(receipt,sort_keys=True)))
    return {'token':token,**receipt}


def _validate_lineage_receipt(store,job,previous,config):
    from .store import Conflict
    from autotube.factual_spoken import preparation_identity
    import re
    claim=job.get('execution_context',{}).get(LINEAGE_KEY)
    if not isinstance(claim,dict) or not re.fullmatch(r'[a-f0-9]{32}',str(claim.get('token',''))):
        raise Conflict('Sealed factual child has no server-issued rebuild receipt')
    with store.connection() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='story_factual_lineage'").fetchone():
            raise Conflict('Server-issued factual rebuild receipts are missing')
        row=db.execute('SELECT receipt_json FROM story_factual_lineage WHERE token=?',(claim['token'],)).fetchone()
    if not row:raise Conflict('Unknown server-issued factual rebuild receipt')
    receipt=_json(row['receipt_json'])
    if claim!={'token':claim['token'],**receipt} or job.get('external_id')!=receipt['external_id'] or receipt['source_job_id']!=previous['id']:
        raise Conflict('Factual rebuild receipt belongs to another job or was changed')
    if _lineage_pins(previous)!={key:receipt.get(key) for key in _lineage_pins(previous)}:
        raise Conflict('Factual source revision or context changed after the rebuild was queued')
    if preparation_identity(config)!=receipt['child_preparation_sha256']:
        raise Conflict('Factual child preparation changed after its server-issued rebuild receipt')


def load_sealed_workflow(config,ctx):
    """Only a locally installed archive lineage can activate the proof view."""
    from .store import Store
    import re
    sealed=ctx.execution_context.get('sealed_factual')
    if not isinstance(sealed,dict) or set(sealed)!={'version','digest','archive_sha256'} or sealed['version']!=1 or any(not re.fullmatch(SHA,str(sealed[key])) for key in ('digest','archive_sha256')):
        raise ValueError('Invalid sealed factual replay identity')
    if config.generation_policy!='cache_only' or config.paid_generation_approved or config.budget_override_approved or ctx.execution_context.get('publish_policy')!='never':
        raise ValueError('Imported factual history authorizes only cache-only replay without payment or publication')
    directory=Path(ctx.data_dir)
    intent_path=contained_file(directory,'cache/story-archives/imports/'+sealed['archive_sha256']+'.json')
    intent=_json(intent_path.read_bytes())
    if intent.get('factual_digest')!=sealed['digest'] or intent.get('archive_sha256')!=sealed['archive_sha256'] or intent.get('authentication')!='external_history_not_authenticated':
        raise ValueError('Sealed factual replay lacks its local import receipt')
    store=Store(directory);job=store.job(ctx.job_id);visited=set()
    binding=ctx.execution_context.get('factual_review')
    if ctx.execution_context.get(LINEAGE_KEY)!=job.get('execution_context',{}).get(LINEAGE_KEY):
        raise ValueError('Factual runtime lineage differs from the persisted local job')
    while True:
        if job['id'] in visited or len(visited)>=50:raise ValueError('Invalid sealed factual local rebuild lineage')
        visited.add(job['id']);context=job.get('execution_context',{})
        if context.get('sealed_factual')!=sealed or context.get('factual_review')!=binding or context.get('publish_policy')!='never':
            raise ValueError('Sealed factual proof does not belong to this local job')
        if job['id']==intent['local_job_id']:break
        previous=context.get('story_rebuild_source_job_id')
        if not previous:raise ValueError('Sealed factual replay has no imported source lineage')
        previous=store.job(previous)
        from autotube.models import StoryConfig
        _validate_lineage_receipt(store,job,previous,config if job['id']==ctx.job_id else StoryConfig.model_validate(job['config']))
        job=previous
    if job['external_id']!='story-archive:'+sealed['archive_sha256']:
        raise ValueError('Sealed factual source is not the accepted archive job')
    if _json(contained_file(directory/'jobs'/job['id'],'archive-import.json').read_bytes())!=intent:
        raise ValueError('Factual import receipt differs from its immutable job origin')
    history=origin_history(intent)
    if job['execution_context'].get('story_archive_import')!={key:history[-1][key] for key in ('archive_sha256','authentication','accepted_at')}:
        raise ValueError('Factual local import origin changed')
    root=contained_file(directory,'cache/story-factual/'+sealed['digest']+'/manifest.json').parent
    closure=FactualClosure.model_validate(_json((root/'manifest.json').read_bytes()))
    origins=_json(contained_file(root,'external-origins.json').read_bytes())
    if not any(row.get('archive_sha256')==sealed['archive_sha256'] and row.get('authentication')=='external_history_not_authenticated' for row in origins):
        raise ValueError('Sealed factual proof has no external provenance receipt')
    assets={ident:contained_file(root,'assets/'+row.sha256) for ident,row in closure.assets.items()}
    view,original=validate_closure(closure,root/'documents',assets,config,directory,ctx)
    if view._read('factual-render-binding.json')!=binding:raise ValueError('Sealed factual execution binding changed')
    view.external_history=history
    return view,original
