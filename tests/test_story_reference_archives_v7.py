"""Portable immutable approval history, hostile archives and actual fresh render."""
import copy
import json
from pathlib import Path
import stat
import zipfile

from PIL import Image
import pytest

from studio.store import Store, Conflict
from studio.story_reference_models import ReferenceAnalysisRequest, ProfileApproval
from studio.story_reference_analysis import analyze_reference, analysis_root, digest, file_hash, read_analysis
from studio.story_reference_profiles import approve_profile, read_profile
from studio.story_reference_archives import ArchiveRequest, export_archive, import_archive, inspect_archive, profile_origin


@pytest.fixture
def archive_source(tmp_path):
    directory=tmp_path/'original';store=Store(directory)
    path=directory/'assets'/'original.png'
    image=Image.new('RGB',(96,64),'#304050');image.paste('#D2DCE6',(48,0,96,64));image.save(path)
    asset=store.add_asset({'id':'original','name':'Цвета гавани.png','path':str(path),'category':'image','hash':file_hash(path),'metadata':{'type':'image','width':96,'height':64,'duration':0,'has_audio':False}})
    report=analyze_reference(path,directory,ReferenceAnalysisRequest(asset_id=asset['id'],expected_sha256=asset['hash'],roles=['style'],fields=['palette']))
    one=approve_profile(directory,ProfileApproval(analysis_id=report['id'],title='Версия один',observations=report['observations']))
    rows=copy.deepcopy(one['observations']);rows[0]['value']='#112233 #EEEEAA';rows[0]['provenance']='measured'
    two=approve_profile(directory,ProfileApproval(analysis_id=report['id'],expected_revision=1,title='Версия два',observations=rows))
    assert two['observations'][0]['provenance']=='user'
    bindings=[{'profile_id':one['id'],'revision':1,'digest':one['digest'],'fields':['palette'],'block_ids':['first']},
              {'profile_id':two['id'],'revision':2,'digest':two['digest'],'fields':['palette'],'block_ids':['second']}]
    return directory,store,bindings,one,two


def exported(source,include=True):
    directory,store,bindings,*_=source
    report=export_archive(directory,store,ArchiveRequest(bindings=bindings,include_source_media=include))
    return directory/'cache'/'reference-archives'/'exports'/(report['archive_id']+'.zip'),report


def unpack(path):
    with zipfile.ZipFile(path) as archive:return {row.filename:archive.read(row) for row in archive.infolist()}


def repack(path,entries):
    with zipfile.ZipFile(path,'w') as archive:
        for name,data in entries.items():archive.writestr(name,data)


def rewrite_manifest(entries,mutate):
    value=json.loads(entries['manifest.json']);mutate(value)
    value['digest']=digest({k:v for k,v in value.items() if k!='digest'})
    entries['manifest.json']=json.dumps(value).encode()


def test_roundtrip_all_revisions_binding_digests_source_mapping_and_reimport(archive_source,tmp_path,monkeypatch):
    path,export=exported(archive_source);destination=tmp_path/'restored';store=Store(destination)
    preview=inspect_archive(destination,path)
    assert preview['profiles'][0]['revisions']==2 and preview['source_media_count']==1
    assert preview['requires_explicit_acceptance'] and preview['authentication']=='external_history_not_authenticated'
    assert not store.assets() and not (destination/'reference-profiles').exists()
    with pytest.raises(ValueError,match='явно принять'):import_archive(destination,store,path,expected_sha256=export['sha256'])
    monkeypatch.setattr('studio.story_reference_analysis.analyze_reference',lambda *_a,**_k:pytest.fail('Import must not analyze or invoke a model'))
    result=import_archive(destination,store,path,expected_sha256=export['sha256'],accept_external_history=True)
    assert result['bindings']==archive_source[2] and result['paid_calls']==0
    for revision,original in enumerate(archive_source[3:],1):assert read_profile(destination,original['id'],revision)==original
    assert len(store.assets())==1 and store.assets()[0]['id']!='original'
    assert result['source_asset_ids_by_sha256'][store.assets()[0]['hash']]==store.assets()[0]['id']
    origins=profile_origin(destination,archive_source[3]['id']);assert len(origins)==1 and origins[0]['through_revision']==2
    again=import_archive(destination,store,path,expected_sha256=export['sha256'],accept_external_history=True)
    assert again['source_asset_ids_by_sha256']==result['source_asset_ids_by_sha256'] and len(store.assets())==1
    assert profile_origin(destination,archive_source[3]['id'])==origins
    raw=unpack(path);manifest=json.loads(raw['manifest.json'])
    assert len(raw)==1+len({blob['sha256'] for blob in manifest['blobs']})
    assert str(archive_source[0]).encode() not in raw['manifest.json'] and 'jobs' not in raw
    with store.connection() as db:assert db.execute('SELECT COUNT(*) FROM jobs').fetchone()[0]==0


