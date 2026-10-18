"""Portable reference evidence/history, with explicit acceptance of external data.

Hashes detect corruption, not authorship. Archives never grant paid permission,
restore jobs, execute analysis, or write paths selected by archive contents.
"""
from __future__ import annotations

from .processes import run as run_process

from contextlib import ExitStack, contextmanager
import hashlib
import json
import math
from pathlib import Path
import re
import shutil
import stat
import subprocess
import tempfile
import uuid
import zipfile

from filelock import FileLock, Timeout
from fastapi import Request
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .paths import contained_file
from .runtime import atomic_json
from .store import Conflict, timestamp
from .story_reference_analysis import VERSION, analysis_root, digest, file_hash, read_analysis
from .story_reference_models import ReferenceAnalysisRequest, ProfileApproval, ProfileObservation, StoryReferenceBinding
from .story_reference_profiles import _root, read_profile

MAX_BYTES = 2 * 1024**3
MAX_MANIFEST = 20 * 1024**2
SHA = r'^[a-f0-9]{64}$'
FRAME = re.compile(r'^(?:frame-\d{3}|motion-\d-\d)\.png$')


class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)


class ArchiveRequest(Strict):
    bindings: list[StoryReferenceBinding]=Field(min_length=1,max_length=20)
    include_source_media: bool=Field(default=False,strict=True)


class Blob(Strict):
    sha256: str=Field(pattern=SHA)
    bytes: int=Field(gt=0,le=MAX_BYTES,strict=True)


class SourceMedia(Strict):
    sha256: str=Field(pattern=SHA)
    name: str=Field(min_length=1,max_length=255)
    suffix: str=Field(pattern=r'^\.[a-z0-9]{1,8}$')
    category: str=Field(pattern=r'^(image|video)$')

    @model_validator(mode='after')
    def safe_name(self):
        if '/' in self.name or '\\' in self.name or ':' in self.name or self.name in {'.','..'}:
            raise ValueError('Архив содержит небезопасное имя исходника.')
        from .media import IMAGE_EXTENSIONS, VIDEO_EXTENSIONS
        if self.suffix not in (IMAGE_EXTENSIONS if self.category=='image' else VIDEO_EXTENSIONS):
            raise ValueError('Формат исходника не поддерживается.')
        return self


class Origin(Strict):
    archive_sha256: str=Field(pattern=SHA)
    accepted_at: str=Field(min_length=1,max_length=80)
    through_revision: int=Field(ge=1,strict=True)
    authentication: str=Field(pattern=r'^external_history_not_authenticated$')


class ProfileHistory(Strict):
    profile_id: str=Field(pattern=SHA)
    analysis: dict
    revisions: list[dict]=Field(min_length=1,max_length=1000)
    prior_imports: list[Origin]=Field(default_factory=list,max_length=100)


class Manifest(Strict):
    format: str=Field(pattern=r'^felinema-reference-archive$')
    schema_version: int=Field(ge=1,le=1,strict=True)
    bindings: list[StoryReferenceBinding]=Field(min_length=1,max_length=20)
    profiles: list[ProfileHistory]=Field(min_length=1,max_length=20)
    blobs: list[Blob]=Field(min_length=1,max_length=1000)
    sources: list[SourceMedia]=Field(default_factory=list,max_length=20)
    digest: str=Field(pattern=SHA)


def _json(raw):
    def unique(rows):
        result={}
        for key,value in rows:
            if key in result:raise ValueError('Повторный ключ JSON в архиве.')
            result[key]=value
        return result
    return json.loads(raw,object_pairs_hook=unique,parse_constant=lambda value:(_ for _ in ()).throw(ValueError('Нечисловое значение JSON: '+value)))


def _data_guard(value):
    # Original analysis schemas contain measurements and text, never credentials,
    # executable recipes, runtime filesystem paths or job records.
    forbidden={'api_key','access_token','refresh_token','password','secret','authorization','path','source_path','model_dir','python','jobs','execution_context'}
    if isinstance(value,dict):
        for key,child in value.items():
            if key.casefold() in forbidden:raise ValueError('Архив содержит служебные пути, задания или секретные настройки.')
            _data_guard(child)
    elif isinstance(value,list):
        for child in value:_data_guard(child)


