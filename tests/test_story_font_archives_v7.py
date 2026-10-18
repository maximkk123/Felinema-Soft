"""Font transport proof uses real licensed font bytes and native libass output."""
import json
from pathlib import Path
import shutil

import numpy as np
import pytest

from autotube.models import StoryConfig
from studio.models import Subtitles,Cue
from studio.runtime import JobContext
from studio.store import Store
from studio.story_font_archives import collect_font,validate_font,StoryFont
from studio.story_reference_analysis import digest,file_hash
from studio.subtitles import write_subtitles
from test_imported_subtitle_fonts import imported_font,pixels


@pytest.fixture(scope='module')
def font_proof(tmp_path_factory):
    root=tmp_path_factory.mktemp('story-font-closure');store=Store(root/'source')
    asset=imported_font(store.directory/'assets/original.ttf');store.add_asset(asset)
    style=Subtitles(font_asset=asset['id'],animation='none',size=44,bold=False,outline=0,shadow=0)
    config=StoryConfig(script_text='The lamp glows.',subtitle_style=style)
    ctx=JobContext(store.directory,'original',store.asset,lambda:False,lambda *_:None)
    row,blobs,bundle=collect_font(store.directory,config,ctx)
    staging=root/'private-stage';staging.mkdir();source=staging/'source.ttf';shutil.copyfile(blobs[row.source.sha256],source)
    licenses={}
    for name,part in row.license_files.items():
        path=staging/name;shutil.copyfile(blobs[part.sha256],path);licenses[name]=path
    rebuilt=validate_font(row,source,licenses,style,staging/'runtime')
    return {'root':root,'store':store,'asset':asset,'config':config,'style':style,'row':row,'source':source,'licenses':licenses,'bundle':bundle,'rebuilt':rebuilt}


def test_font_closure_reproduces_real_mixed_script_glyphs_and_license_bytes(font_proof):
    case=font_proof;row=case['row']
    assert row.original_asset_id==case['style'].font_asset
    assert row.bundle_identity==case['bundle'].identity==case['rebuilt'].identity
    assert row.license_status=='embedded_metadata_only' and row.embedded_license
    assert all(file_hash(path)==row.license_files[name].sha256 for name,path in case['licenses'].items())
    frames=[]
    for name,bundle in [('original',case['bundle']),('reproduced',case['rebuilt'])]:
        folder=case['root']/name
        write_subtitles([Cue(start=0,end=2,text='Alice 123 — 猫回家 — مرحبا')],case['style'],folder,720,720,font_bundle=bundle)
        frame,log=pixels(folder/'captions.ass',bundle)
        assert 'Noto Sans CJK SC' in log and 'Noto Sans Arabic' in log
        frames.append(frame)
    assert np.array_equal(*frames)
    assert file_hash(Path(case['asset']['path']))==row.source.sha256


@pytest.mark.parametrize('damage',['source_bytes','embedded_license','missing_license','license_bytes','family','different_id','runtime_alias','bundle_identity','source_path'])
def test_font_closure_rejects_modified_source_license_identity(font_proof,tmp_path,damage):
    case=font_proof;value=case['row'].model_dump();source=case['source'];licenses=dict(case['licenses']);style=case['style']
    if damage=='source_bytes':source=tmp_path/'source.ttf';source.write_bytes(b'changed')
    elif damage=='embedded_license':value['embedded_license'][0]['text']='Changed license claim'
    elif damage=='missing_license':licenses.pop(next(iter(licenses)))
    elif damage=='license_bytes':
        path=tmp_path/'LICENSE.txt';path.write_text('changed');licenses[next(iter(licenses))]=path
    elif damage=='family':value['family']='Foreign family'
    elif damage=='different_id':style=style.model_copy(update={'font_asset':'foreign'})
    elif damage=='runtime_alias':value['runtime_files']['imported-'+value['source']['sha256']+value['suffix']]='a'*64
    elif damage=='bundle_identity':value['bundle_identity']='a'*64
    elif damage=='source_path':value['original_name']='../foreign.ttf'
    value['digest']=digest({key:part for key,part in value.items() if key!='digest'})
    with pytest.raises(ValueError):validate_font(StoryFont.model_validate(value),source,licenses,style,tmp_path/'runtime')
    assert case['store'].jobs()==[]