def test_sources_are_excluded_unless_explicit_and_newer_local_history_is_preserved(archive_source,tmp_path):
    path,export=exported(archive_source,include=False);destination=tmp_path/'restored';store=Store(destination)
    assert inspect_archive(destination,path)['source_media_count']==0
    import_archive(destination,store,path,expected_sha256=export['sha256'],accept_external_history=True)
    assert store.assets()==[]
    prior=archive_source[4]
    three=approve_profile(destination,ProfileApproval(analysis_id=prior['id'],expected_revision=2,title='Локальная версия три',observations=prior['observations']))
    import_archive(destination,store,path,expected_sha256=export['sha256'],accept_external_history=True)
    assert read_profile(destination,prior['id'],3)==three
    assert json.loads((destination/'reference-profiles'/prior['id']/'index.json').read_text())['latest_revision']==3


def test_reexport_keeps_external_origin_and_new_local_revision(archive_source,tmp_path):
    path,first_export=exported(archive_source);middle=tmp_path/'middle';store=Store(middle)
    import_archive(middle,store,path,expected_sha256=first_export['sha256'],accept_external_history=True)
    prior=archive_source[4]
    local=approve_profile(middle,ProfileApproval(analysis_id=prior['id'],expected_revision=2,title='Локальная версия три',observations=prior['observations']))
    local_binding={'profile_id':local['id'],'revision':3,'digest':local['digest'],'fields':['palette'],'block_ids':['second']}
    second=export_archive(middle,store,ArchiveRequest(bindings=[local_binding],include_source_media=True))
    final=tmp_path/'final';final_store=Store(final)
    imported=import_archive(final,final_store,middle/'cache/reference-archives/exports'/(second['archive_id']+'.zip'),expected_sha256=second['sha256'],accept_external_history=True)
    assert imported['bindings']==[local_binding]
    assert read_profile(final,local['id'],3)==local
    origins=profile_origin(final,local['id'])
    assert [row['archive_sha256'] for row in origins]==[first_export['sha256'],second['sha256']]
    assert [row['through_revision'] for row in origins]==[2,3]
    assert origins[0]==profile_origin(middle,local['id'])[0]
    assert all(row['authentication']=='external_history_not_authenticated' for row in origins)
    assert len(final_store.assets())==1


