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
from fastapi import Request

from .paths import contained_file
from .runtime import JobContext,atomic_json
from .store import Conflict,encoded,timestamp
from .story_reference_archives import (Strict,Blob,MAX_BYTES,MAX_MANIFEST,SHA,
    _json,_copy_new,_lock,ArchiveRequest,ArchiveImport,export_archive,inspect_archive,import_archive)
from .story_reference_analysis import file_hash,digest
from .story_factual_archives import FactualClosure,FactualOrigin,DISPATCH_FIELDS,LINEAGE_KEY
from .story_visual_archives import VisualSource
from .story_font_archives import StoryFont
from .story_font_lineage import FontOrigin

NATIVE_FILE=re.compile(r'^[A-Za-z0-9][A-Za-z0-9_.-]{0,180}$')
CACHE_DIR=re.compile(r'^(?:image|motion|reference-montage|voice|voice/phrase-cache|hook-voice|hook-voice/phrase-cache|prepared-script|thumbnail-source|stages/[a-z][a-z0-9_-]{0,70})/[a-f0-9]{64}$')
SUFFIXES={'.json','.mp4','.wav','.png','.jpg','.srt','.vtt','.ass','.diff','.ffconcat'}


class ExportRequest(Strict):
    include_reference_sources: bool=Field(default=False,strict=True)
    include_factual_sources: bool=Field(default=False,strict=True)
    include_font_source: bool=Field(default=False,strict=True)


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
    factual: FactualClosure | None=None
    factual_history:list[FactualOrigin]=Field(default_factory=list,max_length=49)
    visual_sources:list[VisualSource]=Field(default_factory=list,max_length=10000)
    font:StoryFont|None=None
    font_history:list[FontOrigin]=Field(default_factory=list,max_length=49)
    digest: str=Field(pattern=SHA)


class RevisionManifest(Strict):
    job_id: str=Field(pattern=r'^[a-f0-9]{32}$')
    revision: int=Field(ge=0,le=0,strict=True)
    files: list[NativeFile]=Field(min_length=1,max_length=2000)
    portable: Portable


def _supported(value,*,factual=False,font=False):
    """Do not silently discard a reference, permission or proof we cannot move."""
    from autotube.models import StoryConfig
    config=StoryConfig.model_validate(value['config'])
    if config.world_extraction.mode!='off':
        raise ValueError('Перенос подтверждения извлечённого мира ещё не поддержан: нужны точный источник, история кандидата и проверяемое решение. Исходный Story сохранён; подтверждение не удаляется и не подделывается.')
    context=value.get('execution_context',{})
    safe_context={'publish_policy','story_rebuild_source_job_id','pipeline_frozen','story_archive_import'}
    if factual:safe_context|={'factual_review','sealed_factual',LINEAGE_KEY,*DISPATCH_FIELDS}
    if font:
        from .story_font_lineage import KEY as FONT_KEY,LINEAGE_KEY as FONT_LINEAGE_KEY
        safe_context|={FONT_KEY,FONT_LINEAGE_KEY}
    if set(value)!={'id','mode','kind','revision','config','execution_context'}:
        raise ValueError('Неизвестный контракт исходного задания архива.')
    if value.get('mode')!='story' or config.mode!='story' or (not factual and (config.channel_id or config.episode_id)) or set(context)-safe_context:
        raise ValueError('Этот тип Story или execution context пока не поддерживает перенос. Исходное задание и его доказательства сохранены; чужие полномочия не импортируются.')
    if factual and not context.get('factual_review'):raise ValueError('Factual proof has no native execution binding')
    if ('publish_policy' in context and context['publish_policy'] not in ({'never','scheduled'} if factual else {'never'})) or ('pipeline_frozen' in context and type(context['pipeline_frozen']) is not bool):
        raise ValueError('Архив не переносит полномочия выполнения или публикации.')
    if 'story_rebuild_source_job_id' in context and not re.fullmatch(r'[a-f0-9]{32}',str(context['story_rebuild_source_job_id'])):
        raise ValueError('Некорректная ссылка на исходное задание; чужое задание не импортируется.')
    if 'story_archive_import' in context:
        origin=context['story_archive_import']
        if not isinstance(origin,dict) or set(origin)!={'archive_sha256','authentication','accepted_at'} or not re.fullmatch(SHA,str(origin['archive_sha256'])) or origin['authentication']!='external_history_not_authenticated':
            raise ValueError('Некорректная история внешнего происхождения.')
    if value.get('revision',0)!=0:
        raise ValueError('Перенос редактировавшейся истории задания ещё не реализован; исходный архив версий сохранён.')
    def assets(item):
        if isinstance(item,dict):
            # EffectiveCreativeProfile repeats the selected font in values and
            # decisions. Permit only that same original ID, never another font.
            return any(((key.endswith('asset_id') or key.endswith('asset_ids') or key=='font_asset') and bool(child)
                        and not (key=='font_asset' and font and config.subtitle_style and child==config.subtitle_style.font_asset))
                       or assets(child) for key,child in item.items())
        return isinstance(item,list) and any(assets(child) for child in item)
    if assets(value['config']):
        raise ValueError('Перенос внешних image/audio/font/world assets требует отдельной карты ID; этот архив не обнуляет их настройки.')
    if any(block.visual_review and block.visual_review.approved_for for block in config.story_blocks):
        raise ValueError('Перенос прежней ручной проверки C2.9 ещё не реализован; её подтверждение не удаляется и не подделывается.')
    if config.animation_provider=='local' or config.image_provider=='local' or config.local_model_dir or config.local_python:
        raise ValueError('Перенос локальных model identity/weight paths ещё не реализован; повторный инференс не запускается.')
    return config