def _check_history(history):
    analysis=history.analysis
    required={'id','status','version','source_sha256','source','settings','interval','frames','motion_frames','observations','unknown_fields','measurements','coverage','cost','limitations','digest'}
    if set(analysis)!=required or analysis['id']!=history.profile_id or analysis['status']!='completed' or analysis['version']!=VERSION:
        raise ValueError('Архив требует завершённого анализа поддерживаемой версии.')
    if digest({k:v for k,v in analysis.items() if k!='digest'})!=analysis['digest']:
        raise ValueError('Контрольная сумма анализа не совпадает.')
    _data_guard(analysis)
    request=ReferenceAnalysisRequest(asset_id='archive-source',expected_sha256=analysis['source_sha256'],**analysis['settings'])
    # Preserve the exact frozen JSON representation: historical Pydantic
    # defaults may be integers, while a validated reload casts them to floats.
    # 0 and 0.0 have the same settings meaning but different historical hashes.
    identity_settings=dict(analysis['settings'])
    if request.semantic_executor=='none':
        for key in ('local_endpoint','local_model','semantic_max_tokens'):identity_settings.pop(key)
    if digest({'version':analysis['version'],'sha256':analysis['source_sha256'],'settings':identity_settings})!=history.profile_id:
        raise ValueError('ID анализа не соответствует источнику, настройкам и версии.')
    source=analysis['source'];start,end=analysis['interval']
    if source['type'] not in {'image','video'} or type(source['bytes']) is not int or source['bytes']<1:
        raise ValueError('Некорректное описание исходника анализа.')
    if source['type']=='image':
        if [start,end]!=[0,0] or request.start_seconds!=0 or request.end_seconds is not None:raise ValueError('У изображения не может быть видеоинтервала.')
    elif start!=request.start_seconds or end!=(request.end_seconds if request.end_seconds is not None else source['duration_seconds']) or not 0<=start<end<=source['duration_seconds']+.001 or end-start>request.max_interval_seconds:
        raise ValueError('Архив изменил выбранный интервал анализа.')
    if analysis['cost']['api_usd']!=0 or analysis['cost']['paid_requests']!=0 or analysis['coverage']['all_frames_semantically_reviewed'] is not False:
        raise ValueError('Эта версия анализатора не подтверждает платные расходы или полный смысловой просмотр.')
    from urllib.parse import urlsplit
    endpoint=urlsplit(request.local_endpoint)
    if endpoint.username or endpoint.password or endpoint.query or endpoint.fragment:
        raise ValueError('Endpoint анализа содержит непереносимые секретные параметры.')
    if request.local_model.startswith(('/','\\','~')) or re.match(r'^[a-zA-Z]:[\\/]',request.local_model):
        raise ValueError('Путь локальной модели нельзя включать в переносимый архив.')
    frames=analysis['frames']+analysis['motion_frames']
    if not 1<=len(frames)<=32 or len({frame['id'] for frame in frames})!=len(frames):
        raise ValueError('Некорректная выборка кадров архива.')
    for frame in frames:
        if not FRAME.fullmatch(frame['file']) or frame['file']!=frame['id']+'.png' or not re.fullmatch(SHA,frame['sha256']):
            raise ValueError('Некорректный кадр или путь в архиве.')
        if any(type(frame[key]) is not int or not 1<=frame[key]<=960 for key in ('width','height')):
            raise ValueError('Размер evidence-кадра превышает разрешённую выборку.')
        if source['type']=='video' and (not isinstance(frame['pts_seconds'],(int,float)) or not start-1e-5<=frame['pts_seconds']<end+1e-5):
            raise ValueError('PTS кадра находится вне выбранного интервала.')
    if analysis['coverage']['representative_frames']!=len(analysis['frames']):raise ValueError('Покрытие анализа не совпадает с выборкой.')
    original={}
    for row in analysis['observations']:
        observation=ProfileObservation.model_validate(row)
        if observation.field in original or observation.field not in request.fields or not set(observation.evidence_frame_ids)<={frame['id'] for frame in frames}:
            raise ValueError('Наблюдение анализа не соответствует выбранным свойствам и кадрам.')
        original[observation.field]=row
    profile_keys={'id','revision','title','analysis_id','analysis_digest','source_sha256','interval','roles','include_narrative','observations','coverage','limitations','cost','digest'}
    for revision,value in enumerate(history.revisions,1):
        if set(value)!=profile_keys or value['id']!=history.profile_id or value['analysis_id']!=history.profile_id or type(value['revision']) is not int or value['revision']!=revision:
            raise ValueError('История должна содержать все версии профиля по порядку.')
        if digest({k:v for k,v in value.items() if k!='digest'})!=value['digest'] or value['analysis_digest']!=analysis['digest']:
            raise ValueError('Версия профиля повреждена или относится к другому анализу.')
        ProfileApproval(analysis_id=history.profile_id,expected_revision=revision-1,title=value['title'],observations=value['observations'])
        for key,expected in {'source_sha256':analysis['source_sha256'],'interval':analysis['interval'],'roles':request.roles,'include_narrative':request.include_narrative,'coverage':analysis['coverage'],'limitations':analysis['limitations'],'cost':analysis['cost']}.items():
            if value[key]!=expected:raise ValueError('История профиля изменила происхождение анализа: '+key)
        seen=set()
        for raw in value['observations']:
            row=ProfileObservation.model_validate(raw)
            if row.field in seen or row.field not in request.fields or not set(row.evidence_frame_ids)<={frame['id'] for frame in frames}:
                raise ValueError('Утверждённое наблюдение имеет неверную область или кадры.')
            seen.add(row.field)
            measured=original.get(row.field)
            if row.provenance!='user' and (not measured or row.provenance!=measured['provenance'] or any(raw[key]!=measured[key] for key in ('value','evidence_frame_ids','limitations'))):
                raise ValueError('Ручное наблюдение не может выдаваться за измерение или результат модели.')
        if not seen or len(seen)>16:raise ValueError('Утверждённая версия должна содержать выбранные свойства.')
        _data_guard(value)
    return frames


