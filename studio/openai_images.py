"""Direct official GPT Image 2.5 generation/editing with durable paid outcomes.

Schema evidence is pinned under docs/provider-schemas/openai-images. A configured
full-request allowance is an estimate, never a provider invoice or price promise.
"""
from __future__ import annotations

import base64
from datetime import datetime,timezone
import hashlib
import io
import json
from pathlib import Path
from typing import Literal

import httpx
from PIL import Image
from pydantic import BaseModel,ConfigDict,Field,model_validator

from .providers import ProviderError,get_key

MODELS=('gpt-image-2.5-sunburst','gpt-image-2.5-sunburst-2026-09-08','gpt-image-2.5-flare','gpt-image-2.5-flare-2026-09-08')
SCHEMA_COMMIT='e71d781ac5e7b3f365ac130bf338baaf13ae720d'
PRICING_SOURCE='https://developers.openai.com/api/docs/pricing'
ENDPOINT='https://api.openai.com/v1/images/'


class OpenAIImageAllowanceScope(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    model:str
    quality:str
    background:str
    output_format:str
    width:int=Field(ge=16,le=3840,strict=True)
    height:int=Field(ge=16,le=3840,strict=True)
    reference_sha256:list[str]=Field(default_factory=list,max_length=20)
    max_reference_count:int=Field(0,ge=0,le=16,strict=True)
    max_prompt_characters:int=Field(32000,ge=1,le=32000,strict=True)
    images_per_request:Literal[1]=1

    @model_validator(mode='after')
    def valid_hashes(self):
        import re
        if any(not re.fullmatch(r'[0-9a-f]{64}',value) for value in self.reference_sha256):
            raise ValueError('Allowance scope needs actual lowercase SHA-256 reference identities')
        return self


class OpenAIImageConfig(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False,validate_assignment=True)
    model:Literal['gpt-image-2.5-sunburst','gpt-image-2.5-sunburst-2026-09-08','gpt-image-2.5-flare','gpt-image-2.5-flare-2026-09-08']='gpt-image-2.5-sunburst-2026-09-08'
    quality:Literal['low','medium','high','xhigh','max','auto']='high'
    background:Literal['opaque','transparent','auto']='opaque'
    output_format:Literal['png','jpeg','webp']='png'
    key_env:str=Field('OPENAI_API_KEY',pattern=r'^[A-Z][A-Z0-9_]{1,100}$')
    timeout_seconds:int=Field(300,ge=5,le=900)
    request_cost_usd:float|None=Field(None,gt=0,le=100)
    full_cost_allowance_confirmed:bool=False
    allowance_scope:OpenAIImageAllowanceScope|None=None
    price_verified_at:str=''
    price_source:str=PRICING_SOURCE

    @model_validator(mode='after')
    def transparent_format(self):
        if self.background=='transparent' and self.output_format=='jpeg':
            raise ValueError('Transparent GPT Image output requires PNG or WebP')
        return self


def _recent(value):
    try:
        checked=datetime.fromisoformat(value.replace('Z','+00:00'))
        if checked.tzinfo is None:checked=checked.replace(tzinfo=timezone.utc)
        return 0<=(datetime.now(timezone.utc)-checked).total_seconds()<=30*86400
    except (ValueError,TypeError):return False


def image_allowance_scope(settings,*,width,height,reference_sha256=(),max_reference_count=0):
    """Build an explicit quote snapshot; never confirms permission or a price."""
    settings=OpenAIImageConfig.model_validate(settings)
    return OpenAIImageAllowanceScope(model=settings.model,quality=settings.quality,background=settings.background,output_format=settings.output_format,width=width,height=height,reference_sha256=sorted(set(reference_sha256)),max_reference_count=max_reference_count)


def image_allowance_scope_errors(settings,*,width=None,height=None,reference_count=0,reference_sha256=None,prompt_characters=None):
    settings=OpenAIImageConfig.model_validate(settings);scope=settings.allowance_scope
    if scope is None:return ['GPT Image: резерв не привязан к размеру, качеству и референсам; подтвердите полную стоимость для текущего запроса.']
    mismatch=[field for field in ('model','quality','background','output_format') if getattr(scope,field)!=getattr(settings,field)]
    if width is not None and scope.width!=width:mismatch.append('width')
    if height is not None and scope.height!=height:mismatch.append('height')
    if isinstance(reference_count,int) and reference_count>scope.max_reference_count:mismatch.append('reference_count')
    if reference_count and (reference_sha256 is None or any(not isinstance(value,str) or len(value)!=64 for value in reference_sha256)):
        mismatch.append('reference_sha256_unknown')
    if reference_sha256 is not None and not set(reference_sha256)<=set(scope.reference_sha256):mismatch.append('reference_sha256')
    if prompt_characters is not None and prompt_characters>scope.max_prompt_characters:mismatch.append('prompt_characters')
    return ['GPT Image: настройки вышли за подтверждённый резерв ('+', '.join(mismatch)+'); перепроверьте стоимость и подтвердите новый профиль.'] if mismatch else []


def openai_image_preflight(settings,*,paid_approved=False,reference_count=0,reference_sha256=None,check_key=True,width=None,height=None):
    settings=OpenAIImageConfig.model_validate(settings)
    errors=[]
    if not paid_approved:errors.append('GPT Image: платная генерация этого выпуска не разрешена.')
    if check_key and not get_key('openai',env_name=settings.key_env):errors.append('GPT Image: отсутствует выбранный ключ '+settings.key_env+'.')
    if not settings.full_cost_allowance_confirmed or settings.request_cost_usd is None or not _recent(settings.price_verified_at) or settings.price_source not in {PRICING_SOURCE,'https://openai.com/api/pricing/','https://platform.openai.com/docs/pricing'}:
        errors.append('GPT Image: подтвердите актуальный консервативный резерв полной стоимости одного запроса, включая входные изображения и токены, для выбранной модели/качества/размера; неизвестная цена не считается нулём.')
    errors.extend(image_allowance_scope_errors(settings,width=width,height=height,reference_count=reference_count,reference_sha256=reference_sha256))
    if not isinstance(reference_count,int) or isinstance(reference_count,bool) or not 0<=reference_count<=16:errors.append('GPT Image: допустимо до 16 референсных изображений на запрос.')
    if width is not None or height is not None:
        valid=all(isinstance(v,int) and not isinstance(v,bool) and 16<=v<=3840 and v%16==0 for v in (width,height))
        if not valid or width*height>3840*2160 or not 1/3<=width/height<=3:
            errors.append('GPT Image: размеры должны делиться на 16, соотношение сторон — от 1:3 до 3:1, предел — 3840×2160 пикселей. Размер не меняется скрыто.')
    return errors


def openai_image_estimate(settings,*,count=1,paid_approved=False,reference_count=0,reference_sha256=None,width=None,height=None):
    settings=OpenAIImageConfig.model_validate(settings)
    errors=openai_image_preflight(settings,paid_approved=True,reference_count=reference_count,reference_sha256=reference_sha256,check_key=False,width=width,height=height)
    if not isinstance(count,int) or isinstance(count,bool) or count<0:raise ValueError('Image estimate count must be a nonnegative integer')
    amount=None if errors else count*settings.request_cost_usd
    return {'estimated_usd':amount,'price_status':'user_confirmed_full_request_allowance' if not errors else 'unverified','model':settings.model,'source':settings.price_source,'checked_at':settings.price_verified_at,'errors':errors,'billing_confirmed':False,'unit':'complete_image_request','request_count':count,'quality':settings.quality,'allowance_scope':settings.allowance_scope.model_dump() if settings.allowance_scope else None,'schema_commit':SCHEMA_COMMIT}


def _reference_files(references):
    result=[]
    for index,path in enumerate(references):
        path=Path(path)
        if not path.is_file() or path.stat().st_size>=50_000_000:
            raise ProviderError('GPT Image: reference must be an available image smaller than 50 MB')
        raw=path.read_bytes()
        try:
            with Image.open(io.BytesIO(raw)) as image:
                kind=image.format
                if kind not in {'PNG','JPEG','WEBP'}:raise ValueError
                image.verify()
        except (OSError,ValueError,SyntaxError):raise ProviderError('GPT Image accepts actual PNG, JPEG or WebP reference bytes') from None
        mime={'PNG':'image/png','JPEG':'image/jpeg','WEBP':'image/webp'}[kind]
        extension={'PNG':'png','JPEG':'jpg','WEBP':'webp'}[kind]
        result.append({'hash':hashlib.sha256(raw).hexdigest(),'file':('image[]',(f'reference-{index+1}.{extension}',raw,mime))})
    return result


def _safe_usage(value):
    """Only documented nonnegative numeric counters; never credentials or free text."""
    if not isinstance(value,dict):return None
    result={key:count for key,count in value.items() if key in {'input_tokens','output_tokens','total_tokens'} and isinstance(count,int) and not isinstance(count,bool) and 0<=count<=10**15}
    for group in ('input_tokens_details','output_tokens_details'):
        details=value.get(group)
        if isinstance(details,dict):
            known={key:count for key,count in details.items() if key in {'text_tokens','image_tokens'} and isinstance(count,int) and not isinstance(count,bool) and 0<=count<=10**15}
            if known:result[group]=known
    return result or None


def decode_image_response(value, *, width, height, output_format):
    """Decode an already saved response without credentials, pricing or HTTP."""
    try:
        data=value['data']
        if not isinstance(data,list) or len(data)!=1:raise ValueError
        raw=base64.b64decode(data[0]['b64_json'],validate=True)
        if len(raw)>64*1024*1024:raise ValueError
        with Image.open(io.BytesIO(raw)) as image:
            if image.format!={'png':'PNG','jpeg':'JPEG','webp':'WEBP'}[output_format] or image.size!=(width,height):raise ValueError
            image.verify()
        return raw
    except (KeyError,TypeError,ValueError,OSError,SyntaxError):
        raise ProviderError('GPT Image response does not contain exactly one valid image of the requested format and size. The paid response remains cached; no new request was sent.') from None


def generate_openai_image(settings,prompt,output,ctx,*,width,height,references=None,budget_usd,paid_approved,scene_id=None,transport=None,operation_stage="image"):
    """Return verified local image metadata; a retry never resubmits unknown work."""
    from .cloud import ProviderClient,_guarded_direct,_hash
    from .runtime import atomic_json
    settings=OpenAIImageConfig.model_validate(settings)
    references=list(references or [])
    errors=openai_image_preflight(settings,paid_approved=paid_approved,reference_count=len(references),width=width,height=height)
    structural=[error for error in errors if error.startswith(('GPT Image: размеры','GPT Image: допустимо'))]
    if structural:raise ProviderError(' '.join(structural))
    if not isinstance(prompt,str) or not prompt.strip() or len(prompt)>32000:raise ProviderError('GPT Image prompt must contain 1..32000 characters')
    ctx.check_cancel()
    files=_reference_files(references)
    errors=openai_image_preflight(settings,paid_approved=paid_approved,reference_count=len(files),reference_sha256=[item['hash'] for item in files],width=width,height=height)
    errors.extend(image_allowance_scope_errors(settings,width=width,height=height,reference_count=len(files),reference_sha256=[item['hash'] for item in files],prompt_characters=len(prompt)))
    payload={'model':settings.model,'prompt':prompt,'n':1,'quality':settings.quality,'size':f'{width}x{height}','background':settings.background,'output_format':settings.output_format,'moderation':'auto'}
    route='edits' if files else 'generations'
    # moderation is not documented in the editing request schema.
    if files:payload.pop('moderation')
    identity={'payload':payload,'endpoint':ENDPOINT+route,'reference_sha256':[item['hash'] for item in files],'job_id':ctx.job_id,'channel_id':getattr(ctx,'channel_id',None),'scene_id':scene_id,'key_binding':settings.key_env}
    stage=operation_stage+':'+str(scene_id or 'single')
    digest=_hash({'provider':'openai','model':settings.model,'stage':stage,'version':'1','input':identity})
    client=ProviderClient(ctx.data_dir,ctx.job_id,budget_usd,approved=paid_approved,ctx=ctx,transport=transport)
    try:
        cached=client.ledger.get(digest)
        if errors and not (cached and cached['response_json']):raise ProviderError(' '.join(errors))
        key=get_key('openai',env_name=settings.key_env)
        accounting_path=client.cache_dir/(digest+'.openai-image-accounting.json')
        def submit():
            args={'headers':{'Authorization':'Bearer '+key},'timeout':settings.timeout_seconds}
            if files:args.update(data={k:str(v) for k,v in payload.items()},files=[item['file'] for item in files])
            else:args['json']=payload
            response=client._post(ENDPOINT+route,**args)
            operation=client.ledger.get(digest)
            if operation and response.headers.get('x-request-id'):
                client.ledger.update(operation['operation_id'],request_id=response.headers['x-request-id'][:200])
            if len(response.content)>128*1024*1024:
                if operation:client.ledger.update(operation['operation_id'],status='outcome_unknown',diagnostic='Image response exceeds supported size; retained allowance')
                raise ProviderError('GPT Image response exceeds 128 MiB; the paid outcome is retained and automatic resubmission is blocked')
            if 200<=response.status_code<300 and not accounting_path.exists():
                try:usage=_safe_usage(response.json().get('usage'))
                except (ValueError,AttributeError):usage=None
                atomic_json(accounting_path,{'usage':usage,'request_cost_usd':settings.request_cost_usd,'price_source':settings.price_source,'price_verified_at':settings.price_verified_at,'model':settings.model,'quality':settings.quality,'size':payload['size'],'reference_count':len(files),'allowance_scope':settings.allowance_scope.model_dump() if settings.allowance_scope else None})
            return response
        from .account_admission import explicit_reservation_basis
        value=_guarded_direct(client,provider='openai',model=settings.model,stage=stage,identity=identity,cost=settings.request_cost_usd,submit=submit,
            pricing_basis=explicit_reservation_basis(settings.model,settings.request_cost_usd,'Reviewed image request allowance; '+str(settings.price_source)))
        ctx.check_cancel()
        raw=decode_image_response(value,width=width,height=height,output_format=settings.output_format)
        output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
        temporary=output.with_name(output.name+'.part');temporary.write_bytes(raw);temporary.replace(output)
        output_hash=hashlib.sha256(raw).hexdigest();operation=client.ledger.get(digest)
        client.ledger.update(operation['operation_id'],status='downloaded',output_path=str(output),output_hash=output_hash)
        accounting=json.loads(accounting_path.read_text(encoding='utf-8')) if accounting_path.exists() else {}
        metadata={'path':str(output),'sha256':output_hash,'width':width,'height':height,'provider':'openai','model':settings.model,'quality':settings.quality,'reference_sha256':identity['reference_sha256'],'scene_id':scene_id,'operation_id':operation['operation_id'],'request_id':operation['request_id'],'usage':_safe_usage(accounting.get('usage')),'accounted_estimate_usd':operation['reservation_micros']/1_000_000,'billing_confirmed_usd':None,'price_source':accounting.get('price_source',settings.price_source),'price_verified_at':accounting.get('price_verified_at',settings.price_verified_at),'allowance_scope':accounting.get('allowance_scope'),'schema_commit':SCHEMA_COMMIT,'identity_guaranteed':False}
        atomic_json(output.with_suffix('.openai-image.json'),metadata)
        return metadata
    finally:client.close()
