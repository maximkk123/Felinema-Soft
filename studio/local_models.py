"""Explicit model installation and offline-only ASR.

Exports never install models. Each installation downloads a pinned repository
revision, verifies published SHA-256 / Git blob hashes, and atomically promotes
an ordinary directory. No credential is needed for these public weights.
"""
from __future__ import annotations

import hashlib
import importlib.util
import json
import os
import shutil
import threading
import uuid
from pathlib import Path

from .providers import ProviderError


_MODELS = {
    'tiny': {'size_mb':79,'quality':'Быстро, базовая точность','repo_id':'Systran/faster-whisper-tiny'},
    'base': {'size_mb':148,'quality':'Баланс скорости и точности','repo_id':'Systran/faster-whisper-base'},
    'small': {'size_mb':487,'quality':'Выше точность, больше памяти и времени','repo_id':'Systran/faster-whisper-small'},
}
_REQUIRED = ('model.bin','config.json','tokenizer.json')
_INSTALL_THREADS: dict[str,threading.Thread] = {}
_LOCK = threading.Lock()


def _root(data_dir):
    return Path(data_dir) / 'models' / 'asr'


def _write(path:Path,value):
    path.parent.mkdir(parents=True,exist_ok=True)
    temp=path.with_name(path.name+'.tmp-'+uuid.uuid4().hex)
    try:
        with temp.open('x',encoding='utf-8') as stream:
            json.dump(value,stream,ensure_ascii=False,allow_nan=False,indent=2)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temp,path)
    finally:
        temp.unlink(missing_ok=True)


def _safe_dir(path):
    path=Path(path).absolute()
    for component in (path,*path.parents):
        if component.is_symlink() or (hasattr(component,'is_junction') and component.is_junction()):
            raise ProviderError('Каталог модели не должен содержать symlink или junction.')
    return path


def validate_model_path(path:Path)->Path:
    path=_safe_dir(path)
    if not path.is_dir():
        raise ProviderError('Локальная модель не установлена. Установите её в Настройки → Локальные модели либо импортируйте SRT/ASS.')
    for file in path.rglob('*'):
        if file.is_symlink() or (hasattr(file,'is_junction') and file.is_junction()):
            raise ProviderError('В каталоге модели обнаружена ссылка вместо обычного файла.')
    for name in _REQUIRED:
        item=path/name
        if not item.is_file() or item.stat().st_size==0:
            raise ProviderError('Неполная модель ASR: отсутствует '+name)
    for name in ('config.json','tokenizer.json'):
        try:
            value=json.loads((path/name).read_text(encoding='utf-8'))
            if not isinstance(value,dict):
                raise ValueError
        except (ValueError,OSError):
            raise ProviderError('Некорректный файл модели '+name) from None
    return path


def model_status(data_dir:Path,size:str):
    if size not in _MODELS:
        raise ProviderError('Поддерживаются модели ASR tiny, base, small.')
    root=_root(data_dir)
    path=root/size
    record_path=root/(size+'.status.json')
    record={}
    if record_path.is_file():
        try:
            record=json.loads(record_path.read_text(encoding='utf-8'))
        except (ValueError,OSError):
            record={'state':'failed','error':'Повреждён журнал установки.'}
    key=str(path.absolute())
    state=record.get('state','not_installed')
    active=key in _INSTALL_THREADS and _INSTALL_THREADS[key].is_alive()
    if state in ('queued','downloading','verifying') and not active:
        state='interrupted'
    installed=False
    if state not in ('interrupted','queued','downloading','verifying','failed'):
        try:
            validate_model_path(path)
            installed=True
            state='installed'
        except ProviderError:
            pass
    return {**_MODELS[size],**record,'id':size,'size':size,'license':'MIT',
            'license_source':'https://huggingface.co/'+_MODELS[size]['repo_id'],
            'path':str(path),'installed':installed,'state':state,
            'runtime_ready':importlib.util.find_spec('faster_whisper') is not None,
            'offline_after_install':True}


def catalog(data_dir:Path):
    return [model_status(data_dir,size) for size in _MODELS]


def start_install(data_dir:Path,size:str,*,explicit=False):
    if not explicit:
        raise ProviderError('Установка весов требует отдельного действия пользователя.')
    if size not in _MODELS:
        raise ProviderError('Неизвестная модель ASR.')
    if importlib.util.find_spec('huggingface_hub') is None:
        raise ProviderError('Для установки модели нужен пакет huggingface-hub; веса ещё не скачаны.')
    root=_root(data_dir)
    _safe_dir(root)
    root.mkdir(parents=True,exist_ok=True)
    key=str((root/size).absolute())
    with _LOCK:
        previous=_INSTALL_THREADS.get(key)
        if previous and previous.is_alive():
            return model_status(data_dir,size)
        if model_status(data_dir,size)['installed']:
            return model_status(data_dir,size)
        _write(root/(size+'.status.json'),{'state':'queued','downloaded_bytes':0,'progress':0})
        thread=threading.Thread(target=_install,args=(Path(data_dir),size),name='asr-install-'+size,daemon=True)
        _INSTALL_THREADS[key]=thread
        thread.start()
    return model_status(data_dir,size)


def _verify_download(path:Path,sibling):
    lfs=getattr(sibling,'lfs',None)
    expected=(getattr(lfs,'sha256',None) or (lfs.get('sha256') if isinstance(lfs,dict) else None)) if lfs else None
    if expected:
        digest=hashlib.sha256()
    else:
        expected=getattr(sibling,'blob_id',None)
        digest=hashlib.sha1()
        digest.update(f'blob {path.stat().st_size}\0'.encode())
    if not expected:
        raise ProviderError('Хранилище не предоставило контрольную сумму '+path.name)
    with path.open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            digest.update(block)
    if digest.hexdigest()!=expected:
        raise ProviderError('Контрольная сумма модели не совпала: '+path.name)