@pytest.fixture(scope='module')
def completed_font_story(tmp_path_factory):
    return build_completed_font(tmp_path_factory.mktemp('font-story')/'source')


def build_completed_font(directory):
    from scripts.verify_content_languages import settings
    from autotube.story import run_story
    from studio.runtime import atomic_json
    store=Store(directory)
    asset=imported_font(store.directory/'assets/original.ttf');store.add_asset(asset)
    raw=settings().model_dump();raw.update(thumbnail=False,output_resolution='480p',image_size_mode='custom',image_width=320,image_height=320)
    raw['subtitle_style'].update(font_asset=asset['id'],animation='none',word_mode='phrase',bold=False,outline=0,shadow=0,size=54)
    for row,text in zip(raw['translations']['subtitles']['segments'],['猫回家 — مرحبا بالعالم','灯照路 — عاد القارب']):row['text']=text
    raw['subtitle_delivery']={'spoken':{'files':['ass'],'embed':True},'display':{'files':['ass'],'embed':True},'default_track':'none'}
    job=store.enqueue({'mode':'story','config':StoryConfig.model_validate(raw).model_dump()})
    config=StoryConfig.model_validate(job['config']);root=store.directory/'jobs'/job['id'];root.mkdir(parents=True)
    atomic_json(root/'config.json',{'mode':'story','kind':'automatic','config':job['config'],'execution_context':job['execution_context']})
    result=run_story(config,root,JobContext(store.directory,job['id'],store.asset,lambda:False,lambda *_:None,execution_context=job['execution_context']))
    store.finish_job(job['id'],'completed',result=result)
    return store,store.job(job['id']),config,root,asset


def test_completed_font_story_fresh_import_immediate_native_rebuild(completed_font_story,tmp_path,monkeypatch):
    from uuid import uuid4
    from fastapi.testclient import TestClient
    from autotube.story import run_story
    from studio.api import create_app
    from studio.story_job_archives import ExportRequest,export_job,import_job_archive
    store,job,config,root,asset=completed_font_story
    original={path.name:file_hash(path) for path in root.iterdir() if path.is_file()}
    exported=export_job(store,job['id'],ExportRequest(include_font_source=True))
    archive=store.directory/'cache/story-archives/exports'/(exported['archive_id']+'.zip')
    app=create_app(tmp_path/'fresh');destination=app.state.store
    def forbidden(*args,**kwargs):pytest.fail('Font transfer called a provider or media generator')
    for target in ('autotube.story._local_speech','autotube.local_animation.procedural_animation','autotube.illustrations.render_illustration','autotube.agents.RoleRunner.run'):
        monkeypatch.setattr(target,forbidden)
    receipt=import_job_archive(destination,archive,expected_sha256=exported['sha256'],accept_external_history=True)
    imported=receipt['job'];import_root=destination.directory/'jobs'/imported['id']
    assert imported['config']['subtitle_style']['font_asset']==config.subtitle_style.font_asset
    fonts=[row for row in destination.assets() if row['category']=='font']
    assert len(fonts)==1 and fonts[0]['id']!=asset['id']
    assert file_hash(Path(fonts[0]['path']))==asset['hash']
    baseline=json.loads((root/'blocks.json').read_text())['config_snapshot']
    assert file_hash(import_root/baseline['file'])==baseline['sha256']
    client=TestClient(app,headers={'X-Felinema':'1'})
    response=client.post('/api/story/jobs/'+imported['id']+'/rebuild',json={'config':imported['config'],'request_id':str(uuid4())})
    assert response.status_code==200,response.text
    child=response.json();child_config=StoryConfig.model_validate(child['config']);output=destination.directory/'jobs'/child['id']
    result=run_story(child_config,output,JobContext(destination.directory,child['id'],destination.asset,lambda:False,lambda *_:None,execution_context=child['execution_context']))
    assert result['cache_hits']=={'audio':2,'images':2,'motion':2}
    for name in ('narration.wav','captions.ass','captions-spoken.ass','captions-display.ass','subtitle-fonts.zip'):
        assert file_hash(output/name)==original[name]
    assert file_hash(Path(asset['path']))==asset['hash']
    assert {name:file_hash(root/name) for name in original}==original


