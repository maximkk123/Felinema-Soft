"""Strict font closure for native Story ZIPs; local authority is separate.

Embedded licensing metadata is evidence carried with the original font bytes,
not an assertion that this application can grant redistribution rights.
"""
from __future__ import annotations

import base64
import hashlib
import json
from pathlib import Path
import re
import stat
import zipfile
from types import SimpleNamespace
from typing import Literal

from fontTools.ttLib import TTFont
from pydantic import Field

from .media import probe
from .paths import contained_file,resource_root
from .story_reference_archives import Strict,Blob,SHA
from .story_reference_analysis import digest,file_hash
from .subtitle_fonts import prepare_imported_font

FONT_MAX_BYTES=30*1024*1024
BUNDLE_MAX_BYTES=128*1024*1024


class EmbeddedLicense(Strict):
    name_id:Literal[13,14]
    platform_id:int=Field(ge=0,le=65535,strict=True)
    encoding_id:int=Field(ge=0,le=65535,strict=True)
    language_id:int=Field(ge=0,le=65535,strict=True)
    bytes_base64:str=Field(max_length=512000)
    sha256:str=Field(pattern=SHA)
    text:str|None=Field(default=None,max_length=128000)


class StoryFont(Strict):
    version:Literal[1]=1
    authentication:Literal['external_history_not_authenticated']='external_history_not_authenticated'
    original_asset_id:str=Field(min_length=1,max_length=200)
    original_name:str=Field(min_length=1,max_length=255)
    source:Blob
    suffix:Literal['.ttf','.otf']
    family:str=Field(min_length=1,max_length=512)
    embedded_license:list[EmbeddedLicense]=Field(max_length=100)
    license_status:Literal['embedded_metadata_only','not_provided']
    bundled_files:dict[str,str]
    license_files:dict[str,Blob]
    runtime_files:dict[str,str]
    bundle_identity:str=Field(pattern=SHA)
    digest:str=Field(pattern=SHA)


def license_records(path):
    result=[]
    with TTFont(path,recalcTimestamp=False) as font:
        for record in font['name'].names:
            if record.nameID not in {13,14}:continue
            raw=record.string
            try:text=record.toUnicode()
            except UnicodeError:text=None
            result.append({'name_id':record.nameID,'platform_id':record.platformID,
                'encoding_id':record.platEncID,'language_id':record.langID,
                'bytes_base64':base64.b64encode(raw).decode(),
                'sha256':hashlib.sha256(raw).hexdigest(),'text':text})
    return sorted(result,key=lambda row:(row['name_id'],row['platform_id'],row['encoding_id'],row['language_id'],row['sha256']))


def bundled_manifest():
    folder=resource_root()/'assets/fonts'
    return {path.name:file_hash(path) for path in sorted(folder.iterdir()) if path.is_file()}


def checked_font(value):
    row=value if isinstance(value,StoryFont) else StoryFont.model_validate(value)
    body=row.model_dump()
    if digest({key:part for key,part in body.items() if key!='digest'})!=row.digest:
        raise ValueError('Font closure digest changed')
    if row.source.bytes>FONT_MAX_BYTES:raise ValueError('Font source exceeds 30 MiB')
    if any(token in row.original_name for token in ('/','\\',':')) or row.original_name in {'.','..'}:
        raise ValueError('Font source name is not portable')
    if row.license_status!=('embedded_metadata_only' if row.embedded_license else 'not_provided'):
        raise ValueError('Font licensing status differs from the carried metadata')
    for part in row.embedded_license:
        try:raw=base64.b64decode(part.bytes_base64,validate=True)
        except ValueError:raise ValueError('Invalid embedded font license encoding') from None
        if hashlib.sha256(raw).hexdigest()!=part.sha256:raise ValueError('Embedded font license SHA changed')
    names=set(row.bundled_files)
    if not names or any(not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,180}',name) or not re.fullmatch(SHA,sha) for name,sha in row.bundled_files.items()):
        raise ValueError('Invalid bundled font manifest')
    licenses={name for name in names if name.endswith('LICENSE.txt')}
    if not licenses or set(row.license_files)!=licenses or any(part.sha256!=row.bundled_files[name] for name,part in row.license_files.items()):
        raise ValueError('Bundled font license closure is incomplete')
    alias='imported-'+row.source.sha256+row.suffix
    if set(row.runtime_files)!=names|{alias} or any(not re.fullmatch(SHA,sha) for sha in row.runtime_files.values()) or any(row.runtime_files[name]!=sha for name,sha in row.bundled_files.items()):
        raise ValueError('Runtime font closure differs from the exact source and fallback files')
    return row