@pytest.mark.parametrize('kind',['blob_sha','traversal','foreign_job','manifest_digest','revision_digest','fake_provenance','extra_secret','missing_revision'])
def test_rejects_tampered_or_unrelated_archive_before_promoting_any_assets(archive_source,tmp_path,kind):
    path,_=exported(archive_source);entries=unpack(path)
    if kind=='blob_sha':entries[next(name for name in entries if name.startswith('blobs/'))]=b'not an image'
    elif kind=='traversal':entries['../../jobs/foreign/config.json']=b'{}'
    elif kind=='foreign_job':entries['jobs/foreign/config.json']=b'{}'
    elif kind=='manifest_digest':
        value=json.loads(entries['manifest.json']);value['digest']='0'*64;entries['manifest.json']=json.dumps(value).encode()
    elif kind=='revision_digest':rewrite_manifest(entries,lambda value:value['profiles'][0]['revisions'][0].update(title='Changed title'))
    elif kind=='fake_provenance':
        def fake(value):
            revision=value['profiles'][0]['revisions'][1];revision['observations'][0]['provenance']='measured'
            revision['digest']=digest({k:v for k,v in revision.items() if k!='digest'})
            value['bindings'][1]['digest']=revision['digest']
        rewrite_manifest(entries,fake)
    elif kind=='extra_secret':rewrite_manifest(entries,lambda value:value.update(api_key='must-never-be-imported'))
    elif kind=='missing_revision':rewrite_manifest(entries,lambda value:value['profiles'][0]['revisions'].pop(0))
    corrupt=tmp_path/'corrupt.zip';repack(corrupt,entries);destination=tmp_path/'target';store=Store(destination)
    with pytest.raises(ValueError):import_archive(destination,store,corrupt,expected_sha256=file_hash(corrupt),accept_external_history=True)
    assert not store.assets() and not (destination/'reference-profiles').exists()


def test_duplicate_symlink_and_wrong_selected_archive_are_rejected(archive_source,tmp_path):
    path,export=exported(archive_source);entries=unpack(path);destination=tmp_path/'target';store=Store(destination)
    duplicate=tmp_path/'duplicate.zip'
    with pytest.warns(UserWarning):
        with zipfile.ZipFile(duplicate,'w') as archive:
            archive.writestr('manifest.json',entries['manifest.json']);archive.writestr('manifest.json',entries['manifest.json'])
    with pytest.raises(ValueError,match='Повторные'):inspect_archive(destination,duplicate)
    link=tmp_path/'link.zip'
    with zipfile.ZipFile(link,'w') as archive:
        for name,data in entries.items():
            info=zipfile.ZipInfo(name)
            if name.startswith('blobs/'):info.external_attr=(stat.S_IFLNK|0o777)<<16
            archive.writestr(info,data)
    with pytest.raises(ValueError,match='запрещённый'):inspect_archive(destination,link)
    with pytest.raises(ValueError,match='изменился после'):import_archive(destination,store,path,expected_sha256='0'*64,accept_external_history=True)
    assert not store.assets()


def test_conflicting_profile_or_broken_existing_frame_never_gets_overwritten(archive_source,tmp_path):
    path,export=exported(archive_source);destination=tmp_path/'target';store=Store(destination)
    import_archive(destination,store,path,expected_sha256=export['sha256'],accept_external_history=True)
    ident=archive_source[3]['id'];frame=analysis_root(destination,ident)/'frame-000.png';frame.write_bytes(b'broken user file')
    before=frame.read_bytes()
    with pytest.raises(Conflict,match='кадр'):import_archive(destination,store,path,expected_sha256=export['sha256'],accept_external_history=True)
    assert frame.read_bytes()==before and len(store.assets())==1


@pytest.mark.parametrize('cut',['archive-origins.json','revision-1.json','index.json'])
def test_crash_visible_history_always_has_external_provenance_and_retry_converges(archive_source,tmp_path,monkeypatch,cut):
    import studio.story_reference_archives as archives
    path,export=exported(archive_source);destination=tmp_path/'cut';store=Store(destination)
    original=archives.atomic_json
    def fail_after_write(path,value):
        original(path,value)
        if path.name==cut:raise OSError('Simulated process interruption after durable write')
    with monkeypatch.context() as patch:
        patch.setattr(archives,'atomic_json',fail_after_write)
        with pytest.raises(OSError,match='Simulated'):import_archive(destination,store,path,expected_sha256=export['sha256'],accept_external_history=True)
    profile_dir=destination/'reference-profiles'/archive_source[3]['id']
    for revision in (1,2):
        if not (profile_dir/f'revision-{revision}.json').exists():continue
        assert read_profile(destination,archive_source[3]['id'],revision)==archive_source[revision+2]
        assert profile_origin(destination,archive_source[3]['id'])[0]['authentication']=='external_history_not_authenticated'
    existing_assets=store.assets();assert len(existing_assets)==1
    receipt=import_archive(destination,store,path,expected_sha256=export['sha256'],accept_external_history=True)
    assert receipt['bindings']==archive_source[2] and store.assets()==existing_assets
    assert read_profile(destination,archive_source[3]['id'],2)==archive_source[4]
    assert len(profile_origin(destination,archive_source[3]['id']))==1