def _install(data_dir:Path,size:str):
    from filelock import FileLock, Timeout
    root=_root(data_dir)
    _safe_dir(root)
    root.mkdir(parents=True,exist_ok=True)
    # A second API process must not mutate another installer's staging files.
    lock=FileLock(str(_safe_dir(root/(size+'.install.lock'))))
    try:
        with lock.acquire(timeout=0):
            _install_locked(data_dir,size)
    except Timeout:
        return


def _install_locked(data_dir:Path,size:str):
    from huggingface_hub import HfApi, hf_hub_download
    root=_root(data_dir)
    status=root/(size+'.status.json')
    staging=_safe_dir(root/('.'+size+'-staging'))
    staging.mkdir(exist_ok=True)
    manifest=_safe_dir(staging/'felinema-install.json')
    completed=0
    try:
        # Resume the same immutable snapshot, even if upstream main changes.
        previous=json.loads(manifest.read_text(encoding='utf-8')) if manifest.is_file() else {}
        if previous and previous.get('repo_id') != _MODELS[size]['repo_id']:
            raise ProviderError('Каталог незавершённой установки относится к другой модели.')
        arguments={'files_metadata':True}
        if previous.get('revision'):
            arguments['revision']=previous['revision']
        info=HfApi().model_info(_MODELS[size]['repo_id'],**arguments)
        revision=info.sha
        if not revision:
            raise ProviderError('Не удалось зафиксировать revision весов.')
        if previous.get('revision') and revision!=previous['revision']:
            raise ProviderError('Revision возобновлённой загрузки изменилась.')
        _write(manifest,{'repo_id':_MODELS[size]['repo_id'],'revision':revision})
        siblings={item.rfilename:item for item in info.siblings}
        names=[name for name in (*_REQUIRED,'vocabulary.txt','vocabulary.json','preprocessor_config.json') if name in siblings]
        if not set(_REQUIRED).issubset(names):
            raise ProviderError('В репозитории модели отсутствуют обязательные файлы.')
        total=sum(getattr(siblings[name],'size',0) or 0 for name in names)
        _write(status,{'state':'downloading','downloaded_bytes':0,'total_bytes':total,'revision':revision,'progress':0})
        for name in names:
            # HF verifies TLS. Pinned revision plus independently verified artifact
            # hashes prevent treating an incomplete/modified download as installed.
            downloaded=_safe_dir(staging/name)
            valid=False
            if downloaded.is_file():
                try:
                    _verify_download(downloaded,siblings[name])
                    valid=True
                except ProviderError:
                    # Remove only our corrupted staging artifact, never a user's model.
                    downloaded.unlink()
            if not valid:
                downloaded=Path(hf_hub_download(repo_id=_MODELS[size]['repo_id'],filename=name,revision=revision,local_dir=staging))
                _safe_dir(downloaded)
                _verify_download(downloaded,siblings[name])
            completed+=downloaded.stat().st_size
            _write(status,{'state':'downloading','downloaded_bytes':completed,'total_bytes':total,'revision':revision,
                           'progress':min(.95,completed/total*.95) if total else 0})
        _write(status,{'state':'verifying','downloaded_bytes':completed,'total_bytes':total,'revision':revision,'progress':.96})
        validate_model_path(staging)
        # Do not overwrite a previously complete model; that would race an export.
        target=root/size
        if target.exists():
            validate_model_path(target)
            shutil.rmtree(staging)
        else:
            os.replace(staging,target)
        _write(status,{'state':'installed','downloaded_bytes':completed,'total_bytes':total,'revision':revision,'progress':1})
    except Exception as exc:
        # Never persist arbitrary HTTP exception strings that could contain tokens.
        error=str(exc) if isinstance(exc,ProviderError) else 'Установка не завершена ('+type(exc).__name__+'). Проверьте подключение и повторите установку.'
        _write(status,{'state':'failed','downloaded_bytes':completed,'error':error,'progress':0,
                       'resumable':True,'revision':locals().get('revision')})
        # Keep verified files and HF partial downloads for an explicit retry.
        # Export still requires a fully verified, atomically promoted target.


def transcribe(audio:Path,model_path:Path,*,language='ru',ctx=None):
    if ctx is not None:
        from .local_asr import transcribe_cached
        return transcribe_cached(audio,model_path,language=language,ctx=ctx)
    model_path=validate_model_path(model_path)
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        raise ProviderError('Локальное ASR требует пакет faster-whisper. Импортируйте SRT/ASS или установите ASR runtime.') from None
    # Passing a validated local directory and local_files_only prevents implicit
    # Hugging Face downloads from the render path.
    model=WhisperModel(str(model_path),device='cpu',compute_type='int8',local_files_only=True,cpu_threads=2,num_workers=1)
    segments,_=model.transcribe(str(audio),language=language or None,vad_filter=True,word_timestamps=True,condition_on_previous_text=False)
    return [{'start':max(0.,float(segment.start)),'end':float(segment.end),'text':segment.text.strip(),
             'words':[{'start':max(0.,float(word.start)),'end':float(word.end),'text':word.word.strip()}
                      for word in (segment.words or []) if word.word.strip() and word.end>max(0,word.start)]}
            for segment in segments if segment.text.strip() and segment.end>max(0,segment.start)]