def font_archive(case):
    from studio.story_job_archives import ExportRequest,export_job
    store,job,*_=case
    exported=export_job(store,job['id'],ExportRequest(include_font_source=True))
    return store.directory/'cache/story-archives/exports'/(exported['archive_id']+'.zip'),exported


def imported_font_job(case,directory):
    from studio.api import create_app
    from studio.story_job_archives import import_job_archive
    app=create_app(directory);archive,exported=font_archive(case)
    receipt=import_job_archive(app.state.store,archive,expected_sha256=exported['sha256'],accept_external_history=True)
    return app,receipt,archive,exported


def no_generation(monkeypatch):
    def forbidden(*args,**kwargs):pytest.fail('Font transport called a generator or editorial provider')
    for target in ('autotube.story._local_speech','autotube.local_animation.procedural_animation','autotube.illustrations.render_illustration','autotube.agents.RoleRunner.run'):
        monkeypatch.setattr(target,forbidden)


def replay(app,job):
    from uuid import uuid4
    from fastapi.testclient import TestClient
    from autotube.story import run_story
    store=app.state.store;client=TestClient(app,headers={'X-Felinema':'1'})
    response=client.post('/api/story/jobs/'+job['id']+'/rebuild',json={'config':job['config'],'request_id':str(uuid4())})
    assert response.status_code==200,response.text
    child=response.json();output=store.directory/'jobs'/child['id']
    result=run_story(StoryConfig.model_validate(child['config']),output,JobContext(store.directory,child['id'],store.asset,lambda:False,lambda *_:None,execution_context=child['execution_context']))
    store.finish_job(child['id'],'completed',result=result)
    return store.job(child['id']),output


def test_font_export_requires_explicit_original_bytes(completed_font_story):
    from studio.story_job_archives import ExportRequest,export_job
    store,job,*_=completed_font_story
    with pytest.raises(ValueError,match='Явно включите исходный TTF/OTF'):
        export_job(store,job['id'],ExportRequest())


def test_font_reexport_three_stores_preserves_original_closure_and_external_history(completed_font_story,tmp_path,monkeypatch):
    from studio.story_job_archives import ExportRequest,export_job,import_job_archive,inspect_job_archive
    from studio.story_font_lineage import KEY,LINEAGE_KEY,load_font
    from studio.api import create_app
    app,receipt,archive,first=imported_font_job(completed_font_story,tmp_path/'first')
    no_generation(monkeypatch)
    child,root=replay(app,receipt['job']);store=app.state.store
    exported=export_job(store,child['id'],ExportRequest(include_font_source=True))
    second_archive=store.directory/'cache/story-archives/exports'/(exported['archive_id']+'.zip')
    destination=create_app(tmp_path/'second');target=destination.state.store
    report=inspect_job_archive(target,second_archive)
    assert report['font']['prior_external_origins']==1 and not target.assets() and not target.jobs()
    second=import_job_archive(target,second_archive,expected_sha256=exported['sha256'],accept_external_history=True)
    again,output=replay(destination,second['job'])
    assert child['execution_context'][LINEAGE_KEY]['token']!=again['execution_context'][LINEAGE_KEY]['token']
    assert receipt['font']['local_asset_id']!=second['font']['local_asset_id']!=completed_font_story[4]['id']
    assert again['config']['subtitle_style']['font_asset']==completed_font_story[2].subtitle_style.font_asset
    artifact=json.loads((output/'font-archive-origin.json').read_text())
    assert [row['archive_sha256'] for row in artifact['external_history']]==[first['sha256'],exported['sha256']]
    assert artifact['current_permission']=={'paid_generation':False,'publication':False}
    assert all(row['authentication']=='external_history_not_authenticated' for row in artifact['external_history'])
    ctx=JobContext(target.directory,again['id'],target.asset,lambda:False,lambda *_:None,execution_context=again['execution_context'])
    font,bundle,asset,intent=load_font(StoryConfig.model_validate(again['config']),ctx)
    assert font.digest==receipt['font']['digest']==second['font']['digest']
    for name in ('narration.wav','captions.ass','captions-spoken.ass','captions-display.ass','subtitle-fonts.zip'):
        assert file_hash(output/name)==file_hash(completed_font_story[3]/name)
    import shutil
    shutil.rmtree(app.state.store.directory);shutil.rmtree(completed_font_story[0].directory/'cache/subtitle-fonts')
    assert load_font(StoryConfig.model_validate(again['config']),ctx)[1].identity==bundle.identity
    assert again['result']['cache_hits']=={'audio':2,'images':2,'motion':2}