def _relative_to_root(value,root):
    """Use the host path flavour, including Windows drives/separators."""
    try:return type(root)(value).relative_to(root).as_posix()
    except ValueError:return None


def _secret_field(key):
    name=key.casefold().replace('-','_')
    return name in {'api_key','password','secret','authorization','access_token','refresh_token','client_secret','private_key','credentials'} or name.endswith(('_api_key','_password','_secret','_access_token','_refresh_token','_private_key'))


def _transform(value,cache_root,job_root,*,decode=False):
    if isinstance(value,dict):
        for key,child in value.items():
            if _secret_field(key) and child:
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
        relative=_relative_to_root(value,root)
        if relative is not None:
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
    has_font=bool(source['config'].get('subtitle_style',{}).get('font_asset')) if source['config'].get('subtitle_style') else False
    config=_supported(source,factual=bool(source['execution_context'].get('factual_review')),font=has_font)
    if job['status']!='completed':raise Conflict('Для переносимого архива нужен завершённый Story.')
    with _edit_lock(root):
        if has_font and not request.include_font_source:raise ValueError('Явно включите исходный TTF/OTF в архив Story; выбранный шрифт не заменяется.')
        from .story_font_archives import collect_font,validate_output_bundle
        font_context=JobContext(directory,ident,store.asset,lambda:False,lambda *_:None,execution_context=source['execution_context'])
        font,font_blobs,font_bundle=collect_font(directory,config,font_context)
        font_context._subtitle_font_bundle=font_bundle
        completed=_restore_completed_story(config,root,font_context)
        if completed is None:raise ValueError('Нет проверенного completion исходного Story.')
        try:receipt=_json(contained_file(root,'cache-inputs.json').read_bytes())
        except FileNotFoundError:raise ValueError('В старом результате нет точного списка cache inputs. Сначала выполните обычную cache-only пересборку в новое задание; генерация не нужна.') from None
        if receipt.get('schema_version')!=1 or receipt.get('scope')!='exact_native_story_cache_dependencies':raise ValueError('Версия cache receipt не поддерживается.')
        canonical={key:value for key,value in receipt.items() if key!='digest'}
        if hashlib.sha256(json.dumps(canonical,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()!=receipt['digest']:raise ValueError('Cache receipt повреждён.')
        contents={};files=[];blobs=dict(font_blobs);entries=[]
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
            if not NATIVE_FILE.fullmatch(name) or (Path(name).suffix not in SUFFIXES and name!='subtitle-fonts.zip'):raise ValueError('Файл результата не поддерживается переносимым revision ZIP.')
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
        if 'subtitle-fonts.zip' in contents:
            if font is None:raise ValueError('Native font ZIP has no original font source closure')
            validate_output_bundle(root/'subtitle-fonts.zip',font,font_bundle,{name:_json(item) for name,item in contents.items() if name.endswith('.json') and isinstance(item,bytes)})
        font_history=[]
        if font:
            from .story_font_lineage import KEY as FONT_KEY,load_font,origin_history,validate_archive_history
            if source['execution_context'].get(FONT_KEY):font_history=origin_history(load_font(config,font_context)[3])
            validate_archive_history(font_history,source,font,{name:_json(item) for name,item in contents.items() if name.endswith('.json') and isinstance(item,bytes)})
        factual=None;factual_history=[]
        if source['execution_context'].get('factual_review'):
            from .story_factual_archives import collect_closure
            closure,proof_blobs,factual_history=collect_closure(store,job,config)
            if closure.assets and not request.include_factual_sources:
                raise ValueError('Для полного factual архива явно включите исходные файлы доказательств; без них перенос не выполняется.')
            factual=closure.model_dump();_check_tokens(factual,set())
            blobs.update(proof_blobs)
            from .story_factual_archives import validate_archive_history
            validate_archive_history(factual_history,source,closure,{name:_json(item) for name,item in contents.items() if name.endswith('.json') and isinstance(item,bytes)})
        from .story_visual_archives import collect_sources,validate_sources
        visual_sources,visual_blobs=collect_sources(directory,config)
        validate_sources(config,visual_sources);blobs.update(visual_blobs)
        reference=None
        if config.reference_profiles:
            exported=export_archive(directory,store,ArchiveRequest(bindings=config.reference_profiles,include_source_media=request.include_reference_sources))
            path=directory/'cache/reference-archives/exports'/(exported['archive_id']+'.zip')
            reference={'sha256':exported['sha256'],'bytes':exported['bytes']};blobs[exported['sha256']]=path
        value={'job_id':ident,'revision':job['revision'],'files':files,'portable':{'version':1,'authentication':'external_history_not_authenticated',
               'source_completion_sha256':file_hash(root/'completion.json'),'cache':entries,'reference_archive':reference}}
        if factual is not None:value['portable']['factual']=factual
        if factual_history:value['portable']['factual_history']=factual_history
        if visual_sources:value['portable']['visual_sources']=[row.model_dump() for row in visual_sources]
        if font:value['portable']['font']=font.model_dump()
        if font_history:value['portable']['font_history']=font_history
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


def _check_tokens(value,allowed):
    if isinstance(value,dict):
        for key,child in value.items():
            if _secret_field(key) and child:
                raise ValueError('Архив содержит секретные настройки.')
            _check_tokens(child,allowed)
    elif isinstance(value,list):
        for child in value:_check_tokens(child,allowed)
    elif isinstance(value,str):
        if value.startswith(('felinema-cache:/','felinema-job:/')) and value not in allowed:
            raise ValueError('Путь документа не входит в точный состав этого архива.')
        if value.startswith(('/','\\')) or re.match(r'^[A-Za-z]:[\\/]',value):
            raise ValueError('Абсолютные пути другого компьютера не принимаются.')


def _stage_job(store,path,staging):
    import wave
    import struct
    from fontTools.ttLib import TTLibError
    try:return _stage_job_contents(store,path,staging)
    except (zipfile.BadZipFile,KeyError,TypeError,UnicodeError,EOFError,wave.Error,struct.error,TTLibError) as exc:
        raise ValueError('Повреждён или не поддерживается контракт переносимого Story ZIP.') from exc


def _stage_job_contents(store,path,staging):
    """Read only to private staging; no profile/cache/job promotion here."""
    if Path(path).stat().st_size>MAX_BYTES:raise ValueError('Архив превышает 2 ГиБ.')
    with zipfile.ZipFile(path) as archive:
        rows=archive.infolist();names=[row.filename for row in rows]
        if len(names)!=len(set(names)) or len(names)>20001 or 'revision-manifest.json' not in names:raise ValueError('Повторные записи или неверный состав revision ZIP.')
        if sum(row.file_size for row in rows)>MAX_BYTES:raise ValueError('Распакованный revision ZIP превышает 2 ГиБ.')
        for row in rows:
            if row.flag_bits&1 or row.is_dir() or stat.S_IFMT(row.external_attr>>16) not in {0,stat.S_IFREG} or row.compress_type not in {zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED}:
                raise ValueError('Шифрованные ZIP, ссылки и специальные файлы запрещены.')
        if archive.getinfo('revision-manifest.json').file_size>MAX_MANIFEST:raise ValueError('Описание ZIP слишком велико.')
        raw=_json(archive.read('revision-manifest.json'));manifest=RevisionManifest.model_validate(raw)
        if _portable_digest(raw)!=manifest.portable.digest:raise ValueError('Digest revision ZIP не совпадает.')
        native={row.name:row for row in manifest.files}
        if len(native)!=len(manifest.files) or {'revision-config.json','completion.json','cache-inputs.json','blocks.json','script.json','output.mp4'}-set(native):raise ValueError('Нет полного описания завершённого Story.')
        if any((Path(name).suffix not in SUFFIXES and name!='subtitle-fonts.zip') or name=='revision-manifest.json' for name in native):raise ValueError('Неизвестный материал исходного результата.')
        blobs={};directories=set()
        for entry in manifest.portable.cache:
            if not CACHE_DIR.fullmatch(entry.directory) or entry.directory in directories:raise ValueError('Повторная или неизвестная native cache directory.')
            directories.add(entry.directory)
            if entry.manifest.get('files')!={name:row.sha256 for name,row in entry.files.items()} or not entry.files:raise ValueError('Native cache manifest не соответствует составу.')
            for name,row in entry.files.items():
                if not NATIVE_FILE.fullmatch(name) or name=='manifest.json' or Path(name).suffix not in {'.json','.png','.jpg','.jpeg','.webp','.wav','.mp4'}:raise ValueError('Запрещённый материал native cache.')
                if row.sha256 in blobs and blobs[row.sha256]!=row:raise ValueError('Один SHA получил разные размеры.')
                blobs[row.sha256]=row
        if manifest.portable.reference_archive:
            row=manifest.portable.reference_archive
            if row.sha256 in blobs and blobs[row.sha256]!=row:raise ValueError('Конфликт reference archive blob.')
            blobs[row.sha256]=row
        if manifest.portable.factual:
            for row in [*manifest.portable.factual.files.values(),*manifest.portable.factual.assets.values()]:
                if row.sha256 in blobs and blobs[row.sha256]!=row:raise ValueError('Конфликт factual proof blob.')
                blobs[row.sha256]=row
        for source in manifest.portable.visual_sources:
            for part in (source.image,*source.clips):
                row=Blob(sha256=part.sha256,bytes=part.bytes)
                if row.sha256 in blobs and blobs[row.sha256]!=row:raise ValueError('Конфликт C2.9 source blob.')
                blobs[row.sha256]=row
        if manifest.portable.font:
            for row in [manifest.portable.font.source,*manifest.portable.font.license_files.values()]:
                if row.sha256 in blobs and blobs[row.sha256]!=row:raise ValueError('Конфликт font source blob.')
                blobs[row.sha256]=row
        expected_names={'revision-manifest.json',*native,*('portable/blobs/'+sha for sha in blobs)}
        if set(names)!=expected_names:raise ValueError('ZIP содержит посторонний путь, задание или пропущенные материалы.')
        (staging/'native').mkdir();(staging/'blobs').mkdir()
        for name,expected in [*native.items(),*(('portable/blobs/'+sha,blob) for sha,blob in blobs.items())]:
            info=archive.getinfo(name)
            if info.file_size!=expected.bytes:raise ValueError('Размер материала ZIP не совпадает.')
            target=staging/('blobs/'+expected.sha256 if name.startswith('portable/') else 'native/'+name)
            with archive.open(info) as source,target.open('xb') as output:shutil.copyfileobj(source,output,1024*1024)
            if file_hash(target)!=expected.sha256:raise ValueError('SHA материала ZIP не совпадает.')
    documents={}
    for name in native:
        if Path(name).suffix!='.json':continue
        source=staging/'native'/name
        if source.stat().st_size>MAX_MANIFEST:raise ValueError('JSON результата превышает предел документа.')
        documents[name]=_json(source.read_bytes())
    source=documents['revision-config.json'];config=_supported(source,factual=manifest.portable.factual is not None,font=manifest.portable.font is not None)
    font_bundle=None
    if manifest.portable.font:
        from .story_font_archives import validate_font,validate_output_bundle
        font=manifest.portable.font
        font_source=staging/('original-font'+font.suffix);shutil.copyfile(staging/'blobs'/font.source.sha256,font_source)
        font_bundle=validate_font(font,font_source,{name:staging/'blobs'/row.sha256 for name,row in font.license_files.items()},config.subtitle_style,staging/'font-runtime')
        if 'subtitle-fonts.zip' in native:validate_output_bundle(staging/'native/subtitle-fonts.zip',font,font_bundle,documents)
        from .story_font_lineage import validate_archive_history
        validate_archive_history(manifest.portable.font_history,source,font,documents)
    elif 'subtitle-fonts.zip' in native:raise ValueError('Native font ZIP has no original font source closure')
    elif manifest.portable.font_history:raise ValueError('Font history has no font source closure')
    from .story_visual_archives import validate_sources
    validate_sources(config,manifest.portable.visual_sources)
    if manifest.portable.factual:
        from .story_factual_archives import validate_closure,validate_dispatch_context,validate_archive_history
        closure=manifest.portable.factual;proof_root=staging/'factual-documents';proof_root.mkdir()
        for name,row in closure.files.items():
            destination=contained_file(proof_root,name,required=False);destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copyfile(staging/'blobs'/row.sha256,destination)
        assets={ident:staging/'blobs'/row.sha256 for ident,row in closure.assets.items()}
        view,_=validate_closure(closure,proof_root,assets,config,store.directory)
        if view._read('factual-render-binding.json')!=source['execution_context']['factual_review']:
            raise ValueError('Factual closure does not match the source execution binding')
        validate_dispatch_context(source['execution_context'],closure)
        validate_archive_history(manifest.portable.factual_history,source,closure,documents)
        _check_tokens(closure.model_dump(),set())
    elif manifest.portable.factual_history:raise ValueError('Factual origin history has no proof closure')
    if source['id']!=manifest.job_id or source['revision']!=manifest.revision:raise ValueError('Revision ZIP относится к другому исходному заданию.')
    from studio.story_completion import VERSION,matches
    completion=documents['completion.json']
    if manifest.portable.source_completion_sha256!=native['completion.json'].original_sha256:
        raise ValueError('Исходный completion SHA не соответствует описанию архива.')
    original=documents.get(completion.get('config_file')) if completion.get('identity_version')==VERSION else source['config']
    original_font_identity=documents.get('captions.json',{}).get('imported_font',{}).get('bundle_identity')
    if not matches(config,completion,original,font_bundle,original_font_identity=original_font_identity):raise ValueError('Настройки не соответствуют завершённому Story.')
    expected_files={name for name in completion['files'] if not name.endswith('.ffconcat')}
    if set(native)!=expected_files|{'completion.json','revision-config.json'}:raise ValueError('Состав готового Story неполон или содержит посторонние документы.')
    if any(native[name].original_sha256!=sha for name,sha in completion['files'].items() if name in native):raise ValueError('Original completion SHA не совпадают с историей преобразования.')
    receipt=documents['cache-inputs.json'];canonical={key:value for key,value in receipt.items() if key!='digest'}
    if receipt.get('schema_version')!=1 or receipt.get('scope')!='exact_native_story_cache_dependencies' or hashlib.sha256(json.dumps(canonical,sort_keys=True,ensure_ascii=False,separators=(',',':')).encode()).hexdigest()!=receipt['digest']:
        raise ValueError('Исходный cache receipt повреждён.')
    recorded={row['directory']:row for row in receipt['entries']}
    if len(recorded)!=len(receipt['entries']) or set(recorded)!=directories:raise ValueError('Архив не соответствует точным cache dependencies исходного Story.')
    allowed={'felinema-job:/'+name for name in native}
    allowed|={'felinema-cache:/'+entry.directory+'/'+name for entry in manifest.portable.cache for name in entry.files}
    for entry in manifest.portable.cache:
        row=recorded[entry.directory]
        if entry.original_manifest_sha256!=row['manifest_sha256'] or {name:part.model_dump() for name,part in entry.files.items()}!=row['files']:
            raise ValueError('Cache entry не соответствует исходному receipt.')
        _check_tokens(entry.manifest,allowed)
    for document in documents.values():_check_tokens(document,allowed)
    baseline=documents['blocks.json'].get('config_snapshot',{})
    filename=baseline.get('file')
    if filename not in native or not filename.startswith('story-config-') or native[filename].sha256!=baseline.get('sha256'):
        raise ValueError('Нет неизменного artifact-bound baseline исходных сцен.')
    for name in completion['files']:
        if name.startswith('story-config-') and name in native and native[name].sha256!=native[name].original_sha256:
            raise ValueError('Artifact-bound baseline нельзя менять при переносе этого формата.')
    reference=manifest.portable.reference_archive
    if bool(config.reference_profiles)!=bool(reference):raise ValueError('Отсутствует архив закреплённых профилей.')
    if reference:
        report=inspect_archive(store.directory,staging/'blobs'/reference.sha256)
        if report['bindings']!=[row.model_dump() for row in config.reference_profiles]:raise ValueError('Архив профилей не соответствует выбранным версиям Story.')
    # Real decode, with forced self-contained demuxers before FFmpeg sees bytes.
    from .story_reference_archives import SourceMedia,_source_metadata
    from .media import verify_video
    from PIL import Image
    import wave
    checked=set()
    materials=[(staging/'native'/name,Path(name).suffix) for name in native]
    materials += [(staging/'blobs'/part.sha256,Path(name).suffix) for entry in manifest.portable.cache for name,part in entry.files.items()]
    materials += [(staging/'blobs'/part.sha256,part.suffix) for source in manifest.portable.visual_sources for part in (source.image,*source.clips)]
    for file,suffix in materials:
        key=(file_hash(file),suffix)
        if key in checked:continue
        checked.add(key)
        if suffix in {'.png','.jpg','.jpeg','.webp'}:
            with Image.open(file) as image:
                if max(image.size)>16384 or image.width*image.height>67108864:raise ValueError('Изображение превышает безопасный размер переноса.')
                image.verify()
        elif suffix=='.wav':
            with wave.open(str(file),'rb') as audio:
                frames=audio.getnframes();size=audio.getnchannels()*audio.getsampwidth()
                if frames<1:raise ValueError('PCM WAV архива пуст.')
                left=frames
                while left:
                    count=min(65536,left)
                    if len(audio.readframes(count))!=count*size:raise ValueError('PCM WAV архива повреждён.')
                    left-=count
        elif suffix=='.mp4':
            media=staging/(key[0]+'.mp4');shutil.copyfile(file,media)
            _source_metadata(media,SourceMedia(sha256=key[0],name='archived.mp4',suffix='.mp4',category='video'))
            verify_video(media)
        elif suffix=='.json':
            if file.stat().st_size>MAX_MANIFEST:raise ValueError('Cache JSON слишком велик.')
            _check_tokens(_json(file.read_bytes()),allowed)
    return manifest,documents


def inspect_job_archive(store,path):
    root=store.directory/'cache/story-archives';root.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as temporary:
        manifest,documents=_stage_job(store,path,Path(temporary))
    return {'archive_sha256':file_hash(path),'manifest_digest':manifest.portable.digest,'source_job_id':manifest.job_id,
            'title':documents['revision-config.json']['config']['title'],'cache_entries':len(manifest.portable.cache),
            'profiles_included':bool(manifest.portable.reference_archive),'factual_proof_included':bool(manifest.portable.factual),'prior_external_origins':len(manifest.portable.factual_history),'authentication':'external_history_not_authenticated',
            'font':({'original_name':manifest.portable.font.original_name,'family':manifest.portable.font.family,'source_sha256':manifest.portable.font.source.sha256,'license_status':manifest.portable.font.license_status,'prior_external_origins':len(manifest.portable.font_history)} if manifest.portable.font else None),
            'requires_explicit_acceptance':True,'paid_calls':0,'source_files_preserved':True,'ready_to_generate':False}


def _base_cache_manifest(value):
    result={key:item for key,item in value.items() if key!='imported_archive'}
    if isinstance(result.get('actual_provider'),dict):
        result['actual_provider']={key:item for key,item in result['actual_provider'].items() if key!='archive_origin'}
    return result


def import_job_archive(store,path,*,expected_sha256,accept_external_history=False):
    if not accept_external_history:raise ValueError('Явно примите внешнюю историю: SHA не подтверждает автора или художественное качество.')
    if file_hash(path)!=expected_sha256:raise ValueError('Архив изменился после просмотра.')
    directory=store.directory;root=directory/'cache/story-archives';root.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(dir=root) as temporary,ExitStack() as stack:
        staging=Path(temporary);manifest,documents=_stage_job(store,path,staging)
        if file_hash(path)!=expected_sha256:raise ValueError('Архив изменился во время проверки.')
        stack.enter_context(_lock(root/'.import.lock'))
        imports=root/'imports';imports.mkdir(exist_ok=True)
        intent_path=imports/(expected_sha256+'.json')
        saved_intent=intent_path.exists()
        if saved_intent:
            intent=_json(intent_path.read_bytes())
            if intent.get('archive_sha256')!=expected_sha256 or intent.get('manifest_digest')!=manifest.portable.digest or intent.get('factual_digest')!=(manifest.portable.factual.digest if manifest.portable.factual else None) or not re.fullmatch(r'[a-f0-9]{32}',intent.get('local_job_id','')):
                raise Conflict('Журнал переноса повреждён; автоматическая замена запрещена.')
        else:
            intent={'archive_sha256':expected_sha256,'manifest_digest':manifest.portable.digest,'local_job_id':uuid.uuid4().hex,
                    'source_job_id':manifest.job_id,'accepted_at':timestamp(),'authentication':'external_history_not_authenticated'}
        if manifest.portable.factual:intent['factual_digest']=manifest.portable.factual.digest
        history=[row.model_dump() for row in manifest.portable.factual_history]
        if saved_intent and intent.get('factual_history',[])!=history:raise Conflict('Factual origin history changed after import; it is not overwritten')
        if history:
            if expected_sha256 in {row['archive_sha256'] for row in history}:raise ValueError('Cyclic factual archive history')
            intent['factual_history']=history
        visual_sources={row.source_id:row.digest for row in manifest.portable.visual_sources}
        if saved_intent and intent.get('visual_sources',{})!=visual_sources:raise Conflict('C2.9 source closure changed after import; it is not overwritten')
        if visual_sources:intent['visual_sources']=visual_sources
        if manifest.portable.font:
            from .story_font_archives import plan_mapping,preflight_install
            intent['font']=plan_mapping(store,manifest.portable.font,intent)
            preflight_install(store,manifest.portable.font,intent['font'])
        font_history=[row.model_dump() for row in manifest.portable.font_history]
        if saved_intent and intent.get('font_history',[])!=font_history:raise Conflict('Font origin history changed after import; it is not overwritten')
        if font_history:
            if expected_sha256 in {row['archive_sha256'] for row in font_history}:raise ValueError('Cyclic font archive history')
            intent['font_history']=font_history
        local_id=intent['local_job_id'];job_root=directory/'jobs'/local_id
        with store.connection() as db:
            existing=db.execute('SELECT id,external_id FROM jobs WHERE id=? OR external_id=?',(local_id,'story-archive:'+expected_sha256)).fetchall()
        if existing and any(row['id']!=local_id or row['external_id']!='story-archive:'+expected_sha256 for row in existing):
            raise Conflict('Локальный ID уже относится к другому заданию; оно не изменено.')
        if job_root.exists():
            origin_path=job_root/'archive-import.json'
            recover_empty=saved_intent and not existing and not any(job_root.iterdir())
            if not recover_empty and (not origin_path.exists() or _json(origin_path.read_bytes())!=intent):
                raise Conflict('Каталог назначения уже существует без точного журнала этого переноса.')
        origin={'archive_sha256':expected_sha256,'authentication':'external_history_not_authenticated','accepted_at':intent['accepted_at']}
        cache_manifests={}
        for entry in sorted(manifest.portable.cache,key=lambda row:row.directory):
            folder=contained_file(directory/'cache/story',entry.directory+'/manifest.json',required=False).parent
            folder.mkdir(parents=True,exist_ok=True)
            lock='.voice.lock' if entry.directory.startswith(('voice/','hook-voice/')) and '/phrase-cache/' not in entry.directory else '.lock'
            stack.enter_context(_lock(folder/lock))
            data=_transform(entry.manifest,directory/'cache/story',job_root,decode=True)
            saved=folder/'manifest.json'
            if saved.exists() and _base_cache_manifest(_json(saved.read_bytes()))!=_base_cache_manifest(data):raise Conflict('Существующий native cache manifest конфликтует с импортом; он не заменён.')
            for name,part in entry.files.items():
                material=contained_file(folder,name,required=False)
                if material.exists() and file_hash(material)!=part.sha256:raise Conflict('Существующий native cache файл повреждён или отличается; он не заменён.')
            cache_manifests[entry.directory]=data
        local_documents={name:_transform(value,directory/'cache/story',job_root,decode=True) for name,value in documents.items()}
        # These are external source records. Never install a foreign completion
        # as a runnable shortcut; the ordinary rebuild verifies and writes its
        # own completion using the moved native caches.
        active_names={row.name for row in manifest.files}-{'completion.json','revision-config.json'}
        for name in active_names:
            target=contained_file(job_root,name,required=False)
            payload=_raw(local_documents[name]) if name.endswith('.json') else None
            expected=hashlib.sha256(payload).hexdigest() if payload is not None else next(row.sha256 for row in manifest.files if row.name==name)
            if target.exists() and file_hash(target)!=expected:raise Conflict('Материал импортированного результата изменён локально; повтор не перезаписал его.')
        for name in ('completion.json','revision-config.json'):
            target=contained_file(job_root,'archive-evidence/'+name,required=False)
            if target.exists() and file_hash(target)!=file_hash(staging/'native'/name):
                raise Conflict('Неизменная исходная история архива повреждена; повтор не заменил её.')
        if manifest.portable.factual:
            from .story_factual_archives import preflight_closure
            preflight_closure(directory,manifest.portable.factual)
        from .story_visual_archives import preflight_sources,install_sources
        preflight_sources(directory,manifest.portable.visual_sources)
        # Durable intent/origin precedes every imported cache manifest/job file.
        atomic_json(intent_path,intent)
        job_root.mkdir(parents=True,exist_ok=True)
        atomic_json(job_root/'archive-import.json',intent)
        if manifest.portable.font:
            from .story_font_archives import install_font
            font=manifest.portable.font
            install_font(store,font,intent['font'],{row.sha256:staging/'blobs'/row.sha256 for row in (font.source,*font.license_files.values())},origin)
        install_sources(directory,manifest.portable.visual_sources,{part.sha256:staging/'blobs'/part.sha256 for source in manifest.portable.visual_sources for part in (source.image,*source.clips)},origin)
        if manifest.portable.factual:
            from .story_factual_archives import install_closure
            closure=manifest.portable.factual
            install_closure(directory,closure,{row.sha256:staging/'blobs'/row.sha256 for row in (*closure.files.values(),*closure.assets.values())},origin)
        reference=manifest.portable.reference_archive
        reference_receipt=None
        if reference:
            reference_receipt=import_archive(directory,store,staging/'blobs'/reference.sha256,expected_sha256=reference.sha256,accept_external_history=True)
        for entry in manifest.portable.cache:
            folder=directory/'cache/story'/entry.directory
            for name,part in entry.files.items():
                destination=folder/name
                if not destination.exists():_copy_new(staging/'blobs'/part.sha256,destination)
            saved=folder/'manifest.json'
            if not saved.exists():
                data={**cache_manifests[entry.directory],'imported_archive':origin}
                if isinstance(data.get('actual_provider'),dict):data['actual_provider']={**data['actual_provider'],'archive_origin':origin}
                atomic_json(saved,data)
        for name in sorted(active_names):
            destination=job_root/name
            if not destination.exists():
                if name.endswith('.json'):atomic_json(destination,local_documents[name])
                else:_copy_new(staging/'native'/name,destination)
        archive_evidence=job_root/'archive-evidence';archive_evidence.mkdir(exist_ok=True)
        for name in ('completion.json','revision-config.json'):
            destination=archive_evidence/name
            if not destination.exists():_copy_new(staging/'native'/name,destination)
        from autotube.models import StoryConfig
        active_config=StoryConfig.model_validate(documents['revision-config.json']['config']).model_copy(update={'generation_policy':'cache_only','paid_generation_approved':False,'budget_override_approved':False}).model_dump(mode='json')
        context={'publish_policy':'never','story_archive_import':origin}
        if manifest.portable.factual:
            context['factual_review']=documents['revision-config.json']['execution_context']['factual_review']
            context['sealed_factual']={'version':1,'digest':manifest.portable.factual.digest,'archive_sha256':expected_sha256}
        if manifest.portable.font:
            from .story_font_lineage import KEY as FONT_KEY
            context[FONT_KEY]={'version':1,'digest':manifest.portable.font.digest,'archive_sha256':expected_sha256}
        result=local_documents['completion.json']['result']|{'imported_external_result':True,'archive_origin':origin,'import_operation_paid_calls':0,
                    'files':sorted(active_names|{'archive-import.json'})}
        now=timestamp()
        # A worker can never observe a partially copied queued foreign job.
        with store.connection(write=True) as db:
            exists=db.execute('SELECT id FROM jobs WHERE external_id=?',('story-archive:'+expected_sha256,)).fetchone()
            if exists is None:
                db.execute("INSERT INTO jobs(id,mode,config,kind,status,stage,progress,created,updated,external_id,execution_context,result) VALUES(?,'story',?,'automatic','completed','completed',1,?,?,?,?,?)",
                           (local_id,encoded(active_config),now,now,'story-archive:'+expected_sha256,encoded(context),encoded(result)))
                db.execute('INSERT INTO job_config_history(job_id,revision,config,created) VALUES(?,0,?,?)',(local_id,encoded(active_config),now))
                db.execute("INSERT INTO events(job_id,at,stage,message) VALUES(?,?,'imported',?)",(local_id,now,'Внешний Story перенесён с проверкой байтов; разрешена только локальная cache-only сборка.'))
        receipt={**intent,'job':store.job(local_id),'reference_profiles':reference_receipt,'paid_calls':0,'generation_started':False}
        atomic_json(imports/(expected_sha256+'.receipt.json'),{key:value for key,value in receipt.items() if key!='job'})
        return receipt


def register_job_archives(app,directory,store):
    from fastapi.responses import FileResponse
    from starlette.concurrency import run_in_threadpool
    from starlette.datastructures import UploadFile
    root=Path(directory)/'cache/story-archives'

    @app.get('/api/story/jobs/{ident}/archive-font')
    def archive_font(ident:str):
        from autotube.models import StoryConfig
        from .story_font_lineage import KEY,load_font
        job=store.job(ident)
        if job['mode']!='story':raise ValueError('Font preview requires a Story job')
        if not job['execution_context'].get(KEY):return None
        config=StoryConfig.model_validate(job['config'])
        ctx=JobContext(Path(directory),ident,store.asset,lambda:False,lambda *_:None,execution_context=job['execution_context'])
        row,_,asset,_=load_font(config,ctx)
        return {'original_asset_id':row.original_asset_id,'local_asset_id':asset['id'],'name':row.original_name,
                'family':row.family,'sha256':row.source.sha256,'license_status':row.license_status,
                'authentication':'external_history_not_authenticated'}

    @app.post('/api/story/jobs/{ident}/history/{revision}/export')
    def export(ident:str,revision:int,body:ExportRequest):
        from .job_revisions import _snapshot
        return _snapshot(store,ident,revision,portable=True,include_reference_sources=body.include_reference_sources,include_factual_sources=body.include_factual_sources,include_font_source=body.include_font_source)

    @app.get('/api/story/archives/exports/{ident}')
    def download(ident:str):
        if not re.fullmatch(r'[a-f0-9]{32}',ident):raise ValueError('Некорректный ID архива.')
        return FileResponse(contained_file(root/'exports',ident+'.zip'),filename='felinema-story-revision.zip',content_disposition_type='attachment')

    @app.post('/api/story/archives/inspect')
    async def inspect(request:Request):
        form=await request.form(max_files=1,max_fields=2)
        files=[value for _,value in form.multi_items() if isinstance(value,UploadFile)]
        if len(files)!=1:raise ValueError('Выберите один ZIP готового Story.')
        upload=files[0];folder=root/'uploads';folder.mkdir(parents=True,exist_ok=True)
        ident=uuid.uuid4().hex;path=contained_file(folder,ident+'.zip',required=False);size=0
        try:
            with path.open('xb') as output:
                while chunk:=await upload.read(1024*1024):
                    size+=len(chunk)
                    if size>MAX_BYTES:raise ValueError('Архив превышает 2 ГиБ.')
                    await run_in_threadpool(output.write,chunk)
            report=await run_in_threadpool(inspect_job_archive,store,path)
            return {**report,'upload_id':ident}
        except Exception:
            path.unlink(missing_ok=True);raise
        finally:await upload.close()

    @app.post('/api/story/archives/import')
    def restore(body:ArchiveImport):
        return import_job_archive(store,contained_file(root/'uploads',body.upload_id+'.zip'),expected_sha256=body.expected_sha256,accept_external_history=body.accept_external_history)