def _source_metadata(path,source):
    if source.category=='image':
        from .media import probe
        return probe(path)
    # A playlist renamed to .mp4 must not resolve URLs or external files.
    from .runtime import ffprobe
    demuxer='matroska' if source.suffix in {'.mkv','.webm'} else 'mov'
    command=[ffprobe(),'-v','error','-protocol_whitelist','file','-f',demuxer]
    if demuxer=='mov':command+=['-enable_drefs','0']
    result=run_process(command+['-show_streams','-show_format','-of','json',str(path)],capture_output=True,text=True,timeout=30)
    if result.returncode:raise ValueError('Исходное видео архива не является поддерживаемым автономным контейнером.')
    data=_json(result.stdout);streams=data.get('streams',[])
    video=next((row for row in streams if row.get('codec_type')=='video' and not row.get('disposition',{}).get('attached_pic')),None)
    audio=next((row for row in streams if row.get('codec_type')=='audio'),None)
    duration=float(data.get('format',{}).get('duration') or (video or {}).get('duration') or 0)
    if not video or not math.isfinite(duration) or not duration>0:raise ValueError('В исходнике архива нет доступного видео положительной длительности.')
    return {'type':'video','duration':duration,'width':int(video['width']),'height':int(video['height']),'fps':video.get('avg_frame_rate'),
            'has_audio':bool(audio),'video_codec':video.get('codec_name'),'audio_codec':(audio or {}).get('codec_name'),'bytes':path.stat().st_size}


def _copy_new(source,destination):
    temporary=destination.with_name(destination.name+'.partial-'+uuid.uuid4().hex)
    try:
        shutil.copyfile(source,temporary)
        temporary.replace(destination)
    finally:temporary.unlink(missing_ok=True)


def profile_origin(directory,ident):
    path=contained_file(_root(directory,ident),'archive-origins.json',required=False)
    return [Origin.model_validate(row).model_dump() for row in _json(path.read_bytes())] if path.exists() else []


@contextmanager
def _lock(path):
    try:
        with FileLock(str(path),timeout=0):yield
    except Timeout:raise Conflict('Профиль или архив сейчас изменяется другим процессом. Повторите после завершения операции.') from None


