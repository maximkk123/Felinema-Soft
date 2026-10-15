"""Finite, explicit production recipes and permission-preserving selection.

Assessment only reads configuration, local evidence and current quotes. It
does not install models, generate media, alter budgets or grant API permission.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
import copy
import hashlib
import json
import math
import os
from pathlib import Path
import sqlite3

from .pipeline_models import PipelineConstraints, PipelineSelection
from .providers import ProviderError


CATALOG=[
    {'id':'P1','name':'Локальный','description':'Установленные локальные сценарист, изображения, I2V, голос и монтаж.'},
    {'id':'P2','name':'Экономный loop','description':'FLUX Schnell, короткий LongCat I2V, локальная петля и выбранный голос.'},
    {'id':'P3','name':'Гибрид','description':'Выбранные облачные изображения, локальный LTX, локальный голос и монтаж.'},
    {'id':'P4','name':'Баланс','description':'Nano Banana и LongCat 720p; сравните цену, исходное качество и ресурсы.'},
    {'id':'P5','name':'Максимальное качество','description':'Выбранный GPT Image либо Nano Banana, Veo 1080p/4K; текущая смета обязательна.'},
    {'id':'P6','name':'Мой конвейер','description':'Ваши точные стадии; можно сохранить независимый шаблон.'},
    {'id':'P7','name':'Картинки с приближением/отдалением','description':'Выбранные картинки, сценарист и голос; только локальная камера, без I2V.'},
    {'id':'P8','name':'Смешанное движение','description':'I2V выбранных сцен, локальная камера остальных; необязательная камера поверх клипов.'},
]
IDS={item['id'] for item in CATALOG}
STAGE_FIELDS={
 'text':('text_provider','text_model','gemini','openai_text','local_text_model','local_text_endpoint'),
 'image':('image_provider','image_model','openai_image','local_image'),
 'animation':('animation_provider','animation_model','animation_resolution','local_python','local_model_dir','local_device'),
 'tts':('tts_provider','tts_model','voice'),
}
TEMPLATE_FIELDS=set(sum(STAGE_FIELDS.values(),()))|{'image_size_mode','image_width','image_height','animation_mode','clip_seconds',
    'camera','scene_camera','animated_scene_count','animation_block_ids','output_resolution','fps','orientation','fit','pipeline'}


def _json(value):return json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False)
def _hash(value):return hashlib.sha256(_json(value).encode()).hexdigest()


def _config(value):
    from autotube.models import StoryConfig
    return value if isinstance(value,StoryConfig) else StoryConfig.model_validate(value)


def _credential_present(provider,env_name=None):
    """Do not use the legacy key migration side effect of get_key on a read."""
    from .providers import PROVIDERS,_secure_keyring
    if any(os.environ.get(name,'').strip() for name in ([env_name] if env_name else PROVIDERS.get(provider,()))):return True
    backend=_secure_keyring()
    if backend:
        try:return bool(backend.get_password('Felinema',provider) or backend.get_password('vidforge',provider))
        except Exception:return False
    return False


def motion_kind(config):
    config=_config(config)
    if config.animation_provider=='camera' or not config.animation_indices():return 'camera'
    if config.animation_provider=='demo':return 'procedural'
    return 'i2v_all' if len(config.animation_indices())==config.generation_count else 'mixed'


def recipe(config,profile_id):
    """An explicit proposal, preserving all content and permission fields."""
    config=_config(config)
    if profile_id not in IDS:raise ProviderError('Неизвестный профиль конвейера.')
    value=config.model_dump(mode='json')
    # Auto's effective text provider must not silently follow a changed image
    # provider. P7/P8 never force Gemini or any other new text service.
    value['text_provider']=config.resolved_text_provider()
    if profile_id=='P1':
        value.update(text_provider='local_model',image_provider='local',animation_provider='local',tts_provider='local')
    elif profile_id in ('P2','P4'):
        native='480p' if profile_id=='P2' else '720p'
        image='fal-ai/flux/schnell' if profile_id=='P2' else 'fal-ai/nano-banana-pro'
        # Existing references require an implemented reference-aware endpoint.
        if config.visual_references:image='fal-ai/nano-banana-pro'
        value.update(image_provider='fal',image_model=image,animation_provider='fal',animation_resolution=native,
                     animation_model='fal-ai/longcat-video/distilled/image-to-video/'+native,animation_mode='loop')
    elif profile_id=='P3':
        value.update(image_provider=config.image_provider if config.image_provider in ('fal','openai') else 'fal',
                     animation_provider='local',tts_provider='local')
    elif profile_id=='P5':
        native=config.animation_resolution if config.animation_resolution in ('1080p','2160p') else '1080p'
        value.update(image_provider=config.image_provider if config.image_provider=='openai' else 'fal',
                     image_model=config.image_model if config.image_provider=='openai' else 'fal-ai/nano-banana-pro',animation_provider='fal',animation_resolution=native,
                     animation_model='fal-ai/veo3.1/image-to-video@'+native,clip_seconds=8.)
    elif profile_id=='P7':
        value.update(animation_provider='camera',animated_scene_count=0,animation_block_ids=[])
        value['camera']={**value['camera'],'enabled':True}
    elif profile_id=='P8':
        if config.generation_count<2:raise ProviderError('Для смешанного движения нужны минимум две сцены.')
        if config.animation_provider not in ('fal','local'):
            value.update(animation_provider='fal',animation_resolution='480p',animation_model='fal-ai/longcat-video/distilled/image-to-video/480p')
        current=len(config.animation_indices())
        count=current if 0<current<config.generation_count else max(1,config.generation_count//2)
        value['animated_scene_count']=count
        identifiers=[block.block_id for block in config.story_blocks] or [f'scene-{i+1:03d}' for i in range(config.generation_count)]
        selected=getattr(config,'animation_block_ids',None)
        value['animation_block_ids']=selected if selected and len(selected)<config.generation_count else [identifiers[i*config.generation_count//count] for i in range(count)]
        value['camera']={**value['camera'],'enabled':True}
    if profile_id in ('P1','P2','P3','P4','P5') and not config.animation_indices():
        value.update(animation_block_ids=None,animated_scene_count=None)
    if profile_id in ('P1','P3') and config.tts_provider!='local':
        from .language_profiles import resolve_languages
        value['voice']=resolve_languages(config.language_profile,config.language)['voice_locale']
    policy=config.pipeline.model_dump(mode='json')
    if profile_id!='P6':policy.update(template_id=None,template_version=None)
    value['pipeline']={**policy,'profile_id':profile_id,'snapshot':None}
    return _config(value)


def constraint_errors(original,candidate,constraints=None):
    original,candidate=_config(original),_config(candidate)
    rules=PipelineConstraints.model_validate(constraints or original.pipeline.constraints.model_dump())
    before,after=original.model_dump(mode='json'),candidate.model_dump(mode='json')
    errors=[]
    # Explicitly immutable task content. Recipes cannot trade these for a low
    # price, including the newer independent language/audio configurations.
    protected=('generation_count','target_duration_seconds','duration_mode','duration_min_seconds','duration_max_seconds',
               'duration_tolerance_seconds','language','language_profile','translations','visual_style','style_profile',
               'characters','character_lock','recurring_characters','visual_references','script_text','idea','story_blocks',
               'audio','paid_generation_approved','budget_override_approved','max_video_budget_usd','fps','orientation')
    for field in protected:
        if before.get(field)!=after.get(field):errors.append('Закреплённое требование изменено: '+field)
    for stage in rules.locked_stages:
        # Treat auto and its current effective provider as equivalent.
        a={key:before.get(key) for key in STAGE_FIELDS[stage]};b={key:after.get(key) for key in STAGE_FIELDS[stage]}
        if stage=='text':a['text_provider']=original.resolved_text_provider();b['text_provider']=candidate.resolved_text_provider()
        if a!=b:errors.append('Исполнитель стадии закреплён: '+stage)
    if motion_kind(candidate) not in (rules.allowed_motion or [motion_kind(original)]):errors.append('Вид движения не разрешён: '+motion_kind(candidate))
    if rules.preserve_i2v_count and len(original.animation_indices())!=len(candidate.animation_indices()):errors.append('Число сцен I2V закреплено.')
    if getattr(original,'animation_block_ids',None) is not None and rules.preserve_i2v_count and original.animation_block_ids!=candidate.animation_block_ids:
        errors.append('Выбранные ID анимируемых блоков закреплены.')
    sizes=[('изображений',math.prod(candidate.image_size()),rules.min_image_pixels or math.prod(original.image_size())),
           ('экспорта',math.prod(candidate.output_size()),rules.min_export_pixels or math.prod(original.output_size()))]
    if candidate.animation_indices() and candidate.animation_provider in ('fal','local'):
        sizes.append(('анимации',math.prod(candidate.native_size()),rules.min_animation_pixels or math.prod(original.native_size())))
    for label,actual,minimum in sizes:
        if actual<minimum:errors.append('Нативное качество '+label+' ниже заданного минимума.')
    return errors


def _workspace_remaining(data_dir):
    path=Path(data_dir)/'provider-ledger.sqlite3'
    if not path.is_file():return 20.
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        names={row[0] for row in db.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        if not {'settings','operations'}<=names:return 20.
        limit=db.execute("SELECT value FROM settings WHERE key='monthly_limit_micros'").fetchone()
        used=db.execute('SELECT COALESCE(SUM(COALESCE(confirmed_micros,reservation_micros)),0) FROM operations WHERE month=?',(datetime.now(timezone.utc).strftime('%Y-%m'),)).fetchone()[0]
        return max(0,((limit[0] if limit else 20000000)-used)/1e6)


def _prepared_text_stage(profile,quote,paid_approved,probe_runtime,*,role='writer'):
    from autotube.config import LLMConfig
    from urllib.parse import urlsplit
    profile=profile if isinstance(profile,LLMConfig) else LLMConfig.model_validate(profile)
    row={'stage':'text' if role=='writer' else 'autotube_'+role,'provider':profile.provider,'model':profile.model,'active':True,'adapter_supported':True,
         'runtime_ready':None,'credential_configured':None,'account_access_verified':False,'live_quality_verified':False,
         'errors':[],'source':'autotube_'+role,'content_state':'not_yet_generated'}
    host=urlsplit(profile.base_url).hostname
    expected_provider='local' if profile.provider=='local_model' else profile.provider if profile.provider!='openai_compatible' else 'local' if host in ('localhost','127.0.0.1','::1') else 'openai' if host=='api.openai.com' else 'openai_compatible'
    coverage=next((stage for stage in quote.get('editorial_stages',[]) if stage.get('stage')=='autotube_'+role
                   and stage.get('provider')==expected_provider and stage.get('model')==profile.model and (stage.get('units') or 0)>0
                   and stage.get('estimated_usd') is not None and stage.get('price_verified')),None)
    if not coverage:row['errors'].append('Полная смета не содержит выбранного AutoTube '+role+'.');return row
    if not profile.model:row['errors'].append('Не выбрана модель AutoTube '+role+'.');return row
    if profile.provider=='local_model':
        row['credential_required']=False
        row['external_api_cost_usd']=0
        if probe_runtime:
            from .cloud import local_llm_status
            status=local_llm_status(profile.base_url,profile.model)
            row['runtime_ready']=bool(status.get('ready'));row['runtime_evidence']=status
            if not row['runtime_ready']:row['errors'].append('Локальная роль '+role+' не готова: '+str(status.get('reason') or 'модель недоступна'))
        return row
    elif profile.provider=='gemini':
        from autotube.gemini import gemini_preflight,selected_key
        row['credential_configured']=bool(selected_key(profile.gemini))
        row['errors'].extend(gemini_preflight(profile.gemini,paid_approved=paid_approved))
    elif profile.provider=='fal':
        from .providers import get_model
        try:row['adapter_supported']=get_model(profile.model)['role']=='text'
        except ProviderError:row['adapter_supported']=False
        if not row['adapter_supported']:row['errors'].append('Нет fal text adapter для AutoTube writer.')
        row['credential_configured']=_credential_present('fal')
        if not paid_approved:row['errors'].append('Платная роль AutoTube writer не разрешена.')
    else:
        host=urlsplit(profile.base_url).hostname
        if host in ('localhost','127.0.0.1','::1'):
            row['adapter_supported']=False
            row['errors'].append('AutoTube compatible role executor требует внешний HTTPS API; для локальной роли явно выберите local_model.')
        elif probe_runtime:
            from .cloud import validate_public_api_url
            try:validate_public_api_url(profile.base_url)
            except ProviderError as exc:row['errors'].append(str(exc))
        from .providers import PROVIDERS
        credential=next((provider for provider,names in PROVIDERS.items() if profile.api_key_env in names),'autotube_llm')
        row['credential_configured']=_credential_present(credential,profile.api_key_env)
        if not paid_approved:row['errors'].append('Платная роль AutoTube writer не разрешена.')
    if not row['credential_configured']:row['errors'].append('Не настроен выбранный ключ AutoTube writer.')
    row['runtime_ready']=not row['errors']
    return row


def assess_pipeline(config,data_dir,*,constraints=None,probe_runtime=False,quote=None,prepared_text_profile=None,prepared_text_paid_approved=False):
    """Read-only feasibility, never proof of account entitlement or live quality.

    Default avoids endpoint/process probes; absent runtime evidence stays
    unknown. ``probe_runtime=True`` uses bounded local readiness checks only.
    """
    config=_config(config)
    from autotube.story_budget import estimate_story
    from .providers import get_model
    quote=quote or estimate_story(config,data_dir=Path(data_dir))
    total=quote.get('estimated_usd',quote.get('total'))
    details=quote.get('story',quote)
    reasons=[];unknown=[];stages=[]
    if not details.get('prices_verified',False):reasons.append('Неизвестные/просроченные цены: '+', '.join(details.get('unknown_components',[])))
    if total is None or total>config.max_video_budget_usd:reasons.append('Полная смета неизвестна или превышает бюджет выпуска.')
    if quote.get('within_budget') is False:reasons.append('Смета превышает применимый лимит или содержит неизвестные цены.')
    if config.pipeline.profile_id=='P1' and any(stage.get('provider') not in ('local',None) and (stage.get('units') or 0)>0 for stage in quote.get('editorial_stages',[])):
        reasons.append('P1 не допускает внешние API-роли AutoTube после настройки.')
    remaining=_workspace_remaining(data_dir)
    if total is not None and total>remaining:reasons.append('Недостаточно оставшегося месячного API-лимита workspace.')
    active_image=bool(details.get('image_count')) or bool(config.thumbnail and config.thumbnail_style.source=='generate')
    active_animation=bool(details.get('animated_scene_count'))
    for role,provider,model,active in [
        ('text',config.resolved_text_provider(),config.gemini.model if config.resolved_text_provider()=='gemini' else config.openai_text.model if config.resolved_text_provider()=='openai' else config.local_text_model if config.resolved_text_provider()=='local_model' else config.text_model,True),
        ('image',config.image_provider,config.openai_image.model if config.image_provider=='openai' else config.image_model,active_image),
        ('animation',config.animation_provider,config.animation_model,active_animation),
        ('tts',config.tts_provider,config.tts_model,True),
    ]:
        if role=='text' and prepared_text_profile is not None and (not config.script_text or config.input_mode=='idea'):
            row=_prepared_text_stage(prepared_text_profile,quote,prepared_text_paid_approved,probe_runtime)
            if row['runtime_ready'] is None and not row['errors']:unknown.append('Не проверена готовность локальной роли writer.')
            reasons.extend(row['errors']);stages.append(row);continue
        row={'stage':role,'provider':provider,'model':model,'active':active,'adapter_supported':True,'runtime_ready':None,
             'credential_configured':None,'account_access_verified':False,'live_quality_verified':False,'errors':[]}
        if not active:row.update(runtime_ready=True,source='existing_materials');stages.append(row);continue
        if provider in ('fal','openai','elevenlabs','gemini'):
            key_env=config.openai_image.key_env if role=='image' and provider=='openai' else config.openai_text.key_env if role=='text' and provider=='openai' else config.gemini.key_env if provider=='gemini' else None
            if provider=='gemini':
                from autotube.gemini import selected_key
                row['credential_configured']=bool(selected_key(config.gemini))
            else:row['credential_configured']=_credential_present(provider,key_env)
            row['runtime_ready']=row['credential_configured']
            if not row['credential_configured']:row['errors'].append('Не настроен выбранный ключ '+provider+'.')
            if provider=='fal':
                try:
                    info=get_model(model if role!='tts' else 'fal-ai/inworld-tts')
                    row.update(schema_verified=info.get('schema_verified',False),endpoint=info.get('endpoint',info['id']))
                    if not info.get('schema_verified'):row['errors'].append('Контракт endpoint не подтверждён.')
                except ProviderError as exc:row['adapter_supported']=False;row['errors'].append(str(exc))
            if provider=='gemini':
                from autotube.gemini import gemini_preflight
                row['errors'].extend(gemini_preflight(config.gemini,paid_approved=config.paid_generation_approved))
            elif not config.paid_generation_approved:row['errors'].append('Новая платная операция не разрешена.')
        elif role=='text' and provider=='local_model':
            if not config.local_text_model:row['errors'].append('Не выбрана установленная локальная LLM.')
            elif probe_runtime:
                from .cloud import local_llm_status
                status=local_llm_status(config.local_text_endpoint,config.local_text_model)
                row['runtime_ready']=bool(status.get('ready'));row['runtime_evidence']=status
                if not row['runtime_ready']:row['errors'].append('Локальная LLM не готова.')
        elif role=='text' and provider=='local_rules':
            row['runtime_ready']=True
            if config.input_mode=='idea' or config.adapt_script:row['errors'].append('Локальные правила не генерируют новый сценарий.')
        elif role=='animation' and provider=='local':
            if not config.local_python or not config.local_model_dir:row['errors'].append('Не настроены Python/веса локального LTX.')
            elif probe_runtime:
                from autotube.local_animation import local_status
                status=local_status(config.local_python,config.local_model_dir,device=config.local_device)
                row['runtime_ready']=bool(status.get('ready'));row['runtime_evidence']=status;row['errors'].extend(status.get('errors',[]))
        elif role=='image' and provider=='local':
            try:
                from .local_images import local_image_preflight
                status=local_image_preflight(config.local_image,width=config.image_size()[0],height=config.image_size()[1],references=config.visual_references,require_runtime=probe_runtime)
                row['runtime_ready']=bool(status.get('ready')) if probe_runtime else None
                row['runtime_evidence']=status;row['errors'].extend(status.get('errors',[]))
            except ImportError:row['adapter_supported']=False;row['errors'].append('Локальный image adapter ещё недоступен.')
        elif role=='tts' and provider=='local':
            if probe_runtime:
                from .languages import validate_voice
                from .language_profiles import resolve_languages
                locale=resolve_languages(config.language_profile,config.language)['voice_locale']
                try:row['runtime_evidence']=validate_voice('local','espeak-ng',locale,config.voice);row['runtime_ready']=True
                except ProviderError as exc:row['runtime_ready']=False;row['errors'].append(str(exc))
        elif provider in ('demo','camera','assets'):
            row.update(runtime_ready=True,ai_generated=False if provider in ('demo','camera') else None)
        else:row['adapter_supported']=False;row['errors'].append('Для стадии нет поддержанного адаптера.')
        if row['runtime_ready'] is None and not row['errors']:unknown.append('Не проверена готовность стадии '+role+'.')
        reasons.extend(row['errors']);stages.append(row)
    # Every selected local editorial role can use a different loopback/model.
    # A ready writer does not prove that editor/director/metadata are available.
    for role,profile in quote.get('editorial_profiles',{}).items():
        if profile.get('provider')!='local_model' or (role=='writer' and prepared_text_profile is not None and (not config.script_text or config.input_mode=='idea')):continue
        row=_prepared_text_stage(profile,quote,prepared_text_paid_approved,probe_runtime,role=role)
        if row['runtime_ready'] is None and not row['errors']:unknown.append('Не проверена готовность локальной роли '+role+'.')
        reasons.extend(row['errors']);stages.append(row)
    from .language_profiles import needs_translation
    for name,translation in details.get('translation',{}).get('roles',{}).items():
        if translation.get('auto_calls') and config.resolved_text_provider()=='local_rules':
            reasons.append('Для перевода '+name+' не выбран исполняемый текстовый провайдер.')
        if needs_translation(translation.get('source_language',''),translation.get('target_language','')) and translation.get('mode')=='provided' and not getattr(config.translations,name).segments:
            reasons.append('Для перевода '+name+' не предоставлены переведённые сегменты.')
    hook=config.hook
    hook_generation=hook.mode=='auto' and not (hook.candidates and hook.selected_id)
    if hook_generation and hook.executor in ('api','hybrid'):
        configured=_credential_present(hook.provider)
        errors=[]
        if not configured:errors.append('Не настроен ключ генератора хука '+hook.provider+'.')
        if not hook.approved or not config.paid_generation_approved:errors.append('Платный генератор хука не разрешён.')
        stages.append({'stage':'hook','provider':hook.provider,'model':hook.model,'active':True,'credential_configured':configured,'adapter_supported':True,'runtime_ready':not errors,'errors':errors,'account_access_verified':False,'live_quality_verified':False})
        reasons.extend(errors)
    elif hook_generation and hook.executor=='local_model':
        if probe_runtime:
            from .cloud import local_llm_status
            if not local_llm_status(hook.local_endpoint,hook.model).get('ready'):reasons.append('Локальная модель хука не готова.')
        else:unknown.append('Локальная модель хука ещё не проверена.')
    from .visual_references import visual_reference_preflight
    reasons.extend(visual_reference_preflight(config))
    if config.animation_provider=='fal' and active_animation:
        from .veo import veo_preflight
        reasons.extend(veo_preflight(config))
    if config.image_provider=='fal' and active_image and config.image_model=='fal-ai/flux/schnell' and math.prod(config.image_size())>2097152:
        reasons.append('FLUX Schnell: исходное изображение превышает 2 мегапикселя.')
    rules=PipelineConstraints.model_validate(constraints or config.pipeline.constraints.model_dump())
    if rules.require_live_access_evidence and any(row['active'] and row['provider'] in ('fal','openai','gemini','elevenlabs') and not row['account_access_verified'] for row in stages):
        unknown.append('Доступ аккаунта к выбранным API не проверен живым запросом.')
    try:
        from .runtime import ffmpeg,ffprobe
        ffmpeg();ffprobe()
    except RuntimeError as exc:reasons.append(str(exc))
    return {'admissible':not reasons and not unknown,'status':'blocked' if reasons else 'unknown' if unknown else 'ready_for_authorized_attempt',
            'reasons':list(dict.fromkeys(reasons)),'unknowns':list(dict.fromkeys(unknown)),'stages':stages,
            'prices_verified':details.get('prices_verified',False),'quote':quote,'workspace_remaining_usd':remaining,
            'account_access_verified':False,'live_quality_verified':False,'motion':motion_kind(config),
            'resources':{'local_runtime_seconds':None,'measured_throughput':False},'no_generation':True,'no_permission_changes':True}


def compare_pipelines(config,data_dir,*,profiles=None,probe_runtime=False,estimate_fn=None,extra_candidates=(),prepared_text_profile=None,prepared_text_paid_approved=False):
    config=_config(config);selected=profiles or config.pipeline.allowed_profiles
    if not selected or len(selected)>8 or any(value not in IDS for value in selected):raise ProviderError('Выберите 1–8 известных конвейеров.')
    rows=[];candidates=[]
    for ident in dict.fromkeys(selected):
        try:candidates.append((ident,recipe(config,ident)))
        except (ValueError,ProviderError) as exc:rows.append({'id':ident,'admissible':False,'reasons':[str(exc)],'quote':None})
    for item in extra_candidates:
        candidates.append((str(item['id']),_config(item['config'])))
    for ident,candidate in candidates:
        violations=constraint_errors(config,candidate)
        try:
            quote=estimate_fn(candidate) if estimate_fn else None
            report=assess_pipeline(candidate,data_dir,probe_runtime=probe_runtime,quote=quote,prepared_text_profile=prepared_text_profile,prepared_text_paid_approved=prepared_text_paid_approved)
        except (ValueError,ProviderError) as exc:
            rows.append({'id':ident,'admissible':False,'status':'blocked','reasons':violations+[str(exc)],'quote':None})
            continue
        report['reasons']=violations+report['reasons'];report['admissible']=report['admissible'] and not violations
        report.update(id=ident,config=candidate.model_dump(mode='json'),changes={key:{'before':config.model_dump(mode='json').get(key),'after':value} for key,value in candidate.model_dump(mode='json').items() if key!='pipeline' and value!=config.model_dump(mode='json').get(key)},
                      source_quality={'image_pixels':math.prod(candidate.image_size()),'animation_pixels':math.prod(candidate.native_size()) if candidate.animation_indices() else None,'export_pixels':math.prod(candidate.output_size())})
        rows.append(report)
    def price(row):return row['quote'].get('estimated_usd',row['quote'].get('total'))
    eligible=[row for row in rows if row.get('admissible') and price(row) is not None]
    winner=min(eligible,key=lambda row:(price(row),row['id'])) if eligible else None
    summary={'version':1,'candidates':rows,'selected_id':winner['id'] if winner else None,'candidate_ids':[row['id'] for row in rows],
             'optimality':'Minimum conservative complete-production estimate among the listed admissible candidates only.',
             'checked_at':datetime.now(timezone.utc).isoformat(),'no_generation':True,'automatic_apply':False,
             'constraints':config.pipeline.constraints.model_dump(mode='json')}
    summary['comparison_hash']=_hash({'config':config.model_dump(mode='json'),'candidates':[{k:r.get(k) for k in ('id','admissible','reasons','unknowns','quote')} for r in rows]})
    return summary


def _settings_hash(config):
    value=_config(config).model_dump(mode='json')
    return _hash({key:value.get(key) for key in TEMPLATE_FIELDS if key!='pipeline'})


def profile_errors(config):
    config=_config(config)
    if config.pipeline.profile_id=='P6':return []
    try:expected=recipe(config,config.pipeline.profile_id)
    except (ValueError,ProviderError) as exc:return [str(exc)]
    before=config.model_dump(mode='json');after=expected.model_dump(mode='json')
    before['text_provider']=config.resolved_text_provider();after['text_provider']=expected.resolved_text_provider()
    changed=sorted(key for key in TEMPLATE_FIELDS-{'pipeline'} if before.get(key)!=after.get(key))
    errors=['Профиль '+config.pipeline.profile_id+' не соответствует стадиям ('+', '.join(changed)+'); примените его заново или выберите P6 для собственных настроек.'] if changed else []
    if config.pipeline.profile_id=='P1' and config.hook.mode!='off' and config.hook.executor in ('api','hybrid'):
        errors.append('P1 не допускает внешнюю API-стадию хука; выберите P6 или локальный хук.')
    return errors


def _policy_hash(config):
    value=_config(config).pipeline.model_dump(mode='json',exclude={'snapshot'})
    return _hash(value)


def validate_pipeline_snapshot(config):
    config=_config(config);snapshot=config.pipeline.snapshot
    errors=profile_errors(config) if snapshot or config.pipeline.mode=='manual' else []
    if snapshot and (snapshot.get('version')!=1 or snapshot.get('settings_sha256')!=_settings_hash(config)):
        errors.append('Снимок конвейера не соответствует исполнителям/настройкам задания; пересчитайте перед новым запуском.')
    if snapshot and snapshot.get('policy_sha256')!=_policy_hash(config):
        errors.append('Ограничения/список разрешённых конвейеров изменились либо старый снимок их не фиксировал; явно обновите выбор перед новым запуском.')
    if snapshot and config.pipeline.mode=='cheapest':
        rules=config.pipeline.constraints
        selected=snapshot.get('selected_id')
        if selected in IDS and selected not in config.pipeline.allowed_profiles:
            errors.append('Сохранённый конвейер больше не входит в разрешённые кандидаты.')
        if rules.allowed_motion and motion_kind(config) not in rules.allowed_motion:
            errors.append('Движение сохранённого конвейера не разрешено текущими ограничениями.')
        for label,actual,minimum in [('картинки',math.prod(config.image_size()),rules.min_image_pixels),
                                     ('экспорта',math.prod(config.output_size()),rules.min_export_pixels),
                                     ('I2V',math.prod(config.native_size()) if config.animation_indices() else None,rules.min_animation_pixels)]:
            if actual is not None and minimum is not None and actual<minimum:
                errors.append('Размер '+label+' сохранённого конвейера ниже заданного минимума.')
    return errors


def resolve_pipeline(config,data_dir,*,probe_runtime=True,estimate_fn=None,extra_candidates=(),prepared_text_profile=None,prepared_text_paid_approved=False,reuse_snapshot=False):
    """Resolve once before job persistence. A worker never reselects models."""
    config=_config(config)
    if config.generation_policy=='cache_only':return config,None
    if reuse_snapshot and config.pipeline.snapshot:
        errors=validate_pipeline_snapshot(config)
        if errors:raise ProviderError(' '.join(errors))
        return config,None
    if config.pipeline.mode=='manual':
        errors=profile_errors(config)
        if errors:raise ProviderError(' '.join(errors))
        value=config.model_dump(mode='json')
        value['pipeline']['snapshot']={'version':1,'selected_id':config.pipeline.profile_id,'settings_sha256':_settings_hash(config),
                                      'candidate_ids':[config.pipeline.profile_id],'selection_mode':'manual','checked_at':datetime.now(timezone.utc).isoformat(),'policy_sha256':_policy_hash(config)}
        return _config(value),None
    report=compare_pipelines(config,data_dir,probe_runtime=probe_runtime,estimate_fn=estimate_fn,extra_candidates=extra_candidates,
                             prepared_text_profile=prepared_text_profile,prepared_text_paid_approved=prepared_text_paid_approved)
    if report['selected_id'] is None:
        explanation='; '.join(row['id']+': '+', '.join(row.get('reasons',[])+row.get('unknowns',[])) for row in report['candidates'])
        raise ProviderError('Нет допустимого конвейера в разрешённых границах. '+explanation)
    return freeze_pipeline_comparison(config,report),report

def freeze_pipeline_comparison(config,report):
    """Persist an internally computed comparison; no provider probes or requests."""
    config=_config(config)
    winner=next(row for row in report['candidates'] if row['id']==report['selected_id'])
    value=copy.deepcopy(winner['config']);policy=config.pipeline.model_dump(mode='json')
    policy.update(profile_id=winner['id'] if winner['id'] in IDS else 'P6',
                  template_id=value['pipeline'].get('template_id') if winner['id']=='P6' else None,
                  template_version=value['pipeline'].get('template_version') if winner['id']=='P6' else None,
                  snapshot={'version':1,'selected_id':winner['id'],'comparison_hash':report['comparison_hash'],'checked_at':report['checked_at'],
                            'candidate_ids':report['candidate_ids'],'estimated_usd':winner['quote'].get('estimated_usd',winner['quote'].get('total')),
                            'constraints':report['constraints'],'source_quality':winner['source_quality'],'account_access_verified':False,'live_quality_verified':False})
    value['pipeline']=policy
    value['pipeline']['snapshot']['settings_sha256']=_settings_hash(value)
    value['pipeline']['snapshot']['policy_sha256']=_policy_hash(value)
    return _config(value)


def duration_comparison(config,data_dir,*,durations=(300,600,1200,1800),scene_counts=(20,30),profiles=None):
    """Planning scenarios, not claims to have rendered these long videos."""
    config=_config(config);rows=[]
    for seconds in durations:
        for count in scene_counts:
            value=config.model_dump(mode='json')
            # A projection uses generated text; existing authored content is
            # preserved in the saved project and is never silently truncated.
            value.update(target_duration_seconds=seconds,duration_mode='exact',generation_count=count,story_blocks=[],animation_block_ids=None,
                         input_mode='idea',script_text='',idea=config.idea or 'Новый сценарий для расчётной длительности. Только прогноз, без генерации.',
                         animated_scene_count=None if config.animated_scene_count is None else min(count,config.animated_scene_count))
            identifiers=[block.block_id for block in config.story_blocks] or [f'scene-{i+1:03d}' for i in range(config.generation_count)]
            for commentary in value.get('audio',{}).get('commentary',[]):
                index=identifiers.index(commentary['after_block_id'])
                commentary['after_block_id']=f'scene-{min(index,count-1)+1:03d}'
            report=compare_pipelines(value,data_dir,profiles=profiles,probe_runtime=False)
            rows.append({'target_duration_seconds':seconds,'scene_count':count,'report':report,'projection_only':True})
    return {'scenarios':rows,'no_generation':True,'actual_long_video_verified':False}
