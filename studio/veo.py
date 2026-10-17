"""Documented Veo 3.1 I2V through fal, with separate native-resolution tariffs.

Only the public fal queue is used. This is neither a Gemini subscription nor a
claim of live provider availability. Exact schema provenance lives in docs/demo/v7.
"""
from __future__ import annotations

import copy
import math
from pathlib import Path

from PIL import Image

SCHEMA_COMMIT='959d1647dd303a48ff217bf5220d25c0f0d36988'
SCHEMA_SHA256='dd36546d2170af7a5984e6f312b292572ec19f8d32ae88f624311a78b69c6a56'
SCHEMA_SOURCE=f'https://github.com/fal-ai/fal-js/blob/{SCHEMA_COMMIT}/libs/client/src/types/endpoints.ts'
VEO_PROFILES={}
for _variant,_label in [('', 'Veo 3.1'),('/fast','Veo 3.1 Fast'),('/lite','Veo 3.1 Lite')]:
    _endpoint=f'fal-ai/veo3.1{_variant}/image-to-video'
    for _resolution in (('720p','1080p') if _variant=='/lite' else ('720p','1080p','2160p')):
        # @ denotes a local pricing profile, not an invented provider endpoint.
        _id=_endpoint if _resolution=='720p' else f'{_endpoint}@{_resolution}'
        VEO_PROFILES[_id]={
            'id':_id,'model_id':_endpoint,'endpoint':_endpoint,'name':f'{_label} I2V · {_resolution}',
            'provider':'fal','role':'animation','model_family':'veo3.1',
            'native_resolution':_resolution,'resolutions':[_resolution],
            'durations_seconds':[4,6,8],'generate_audio':False,
            'price':{'usd':None,'unit':'second'},'pricing_status':'unverified',
            'pricing_verified':False,'pricing_checked_at':None,'availability_verified':False,
            'schema_verified':True,'schema_checked_at':'2026-10-15','schema_source':SCHEMA_SOURCE,
            'schema_sha256':SCHEMA_SHA256,'source':'https://fal.ai/models/'+_endpoint,
            'documentation_attempted_at':'2026-10-15',
            'verification_note':'Схема подтверждена официальным fal-js. Живой API не проверен. Цена неизвестна: страницы тарифов вернули HTTP 403. Сверьте отдельный тариф этой модели, нативного разрешения и режима без аудио; платный запуск заблокирован до проверки.',
            'tariff_scope':{'model':_endpoint,'resolution':_resolution,'generate_audio':False},
        }


def veo_models():
    return copy.deepcopy(list(VEO_PROFILES.values()))


def validate_veo_selection(model,resolution,seconds):
    from .providers import ProviderError,UnsupportedModel
    if model not in VEO_PROFILES:
        raise UnsupportedModel('Неизвестный профиль Veo. Выберите документированную модель и её нативное разрешение.')
    info=VEO_PROFILES[model]
    if resolution!=info['native_resolution']:
        raise ProviderError('Разрешение Veo не совпадает с выбранным тарифным профилем. Выберите профиль '+resolution+'; разрешение не понижается автоматически.')
    if isinstance(seconds,bool) or not isinstance(seconds,(int,float)) or not math.isfinite(seconds) or seconds not in (4,6,8):
        raise ProviderError('Veo поддерживает клипы ровно 4, 6 или 8 секунд. Выберите длительность явно; скрытого округления нет.')
    return info


def veo_preflight(config):
    from .providers import ProviderError
    if config.animation_provider!='fal' or not str(config.animation_model).startswith('fal-ai/veo'):
        return []
    errors=[]
    try:validate_veo_selection(config.animation_model,config.animation_resolution,config.clip_seconds)
    except ProviderError as exc:errors.append(str(exc))
    if config.orientation not in ('landscape','portrait'):
        errors.append('Veo поддерживает 16:9 и 9:16. Квадратное изображение потребовало бы обрезки; выберите формат явно.')
    width,height=config.image_size()
    if min(width,height)<720:
        errors.append('Для Veo нужно исходное изображение не ниже 720p; размер исходника автоматически не повышается.')
    ratio=max(width,height)/min(width,height)
    if not math.isclose(ratio,16/9,rel_tol=.01):
        errors.append('Исходное изображение Veo должно иметь пропорции 16:9 или 9:16; скрытая обрезка не применяется.')
    return errors