def export_archive(directory,store,request:ArchiveRequest):
    directory=Path(directory);profiles=[];paths={};sources={}
    identities=sorted({binding.profile_id for binding in request.bindings})
    with ExitStack() as stack:
        for ident in identities:
            stack.enter_context(_lock(analysis_root(directory,ident)/'.lock'))
            stack.enter_context(_lock(_root(directory,ident)/'.lock'))
        for ident in identities:
            analysis=read_analysis(directory,ident)
            latest=_json(contained_file(_root(directory,ident),'index.json').read_bytes())['latest_revision']
            history=ProfileHistory(profile_id=ident,analysis=analysis,revisions=[read_profile(directory,ident,index) for index in range(1,latest+1)],prior_imports=profile_origin(directory,ident))
            for frame in _check_history(history):paths[frame['sha256']]=contained_file(analysis_root(directory,ident),frame['file'])
            profiles.append(history.model_dump(mode='json'))
            if request.include_source_media:
                asset=next((asset for asset in store.assets() if asset['hash']==analysis['source_sha256']),None)
                if asset is None:raise ValueError('Для включения оригинала импортируйте исходник SHA '+analysis['source_sha256']+'.')
                root=directory/'assets'
                try:relative=Path(asset['path']).absolute().relative_to(root.absolute()).as_posix()
                except ValueError:raise ValueError('Исходник находится вне медиатеки.') from None
                path=contained_file(root,relative)
                if file_hash(path)!=analysis['source_sha256']:raise ValueError('Исходник изменился после анализа.')
                sources[asset['hash']]=SourceMedia(sha256=asset['hash'],name=asset['name'],suffix=path.suffix.lower(),category=asset['category']).model_dump()
                paths[asset['hash']]=path
        value={'format':'felinema-reference-archive','schema_version':1,'bindings':[b.model_dump() for b in request.bindings],
               'profiles':profiles,'sources':list(sources.values()),'blobs':[{'sha256':sha,'bytes':path.stat().st_size} for sha,path in sorted(paths.items())]}
        value['digest']=digest(value)
        model=Manifest.model_validate(value)
        _validate_bindings(model)
        raw=json.dumps(value,ensure_ascii=False,sort_keys=True,allow_nan=False).encode()
        if len(raw)>MAX_MANIFEST or sum(path.stat().st_size for path in paths.values())+len(raw)>MAX_BYTES:
            raise ValueError('Архив превышает предел 2 ГиБ; экспортируйте профили без исходного видео.')
        root=directory/'cache'/'reference-archives'/'exports';root.mkdir(parents=True,exist_ok=True)
        target=root/(uuid.uuid4().hex+'.zip')
        try:
            with zipfile.ZipFile(target,'w',compression=zipfile.ZIP_STORED,allowZip64=True) as archive:
                archive.writestr('manifest.json',raw)
                for sha,path in paths.items():
                    checksum=hashlib.sha256();size=0
                    with path.open('rb') as source,archive.open('blobs/'+sha,'w',force_zip64=True) as output:
                        while chunk:=source.read(1024*1024):
                            size+=len(chunk)
                            if size>MAX_BYTES:raise ValueError('Материал вырос во время экспорта.')
                            checksum.update(chunk);output.write(chunk)
                    if checksum.hexdigest()!=sha:raise ValueError('Материал изменился во время экспорта.')
            return {'archive_id':target.stem,'sha256':file_hash(target),'bytes':target.stat().st_size,'manifest_digest':value['digest'],
                    'profiles':len(profiles),'revisions':sum(len(p['revisions']) for p in profiles),'source_media_included':len(sources),'paid_calls':0,
                    'url':'/api/story/references/archives/exports/'+target.stem}
        except Exception:
            target.unlink(missing_ok=True);raise


def _validate_bindings(manifest):
    profiles={item.profile_id:item for item in manifest.profiles}
    if len(profiles)!=len(manifest.profiles) or set(profiles)!={binding.profile_id for binding in manifest.bindings}:
        raise ValueError('Список профилей не соответствует выбранным привязкам.')
    for binding in manifest.bindings:
        history=profiles[binding.profile_id]
        if binding.revision>len(history.revisions):raise ValueError('Выбранная версия отсутствует в истории.')
        value=history.revisions[binding.revision-1]
        if value['digest']!=binding.digest or not set(binding.fields)<={row['field'] for row in value['observations']}:
            raise ValueError('Привязка не соответствует утверждённой версии и свойствам.')


