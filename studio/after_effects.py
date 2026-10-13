"""An explicit After Effects handoff, without pretending native effects are AE plugins.

The portable JSX imports a verified, flattened native render and retains the
original timeline as JSON. Rendering a prepared AEP needs installed Adobe tools.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import shutil
import threading
import uuid
from pathlib import Path

from fastapi import APIRouter,Body,HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel,ConfigDict,Field

from .media import verify_video
from .paths import contained_file
from .runtime import JobContext,Cancelled,atomic_json,ffmpeg


_RUNS:dict[str,tuple[threading.Thread,threading.Event]]={}
_LOCK=threading.Lock()


class RendererSettings(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    afterfx:str=''
    aerender:str=''
    template:str=''
    template_comp:str=Field(default='',max_length=200)
    placeholder_layer:str=Field(default='FELINEMA_EDIT',max_length=200)
    required_effects:list[str]=Field(default_factory=list,max_length=100)
    minimum_ae_version:str=Field(default='',max_length=30)
    allow_template_resize:bool=False
    timeout:float|None=Field(default=None,ge=1,le=86400)
    output_module:str=Field(default='',max_length=200)


def _regular(path:Path):
    return path.is_file() and not path.is_symlink() and not (hasattr(path,'is_junction') and path.is_junction())


def _configured_file(value,suffix=None,names=()):
    if not value:
        return None
    path=Path(value).expanduser()
    if not path.is_absolute() or not _regular(path):
        raise ValueError('Укажите существующий абсолютный путь к обычному файлу без символических ссылок.')
    for parent in path.parents:
        if parent.is_symlink() or (hasattr(parent,'is_junction') and parent.is_junction()):
            raise ValueError('Путь к Adobe/template не должен проходить через symlink/junction.')
    if suffix and path.suffix.lower()!=suffix:
        raise ValueError('Ожидается файл '+suffix)
    if names and path.name.lower() not in names:
        raise ValueError('Выбранный исполняемый файл не является '+', '.join(names))
    return path


def diagnose(settings:RendererSettings|dict|None=None):
    settings=settings if isinstance(settings,RendererSettings) else RendererSettings.model_validate(settings or {})
    errors=[]
    files={}
    for key,suffix,names in [('afterfx',None,('afterfx.exe','afterfx','after effects')),
                             ('aerender',None,('aerender.exe','aerender')),
                             ('template','.aep',())]:
        try:
            path=_configured_file(getattr(settings,key),suffix,names)
            files[key]={'configured':bool(path),'exists':bool(path)}
        except ValueError as exc:
            files[key]={'configured':bool(getattr(settings,key)),'exists':False}
            errors.append(key+': '+str(exc))
    supported=platform.system() in ('Windows','Darwin')
    if not supported:
        errors.append('After Effects не поддерживается на этой Linux-машине. JSX можно перенести на Windows/macOS с установленным Adobe.')
    return {'platform':platform.system(),'platform_supported':supported,'bridge_export_available':True,
            'render_available':supported and files['aerender']['exists'] and files['template']['exists'] and not errors,
            'files':files,'errors':errors,'plugins_checked':False,'version_checked':False,
            'required_effects':settings.required_effects,'minimum_ae_version':settings.minimum_ae_version,
            'windows_execution_verified':False,
            'limitations':['Экспорт JSX содержит готовый native-слой и исходный timeline JSON; FFmpeg-эффекты не превращаются в редактируемые Adobe-плагины.',
                           'Проверка версий Adobe, сторонних plugins и автоматическая подстановка в произвольный шаблон не выполнены.']}


def build_jsx(*,name:str,width:int,height:int,fps:float,duration:float):
    if not (isinstance(width,int) and isinstance(height,int) and 2<=width<=8192 and 2<=height<=8192):
        raise ValueError('Некорректный размер композиции.')
    if not all(math.isfinite(x) for x in (fps,duration)) or not (1<=fps<=120 and 0<duration<=86400):
        raise ValueError('Некорректные FPS или длительность композиции.')
    # JSON escapes quotes, slashes, controls and non-ASCII; no interpolation of
    # a user-supplied path into executable ExtendScript source.
    spec=json.dumps({'name':name[:200],'width':width,'height':height,'fps':fps,'duration':duration},ensure_ascii=True,allow_nan=False)
    return '''// Felinema: portable handoff of a verified native render.
// Run via After Effects > File > Scripts > Run Script File.
// Existing project and original media are preserved; save the project yourself.
(function () {
    var spec = '''+spec+''';
    var home = new File($.fileName).parent;
    var media = new File(home.fsName + "/native.mp4");
    if (!media.exists) { throw new Error("native.mp4 missing beside the JSX"); }
    app.beginUndoGroup("Felinema import");
    try {
        if (!app.project) { app.newProject(); }
        var folder = app.project.items.addFolder("Felinema - " + spec.name);
        var footage = app.project.importFile(new ImportOptions(media));
        footage.parentFolder = folder;
        var comp = app.project.items.addComp(spec.name, spec.width, spec.height, 1, spec.duration, spec.fps);
        comp.parentFolder = folder;
        var layer = comp.layers.add(footage);
        layer.name = "FELINEMA_EDIT";
        layer.startTime = 0;
        layer.inPoint = 0;
        layer.outPoint = spec.duration;
        comp.openInViewer();
    } finally {
        app.endUndoGroup();
    }
})();
'''


def _digest(path):
    value=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            value.update(block)
    return value.hexdigest()


def export_bridge(directory:Path,store,job_id:str):
    job=store.job(job_id)
    if job['status']!='completed' or not (job.get('result') or {}).get('output'):
        raise ValueError('Для After Effects нужен завершённый и проверенный native MP4, а не plan-job.')
    output=job['result']['output']
    job_root=Path(directory)/'jobs'/job_id
    source=contained_file(job_root,output)
    metadata=verify_video(source)
    target=Path(directory)/'after-effects'/job_id
    target.mkdir(parents=True,exist_ok=True)
    rendered=target/'native.mp4'
    # Copy into the bridge; never move/delete/rewrite original media or native output.
    temp=target/('native.'+uuid.uuid4().hex+'.partial')
    try:
        shutil.copyfile(source,temp)
        if _digest(temp)!=_digest(source):
            raise ValueError('Не совпала контрольная сумма копии native-ролика.')
        os.replace(temp,rendered)
    finally:
        temp.unlink(missing_ok=True)
    fps=(job.get('config') or {}).get('fps',24)
    name=(job.get('config') or {}).get('name') or (job.get('config') or {}).get('title') or 'Felinema'
    jsx=build_jsx(name=name,width=int(metadata['width']),height=int(metadata['height']),fps=float(fps),duration=float(metadata['duration']))
    (target/'Felinema-import.jsx').write_text(jsx,encoding='utf-8')
    timeline=contained_file(job_root,'timeline.json')
    shutil.copyfile(timeline,target/'timeline.json')
    manifest={'job_id':job_id,'native_sha256':_digest(rendered),'media':metadata,'handoff':'flattened_native_layer',
              'sources_preserved':True,'ae_execution_verified':False,
              'files':['Felinema-import.jsx','native.mp4','timeline.json','bridge.json'],
              'instructions':'Скопируйте весь каталог на Windows/macOS, откройте JSX через File → Scripts → Run Script File. Сохраните AEP вручную перед запуском aerender.'}
    atomic_json(target/'bridge.json',manifest)
    return {**manifest,'downloads':{name:f'/api/after-effects/{job_id}/files/{name}' for name in manifest['files']}}


def _state(directory,run_id):
    file=contained_file(Path(directory)/'after-effects-runs',run_id+'/status.json')
    state=json.loads(file.read_text(encoding='utf-8'))
    key=str(file.parent)
    if state['status'] in ('queued','running') and (key not in _RUNS or not _RUNS[key][0].is_alive()):
        state.update(status='interrupted',stage='interrupted',error='Процесс приложения завершился во время Adobe-render; файл не объявлен готовым.')
        atomic_json(file,state)
    return state


def start_render(directory:Path,store,job_id:str,settings:RendererSettings,*,approved=False,template_prepared=False):
    if approved is not True or template_prepared is not True:
        raise ValueError('Подтвердите запуск установленного Adobe и что AEP уже подготовлен с экспортированным native.mp4.')
    report=diagnose(settings)
    if not report['render_available']:
        raise ValueError(' '.join(report['errors']) or 'Укажите aerender и подготовленный AEP-шаблон.')
    if settings.required_effects or settings.minimum_ae_version:
        raise ValueError('Автоматическая проверка требований к Adobe-плагинам/версии не реализована; выполните диагностику в Adobe перед рендером.')
    job=store.job(job_id)
    if job['status']!='completed':
        raise ValueError('Исходный native-job ещё не завершён.')
    run_id=uuid.uuid4().hex
    root=Path(directory)/'after-effects-runs'/run_id
    root.mkdir(parents=True)
    state={'run_id':run_id,'job_id':job_id,'status':'queued','stage':'queued','progress':None,
           'output':None,'error':None,'events':[],'adobe_execution_verified':False}
    atomic_json(root/'status.json',state)
    stop=threading.Event()
    def work():
        def progress(value,stage,message=''):
            state.update(stage=stage)
            if message:
                state['events']=(state['events']+[{'stage':stage,'message':message}])[-200:]
            atomic_json(root/'status.json',state)
        ctx=JobContext(Path(directory),run_id,store.asset,stop.is_set,progress)
        try:
            state.update(status='running',stage='adobe_render')
            atomic_json(root/'status.json',state)
            intermediate=root/'adobe.partial.mov'
            command=[settings.aerender,'-project',settings.template,'-output',str(intermediate)]
            if settings.template_comp:
                command+=['-comp',settings.template_comp]
            if settings.output_module:
                command+=['-OMtemplate',settings.output_module]
            result=ctx.run(command,timeout=settings.timeout)
            (root/'aerender.log').write_bytes(result.stdout+result.stderr)
            if not intermediate.is_file():
                raise ValueError('aerender завершился без выходного видео.')
            verify_video(intermediate,ctx=ctx)
            partial=root/'output.partial.mp4'
            ctx.progress(0,'encode','Перекодирование результата Adobe в MP4')
            ctx.run([ffmpeg(),'-y','-hide_banner','-loglevel','error','-i',str(intermediate),'-c:v','libx264','-preset','veryfast',
                     '-crf','17','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart',str(partial)])
            verification=verify_video(partial,ctx=ctx)
            ctx.check_cancel()
            os.replace(partial,root/'output.mp4')
            atomic_json(root/'verification.json',verification)
            state.update(status='completed',stage='completed',progress=1,output='output.mp4',adobe_execution_verified=True,
                         output_url=f'/api/after-effects/automatic/{job_id}/{run_id}/output.mp4')
        except Cancelled:
            state.update(status='cancelled',stage='cancelled',error='Adobe-render отменён; исходники сохранены.')
        except Exception as exc:
            from .runtime import redact
            state.update(status='failed',stage='failed',error=redact(str(exc))[:2000])
        finally:
            atomic_json(root/'status.json',state)
    with _LOCK:
        if any(thread.is_alive() and key.startswith(str(Path(directory)/'after-effects-runs')) for key,(thread,event) in _RUNS.items()):
            shutil.rmtree(root)
            raise ValueError('Для этого хранилища Adobe-render уже выполняется.')
        thread=threading.Thread(target=work,name='felinema-aerender-'+run_id,daemon=True)
        _RUNS[str(root)]=(thread,stop)
        thread.start()
    return state


def create_router(directory:Path,store):
    router=APIRouter(prefix='/api/after-effects')
    @router.get('/status')
    def status():
        return diagnose(store.setting('after_effects',{}))

    @router.post('/diagnose')
    def diagnostic(payload:dict=Body(default={})):
        settings=RendererSettings.model_validate(payload.get('settings',payload))
        return diagnose(settings)

    @router.post('/export')
    def export(payload:dict=Body(...)):
        if not isinstance(payload.get('job_id'),str):
            raise ValueError('Укажите job_id завершённого native-видео.')
        return export_bridge(directory,store,payload['job_id'])

    @router.get('/{job_id}/files/{filename}')
    def download(job_id:str,filename:str):
        store.job(job_id)
        if filename not in {'Felinema-import.jsx','native.mp4','timeline.json','bridge.json'}:
            raise HTTPException(404,'Артефакт моста не найден.')
        return FileResponse(contained_file(Path(directory)/'after-effects'/job_id,filename),filename=filename)

    @router.post('/render')
    def render(payload:dict=Body(...)):
        settings=RendererSettings.model_validate(payload.get('settings',{}))
        return start_render(directory,store,payload.get('job_id',''),settings,approved=payload.get('approved') is True,template_prepared=payload.get('template_prepared') is True)

    @router.get('/render/{run_id}')
    def render_status(run_id:str):
        return _state(directory,run_id)

    @router.post('/automatic')
    def automatic(payload:dict=Body(...)):
        # No fictional all-in-one workflow for uninspected Adobe templates.
        raise HTTPException(501,'Автоматическая подготовка произвольного Adobe-шаблона не реализована. Экспортируйте JSX, подготовьте AEP и запустите /render с явным подтверждением.')

    @router.get('/automatic/{job_id}')
    def automatic_status(job_id:str):
        store.job(job_id)
        root=Path(directory)/'after-effects-runs'
        runs=[]
        if root.is_dir():
            for item in root.iterdir():
                if item.is_dir() and not item.is_symlink() and (item/'status.json').is_file():
                    value=_state(directory,item.name)
                    if value['job_id']==job_id:
                        runs.append(value)
        return {'job_id':job_id,'runs':runs,'automatic_template_preparation':False}

    @router.post('/automatic/{job_id}/cancel')
    def cancel(job_id:str):
        store.job(job_id)
        result=[]
        for key,(thread,event) in list(_RUNS.items()):
            if key.startswith(str(Path(directory)/'after-effects-runs')) and thread.is_alive():
                state=json.loads((Path(key)/'status.json').read_text(encoding='utf-8'))
                if state['job_id']==job_id:
                    event.set();result.append(state['run_id'])
        return {'cancel_requested':result,'original_files_preserved':True}

    @router.get('/automatic/{job_id}/{run_id}/{filename}')
    def automatic_download(job_id:str,run_id:str,filename:str):
        store.job(job_id)
        state=_state(directory,run_id)
        if state['job_id']!=job_id or filename not in {'output.mp4','verification.json','aerender.log','status.json'}:
            raise HTTPException(404,'Артефакт не найден.')
        if filename=='output.mp4' and state['status']!='completed':
            raise HTTPException(409,'Результат Adobe ещё не прошёл проверку.')
        return FileResponse(contained_file(Path(directory)/'after-effects-runs',run_id+'/'+filename),filename=filename)
    return router
