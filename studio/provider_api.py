"""Editor provider profiles and explicit, non-billable connection diagnostics."""
from __future__ import annotations

from .processes import run as run_process

import copy
import json
import uuid
from datetime import datetime,timezone
from pathlib import Path
from typing import Literal

import httpx
from fastapi import APIRouter,Body,HTTPException
from pydantic import BaseModel,ConfigDict,Field

from .models import ProjectConfig
from .voice_samples import VoiceSample, VoiceSampleApproval
from .providers import PROVIDERS,ProviderError,connections,get_key,model_catalog,redact


class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid')


class AutomationProfile(Strict):
    execution_mode:Literal['local','hybrid','cloud']='local'
    planner:Literal['local','cloud','api','local_model']='local'
    provider:str=Field(default='openai',max_length=100)
    model:str=Field(default='',max_length=200)
    local_endpoint:str=Field(default='http://127.0.0.1:11434/v1',max_length=500)


class SubtitleProfile(Strict):
    provider:Literal['local','openai','deepgram','assemblyai','elevenlabs']='local'
    cloud_model:str|None=Field(default=None,max_length=200)


class FacelessProfile(Strict):
    text_provider:str=Field(default='openai',max_length=100)
    text_model:str=Field(default='',max_length=200)
    image_provider:str=Field(default='openai',max_length=100)
    image_model:str=Field(default='',max_length=200)
    voice_mode:Literal['own','elevenlabs','openai','flite','none']='none'
    tts_model:str=Field(default='',max_length=200)


class ProfileConfig(Strict):
    automation:AutomationProfile=Field(default_factory=AutomationProfile)
    subtitles:SubtitleProfile=Field(default_factory=SubtitleProfile)
    faceless:FacelessProfile=Field(default_factory=FacelessProfile)


class ProfileCreate(Strict):
    name:str=Field(min_length=1,max_length=120)
    config:ProfileConfig


_BUILTINS=[
 {'id':'local-native','name':'Локально · без облачных AI API','builtin':True,
  'config':ProfileConfig().model_dump()},
 {'id':'openai-story-local-asr','name':'OpenAI · план и локальное ASR','builtin':True,
  'config':ProfileConfig(automation=AutomationProfile(execution_mode='hybrid',planner='cloud',provider='openai',model='gpt-4.1-mini')).model_dump()},
 {'id':'openai-story-whisper','name':'OpenAI · план и Whisper','builtin':True,
  'config':ProfileConfig(automation=AutomationProfile(execution_mode='cloud',planner='cloud',provider='openai',model='gpt-4.1-mini'),
                         subtitles=SubtitleProfile(provider='openai',cloud_model='whisper-1')).model_dump()},
]


def inspect_roles(config:ProjectConfig,kind='automatic'):
    direct_local=config.mode=='general' and kind in ('export','preview')
    roles=[]
    def add(role,provider,model,active,data,implemented=True):
        local=provider in ('local','none','own','flite','native')
        provider_key='openai' if provider=='openai_compatible' else provider
        configured=local or (provider_key in PROVIDERS and bool(get_key(provider_key)))
        roles.append({'role':role,'provider':provider,'model':model,'local':local,'active':active,
                      'configured':configured,'key_required':not local,'key_status':'not_needed' if local else 'configured' if configured else 'missing',
                      'implementation_available':implemented,'data_sent':[] if local else data,
                      'status':'active' if active else 'unused'})
    planning=kind in ('automatic','plan') and config.automation.planner=='cloud' and not direct_local
    add('planner',config.automation.provider if planning else 'local',config.automation.model if planning else 'scene-energy-v1',
        kind in ('automatic','plan'),['Текст задания','ID и границы выбранных фрагментов','Расшифровка выбранных кандидатов'],
        config.automation.provider in ('openai','fal') if planning else True)
    speech=config.subtitles.source=='asr' and (config.subtitles.enabled or config.subtitles.export or config.edits.selection=='speech' or config.edits.remove_pauses or config.mode=='autocut')
    asr='local' if direct_local else config.subtitles.provider
    add('asr',asr,config.subtitles.model_path if asr=='local' else config.subtitles.cloud_model,speech,['Звуковая дорожка исходного материала'],asr in ('local','openai'))
    face=config.faceless
    add('faceless_script',face.text_provider,face.text_model,config.mode=='faceless' and face.script_mode=='generate',['Тема','Исходный сценарий'],False)
    add('faceless_images',face.image_provider,face.image_model,config.mode=='faceless' and face.image_mode in ('generate','mixed'),['Описание сцены','Выбранные референсы'],False)
    add('faceless_voice',face.voice_mode,face.tts_model,config.mode=='faceless' and face.voice_mode not in ('none','own'),['Текст озвучки'],face.voice_mode in ('none','own','flite'))
    add('renderer','native','ffmpeg',kind!='plan',[])
    return {'roles':roles,'paid_approval_granted':False,'direct_general_local':direct_local}