def _stage(path,target):
    try:return _stage_unchecked(path,target)
    except (KeyError,TypeError,OverflowError,RecursionError,zipfile.BadZipFile,OSError,Image.DecompressionBombError,subprocess.TimeoutExpired) as exc:
        raise ValueError('Некорректная структура или повреждённый ZIP архива.') from exc


def _stage_unchecked(path,target):
    """Validate all bytes before writing user assets, profile history or caches."""
    if Path(path).stat().st_size>MAX_BYTES:raise ValueError('Архив превышает 2 ГиБ.')
    with zipfile.ZipFile(path) as archive:
        entries=archive.infolist();names=[entry.filename for entry in entries]
        if len(names)!=len(set(names)) or len(names)>1001 or 'manifest.json' not in names:
            raise ValueError('Повторные записи или неверное число файлов архива.')
        if sum(entry.file_size for entry in entries)>MAX_BYTES:raise ValueError('Распакованный архив превышает 2 ГиБ.')
        for entry in entries:
            if entry.flag_bits&1 or stat.S_IFMT(entry.external_attr>>16) not in {0,stat.S_IFREG} or entry.is_dir() or entry.compress_type not in {zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED} or (entry.filename!='manifest.json' and not re.fullmatch(r'blobs/[a-f0-9]{64}',entry.filename)):
                raise ValueError('Архив содержит запрещённый путь, ссылку или шифрованную запись.')
        if archive.getinfo('manifest.json').file_size>MAX_MANIFEST:raise ValueError('Описание архива слишком велико.')
        raw=_json(archive.read('manifest.json'));manifest=Manifest.model_validate(raw)
        if digest({k:v for k,v in raw.items() if k!='digest'})!=manifest.digest:raise ValueError('Контрольная сумма описания архива не совпадает.')
        _validate_bindings(manifest)
        blobs={blob.sha256:blob for blob in manifest.blobs}
        if len(blobs)!=len(manifest.blobs) or set(names)!={'manifest.json',*('blobs/'+sha for sha in blobs)}:
            raise ValueError('Состав архива не совпадает с описанием.')
        frames=[frame for history in manifest.profiles for frame in _check_history(history)]
        sources={source.sha256:source for source in manifest.sources}
        if len(sources)!=len(manifest.sources) or not set(sources)<={p.analysis['source_sha256'] for p in manifest.profiles}:
            raise ValueError('Архив содержит посторонние исходники.')
        if set(blobs)!={frame['sha256'] for frame in frames}|set(sources):raise ValueError('Архив содержит неполные или посторонние материалы.')
        for sha,blob in blobs.items():
            info=archive.getinfo('blobs/'+sha)
            if info.file_size!=blob.bytes:raise ValueError('Размер материала не соответствует описанию.')
            destination=target/sha
            with archive.open(info) as source,destination.open('xb') as output:shutil.copyfileobj(source,output,1024*1024)
            if file_hash(destination)!=sha:raise ValueError('SHA материала архива не совпадает.')
        for frame in frames:
            with Image.open(target/frame['sha256']) as image:
                if image.format!='PNG' or image.size!=(frame['width'],frame['height']):raise ValueError('Кадр не соответствует сохранённому изображению.')
                image.verify()
        metadata={}
        for sha,source in sources.items():
            material=target/(sha+source.suffix);shutil.copyfile(target/sha,material)
            metadata[sha]=_source_metadata(material,source)
            if metadata[sha]['type']!=source.category:raise ValueError('Тип исходника не соответствует декодированным байтам.')
            for history in manifest.profiles:
                if history.analysis['source_sha256']!=sha:continue
                description=history.analysis['source']
                if description['bytes']!=blobs[sha].bytes or any(description[key]!=metadata[sha][key] for key in ('type','width','height')):
                    raise ValueError('Исходник архива не соответствует метаданным сохранённого анализа.')
        return manifest,metadata