def collect_font(directory,config,ctx):
    """Resolve and verify the actual source before any export shortcut."""
    if not config.subtitle_style or not config.subtitle_style.font_asset:return None,{},None
    from .story_font_lineage import KEY,load_font
    if ctx.execution_context.get(KEY):
        row,bundle,asset,_=load_font(config,ctx)
        root=Path(directory)/'cache/story-fonts'/row.digest
        blobs={row.source.sha256:Path(asset['path'])}
        blobs.update({part.sha256:contained_file(root,'licenses/'+name) for name,part in row.license_files.items()})
        return row,blobs,bundle
    asset=ctx.asset(config.subtitle_style.font_asset)
    root=Path(directory)/'assets'
    try:relative=Path(asset['path']).absolute().relative_to(root.absolute()).as_posix()
    except ValueError:raise ValueError('Font source is outside the local asset library') from None
    path=contained_file(root,relative)
    metadata=probe(path)
    if metadata.get('type')!='font' or file_hash(path)!=asset.get('hash'):
        raise ValueError('Font source identity changed')
    bundle=prepare_imported_font(config.subtitle_style,ctx)
    manifest=bundled_manifest();licenses={};blobs={bundle.source_sha256:path}
    for name in manifest:
        if name.endswith('LICENSE.txt'):
            source=contained_file(resource_root()/'assets/fonts',name)
            licenses[name]={'sha256':manifest[name],'bytes':source.stat().st_size};blobs[manifest[name]]=source
    embedded=license_records(path)
    value={'version':1,'authentication':'external_history_not_authenticated',
        'original_asset_id':config.subtitle_style.font_asset,'original_name':asset['name'],
        'source':{'sha256':bundle.source_sha256,'bytes':path.stat().st_size},'suffix':path.suffix.lower(),
        'family':bundle.family,'embedded_license':embedded,
        'license_status':'embedded_metadata_only' if embedded else 'not_provided',
        'bundled_files':manifest,'license_files':licenses,
        'runtime_files':json.loads((bundle.directory/'font-manifest.json').read_text(encoding='utf-8'))['files'],
        'bundle_identity':bundle.identity}
    value['digest']=digest(value)
    return checked_font(value),blobs,bundle


def validate_font(row,source,licenses,style,directory):
    """Private-staging validation, with no native asset/job/cache promotion."""
    row=checked_font(row);source=Path(source)
    if not style or style.font_asset!=row.original_asset_id:raise ValueError('Font closure belongs to another configuration')
    if source.stat().st_size!=row.source.bytes or file_hash(source)!=row.source.sha256:
        raise ValueError('Font source bytes changed')
    metadata=probe(source)
    if metadata.get('type')!='font' or metadata['family']!=row.family:
        raise ValueError('Font source family/type differs from its closure')
    if license_records(source)!=[part.model_dump() for part in row.embedded_license]:
        raise ValueError('Font embedded license differs from original bytes')
    if bundled_manifest()!=row.bundled_files:
        raise ValueError('Installed fallback font resources differ from the archived native bundle')
    if set(licenses)!=set(row.license_files):raise ValueError('Bundled font license files are missing')
    for name,part in row.license_files.items():
        path=Path(licenses[name])
        if path.stat().st_size!=part.bytes or file_hash(path)!=part.sha256:
            raise ValueError('Bundled font license bytes changed')
    asset={'id':row.original_asset_id,'name':row.original_name,'path':str(source),'category':'font','hash':row.source.sha256,'metadata':metadata}
    def lookup(ident):
        if ident!=row.original_asset_id:raise ValueError('Unrelated font asset ID')
        return asset
    bundle=prepare_imported_font(style,SimpleNamespace(data_dir=Path(directory),asset=lookup))
    if bundle.identity!=row.bundle_identity or json.loads((bundle.directory/'font-manifest.json').read_text(encoding='utf-8'))['files']!=row.runtime_files:
        raise ValueError('Reproduced native font bundle differs from the archived render')
    return bundle


