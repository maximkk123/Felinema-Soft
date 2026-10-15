"""Explicit exact-input voice sample quotes and durable, non-repeating execution."""
from __future__ import annotations
import json
import os
import sqlite3
from pathlib import Path
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator
from .pronunciation import PronunciationDictionary, apply_pronunciation, digest
from .providers import ProviderError
from .runtime import atomic_json


class VoiceSample(BaseModel):
    model_config=ConfigDict(extra='forbid', allow_inf_nan=False)
    provider: Literal['local','fal','openai','elevenlabs']='local'
    model: str=Field(default='system',min_length=1,max_length=200)
    language: str=Field(default='ru',min_length=2,max_length=40)
    voice: str=Field(min_length=1,max_length=200)
    text: str=Field(min_length=1,max_length=400)
    speech_speed: int=Field(default=165,ge=80,le=240,strict=True)
    pronunciation: PronunciationDictionary | None=None
    channel_id: str | None=Field(default=None,pattern=r'^[A-Za-z0-9_-]{1,100}$')

    @model_validator(mode='after')
    def supported_sample_speed(self):
        if self.provider=='local' and self.model!='system':
            raise ValueError('Локальный образец поддерживает только модель system; другой движок не подставляется автоматически.')
        if self.provider!='local' and self.speech_speed!=165:
            raise ValueError('Настройка темпа платного образца не реализована этим адаптером; используйте исходный темп провайдера (165 — маркер по умолчанию).')
        return self


class VoiceSampleApproval(BaseModel):
    model_config=ConfigDict(extra='forbid', allow_inf_nan=False)
    quote_id: str=Field(pattern=r'^[a-f0-9]{64}$')
    approved: bool=Field(default=False,strict=True)
    max_cost_usd: float=Field(default=0,ge=0,le=10)


def _channel_settings(data_dir, channel_id):
    """Read current caps without starting AutoTube services or writing settings."""
    path=Path(data_dir)/'autotube'/'state.sqlite3'
    if not path.is_file():
        if channel_id:raise ValueError('Канал образца не найден; сохраните профиль канала.')
        return {},None
    from contextlib import closing
    from autotube.config import AutoTubeConfig
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True)) as db:
        row=db.execute("SELECT value FROM settings WHERE key='config'").fetchone()
    if not row:return {},None
    config=AutoTubeConfig.model_validate_json(row[0])
    limits={'monthly_limit_usd':config.budget.monthly_limit_usd}
    if not channel_id:return limits,None
    channel=next((item for item in config.channels if item.id==channel_id),None)
    if channel is None:raise ValueError('Канал образца не найден.')
    limits.update(channel_id=channel.id,channel_daily_limit_usd=channel.budget.daily_limit_usd,
                  channel_monthly_limit_usd=channel.budget.monthly_limit_usd,channel_timezone=channel.timezone)
    return limits,channel.pronunciation


def _registry(sample):
    return 'fal-ai/inworld-tts' if sample.provider=='fal' else sample.provider+'/'+sample.model.removeprefix(sample.provider+'/')


def _price(data_dir,sample,pronunciation):
    if sample.provider=='local':return {'reserved_usd':0,'verified':True,'tariff':None,'synthesis_characters':len(pronunciation['synthesis_text'])}
    from .cloud import pricing_model, split_text, _money
    info=pricing_model(data_dir,_registry(sample))
    if not info['pricing_verified'] or info['price']['unit']!='1000_characters':
        raise ProviderError('Перед платным образцом сохраните проверенный актуальный тариф выбранной TTS-модели за 1000 символов.')
    text=pronunciation['synthesis_text']
    # Identical splitter, rate, reserve margin and per-request micro-USD rounding
    # to synthesize_voice; no unsupported per-minute model pricing is guessed.
    micros=sum(_money(len(chunk)/1000*info['price']['usd']*1.15) for chunk in split_text(text,2000 if sample.provider=='fal' else 4000))
    return {'reserved_usd':micros/1e6,'verified':True,'synthesis_characters':len(text),
            'tariff':{name:info.get(name) for name in ('id','price','source','pricing_checked_at','verification_basis')},
            'reserve_margin':.15,'invoice_verified':False}


def _paths(data_dir,key):
    root=Path(data_dir)/'voice-samples';root.mkdir(parents=True,exist_ok=True)
    return root,root/(key+'.wav'),root/(key+'.json')


def _saved(data_dir,key):
    from .cloud import _filehash
    from .media import probe
    root,audio,manifest=_paths(data_dir,key)
    if not manifest.is_file():return None
    value=json.loads(manifest.read_text())
    if audio.is_symlink() or not audio.is_file() or value.get('sha256')!=_filehash(audio):
        raise ProviderError('Сохранённый образец повреждён; автоматическая повторная генерация/оплата запрещена.')
    media=probe(audio)
    if not media.get('has_audio') or not float(media.get('duration') or 0)>0:
        raise ProviderError('Сохранённый образец не прошёл проверку аудио.')
    return value