def test_playlist_named_as_video_cannot_resolve_external_sources(tmp_path):
    from studio.story_reference_archives import SourceMedia,_source_metadata
    path=tmp_path/'playlist.mp4';path.write_text('#EXTM3U\n#EXTINF:1,\nhttp://127.0.0.1:1/private.ts\n')
    with pytest.raises(ValueError,match='автономным контейнером'):
        _source_metadata(path,SourceMedia(sha256=file_hash(path),name='playlist.mp4',suffix='.mp4',category='video'))


def test_actual_video_source_roundtrip_and_foreign_lock(archive_source,tmp_path):
    import subprocess
    from filelock import FileLock
    from studio.runtime import ffmpeg
    directory,store,*_=archive_source;source=directory/'assets'/'film.mp4'
    subprocess.run([ffmpeg(),'-nostdin','-v','error','-y','-f','lavfi','-i','testsrc2=s=192x128:r=12:d=2','-c:v','libx264','-threads','1',str(source)],check=True)
    asset=store.add_asset({'id':'film','name':'Фрагмент.mp4','path':str(source),'category':'video','hash':file_hash(source),'metadata':{'type':'video','duration':2}})
    report=analyze_reference(source,directory,ReferenceAnalysisRequest(asset_id=asset['id'],expected_sha256=asset['hash'],end_seconds=1.7,max_frames=4,fields=['palette']))
    profile=approve_profile(directory,ProfileApproval(analysis_id=report['id'],title='Видео',observations=report['observations']))
    binding={'profile_id':profile['id'],'revision':1,'digest':profile['digest'],'fields':['palette'],'block_ids':[]}
    exported=export_archive(directory,store,ArchiveRequest(bindings=[binding],include_source_media=True));path=directory/'cache/reference-archives/exports'/(exported['archive_id']+'.zip')
    destination=tmp_path/'video-restore';target=Store(destination)
    lockroot=destination/'cache/reference-archives';lockroot.mkdir(parents=True)
    with FileLock(str(lockroot/'.import.lock')):
        with pytest.raises(Conflict,match='другим процессом'):
            import_archive(destination,target,path,expected_sha256=exported['sha256'],accept_external_history=True)
    assert not target.assets()
    receipt=import_archive(destination,target,path,expected_sha256=exported['sha256'],accept_external_history=True)
    restored=target.asset(receipt['source_asset_ids_by_sha256'][asset['hash']])
    assert Path(restored['path']).read_bytes()==source.read_bytes()
    assert restored['metadata']['type']=='video' and restored['metadata']['width']==192
    assert read_analysis(destination,report['id'])['digest']==report['digest']