def test_imported_font_previews_are_job_bound_and_recheck_source_before_cached_result(completed_font_story,tmp_path,monkeypatch):
    from fastapi.testclient import TestClient
    app,receipt,*_=imported_font_job(completed_font_story,tmp_path/'fresh');store=app.state.store;job=receipt['job']
    no_generation(monkeypatch)
    client=TestClient(app,headers={'X-Felinema':'1'})
    info=client.get('/api/story/jobs/'+job['id']+'/archive-font')
    assert info.status_code==200,info.text
    assert info.json()['original_asset_id']==job['config']['subtitle_style']['font_asset']
    assert info.json()['local_asset_id']==receipt['font']['local_asset_id']
    style=job['config']['subtitle_style'];payload={'config':style,'text':'Alice 猫 — مرحبا','format':'1:1','story_job_id':job['id']}
    png=client.post('/api/subtitles/preview',json=payload)
    assert png.status_code==200,png.text
    assert png.json()['image'].startswith('data:image/png;base64,')
    animated={'style':style,'text':payload['text'],'format':'1:1','story_job_id':job['id']}
    video=client.post('/api/subtitle-styles/preview',json=animated)
    assert video.status_code==200,video.text
    assert client.get(video.json()['video_url']).status_code==200
    assert client.post('/api/subtitles/preview',json={key:part for key,part in payload.items() if key!='story_job_id'}).status_code==404
    path=Path(store.asset(receipt['font']['local_asset_id'])['path']);path.write_bytes(b'changed source bytes')
    refused=client.post('/api/subtitle-styles/preview',json=animated)
    assert refused.status_code==400 and 'Mapped local font asset was changed' in refused.text
    assert client.post('/api/subtitles/preview',json=payload).status_code==422
    assert client.get('/api/story/jobs/'+job['id']+'/archive-font').status_code==400


@pytest.mark.parametrize('damage',['copied_context','copied_receipt','wrong_local_id','license_bytes','wrong_bundle','foreign_history'])
def test_imported_font_rejects_local_authority_and_proof_tampering(completed_font_story,tmp_path,monkeypatch,damage):
    from studio.story_font_lineage import load_font,KEY,LINEAGE_KEY
    from studio.store import encoded
    app,receipt,*_=imported_font_job(completed_font_story,tmp_path/'fresh');store=app.state.store;job=receipt['job']
    no_generation(monkeypatch)
    if damage=='copied_receipt':job,_=replay(app,job)
    config=StoryConfig.model_validate(job['config']);context=job['execution_context']
    if damage in {'copied_context','copied_receipt'}:
        fake=store.enqueue({'mode':'story','config':job['config'],'execution_context':context})
        job=fake
    elif damage=='wrong_local_id':
        intent_path=store.directory/'cache/story-archives/imports'/(receipt['archive_sha256']+'.json')
        intent=json.loads(intent_path.read_text());intent['font']['local_asset_id']='f'*32;intent_path.write_text(json.dumps(intent))
    elif damage=='license_bytes':
        path=next((store.directory/'cache/story-fonts'/receipt['font']['digest']/'licenses').iterdir());path.write_text('changed')
    elif damage=='wrong_bundle':
        path=store.directory/'cache/story-fonts'/receipt['font']['digest']/'manifest.json';value=json.loads(path.read_text());value['bundle_identity']='f'*64;path.write_text(json.dumps(value))
    elif damage=='foreign_history':
        path=store.directory/'cache/story-fonts'/receipt['font']['digest']/'external-origins.json';path.write_text('[]')
    ctx=JobContext(store.directory,job['id'],store.asset,lambda:False,lambda *_:None,execution_context=context)
    with pytest.raises((ValueError,RuntimeError,FileNotFoundError)):
        load_font(config,ctx)


