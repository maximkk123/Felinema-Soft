"""Portable extension of native revision ZIPs for completed standalone Story.

External bytes are never an authority to spend, publish, execute foreign jobs,
or certify factual/human review. Unsupported provenance fails before promotion.
"""
from __future__ import annotations

from contextlib import ExitStack
import hashlib
import json
from pathlib import Path
import re
import shutil
import stat
import tempfile
import uuid
import zipfile

from pydantic import Field

from .paths import contained_file
from .runtime import JobContext,atomic_json
from .store import Conflict,encoded,timestamp
from .story_reference_archives import (Strict,Blob,MAX_BYTES,MAX_MANIFEST,SHA,
    _json,_copy_new,_lock,ArchiveRequest,export_archive,inspect_archive,import_archive)
from .story_reference_analysis import file_hash,digest

NATIVE_FILE=re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,180}$')
CACHE_DIR=re.compile(r'^(?:image|motion|voice|voice/phrase-cache|hook-voice|hook-voice/phrase-cache|prepared-script|thumbnail-source|stages/[a-z][a-z0-9_-]{0,70})/[a-f0-9]{64}$')
SUFFIXES={'.json','.mp4','.wav','.png','.jpg','.srt','.vtt','.ass','.diff','.ffconcat'}


class ExportRequest(Strict):
    include_reference_sources: bool=Field(default=False,strict=True)


class NativeFile(Blob):
    name: str=Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,180}$')
    original_sha256: str=Field(pattern=SHA)


class CacheEntry(Strict):
    directory: str
    manifest: dict
    files: dict[str,Blob]
    original_manifest_sha256: str=Field(pattern=SHA)


class Portable(Strict):
    version: int=Field(ge=1,le=1,strict=True)
    authentication: str=Field(pattern=r'^external_history_not_authenticated$')
    source_completion_sha256: str=Field(pattern=SHA)
    cache: list[CacheEntry]=Field(min_length=1,max_length=10000)
    reference_archive: Blob | None=None
    digest: str=Field(pattern=SHA)


class RevisionManifest(Strict):
    job_id: str=Field(pattern=r'^[a-f0-9]{32}$')
    revision: int=Field(ge=0,le=0,strict=True)
    files: list[NativeFile]=Field(min_length=1,max_length=2000)
    portable: Portable


def _supported(value):
    """Do not silently discard a reference, permission or proof we cannot move."""
    from autotube.models import StoryConfig
    config=StoryConfig.model_validate(value['config'])
    context=value.get('execution_context',{})
    safe_context={'publish_policy','story_rebuild_source_job_id','pipeline_frozen','story_archive_import'}
    if set(value)!={'id','mode','kind','revision','config','execution_context'}:
        raise ValueError('Неизвестный контракт исходного задания архива.')
    if value.get('mode')!='story' or config.mode!='story' or config.channel_id or config.episode_id or set(context)-safe_context:
        raise ValueError('Перенос пока поддерживает отдельный Story без AutoTube/factual execution context. Исходное задание сохранено; sealed episode/ledger перенос ещё не реализован.')
    if ('publish_policy' in context and context['publish_policy']!='never') or ('pipeline_frozen' in context and type(context['pipeline_frozen']) is not bool):
        raise ValueError('Архив не переносит полномочия выполнения или публикации.')
    if value.get('revision',0)!=0:
        raise ValueError('Перенос редактировавшейся истории задания ещё не реализован; исходный архив версий сохранён.')
    def assets(item):
        if isinstance(item,dict):
            return any((key.endswith('asset_id') or key.endswith('asset_ids')) and bool(child) or assets(child) for key,child in item.items())
        return isinstance(item,list) and any(assets(child) for child in item)
    if assets(value['config']):
        raise ValueError('Перенос внешних image/audio/font/world assets требует отдельной карты ID; этот архив не обнуляет их настройки.')
    if any(block.visual_review for block in config.story_blocks):
        raise ValueError('Перенос прежней ручной проверки C2.9 ещё не реализован; её подтверждение не удаляется и не подделывается.')
    if config.animation_provider=='local' or config.image_provider=='local' or config.local_model_dir or config.local_python:
        raise ValueError('Перенос локальных model identity/weight paths ещё не реализован; повторный инференс не запускается.')
    return config