@pytest.mark.integration
def test_fresh_import_actual_story_then_cache_only_preserves_exact_approved_versions(archive_source,tmp_path,monkeypatch):
    from autotube.models import StoryConfig
    from autotube import story,illustrations
    from studio.runtime import JobContext
    from studio.media import probe
    path,export=exported(archive_source);destination=tmp_path/'fresh';store=Store(destination)
    imported=import_archive(destination,store,path,expected_sha256=export['sha256'],accept_external_history=True)
    blocks=[{'block_id':'first','text':'Мара зажгла фонарь у тихой гавани.'},{'block_id':'second','text':'Ворота открылись, и путник вернулся домой.'}]
    cfg=StoryConfig(script_text='\n\n'.join(b['text'] for b in blocks),story_blocks=blocks,generation_count=2,reference_profiles=imported['bindings'],
        image_provider='demo',animation_provider='camera',animated_scene_count=0,thumbnail=False,image_size_mode='custom',image_width=320,image_height=320,
        output_resolution='480p',orientation='square',max_video_budget_usd=0)
    ctx=JobContext(destination,'fresh-story',store.asset,lambda:False,lambda *_:None)
    def forbidden(*_a,**_k):pytest.fail('Archive/cache-only must not generate missing media')
    with monkeypatch.context() as patch:
        patch.setattr(story,'_local_speech',forbidden);patch.setattr(illustrations,'render_illustration',forbidden)
        with pytest.raises(ValueError,match='готовых|озвучка|голос'):
            story.run_story(cfg.model_copy(update={'generation_policy':'cache_only'}),destination/'jobs/missing-media',ctx)
    actual=story.run_story(cfg,destination/'jobs/fresh-story',ctx)
    assert probe(destination/'jobs/fresh-story/output.mp4')['has_audio']
    assert [s['source_narration'] for s in actual['plan']['scenes']]==[b['text'] for b in blocks]
    assert all(s['image']['actual_provider']['provider']=='procedural_palette' for s in actual['plan']['scenes'])
    monkeypatch.setattr(story,'_local_speech',forbidden);monkeypatch.setattr(illustrations,'render_illustration',forbidden)
    rebuilt=story.run_story(cfg.model_copy(update={'generation_policy':'cache_only','subtitles':False}),destination/'jobs/cache-only',ctx)
    assert rebuilt['cache_hits']['audio']==rebuilt['cache_hits']['images']==2
    assert [s['image']['sha256'] for s in actual['plan']['scenes']]==[s['image']['sha256'] for s in rebuilt['plan']['scenes']]
    profiles=json.loads((destination/'jobs/cache-only/reference-profiles.json').read_text())['profiles']
    assert [p['profile']['digest'] for p in profiles]==[row['digest'] for row in archive_source[3:]]


def test_api_inspection_requires_explicit_acceptance_and_exposes_import_origin(archive_source,tmp_path):
    from fastapi.testclient import TestClient
    from studio.api import create_app
    path,export=exported(archive_source);app=create_app(tmp_path/'api');client=TestClient(app);headers={'X-Felinema':'1'}
    response=client.post('/api/story/references/archives/inspect',files={'archive':('profiles.zip',path.read_bytes(),'application/zip')},headers=headers)
    assert response.status_code==200,response.text
    report=response.json();body={'upload_id':report['upload_id'],'expected_sha256':report['archive_sha256']}
    rejected=client.post('/api/story/references/archives/import',json=body,headers=headers);assert rejected.status_code==400,rejected.text
    imported=client.post('/api/story/references/archives/import',json={**body,'accept_external_history':True},headers=headers)
    assert imported.status_code==200,imported.text
    profile=client.get('/api/story/references/profiles/'+archive_source[3]['id']+'/revisions/1').json()
    assert profile['digest']==archive_source[3]['digest'] and profile['archive_origin'][0]['authentication']=='external_history_not_authenticated'
    source_id=imported.json()['source_asset_ids_by_sha256'][archive_source[3]['source_sha256']]
    replay=client.post('/api/story/references/analyze',headers=headers,json={'asset_id':source_id,'expected_sha256':archive_source[3]['source_sha256'],'roles':['style'],'fields':['palette']})
    assert replay.status_code==200,replay.text
    assert replay.json()['cache_hit'] and replay.json().get('archive_origin')==profile['archive_origin']
    revised=client.post('/api/story/references/profiles',headers=headers,json={'analysis_id':profile['id'],'expected_revision':2,'title':'Локальная правка внешнего профиля','observations':profile['observations']})
    assert revised.status_code==200,revised.text
    assert revised.json()['revision']==3 and revised.json().get('archive_origin')==profile['archive_origin']