@pytest.mark.parametrize('point',['origin','asset','license','manifest'])
def test_font_import_retry_keeps_durable_origin_and_never_replaces_local_assets(completed_font_story,tmp_path,monkeypatch,point):
    from studio.story_job_archives import import_job_archive
    from studio.story_font_lineage import load_font
    import studio.story_font_archives as fonts
    import studio.runtime as runtime
    import studio.story_reference_archives as archives
    store=Store(tmp_path/'fresh');archive,exported=font_archive(completed_font_story)
    original_json=runtime.atomic_json;original_copy=archives._copy_new;original_add=store.add_asset
    def fail_json(path,data):
        path=Path(path)
        if 'story-fonts' in str(path) and ((point=='origin' and path.name=='external-origins.json') or (point=='manifest' and path.name=='manifest.json')):raise OSError('injected durable font checkpoint interruption')
        return original_json(path,data)
    def fail_copy(source,target):
        if point=='license' and 'story-fonts' in str(target) and '/licenses/' in Path(target).as_posix():raise OSError('injected font license interruption')
        return original_copy(source,target)
    def fail_add(asset):
        if point=='asset' and asset.get('category')=='font':raise OSError('injected font asset interruption')
        return original_add(asset)
    with monkeypatch.context() as patch:
        patch.setattr(runtime,'atomic_json',fail_json);patch.setattr(archives,'_copy_new',fail_copy);patch.setattr(store,'add_asset',fail_add)
        with pytest.raises(OSError,match='injected'):
            import_job_archive(store,archive,expected_sha256=exported['sha256'],accept_external_history=True)
    intents=list((store.directory/'cache/story-archives/imports').glob('*.json'));assert len(intents)==1
    intent=json.loads(intents[0].read_text());assert intent['font'] and not store.jobs()
    if store.assets():assert (store.directory/'cache/story-fonts'/intent['font']['digest']/'external-origins.json').is_file()
    receipt=import_job_archive(store,archive,expected_sha256=exported['sha256'],accept_external_history=True)
    assert receipt['font']==intent['font'] and len(store.assets())==1
    job=receipt['job'];ctx=JobContext(store.directory,job['id'],store.asset,lambda:False,lambda *_:None,execution_context=job['execution_context'])
    assert load_font(StoryConfig.model_validate(job['config']),ctx)[0].digest==intent['font']['digest']


@pytest.mark.parametrize('damage',['traversal','duplicate','manifest','changed_alias','missing_license','compression_bomb','symlink'])
def test_native_font_download_zip_rejects_unsafe_or_unreproducible_bytes(completed_font_story,tmp_path,damage):
    import zipfile
    from studio.story_font_archives import collect_font,validate_output_bundle
    store,job,config,root,_=completed_font_story
    row,_,bundle=collect_font(store.directory,config,JobContext(store.directory,job['id'],store.asset,lambda:False,lambda *_:None,execution_context=job['execution_context']))
    with zipfile.ZipFile(root/'subtitle-fonts.zip') as archive:files={name:archive.read(name) for name in archive.namelist()}
    if damage=='traversal':files['../foreign.ttf']=b'foreign'
    elif damage=='manifest':
        value=json.loads(files['font-manifest.json']);value['bundle_identity']='f'*64;files['font-manifest.json']=json.dumps(value).encode()
    elif damage=='changed_alias':files['imported-'+row.source.sha256+row.suffix]=b'changed source alias'
    elif damage=='missing_license':files.pop(next(name for name in files if name.endswith('LICENSE.txt')))
    elif damage=='compression_bomb':files['payload.ttf']=b'0'*100000
    path=tmp_path/'invalid.zip'
    with zipfile.ZipFile(path,'w',compression=zipfile.ZIP_DEFLATED) as archive:
        for name,data in files.items():archive.writestr(name,data)
        if damage=='duplicate':
            with pytest.warns(UserWarning,match='Duplicate'):archive.writestr('font-manifest.json',files['font-manifest.json'])
        if damage=='symlink':
            entry=zipfile.ZipInfo('symlink.ttf');entry.create_system=3;entry.external_attr=(0o120777<<16);archive.writestr(entry,'/private/font.ttf')
    documents={name:json.loads((root/name).read_text()) for name in ('captions.json','subtitle-delivery.json')}
    with pytest.raises(ValueError):validate_output_bundle(path,row,bundle,documents)