def validate_output_bundle(path,row,bundle,documents):
    """Compare the nested downloadable font ZIP with reproducible local bytes."""
    from .story_reference_archives import _json,MAX_MANIFEST
    from .subtitle_fonts import FILES
    path=Path(path);row=checked_font(row)
    if path.stat().st_size>BUNDLE_MAX_BYTES:raise ValueError('Native font ZIP exceeds the bundle limit')
    with zipfile.ZipFile(path) as archive:
        entries=archive.infolist();names=[entry.filename for entry in entries]
        if len(entries)>64 or len(set(names))!=len(names) or 'font-manifest.json' not in names:
            raise ValueError('Native font ZIP has duplicate or incomplete entries')
        if sum(entry.file_size for entry in entries)>BUNDLE_MAX_BYTES:raise ValueError('Expanded font ZIP exceeds the bundle limit')
        for entry in entries:
            if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]{0,180}',entry.filename) or entry.is_dir() or entry.flag_bits&1 or stat.S_IFMT(entry.external_attr>>16) not in {0,stat.S_IFREG} or entry.compress_type not in {zipfile.ZIP_STORED,zipfile.ZIP_DEFLATED}:
                raise ValueError('Native font ZIP contains an unsafe entry')
            if entry.file_size<1 or entry.file_size>200*max(1,entry.compress_size):raise ValueError('Native font ZIP compression ratio is unsupported')
        if archive.getinfo('font-manifest.json').file_size>MAX_MANIFEST:raise ValueError('Native font ZIP manifest is too large')
        manifest=_json(archive.read('font-manifest.json'))
        if set(manifest)!=set(bundle.evidence())|{'files','usage'} or {key:manifest[key] for key in bundle.evidence()}!=bundle.evidence():
            raise ValueError('Native font ZIP belongs to a different source or bundle')
        families=set()
        for name,document in documents.items():
            if name=='captions.json':
                for cue in document.get('renderer_cues',[]):families.update(cue.get('font_families',[]))
        delivery=documents.get('subtitle-delivery.json')
        if delivery and delivery.get('font_bundle'):
            families.update(FILES)
            evidence=delivery['font_bundle']
            if evidence.get('name')!='subtitle-fonts.zip' or evidence.get('sha256')!=file_hash(path) or any(evidence.get(key)!=part for key,part in bundle.evidence().items()):
                raise ValueError('Subtitle delivery font bundle proof differs from the actual ZIP')
        expected={'imported-'+row.source.sha256+row.suffix,FILES['DejaVu Sans'],*row.license_files}
        expected.update(FILES[family] for family in families if family in FILES)
        if set(names)!=expected|{'font-manifest.json'} or not isinstance(manifest['files'],dict) or manifest['files']!={name:row.runtime_files[name] for name in sorted(expected)}:
            raise ValueError('Native font ZIP differs from the exact required fallback files')
        for name in expected:
            checksum=hashlib.sha256()
            with archive.open(name) as stream:
                for chunk in iter(lambda:stream.read(1024*1024),b''):checksum.update(chunk)
            if checksum.hexdigest()!=row.runtime_files[name]:raise ValueError('Native font ZIP bytes differ from the reproduced bundle')
        expected_usage='Extract beside captions.ass; pass the extracted directory as FFmpeg ass fontsdir. Original imported font bytes are unchanged in the asset library.'
        if manifest['usage']!=expected_usage:raise ValueError('Unknown native font ZIP instructions')


def plan_mapping(store,row,intent):
    """Choose a local asset ID before publishing the durable import intention."""
    from .store import Conflict
    import uuid
    previous=intent.get('font')
    if previous:
        if set(previous)!={'digest','original_asset_id','local_asset_id','source_sha256'} or any(previous.get(key)!=value for key,value in {'digest':row.digest,'original_asset_id':row.original_asset_id,'source_sha256':row.source.sha256}.items()) or not re.fullmatch(r'[a-f0-9]{32}',str(previous.get('local_asset_id',''))):
            raise Conflict('Local font mapping changed after archive acceptance')
        return previous
    ident=None
    for asset in store.assets():
        if asset['id']==row.original_asset_id or not re.fullmatch(r'[a-f0-9]{32}',asset['id']) or asset.get('category')!='font' or asset.get('hash')!=row.source.sha256 or Path(asset['path']).suffix.lower()!=row.suffix:continue
        try:
            relative=Path(asset['path']).absolute().relative_to((store.directory/'assets').absolute()).as_posix()
            path=contained_file(store.directory/'assets',relative)
            if file_hash(path)==row.source.sha256 and asset.get('metadata',{}).get('type')=='font' and asset['metadata'].get('family')==row.family:ident=asset['id'];break
        except (ValueError,OSError):continue
    return {'digest':row.digest,'original_asset_id':row.original_asset_id,
            'local_asset_id':ident or uuid.uuid4().hex,'source_sha256':row.source.sha256}