def test_connection(provider:str,*,remote=False,transport=None):
    if provider not in PROVIDERS:
        raise ProviderError('Неизвестный провайдер.')
    status=next(item for item in connections() if item['provider']==provider)
    result={'provider':provider,'configured':status['configured'],'check':'configuration',
            'remote_checked':False,'remote_verified':False,'paid_calls':0,
            'models':[m for m in model_catalog() if m['provider']==provider],
            'message':'Проверено наличие ключа и локальная схема адаптера; доступ к аккаунту не проверялся.'}
    if not remote:
        return result
    key=get_key(provider)
    if not key:
        raise ProviderError('Ключ выбранного провайдера не настроен.')
    if provider=='openai':
        url='https://api.openai.com/v1/models';headers={'Authorization':'Bearer '+key}
    elif provider=='elevenlabs':
        url='https://api.elevenlabs.io/v1/voices';headers={'xi-api-key':key}
    else:
        result['message']='Для этого адаптера безопасная бесплатная проверка аккаунта не реализована; запрос не отправлен.'
        return result
    try:
        with httpx.Client(transport=transport,timeout=20,follow_redirects=False) as client:
            response=client.get(url,headers=headers)
        if response.is_redirect or response.status_code>=400:
            raise ProviderError('Проверка аккаунта завершилась HTTP '+str(response.status_code)+'. Тело ответа не записывается.')
        data=response.json()
        items=data.get('data' if provider=='openai' else 'voices')
        if not isinstance(items,list):
            raise ValueError
        public=[{'id':str(item.get('id' if provider=='openai' else 'voice_id',''))[:200],
                 'name':str(item.get('name',item.get('id','')))[:200]} for item in items if isinstance(item,dict)]
    except httpx.HTTPError:
        raise ProviderError('Сетевая проверка аккаунта не завершена. Запрос генерации не выполнялся.') from None
    except ValueError:
        raise ProviderError('Провайдер вернул неизвестный формат каталога.') from None
    result.update(check='read_only_account_catalog',remote_checked=True,remote_verified=True,
                  **{'available_models' if provider=='openai' else 'available_voices':redact(public,secrets=(key,))},
                  message='Прочитан каталог аккаунта. Генерация и качество результата этим не проверялись.')
    return result