@pytest.mark.parametrize('damage',['source_blob','invalid_font_format','missing_closure','license_fact','original_id','foreign_binding','bundle','font_history'])
def test_hostile_font_story_zip_is_rejected_before_asset_or_job_promotion(completed_font_story,tmp_path,damage):
    from test_story_job_archives_v7 import altered_archive
    from studio.story_job_archives import import_job_archive
    archive,_=font_archive(completed_font_story)
    def mutate(files,manifest):
        row=manifest['portable']['font']
        if damage=='source_blob':files['portable/blobs/'+row['source']['sha256']]=b'changed'
        elif damage=='invalid_font_format':
            import hashlib
            old=row['source']['sha256'];files.pop('portable/blobs/'+old)
            raw=b'not a valid OpenType font despite self-consistent unsigned hashes';new=hashlib.sha256(raw).hexdigest()
            files['portable/blobs/'+new]=raw;row['source']={'sha256':new,'bytes':len(raw)}
            row['runtime_files']['imported-'+new+row['suffix']]=row['runtime_files'].pop('imported-'+old+row['suffix'])
        elif damage=='missing_closure':manifest['portable'].pop('font')
        elif damage=='license_fact':row['embedded_license'][0]['text']='Invented license'
        elif damage=='original_id':row['original_asset_id']='foreign-source-id'
        elif damage=='bundle':row['bundle_identity']='f'*64
        elif damage=='foreign_binding':
            source=json.loads(files['revision-config.json']);source['execution_context']['story_archive_font']={'version':1,'archive_sha256':'f'*64,'digest':row['digest']};files['revision-config.json']=json.dumps(source).encode()
        elif damage=='font_history':manifest['portable']['font_history']=[{'archive_sha256':'f'*64}]
        row['digest']=digest({key:part for key,part in row.items() if key!='digest'})
    altered=altered_archive(archive,tmp_path/'hostile.zip',mutate);store=Store(tmp_path/'fresh')
    with pytest.raises(ValueError):import_job_archive(store,altered,expected_sha256=file_hash(altered),accept_external_history=True)
    assert not store.assets() and not store.jobs()
    assert not list((store.directory/'cache/story').rglob('manifest.json'))
    assert not (store.directory/'cache/story-fonts').exists()


def test_sealed_factual_and_font_receipts_survive_together_without_editorial_or_media_calls(tmp_path,monkeypatch):
    from test_factual_spoken_v7 import prepare
    from studio.runtime import atomic_json
    from studio.api import create_app
    from studio.story_job_archives import ExportRequest,export_job,import_job_archive
    from autotube.story import run_story
    source=Store(tmp_path/'original');service,_,episode,payload,calls=prepare(source.directory,monkeypatch)
    asset=imported_font(source.directory/'assets/factual.ttf');source.add_asset(asset)
    config=StoryConfig.model_validate(payload['config'])
    config.subtitle_style=Subtitles(font_asset=asset['id'],animation='none',word_mode='phrase')
    from studio.creative_policies import resolve_creative
    config=resolve_creative(config) # Explicit visual-style change, as in the editor.
    job=source.enqueue({**payload,'config':config.model_dump()});config=StoryConfig.model_validate(job['config'])
    root=source.directory/'jobs'/job['id'];root.mkdir(parents=True)
    atomic_json(root/'config.json',{key:job[key] for key in ('mode','kind','config','execution_context')})
    result=run_story(config,root,JobContext(source.directory,job['id'],source.asset,lambda:False,lambda *_:None,execution_context=job['execution_context']))
    source.finish_job(job['id'],'completed',result=result);assert len(calls)==5
    service.get_job=source.job
    service._update(episode['id'],state='running',job_id=job['id'])
    service.reconcile();service._finish_metadata()
    assert service.episode(episode['id'])['state']=='ready'
    original_proof=(root/'spoken-review.json').read_bytes()
    exported=export_job(source,job['id'],ExportRequest(include_font_source=True))
    archive=source.directory/'cache/story-archives/exports'/(exported['archive_id']+'.zip')
    app=create_app(tmp_path/'fresh');target=app.state.store
    no_generation(monkeypatch)
    receipt=import_job_archive(target,archive,expected_sha256=exported['sha256'],accept_external_history=True)
    child,output=replay(app,receipt['job'])
    assert child['execution_context']['sealed_factual_lineage']['token']
    assert child['execution_context']['story_archive_font_lineage']['token']
    assert child['execution_context']['publish_policy']=='never'
    assert (output/'spoken-review.json').read_bytes()==original_proof
    assert file_hash(output/'narration.wav')==file_hash(root/'narration.wav')
    assert file_hash(output/'subtitle-fonts.zip')==file_hash(root/'subtitle-fonts.zip')
    assert len(calls)==5 and child['result']['cache_hits']['images']==1
    assert json.loads((output/'font-archive-origin.json').read_text())['external_history'][0]['archive_sha256']==exported['sha256']
    assert json.loads((output/'factual-archive-origin.json').read_text())['external_history'][0]['archive_sha256']==exported['sha256']