def inspect_archive(directory,path):
    root=Path(directory)/'cache'/'reference-archives';root.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as temporary:
        manifest,_=_stage(path,Path(temporary))
    return {'archive_sha256':file_hash(path),'manifest_digest':manifest.digest,'profile_count':len(manifest.profiles),
            'profiles':[{'id':p.profile_id,'revisions':len(p.revisions),'title':p.revisions[-1]['title'],'source_sha256':p.analysis['source_sha256']} for p in manifest.profiles],
            'bindings':[b.model_dump() for b in manifest.bindings],'source_media_count':len(manifest.sources),'evidence_frames':sum(len(p.analysis['frames'])+len(p.analysis['motion_frames']) for p in manifest.profiles),
            'authentication':'external_history_not_authenticated','requires_explicit_acceptance':True,'paid_calls':0,'story_media_cache_included':False}


class ArchiveImport(Strict):
    upload_id: str=Field(pattern=r'^[a-f0-9]{32}$')
    expected_sha256: str=Field(pattern=SHA)
    accept_external_history: bool=Field(default=False,strict=True)


def register_reference_archives(app,directory,store):
    from fastapi.responses import FileResponse
    from starlette.concurrency import run_in_threadpool
    from starlette.datastructures import UploadFile
    root=Path(directory)/'cache'/'reference-archives'

    @app.post('/api/story/references/archives/export')
    def export(body:ArchiveRequest):
        return export_archive(directory,store,body)

    @app.get('/api/story/references/archives/exports/{ident}')
    def download(ident:str):
        if not re.fullmatch(r'[a-f0-9]{32}',ident):raise ValueError('Некорректный ID архива.')
        return FileResponse(contained_file(root/'exports',ident+'.zip'),filename='felinema-reference-profiles.zip',content_disposition_type='attachment')

    @app.post('/api/story/references/archives/inspect')
    async def inspect(request:Request):
        form=await request.form(max_files=1,max_fields=2)
        files=[value for _,value in form.multi_items() if isinstance(value,UploadFile)]
        if len(files)!=1:raise ValueError('Выберите один ZIP архива профилей.')
        upload=files[0];folder=root/'uploads';folder.mkdir(parents=True,exist_ok=True)
        ident=uuid.uuid4().hex;path=contained_file(folder,ident+'.zip',required=False);size=0
        try:
            with path.open('xb') as output:
                while chunk:=await upload.read(1024*1024):
                    size+=len(chunk)
                    if size>MAX_BYTES:raise ValueError('Архив превышает 2 ГиБ.')
                    await run_in_threadpool(output.write,chunk)
            report=await run_in_threadpool(inspect_archive,directory,path)
            return {**report,'upload_id':ident}
        except Exception:
            path.unlink(missing_ok=True);raise
        finally:await upload.close()

    @app.post('/api/story/references/archives/import')
    def restore(body:ArchiveImport):
        return import_archive(directory,store,contained_file(root/'uploads',body.upload_id+'.zip'),expected_sha256=body.expected_sha256,accept_external_history=body.accept_external_history)