def create_router(directory:Path,store):
    router=APIRouter(prefix='/api')
    with store.connection(write=True) as db:
        db.execute('CREATE TABLE IF NOT EXISTS provider_profiles(id TEXT PRIMARY KEY,name TEXT NOT NULL,config TEXT NOT NULL,updated TEXT NOT NULL)')

    def profiles():
        with store.connection() as db:
            rows=db.execute('SELECT * FROM provider_profiles ORDER BY updated DESC').fetchall()
        return copy.deepcopy(_BUILTINS)+[{'id':row['id'],'name':row['name'],'config':json.loads(row['config']),'updated':row['updated'],'builtin':False} for row in rows]

    @router.get('/provider-profiles')
    def list_profiles():
        return profiles()

    @router.post('/provider-profiles')
    def save_profile(payload:ProfileCreate):
        name=payload.name.strip()
        if not name:
            raise ValueError('Укажите название профиля.')
        ident=uuid.uuid4().hex
        item={'id':ident,'name':name,'config':payload.config.model_dump(),'updated':datetime.now(timezone.utc).isoformat(),'builtin':False}
        with store.connection(write=True) as db:
            db.execute('INSERT INTO provider_profiles VALUES(?,?,?,?)',(ident,name,json.dumps(item['config'],ensure_ascii=False),item['updated']))
        return item

    @router.delete('/provider-profiles/{ident}')
    def delete_profile(ident:str):
        if any(item['id']==ident for item in _BUILTINS):
            raise HTTPException(409,'Встроенный профиль нельзя удалить.')
        with store.connection(write=True) as db:
            if not db.execute('DELETE FROM provider_profiles WHERE id=?',(ident,)).rowcount:
                raise HTTPException(404,'Профиль не найден.')
        return {'ok':True}

    @router.post('/provider-profiles/{ident}/apply')
    def apply_profile(ident:str,payload:dict=Body(...)):
        selected=next((item for item in profiles() if item['id']==ident),None)
        if selected is None:
            raise HTTPException(404,'Профиль не найден.')
        config=ProjectConfig.model_validate(payload.get('config',payload)).model_dump()
        for section,values in selected['config'].items():
            config[section].update(values)
        config['automation'].update(approved=False,approved_estimate_usd=0)
        config['subtitles'].update(approved=False,estimate_usd=0)
        config['faceless']['approved']=False
        return ProjectConfig.model_validate(config).model_dump()

    @router.post('/provider-roles/inspect')
    def roles(payload:dict=Body(...)):
        config=ProjectConfig.model_validate(payload.get('config',payload))
        return inspect_roles(config,payload.get('kind','automatic'))

    @router.post('/providers/{provider}/test')
    def connection_test(provider:str,payload:dict=Body(default={})):
        if set(payload)-{'remote'} or ('remote' in payload and not isinstance(payload['remote'],bool)):
            raise ValueError('Параметры проверки: remote=true/false.')
        return test_connection(provider,remote=payload.get('remote',False))


    @router.get('/provider-services')
    def services():
        from .providers import service_catalog
        return service_catalog(directory)

    @router.post('/provider-prices/refresh')
    def refresh_prices(payload:dict=Body(default={})):
        from .providers import refresh_price_sources
        if set(payload)-{'provider'}:raise ValueError('Неизвестный параметр обновления цен.')
        return refresh_price_sources(directory,provider=payload.get('provider'))

    @router.get('/languages')
    def languages(q:str=''):
        from .languages import language_catalog
        return language_catalog(q)

    @router.get('/voices')
    def voices(provider:str='local',language:str|None=None):
        from .languages import voice_catalog
        return voice_catalog(provider,language)

    @router.post('/voices/preview')
    def preview_voice(payload:dict=Body(...)):
        import hashlib,subprocess,os
        from .languages import validate_voice,espeak_executable,espeak_invocation
        from .system_voices import espeak_text_input,write_streamed_wave
        from .media import probe
        if set(payload)-{'provider','language','voice','text'}:raise ValueError('Неизвестный параметр образца голоса.')
        if payload.get('provider','local')!='local':
            raise ProviderError('Этот образец использует только локальный голос. Платная проверка требует отдельного бюджета и явного разрешения.')
        text=payload.get('text','')
        if not isinstance(text,str) or not text.strip() or len(text)>400:
            raise ValueError('Введите текст образца на выбранном языке: 1..400 символов.')
        language=payload.get('language','ru');voice=payload.get('voice',language)
        compatibility=validate_voice('local','system',language,voice)
        executable=str(Path(espeak_executable()).resolve())
        engine=Path(executable).stat()
        digest=hashlib.sha256(json.dumps([text,language,compatibility['voice'],executable,engine.st_size,engine.st_mtime_ns],ensure_ascii=False).encode()).hexdigest()
        root=Path(directory)/'voice-previews';root.mkdir(parents=True,exist_ok=True)
        output=root/(digest+'.wav');cached=output.is_file() and not output.is_symlink()
        if not cached:
            temporary=root/('preview-'+uuid.uuid4().hex+'.wav')
            try:
                command,cwd=espeak_invocation(executable)
                spoken=run_process([*command,'-b','1','-v',compatibility['voice'],'-s','165','--stdin','--stdout'],cwd=cwd,input=espeak_text_input(text),capture_output=True,timeout=30,check=True)
                write_streamed_wave(temporary,spoken.stdout)
                metadata=probe(temporary)
                if not metadata.get('has_audio') or not float(metadata.get('duration') or 0)>0:raise ProviderError('Локальный движок не создал корректный аудиообразец.')
                os.replace(temporary,output)
            except (OSError,subprocess.SubprocessError):
                raise ProviderError('Не удалось создать локальный образец. Проверьте установленный eSpeak NG и выбранный голос.') from None
            finally:temporary.unlink(missing_ok=True)
        metadata=probe(output)
        return {'audio_url':'/api/voices/preview/'+digest+'.wav','duration':float(metadata['duration']),'api_cost_usd':0,
                'provider':'local','voice':compatibility['voice'],'language':language,'cached':cached,'text':text,'quality_verified':False}

    @router.get('/voices/preview/{filename}')
    def preview_audio(filename:str):
        import re
        from fastapi.responses import FileResponse
        from .paths import contained_file
        if not re.fullmatch(r'[a-f0-9]{64}\.wav',filename):raise HTTPException(404,'Образец не найден.')
        return FileResponse(contained_file(Path(directory)/'voice-previews',filename),media_type='audio/wav',filename=filename)

    @router.post('/voices/samples/quote')
    def voice_sample_quote(payload:VoiceSample):
        from .voice_samples import quote_sample
        return quote_sample(directory,payload)

    @router.post('/voices/samples/run')
    def voice_sample_run(payload:VoiceSampleApproval):
        from .voice_samples import execute_sample
        return execute_sample(directory,payload)

    @router.get('/voices/samples/{filename}')
    def voice_sample_audio(filename:str):
        import re
        from fastapi.responses import FileResponse
        from .paths import contained_file
        if not re.fullmatch(r'[a-f0-9]{64}\.wav',filename):raise HTTPException(404,'Образец не найден.')
        return FileResponse(contained_file(Path(directory)/'voice-samples',filename),media_type='audio/wav',filename=filename)

    @router.post('/local-llm/test')
    def local_model(payload:dict=Body(...)):
        from .cloud import local_llm_status
        if set(payload)-{'endpoint','model'}:raise ValueError('Неизвестный параметр локальной модели.')
        return local_llm_status(payload.get('endpoint','http://127.0.0.1:11434/v1'),payload.get('model'))

    @router.post('/budget/calculate')
    def budget_calculate(payload:dict=Body(...)):
        from .budget import calculate_budget
        return calculate_budget(payload,data_dir=directory)

    @router.post('/budget/projection')
    def budget_projection(payload:dict=Body(...)):
        from .budget import project_budget
        if set(payload)-{'scenario','months'}:raise ValueError('Неизвестный параметр проекции бюджета.')
        return project_budget(payload.get('scenario'),months=payload.get('months',2),data_dir=directory)

    @router.post('/budget/alternatives')
    def budget_options(payload:dict=Body(...)):
        from .budget import economical_alternatives
        return economical_alternatives(payload,data_dir=directory)

    @router.get('/budget/scenarios')
    def scenarios():
        return store.setting('budget_scenarios',[])

    @router.post('/budget/marginal')
    def marginal(payload:dict=Body(...)):
        from .budget import marginal_budget
        return marginal_budget(payload.get('scenario'),payload.get('channel_id'),data_dir=directory)

    @router.post('/budget/scenarios')
    def save_scenario(payload:dict=Body(...)):
        from .budget import BudgetScenario,calculate_budget
        scenario=BudgetScenario.model_validate(payload.get('scenario'))
        name=payload.get('name','Бюджетный сценарий')
        if not isinstance(name,str) or not name.strip() or len(name)>200:raise ValueError('Некорректное имя сценария.')
        calculation=calculate_budget(scenario,data_dir=directory)
        value={'id':uuid.uuid4().hex,'name':name.strip(),'created':datetime.now(timezone.utc).isoformat(),'scenario':scenario.model_dump(mode='json'),'calculation':calculation}
        # Settings use a transaction; immutable versions never replace a course baseline.
        with store.connection(write=True) as db:
            row=db.execute('SELECT value FROM settings WHERE name=?',('budget_scenarios',)).fetchone()
            existing=json.loads(row['value']) if row else []
            existing.append(value)
            if len(existing)>500:raise ValueError('Сохранено 500 сценариев; удалите ненужные версии перед добавлением.')
            db.execute('INSERT INTO settings(name,value) VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value',('budget_scenarios',json.dumps(existing,ensure_ascii=False,allow_nan=False)))
        return value

    @router.get('/budget/scenarios/{ident}/export')
    def export_scenario(ident:str,format:str='json'):
        from fastapi.responses import Response
        import csv,io
        value=next((item for item in scenarios() if item['id']==ident),None)
        if value is None:raise HTTPException(404,'Бюджетный сценарий не найден.')
        if format=='json':return Response(json.dumps(value,ensure_ascii=False,indent=2),media_type='application/json',headers={'Content-Disposition':'attachment; filename=budget-'+ident+'.json'})
        if format!='csv':raise ValueError('Формат экспорта: json/csv.')
        output=io.StringIO();writer=csv.writer(output);writer.writerow(['channel','format','stage','model','monthly_units','expected_usd','price_status'])
        for channel in value['calculation']['channels']:
            for plan in channel['formats']:
                for stage in plan['monthly_stages']:
                    writer.writerow([channel['channel_id'],plan['id'],stage['stage'],stage.get('model'),stage.get('monthly_units'),stage.get('monthly_expected_usd'),stage.get('price_status')])
        return Response('\ufeff'+output.getvalue(),media_type='text/csv',headers={'Content-Disposition':'attachment; filename=budget-'+ident+'.csv'})

    return router