def _transform(value,cache_root,job_root,*,decode=False):
    if isinstance(value,dict):
        for key,child in value.items():
            if key.casefold() in {'api_key','password','secret','authorization','access_token','refresh_token'} and child:
                raise ValueError('Настройки с секретами не включаются в переносимый архив.')
        return {key:_transform(child,cache_root,job_root,decode=decode) for key,child in value.items()}
    if isinstance(value,list):return [_transform(child,cache_root,job_root,decode=decode) for child in value]
    if not isinstance(value,str):return value
    roots={'felinema-cache:/':Path(cache_root).absolute(),'felinema-job:/':Path(job_root).absolute()}
    if decode:
        for prefix,root in roots.items():
            if value.startswith(prefix):
                return str(contained_file(root,value[len(prefix):],required=False))
        # Structured operational paths must be a whole token, never interpolated
        # shell/concat text. Such documents are kept as inert exported evidence.
        return value
    for prefix,root in roots.items():
        if value.startswith(str(root)+'/'):
            relative=Path(value).relative_to(root).as_posix()
            contained_file(root,relative,required=False)
            return prefix+relative
    if str(Path(cache_root).absolute().parents[1]) in value:
        raise ValueError('Документ содержит непереносимый локальный путь вне точной карты материалов.')
    return value


def _raw(value):
    return json.dumps(value,ensure_ascii=False,indent=2,allow_nan=False).encode()+b'\n'


def _portable_digest(value):
    copy={**value,'portable':{key:item for key,item in value['portable'].items() if key!='digest'}}
    return digest(copy)


def _write_verified(archive,name,path,expected):
    checksum=hashlib.sha256();size=0
    with Path(path).open('rb') as source,archive.open(name,'w',force_zip64=True) as output:
        while chunk:=source.read(1024*1024):
            checksum.update(chunk);size+=len(chunk)
            if size>MAX_BYTES:raise ValueError('Материал вырос во время переноса.')
            output.write(chunk)
    if checksum.hexdigest()!=expected:raise ValueError('Материал изменился во время переноса.')