def import_archive(directory,store,path,*,expected_sha256,accept_external_history=False):
    if not accept_external_history:raise ValueError('Для переноса истории требуется явно принять внешний архив; хеши не подтверждают авторство.')
    if file_hash(path)!=expected_sha256:raise ValueError('Выбранный архив изменился после просмотра.')
    directory=Path(directory);root=directory/'cache'/'reference-archives';root.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as temporary,ExitStack() as stack:
        staging=Path(temporary);manifest,metadata=_stage(path,staging)
        if file_hash(path)!=expected_sha256:raise ValueError('Архив изменился во время проверки.')
        stack.enter_context(_lock(root/'.import.lock'))
        for history in sorted(manifest.profiles,key=lambda p:p.profile_id):
            analysis_dir=analysis_root(directory,history.profile_id);profile_dir=_root(directory,history.profile_id)
            analysis_dir.mkdir(parents=True,exist_ok=True);profile_dir.mkdir(parents=True,exist_ok=True)
            stack.enter_context(_lock(analysis_dir/'.lock'))
            stack.enter_context(_lock(profile_dir/'.lock'))
        # Check every conflict before any content promotion; never replace newer work.
        for history in manifest.profiles:
            analysis_dir=analysis_root(directory,history.profile_id);profile_dir=_root(directory,history.profile_id)
            existing=contained_file(analysis_dir,'manifest.json',required=False)
            if existing.exists() and _json(existing.read_bytes())!=history.analysis:raise Conflict('В проекте уже есть другой результат анализа с тем же ID.')
            for frame in history.analysis['frames']+history.analysis['motion_frames']:
                existing=contained_file(analysis_dir,frame['file'],required=False)
                if existing.exists() and file_hash(existing)!=frame['sha256']:raise Conflict('Локальный кадр анализа повреждён; автоматическая замена запрещена.')
            known_origins=profile_origin(directory,history.profile_id)
            if len({expected_sha256,*(row['archive_sha256'] for row in known_origins),*(row.archive_sha256 for row in history.prior_imports)})>100:
                raise Conflict('История происхождения превышает 100 архивов; автоматическое сокращение запрещено.')
            index=contained_file(profile_dir,'index.json',required=False)
            if index.exists():
                latest=_json(index.read_bytes())['latest_revision']
                if type(latest) is not int or not 0<=latest<=1000:raise Conflict('Локальный индекс истории повреждён или превышает предел архива.')
                for revision in range(1,latest+1):read_profile(directory,history.profile_id,revision)
            for revision,value in enumerate(history.revisions,1):
                existing=contained_file(profile_dir,f'revision-{revision}.json',required=False)
                if existing.exists() and _json(existing.read_bytes())!=value:raise Conflict('История профиля конфликтует с локальной версией; она не перезаписана.')
        asset_map={};assets=store.assets()
        for source in manifest.sources:
            matches=[asset for asset in assets if asset['hash']==source.sha256]
            asset=None
            for existing in matches:
                try:
                    relative=Path(existing['path']).absolute().relative_to((directory/'assets').absolute()).as_posix()
                    candidate=contained_file(directory/'assets',relative)
                except (ValueError,FileNotFoundError):continue
                if file_hash(candidate)==source.sha256:asset=existing;break
            if asset is None:
                ident=uuid.uuid4().hex;destination=contained_file(directory/'assets',ident+source.suffix,required=False)
                _copy_new(staging/source.sha256,destination)
                asset=store.add_asset({'id':ident,'name':source.name,'path':str(destination),'category':source.category,'hash':source.sha256,'metadata':{**metadata[source.sha256],'bytes':destination.stat().st_size,'role':'media'}})
                assets.append(asset)
            asset_map[source.sha256]=asset['id']
        accepted_at=timestamp()
        for history in manifest.profiles:
            analysis_dir=analysis_root(directory,history.profile_id);profile_dir=_root(directory,history.profile_id)
            origins=profile_origin(directory,history.profile_id)
            for origin in history.prior_imports:
                if not any(row['archive_sha256']==origin.archive_sha256 for row in origins):origins.append(origin.model_dump())
            if not any(row['archive_sha256']==expected_sha256 for row in origins):
                origins.append({'archive_sha256':expected_sha256,'accepted_at':accepted_at,'through_revision':len(history.revisions),'authentication':'external_history_not_authenticated'})
            # Publish provenance before any imported revision becomes visible.
            # A crash must never make an external history look locally created.
            atomic_json(profile_dir/'archive-origins.json',origins)
            for frame in history.analysis['frames']+history.analysis['motion_frames']:
                destination=contained_file(analysis_dir,frame['file'],required=False)
                if destination.exists() and file_hash(destination)!=frame['sha256']:raise Conflict('Локальный кадр анализа повреждён; автоматическая замена запрещена.')
                if not destination.exists():_copy_new(staging/frame['sha256'],destination)
            atomic_json(analysis_dir/'manifest.json',history.analysis)
            for revision,value in enumerate(history.revisions,1):
                destination=contained_file(profile_dir,f'revision-{revision}.json',required=False)
                if not destination.exists():atomic_json(destination,value)
            index=contained_file(profile_dir,'index.json',required=False)
            latest=_json(index.read_bytes())['latest_revision'] if index.exists() else 0
            atomic_json(index,{'latest_revision':max(latest,len(history.revisions))})
        receipt={'archive_sha256':expected_sha256,'manifest_digest':manifest.digest,'accepted_at':accepted_at,'authentication':'external_history_not_authenticated',
                 'bindings':[binding.model_dump() for binding in manifest.bindings],'source_asset_ids_by_sha256':asset_map,
                 'profile_count':len(manifest.profiles),'paid_calls':0,'story_media_cache_included':False}
        atomic_json(root/(expected_sha256+'.import.json'),receipt)
        return receipt