def test_changed_imported_font_blocks_completed_shortcut_before_any_generator(completed_font_story,tmp_path,monkeypatch):
    from autotube.story import run_story
    app,receipt,*_=imported_font_job(completed_font_story,tmp_path/'fresh');store=app.state.store
    no_generation(monkeypatch);child,root=replay(app,receipt['job'])
    original={name:file_hash(root/name) for name in ('completion.json','output.mp4','narration.wav')}
    path=Path(store.asset(receipt['font']['local_asset_id'])['path']);path.write_bytes(b'modified after completion')
    ctx=JobContext(store.directory,child['id'],store.asset,lambda:False,lambda *_:None,execution_context=child['execution_context'])
    with pytest.raises(ValueError,match='Mapped local font asset was changed'):
        run_story(StoryConfig.model_validate(child['config']),root,ctx)
    assert {name:file_hash(root/name) for name in original}==original


def test_font_mapping_reuses_exact_local_content_and_preserves_colliding_original_id(completed_font_story,tmp_path):
    from studio.story_job_archives import import_job_archive
    from studio.story_font_lineage import load_font
    store=Store(tmp_path/'fresh');original=completed_font_story[4]
    foreign=imported_font(store.directory/'assets/original.ttf','DejaVuSans.ttf');store.add_asset(foreign)
    same_path=store.directory/'assets'/('a'*32+'.ttf');shutil.copyfile(original['path'],same_path)
    local={**original,'id':'a'*32,'name':'previous local copy.ttf','path':str(same_path)};store.add_asset(local)
    before={asset['id']:dict(asset) for asset in store.assets()}
    archive,exported=font_archive(completed_font_story)
    receipt=import_job_archive(store,archive,expected_sha256=exported['sha256'],accept_external_history=True)
    assert receipt['font']['local_asset_id']==local['id'] and len(store.assets())==2
    assert {asset['id']:dict(asset) for asset in store.assets()}==before
    job=receipt['job'];ctx=JobContext(store.directory,job['id'],store.asset,lambda:False,lambda *_:None,execution_context=job['execution_context'])
    row,_,asset,_=load_font(StoryConfig.model_validate(job['config']),ctx)
    assert row.original_asset_id==foreign['id'] and asset['id']==local['id']
    assert file_hash(Path(foreign['path']))==foreign['hash']


def test_retry_refuses_changed_mapped_font_and_keeps_local_changes(completed_font_story,tmp_path):
    from studio.story_job_archives import import_job_archive
    from studio.store import Conflict
    app,receipt,archive,exported=imported_font_job(completed_font_story,tmp_path/'fresh');store=app.state.store
    path=Path(store.asset(receipt['font']['local_asset_id'])['path']);path.write_bytes(b'user changed local source')
    with pytest.raises(Conflict,match='Reserved local font bytes changed'):
        import_job_archive(store,archive,expected_sha256=exported['sha256'],accept_external_history=True)
    assert path.read_bytes()==b'user changed local source' and len(store.jobs())==1