def preflight_install(store,row,mapping):
    from .store import Conflict,NotFound
    root=store.directory/'cache/story-fonts'/row.digest
    marker=contained_file(root,'manifest.json',required=False)
    if marker.exists() and _read_json(marker)!=row.model_dump():raise Conflict('Existing immutable font proof differs; it was not overwritten')
    for name,part in row.license_files.items():
        path=contained_file(root,'licenses/'+name,required=False)
        if path.exists() and (path.stat().st_size!=part.bytes or file_hash(path)!=part.sha256):raise Conflict('Existing font license bytes changed')
    try:asset=store.asset(mapping['local_asset_id'])
    except NotFound:asset=None
    if asset:
        try:relative=Path(asset['path']).absolute().relative_to((store.directory/'assets').absolute()).as_posix()
        except ValueError:raise Conflict('Existing local font asset is outside the media library') from None
        destination=contained_file(store.directory/'assets',relative)
        if asset.get('hash')!=row.source.sha256 or asset.get('category')!='font' or asset.get('metadata',{}).get('type')!='font' or asset['metadata'].get('family')!=row.family or destination.suffix.lower()!=row.suffix:
            raise Conflict('Reserved font asset ID belongs to different local material')
    else:destination=contained_file(store.directory/'assets',mapping['local_asset_id']+row.suffix,required=False)
    if destination.exists() and (destination.stat().st_size!=row.source.bytes or file_hash(destination)!=row.source.sha256):raise Conflict('Reserved local font bytes changed; they were not overwritten')
    return destination,asset


def _read_json(path):
    from .story_reference_archives import _json,MAX_MANIFEST
    if Path(path).stat().st_size>MAX_MANIFEST:raise ValueError('Stored font proof exceeds the document limit')
    return _json(Path(path).read_bytes())


def read_origins(path):
    from datetime import datetime
    values=_read_json(path)
    if not isinstance(values,list) or len(values)>10000:raise ValueError('Invalid external font origin history')
    seen=set()
    for row in values:
        if not isinstance(row,dict) or set(row)!={'archive_sha256','authentication','accepted_at'} or not re.fullmatch(SHA,str(row['archive_sha256'])) or row['archive_sha256'] in seen or row['authentication']!='external_history_not_authenticated':
            raise ValueError('Invalid external font origin receipt')
        if not isinstance(row['accepted_at'],str) or datetime.fromisoformat(row['accepted_at'].replace('Z','+00:00')).tzinfo is None:
            raise ValueError('Invalid external font origin timestamp')
        seen.add(row['archive_sha256'])
    return values


def install_font(store,row,mapping,blobs,origin):
    from .story_reference_archives import _copy_new
    from .runtime import atomic_json
    destination,asset=preflight_install(store,row,mapping)
    root=store.directory/'cache/story-fonts'/row.digest
    origin_path=contained_file(root,'external-origins.json',required=False)
    origins=read_origins(origin_path) if origin_path.exists() else []
    previous=next((item for item in origins if item['archive_sha256']==origin['archive_sha256']),None)
    if previous and previous!=origin:
        from .store import Conflict
        raise Conflict('Existing font external origin changed; it is not overwritten')
    if not previous:origins.append(origin)
    atomic_json(origin_path,origins)
    if not destination.exists():_copy_new(blobs[row.source.sha256],destination)
    if asset is None:
        store.add_asset({'id':mapping['local_asset_id'],'name':row.original_name,'path':str(destination),
            'category':'font','hash':row.source.sha256,'metadata':{**probe(destination),
                'bytes':row.source.bytes,'archive_origin':origin,'license_status':row.license_status}})
    for name,part in row.license_files.items():
        path=contained_file(root,'licenses/'+name,required=False);path.parent.mkdir(parents=True,exist_ok=True)
        if not path.exists():_copy_new(blobs[part.sha256],path)
    marker=contained_file(root,'manifest.json',required=False)
    if not marker.exists():atomic_json(marker,row.model_dump())
