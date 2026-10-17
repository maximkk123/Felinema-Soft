"""Explicit, resumable background generation charged once to brand setup.

Rendering a local template, reopening a draft and binding OAuth never call this
module's generation function. All actual paid calls use BudgetLedger reserves.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import shutil
from typing import Literal

from filelock import FileLock
from PIL import Image
from pydantic import BaseModel,ConfigDict,Field

from .cloud import BudgetLedger,ProviderClient,UnknownOutcome,_hash,_money,pricing_model
from .local_images import LocalImageConfig,local_image_preflight,generate_local_image
from .openai_images import OpenAIImageConfig,openai_image_estimate,generate_openai_image,image_allowance_scope_errors
from .providers import ProviderError,get_key
from .runtime import JobContext,atomic_json,redact
from .store import Store,Conflict,NotFound
from .brand_kits import resolve_art_sources,BrandArtConfig


class BrandGenerationConfig(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    mode:Literal['template','local','api','hybrid']='template'
    provider:Literal['fal','openai']='fal'
    image_model:Literal['fal-ai/flux/schnell','fal-ai/nano-banana-pro']='fal-ai/flux/schnell'
    local_image:LocalImageConfig=Field(default_factory=LocalImageConfig)
    openai_image:OpenAIImageConfig=Field(default_factory=OpenAIImageConfig)
    count:int=Field(1,ge=1,le=4,strict=True)
    prompt:str=Field('',max_length=8000)
    width:int=Field(1280,ge=256,le=2560,strict=True)
    height:int=Field(720,ge=256,le=2560,strict=True)
    setup_budget_usd:float=Field(2,gt=0,le=1000)


def _job(ident):return 'brand-setup:'+ident

def _folder(service,ident,request_id):
    if not re.fullmatch(r'[0-9a-fA-F-]{32,36}',str(request_id)):
        raise ValueError('Для нового фона нужен стабильный UUID запроса.')
    return service.data_dir/'brand-generations'/ident/str(request_id)


def _prepare(service,row,probe_runtime=False):
    document=row['document'];settings=BrandGenerationConfig.model_validate(document.get('generator',{}));art=BrandArtConfig.model_validate(document['art'])
    references=[];identities=[]
    if settings.mode=='hybrid':
        paths,sources=resolve_art_sources(service.data_dir,art)
        if not paths.get('background'):raise ValueError('Для гибрида выберите собственное изображение как опору.')
        references=[paths['background']];identities=[sources['background']['sha256']]
    prompt=(settings.prompt.strip() or '. '.join(str(document.get(field) or '') for field in ['niche','idea','mood','audience']))
    prompt+='\nUser content restrictions: '+json.dumps(document.get('restrictions',[]),ensure_ascii=False)
    prompt+='\nCreate an original visual background only. No lettering, logos, watermarks or UI. Leave the central horizontal area calm for local typography.'
    errors=[];warnings=[];price_evidence={'status':'no_external_api_charge','resource_cost_known':False};provider='local' if settings.mode=='local' else settings.provider;model=settings.image_model;unit=None
    width,height=settings.width,settings.height
    if settings.mode=='template':provider='local_pillow';model='six-concepts-v1';unit=0.
    elif provider=='local':
        status=local_image_preflight(settings.local_image,width=width,height=height,references=references,require_runtime=probe_runtime)
        errors.extend(status['errors']);warnings.extend(status['warnings']);unit=0.;model='StableDiffusionPipeline/SD1.x'
        if not status.get('runtime_checked'):warnings.append('Среда инференса ещё не проверена; $0 API не доказывает готовность обученной модели.')
    elif provider=='openai':
        model=settings.openai_image.model
        quote=openai_image_estimate(settings.openai_image,width=width,height=height,reference_count=len(references),reference_sha256=identities)
        errors.extend(quote['errors']);errors.extend(image_allowance_scope_errors(settings.openai_image,width=width,height=height,reference_count=len(references),reference_sha256=identities,prompt_characters=len(prompt)))
        unit=quote['estimated_usd'];price_evidence={key:quote.get(key) for key in ('price_status','source','checked_at','unit','schema_commit','allowance_scope')}
    else:
        model='fal-ai/nano-banana-pro/edit' if references else model
        if references and settings.image_model!='fal-ai/nano-banana-pro':errors.append('Гибрид с референсом требует Nano Banana Pro edit либо OpenAI Images.')
        info=pricing_model(service.data_dir,model)
        price_evidence={key:info.get(key) for key in ('price','price_4k_usd','pricing_status','source','pricing_checked_at','pricing_evidence_sha256')}
        if not info.get('pricing_verified'):errors.append('Текущий тариф генератора не подтверждён.')
        if model=='fal-ai/flux/schnell':
            if width*height>info['max_pixels']:errors.append('Размер выше предела FLUX Schnell.')
            unit=math.ceil(width*height/1_000_000)*info['price']['usd']*1.15
        else:unit=(info['price_4k_usd'] if max(width,height)>2560 else info['price']['usd'])*1.15
    total=_money(unit)*settings.count/1_000_000 if unit is not None else None
    if total is not None and total>settings.setup_budget_usd:errors.append('Смета всей партии превышает лимит оформления проекта.')
    configuration=service.config();approved=configuration.budget.paid_operations_approved
    ledger=BudgetLedger(service.data_dir);summary=ledger.summary(job_id=_job(row['id']))
    if total is not None and total+summary['total_accounted_usd']>settings.setup_budget_usd:errors.append('Вместе с уже учтёнными операциями партия превышает общий лимит настройки.')
    quote={'kind':'one_time_brand_setup','provider':provider,'model':model,'count':settings.count,'native_width':width,'native_height':height,'export_width':2560,'export_height':1440,
        'per_request_allowance_usd':unit,'total_allowance_usd':total,'setup_budget_usd':settings.setup_budget_usd,'workspace_monthly_limit_usd':configuration.budget.monthly_limit_usd,
        'price_evidence':price_evidence,'paid_permission_present':approved,'errors':errors,'warnings':warnings,'confirmed_cost_usd':None,'existing_setup_accounting':summary,
        'reference_count':len(references),'reference_sha256':identities,'no_generation':True,'billing_confirmed':False}
    quote['input_sha256']=_hash({'project':row['id'],'revision':row['revision'],'settings':settings.model_dump(),'prompt':prompt,'references':identities,'price_evidence':price_evidence,'allowance_usd':total})
    return settings,references,prompt,quote


def quote_generation(service,row,probe_runtime=False):return _prepare(service,row,probe_runtime)[3]


def _register(service,ident,request_id,index,path,metadata):
    store=Store(service.data_dir);digest=hashlib.sha256(path.read_bytes()).hexdigest();asset_id='brand-'+_hash([ident,request_id,index])[:32]
    target=service.data_dir/'assets'/(asset_id+path.suffix)
    try:
        prior=store.asset(asset_id)
        if prior['hash']!=digest or not Path(prior['path']).is_file() or hashlib.sha256(Path(prior['path']).read_bytes()).hexdigest()!=digest:raise Conflict('Готовый фон изменился; перезапись запрещена.')
        return prior
    except NotFound:pass
    target.parent.mkdir(parents=True,exist_ok=True)
    if target.exists() and hashlib.sha256(target.read_bytes()).hexdigest()!=digest:raise Conflict('Путь фона занят другими данными.')
    shutil.copyfile(path,target)
    with Image.open(target) as image:image.verify()
    with Image.open(target) as image:width,height=image.size
    return store.add_asset({'id':asset_id,'name':f'Фон проекта · вариант {index+1}{path.suffix}','category':'image','path':str(target),'hash':digest,
        'metadata':{'type':'image','width':width,'height':height,'role':'brand_background','source_project_id':ident,'request_id':request_id,
                    'provider':metadata.get('provider'),'model':metadata.get('model'),'ai_generated':True,'billing_confirmed_usd':None}})


def public_generation(service,manifest):
    result={k:v for k,v in manifest.items() if k not in {'document','context','prompt','references'}}
    result['variants']=[]
    store=Store(service.data_dir)
    for row in manifest.get('variants',[]):
        item=dict(row)
        if item.get('asset_id'):
            try:asset=store.asset(item['asset_id'])
            except NotFound:
                item.update(status='unavailable',error='Фон удалён из медиатеки; генерация не запускалась.');result['variants'].append(item);continue
            path=Path(asset['path'])
            if not path.is_file() or hashlib.sha256(path.read_bytes()).hexdigest()!=asset['hash']:item.update(status='unavailable',error='Фон отсутствует или изменён; генерация не запускалась.')
            item['url']=f"/api/assets/{asset['id']}/file"
        result['variants'].append(item)
    return result


def list_generations(service,ident):
    root=service.data_dir/'brand-generations'/ident
    return [public_generation(service,json.loads(path.read_text())) for path in sorted(root.glob('*/manifest.json'))]


def generate_backgrounds(service,row,request_id,expected_revision,expected_quote):
    # Serialize initial acceptance against draft deletion/promotion. Keep the
    # directory as a durable request-history marker even if validation fails.
    # No project lock is held while a provider runs, so edits/cancellation work.
    with FileLock(str(service.directory/(row['id']+'.lock')),timeout=0):
        with service.db() as db:
            current=db.execute('SELECT * FROM onboarding_projects WHERE id=?',(row['id'],)).fetchone()
        if not current:raise NotFound('Проект канала не найден; генерация не отправлена.')
        row={**dict(current),'document':json.loads(current['document'])}
        folder=_folder(service,row['id'],request_id);folder.mkdir(parents=True,exist_ok=True)
    with FileLock(str(folder/'.lock'),timeout=0):
        manifest_file=folder/'manifest.json';existing=json.loads(manifest_file.read_text()) if manifest_file.exists() else None
        if existing and len(existing.get('variants',[]))==existing['quote']['count'] and all(item.get('asset_id') for item in existing['variants']):
            existing['status']='completed';atomic_json(manifest_file,existing)
            ledger=BudgetLedger(service.data_dir);hold='brand-hold:'+_hash([row['id'],request_id])
            if saved_hold:=ledger.get(hold):ledger.release_batch_credit(hold,job_id=_job(row['id']),channel_id=saved_hold['channel_id'])
            return public_generation(service,existing)
        if existing and existing['status']=='cancelled':raise Conflict('Эта партия отменена. Для новой генерации выберите новый UUID.')
        if not existing and row['revision']!=expected_revision:raise Conflict('Проект изменился после сметы. Пересчитайте её.')
        if existing:
            # Retry uses precisely the frozen original recipe and original
            # per-project cap. A changed draft never changes an accepted call.
            frozen={'id':row['id'],'revision':existing['revision'],'document':existing['document']}
        else:frozen=row
        settings,references,prompt,quote=_prepare(service,frozen,probe_runtime=True)
        if not existing and quote['input_sha256']!=expected_quote:raise Conflict('Смета относится к другим настройкам проекта.')
        if settings.mode=='template':raise ValueError('Используйте подготовку локального шаблона: новый AI-запрос не нужен.')
        if quote['errors'] and not existing:raise ProviderError(' '.join(quote['errors']))
        if existing:quote=existing['quote']
        paid=quote['provider'] in {'fal','openai'}
        if paid and not existing and not service.config().budget.paid_operations_approved:raise ProviderError('Платные операции workspace не разрешены. Смета и локальное оформление доступны без оплаты.')
        if paid and not existing and not (get_key('openai',env_name=settings.openai_image.key_env) if quote['provider']=='openai' else get_key('fal')):raise ProviderError('Не подключён ключ выбранного API. Новая генерация не отправлена.')
        effective_cap=min(settings.setup_budget_usd,BrandGenerationConfig.model_validate(row['document'].get('generator',{})).setup_budget_usd)
        job_id=_job(row['id']);ledger=BudgetLedger(service.data_dir)
        context=existing.get('context') if existing else {'workspace_monthly_limit_usd':service.config().budget.monthly_limit_usd,'local_batch_cancel_only':True}
        if not existing and row.get('channel_id'):
            _,channel=service.channel_config(row['channel_id']);context.update(channel_id=channel.id,channel_daily_limit_usd=channel.budget.daily_limit_usd,channel_monthly_limit_usd=channel.budget.monthly_limit_usd,channel_timezone=channel.timezone)
        context={**context,'workspace_monthly_limit_usd':min(context['workspace_monthly_limit_usd'],service.config().budget.monthly_limit_usd)}
        ctx=JobContext(service.data_dir,job_id,Store(service.data_dir).asset,lambda:(folder/'cancelled').exists(),lambda *_:None,context)
        manifest=existing or {'project_id':row['id'],'request_id':request_id,'revision':row['revision'],'document':row['document'],'context':context,'quote':quote,'status':'generating','variants':[],'kind':'one_time_brand_setup'}
        atomic_json(manifest_file,manifest)
        hold_hash='brand-hold:'+_hash([row['id'],request_id])
        try:
            if paid:
                hold,_=ledger.reserve_batch(request_hash=hold_hash,job_id=job_id,stage='setup_branding_hold',model=quote['model'],amount_usd=quote['total_allowance_usd'],budget_usd=effective_cap,
                    monthly_limit_usd=context['workspace_monthly_limit_usd'],channel_id=context.get('channel_id'),channel_daily_limit_usd=context.get('channel_daily_limit_usd'),channel_monthly_limit_usd=context.get('channel_monthly_limit_usd'),channel_timezone=context.get('channel_timezone','UTC'))
                if hold['status']!='batch_reserved':raise Conflict('Резерв партии закрыт; новый запрос в этой партии не отправлен.')
                ctx.execution_context['budget_batch_credit_hash']=hold_hash
        except Exception as exc:
            manifest.update(status='interrupted',error=redact(str(exc))[:1500]);atomic_json(manifest_file,manifest)
            raise
        try:
            for index in range(settings.count):
                ctx.check_cancel()
                prior=next((item for item in manifest['variants'] if item['index']==index and item.get('asset_id')),None)
                if prior:continue
                scene=f'brand-{request_id}-{index}';seed=int(_hash(scene)[:8],16)%2147483648
                output=folder/(f'background-{index}.'+(settings.openai_image.output_format if quote['provider']=='openai' else 'png'))
                if quote['provider']=='fal':
                    client=ProviderClient(service.data_dir,job_id,effective_cap,approved=service.config().budget.paid_operations_approved,ctx=ctx)
                    try:metadata=client.generate_image(prompt,settings.image_model,settings.width,settings.height,output,references=references,scene_id=scene,seed=seed,operation_stage='setup_branding_image')
                    finally:client.close()
                elif quote['provider']=='openai':
                    metadata=generate_openai_image(settings.openai_image,prompt,output,ctx,width=settings.width,height=settings.height,references=references,budget_usd=effective_cap,paid_approved=service.config().budget.paid_operations_approved,scene_id=scene,operation_stage='setup_branding_image')
                else:metadata=generate_local_image(settings.local_image,prompt,output,ctx,width=settings.width,height=settings.height,seed=seed,scene_id=scene,references=references)
                metadata.update(provider=quote['provider'],model=quote['model'])
                asset=_register(service,row['id'],request_id,index,output,metadata)
                manifest['variants'].append({'index':index,'status':'ready','asset_id':asset['id'],'sha256':asset['hash'],'provider':quote['provider'],'model':quote['model'],'native_width':settings.width,'native_height':settings.height})
                atomic_json(manifest_file,manifest)
            manifest['status']='completed'
            if paid:ledger.release_batch_credit(hold_hash,job_id=job_id,channel_id=context.get('channel_id'))
        except Exception as exc:
            manifest.update(status='outcome_unknown' if isinstance(exc,UnknownOutcome) else 'interrupted',error=redact(str(exc))[:1500])
            # A retry can reuse the same hold and exact request IDs. Cancellation
            # below releases only unspent credit, never unknown actual calls.
            raise
        finally:
            if (folder/'cancelled').exists():
                # Cancellation can arrive after the manifest is visible but
                # before reserve_batch commits. Its early release then sees no
                # hold; the worker must release that subsequently created
                # credit as well. Actual/unknown provider charges stay intact.
                if paid:
                    ledger.release_batch_credit(hold_hash,job_id=job_id,channel_id=context.get('channel_id'))
                manifest['cancel_requested']=True
                if manifest['status'] not in {'completed','outcome_unknown'}:manifest['status']='cancelled'
            atomic_json(manifest_file,manifest)
        return public_generation(service,manifest)


def cancel_generation(service,ident,request_id):
    from filelock import Timeout
    folder=_folder(service,ident,request_id);path=folder/'manifest.json'
    if not path.is_file():raise NotFound('Партия фонов не найдена.')
    (folder/'cancelled').touch()
    ledger=BudgetLedger(service.data_dir);hold='brand-hold:'+_hash([ident,request_id])
    if saved_hold:=ledger.get(hold):ledger.release_batch_credit(hold,job_id=_job(ident),channel_id=saved_hold['channel_id'])
    try:
        with FileLock(str(folder/'.lock'),timeout=0):
            manifest=json.loads(path.read_text());manifest['cancel_requested']=True
            if manifest['status'] not in {'completed','outcome_unknown'}:manifest['status']='cancelled'
            atomic_json(path,manifest)
    except Timeout:
        # Never overwrite a running worker's newer variant list.
        manifest=json.loads(path.read_text());manifest['cancel_requested']=True
    return public_generation(service,manifest)