def quote_sample(data_dir,payload:VoiceSample):
    from .languages import validate_voice
    _,inherited=_channel_settings(data_dir,payload.channel_id)
    if payload.pronunciation is None and inherited is not None:payload=payload.model_copy(update={'pronunciation':inherited})
    if not payload.text.strip():raise ValueError('Введите непустой текст образца.')
    # No credentials, HTTP, runtime generation, or budget reservation in quote.
    compatible=validate_voice(payload.provider,payload.model.removeprefix(payload.provider+'/'),payload.language,payload.voice,require_installed=False)
    pronunciation=apply_pronunciation(payload.text,payload.pronunciation,locale=payload.language,provider=payload.provider,model=payload.model)
    if len(pronunciation['synthesis_text'])>1000:
        raise ValueError('После замен образец превышает 1000 символов входа TTS; сократите текст пробы.')
    identity={name:getattr(payload,name) for name in ('provider','model','language','voice','text','speech_speed','channel_id')}
    if pronunciation['effective_identity']:identity['pronunciation']=pronunciation['effective_identity']
    key=digest(identity)
    saved=_saved(data_dir,key)
    price={'reserved_usd':0,'cached':True,'verified':True,'tariff':None} if saved else _price(data_dir,payload,pronunciation)
    document={'request':payload.model_dump(),'identity':identity,'sample_id':key,'pronunciation':pronunciation,'price':price,'compatibility':compatible}
    quote_id=digest(document)
    root,_,_=_paths(data_dir,key)
    quote_dir=root/'quotes';quote_dir.mkdir(exist_ok=True)
    atomic_json(quote_dir/(quote_id+'.json'),document)
    return {'quote_id':quote_id,**document,'cached':bool(saved),'requires_approval':payload.provider!='local' and not saved,
            'quality_verified':False,'audio_url':'/api/voices/samples/'+key+'.wav' if saved else None}


def execute_sample(data_dir,approval:VoiceSampleApproval,*,transport=None):
    from .cloud import ProviderClient, _filehash, _money
    from .runtime import JobContext
    from autotube.story import _artifact_lock
    root=Path(data_dir)/'voice-samples'
    path=root/'quotes'/(approval.quote_id+'.json')
    if not path.is_file() or path.is_symlink():raise ValueError('Котировка образца не найдена; рассчитайте её снова.')
    document=json.loads(path.read_text())
    if digest(document)!=approval.quote_id:raise ValueError('Котировка образца повреждена.')
    request=VoiceSample.model_validate(document['request']);key=document['sample_id']
    _,audio,manifest=_paths(data_dir,key)
    ctx=JobContext(Path(data_dir),'voice-sample-'+key,lambda _:None,lambda:False,lambda *_:None)
    with _artifact_lock(root/(key+'.lock'),ctx):
        saved=_saved(data_dir,key)
        if saved:return {**saved,'cached':True,'new_reserved_usd':0,'pronunciation':document['pronunciation']}
        limits,_=_channel_settings(data_dir,request.channel_id)
        price=_price(data_dir,request,document['pronunciation'])
        if price!=document['price']:raise ValueError('Тариф изменился после расчёта. Просмотрите новую котировку; запрос не отправлен.')
        cost=price['reserved_usd']
        if request.provider!='local' and (not approval.approved or _money(approval.max_cost_usd)!=_money(cost)):
            raise ProviderError('Платный образец требует явного подтверждения показанной точной суммы.')
        temporary=root/(key+'.partial.wav')
        new_reserved_usd=0
        try:
            if request.provider=='local':
                from autotube.models import StoryConfig
                from autotube.story import _local_speech
                config=StoryConfig(language=request.language,voice=request.voice,speech_speed=request.speech_speed)
                _local_speech(document['pronunciation']['synthesis_text'],temporary,config,ctx)
                actual={'provider':'local','api_cost_usd':0}
            else:
                client=ProviderClient(Path(data_dir),'voice-sample-'+key,cost,approved=True,transport=transport,**limits)
                try:
                    before=client.ledger.summary('voice-sample-'+key)
                    actual=client.synthesize_voice(document['pronunciation']['synthesis_text'],request.voice,temporary,
                        provider=request.provider,model=request.model,language=request.language,scene_id='preview')
                    actual['accounting']=client.ledger.summary('voice-sample-'+key)
                    # The concrete input may already belong to another saved
                    # Story/sample operation. A quote is a ceiling, not proof
                    # that this execution reserved or spent that amount.
                    new_reserved_usd=max(0,(_money(actual['accounting']['total_accounted_usd'])-_money(before['total_accounted_usd']))/1e6)
                finally:client.close()
            from .media import probe
            metadata=probe(temporary)
            if not metadata.get('has_audio') or not float(metadata.get('duration') or 0)>0:raise ProviderError('Провайдер не создал корректный аудиообразец; повторная оплата запрещена.')
            os.replace(temporary,audio)
            if 'path' in actual:actual['path']=str(audio)
            result={'sample_id':key,'audio_url':'/api/voices/samples/'+key+'.wav','sha256':_filehash(audio),
                    'duration':float(metadata['duration']),'provider':request.provider,'model':request.model,'voice':request.voice,
                    'language':request.language,'text':request.text,'pronunciation':document['pronunciation'],'price':price,
                    'actual':actual,'cached':False,'new_reserved_usd':new_reserved_usd,'quality_verified':False}
            atomic_json(manifest,result)
            return result
        finally:temporary.unlink(missing_ok=True)