def generate_veo(client,image:Path,prompt,model,resolution,seconds,output:Path,*,seed=None,scene_id=None):
    from .providers import ProviderError
    from .cloud import pricing_model,UnverifiedPricing,_filehash
    info=validate_veo_selection(model,resolution,seconds)
    if not isinstance(prompt,str) or not prompt.strip():
        raise ProviderError('Для анимации Veo требуется описание движения сцены.')
    try:
        with Image.open(image) as source:
            source.verify()
        with Image.open(image) as source:width,height=source.size
    except (OSError,ValueError):
        raise ProviderError('Исходное изображение Veo повреждено или не поддерживается.') from None
    if min(width,height)<720 or not math.isclose(max(width,height)/min(width,height),16/9,rel_tol=.01):
        raise ProviderError('Veo требует изображение не ниже 720p в 16:9 или 9:16. Автоматическая обрезка/подмена исходника запрещена.')
    quote=pricing_model(client.data_dir,model)
    rate=quote['price']['usd']
    payload={'prompt':prompt,'aspect_ratio':'16:9' if width>=height else '9:16',
             'duration':f'{int(seconds)}s','resolution':'4k' if resolution=='2160p' else resolution,
             'generate_audio':False,'auto_fix':False}
    if seed is not None:
        if isinstance(seed,bool) or not isinstance(seed,int) or seed<0:
            raise ProviderError('Seed Veo должен быть целым неотрицательным числом.')
        payload['seed']=seed
    prior=client._operation_for_identity(model,'animation',{**payload,'image_url':_filehash(image)})
    if rate is None or not math.isfinite(float(rate)) or float(rate)<=0:
        if not prior or prior['status']=='reserved':
            raise UnverifiedPricing('Тариф Veo для '+resolution+' без аудио неизвестен. Сверьте его в API и подключениях перед платным запуском.')
        rate=0 # The saved operation retains its original reservation.
    payload,identity,_=client._prepare_image_payload(payload,model,'animation',{'image_url':image})
    value,operation,cached=client._queue(payload,model,stage='animation',cost=float(seconds)*float(rate)*1.15,scene_id=scene_id,identity=identity,pricing_basis=quote)
    video=value.get('video')
    if not isinstance(video,dict):raise ProviderError('Veo не вернул видео; оплаченный результат сохранён, повторная генерация не запускается.')
    result=client._download(video.get('url'),output,'animation',operation)
    if result.get('duration',0)+.05<seconds:
        raise ProviderError('Видео Veo короче выбранной длительности; результат не заменяется стоп-кадром или другой моделью.')
    expected=int(resolution.removesuffix('p'))
    actual_width,actual_height=result.get('width',0),result.get('height',0)
    if min(actual_width,actual_height)<expected:
        raise ProviderError('Видео Veo ниже выбранного нативного разрешения; локальный апскейл не выдаётся за результат модели.')
    if (actual_width>=actual_height)!=(width>=height):
        raise ProviderError('Ориентация результата Veo не соответствует исходнику; скрытая обрезка не применяется.')
    if not math.isclose(max(actual_width,actual_height)/min(actual_width,actual_height),16/9,rel_tol=.01):
        raise ProviderError('Пропорции результата Veo не соответствуют выбранным 16:9/9:16; скрытая обрезка не применяется.')
    return {**result,'cached':cached,'native_resolution':resolution,'ai_generated':True,
            'provider_model_id':info['endpoint'],'requested_seconds':seconds,'generate_audio':False,
            'verification':'download_decoded_dimensions_duration; motion/style require separate scene checks'}