def export_job(store,ident,request:ExportRequest):
    from .job_revisions import _edit_lock
    from autotube.story import _restore_completed_story
    directory=store.directory;job=store.job(ident);root=directory/'jobs'/ident
    source={key:job[key] for key in ('id','mode','kind','revision','config','execution_context')}
    config=_supported(source)
    if job['status']!='completed':raise Conflict('Для переносимого архива нужен завершённый Story.')
    with _edit_lock(root):
        completed=_restore_completed_story(config,root,JobContext(directory,ident,store.asset,lambda:False,lambda *_:None))
        if completed is None:raise ValueError('Нет проверенного completion исходного Story.')
        try:receipt=_json(contained_file(root,'cache-inputs.json').read_bytes())
        except FileNotFoundError:raise ValueError('В старом результате нет точного списка cache inputs. Сначала выполните обычную cache-only пересборку в новое задание; генерация не нужна.') from None
        if receipt.get('schema_version')!=1 or receipt.get('scope')!='exact_native_story_cache_dependencies':raise ValueError('Версия cache receipt не поддерживается.')
        canonical={key:value for key,value in receipt.items() if key!='digest'}
        if hashlib.sha256(json.dumps(canonical,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()!=receipt['digest']:raise ValueError('Cache receipt повреждён.')
        contents={};files=[];blobs={};entries=[]
        for row in receipt['entries']:
            relative=row['directory']
            if not CACHE_DIR.fullmatch(relative):raise ValueError('Неизвестная native cache directory; перенос не угадывает её смысл.')
            folder=contained_file(directory/'cache/story',relative+'/manifest.json').parent
            manifest=folder/'manifest.json'
            if file_hash(manifest)!=row['manifest_sha256']:raise ValueError('Native cache manifest изменился после рендера.')
            original=_json(manifest.read_bytes())
            if original['files']!={name:part['sha256'] for name,part in row['files'].items()}:raise ValueError('Cache receipt не совпадает с native manifest.')
            for name,part in row['files'].items():
                path=contained_file(folder,name)
                if not NATIVE_FILE.fullmatch(name) or path.stat().st_size!=part['bytes'] or file_hash(path)!=part['sha256']:raise ValueError('Материал native cache изменился после рендера.')
                if path.suffix=='.json':
                    if path.stat().st_size>MAX_MANIFEST:raise ValueError('Cache JSON превышает предел документа.')
                    data=_json(path.read_bytes())
                    if _transform(data,directory/'cache/story',root)!=data:
                        raise ValueError('Этот cache result содержит локальные пути и требует отдельной миграции; он не экспортирован частично.')
                blobs[part['sha256']]=path
            entries.append({'directory':relative,'manifest':_transform(original,directory/'cache/story',root),'files':row['files'],'original_manifest_sha256':row['manifest_sha256']})
        source_completion=_json((root/'completion.json').read_bytes())
        names=set(source_completion['files'])|{'completion.json'}
        for name in sorted(names):
            if not NATIVE_FILE.fullmatch(name) or Path(name).suffix not in SUFFIXES:raise ValueError('Файл результата не поддерживается переносимым revision ZIP.')
            path=contained_file(root,name)
            if name.endswith('.ffconcat'):
                # Export recipes are never needed to reuse native paid outputs;
                # do not transport executable path expressions from another PC.
                continue
            if path.suffix=='.json':
                if path.stat().st_size>MAX_MANIFEST:raise ValueError('Документ результата слишком велик.')
                contents[name]=_raw(_transform(_json(path.read_bytes()),directory/'cache/story',root))
            else:
                if path.suffix in {'.srt','.vtt','.ass','.diff'} and str(directory.absolute()) in path.read_text(encoding='utf-8'):
                    raise ValueError('Текстовый материал содержит непереносимый локальный путь.')
                contents[name]=path
            item=contents[name]
            files.append({'name':name,'sha256':hashlib.sha256(item).hexdigest() if isinstance(item,bytes) else file_hash(item),
                          'bytes':len(item) if isinstance(item,bytes) else item.stat().st_size,'original_sha256':file_hash(path)})
        contents['revision-config.json']=_raw(source)
        files.append({'name':'revision-config.json','sha256':hashlib.sha256(contents['revision-config.json']).hexdigest(),'bytes':len(contents['revision-config.json']),'original_sha256':digest(source)})
        reference=None
        if config.reference_profiles:
            exported=export_archive(directory,store,ArchiveRequest(bindings=config.reference_profiles,include_source_media=request.include_reference_sources))
            path=directory/'cache/reference-archives/exports'/(exported['archive_id']+'.zip')
            reference={'sha256':exported['sha256'],'bytes':exported['bytes']};blobs[exported['sha256']]=path
        value={'job_id':ident,'revision':job['revision'],'files':files,'portable':{'version':1,'authentication':'external_history_not_authenticated',
               'source_completion_sha256':file_hash(root/'completion.json'),'cache':entries,'reference_archive':reference}}
        value['portable']['digest']=_portable_digest(value);RevisionManifest.model_validate(value)
        manifest_bytes=_raw(value)
        if len(manifest_bytes)>MAX_MANIFEST:raise ValueError('Описание переносимого архива превышает предел документа.')
        if sum(row['bytes'] for row in files)+sum(path.stat().st_size for path in blobs.values())>MAX_BYTES:raise ValueError('Переносимый архив превышает 2 ГиБ.')
        folder=directory/'cache/story-archives/exports';folder.mkdir(parents=True,exist_ok=True)
        target=folder/(uuid.uuid4().hex+'.zip')
        try:
            with zipfile.ZipFile(target,'w',compression=zipfile.ZIP_STORED,allowZip64=True) as archive:
                archive.writestr('revision-manifest.json',manifest_bytes)
                for name,item in contents.items():
                    if isinstance(item,bytes):archive.writestr(name,item)
                    else:_write_verified(archive,name,item,next(row['sha256'] for row in files if row['name']==name))
                for sha,path in blobs.items():_write_verified(archive,'portable/blobs/'+sha,path,sha)
            return {'archive_id':target.stem,'sha256':file_hash(target),'bytes':target.stat().st_size,'manifest_digest':value['portable']['digest'],
                    'cache_entries':len(entries),'paid_calls':0,'url':'/api/story/archives/exports/'+target.stem}
        except BaseException:target.unlink(missing_ok=True);raise
