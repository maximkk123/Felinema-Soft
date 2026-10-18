"""Native revision ZIP portability uses real completed Story and cache bytes."""
import json
import zipfile

from PIL import Image
import pytest

from autotube.models import StoryConfig
from autotube.story import run_story
from studio.runtime import JobContext,atomic_json
from studio.store import Store
from studio.story_reference_analysis import analyze_reference,file_hash
from studio.story_reference_models import ReferenceAnalysisRequest,ProfileApproval
from studio.story_reference_profiles import approve_profile
from studio.story_job_archives import ExportRequest,export_job,inspect_job_archive


@pytest.fixture
def completed_story(tmp_path):
    source=Store(tmp_path/'source')
    path=source.directory/'assets/palette.png'
    image=Image.new('RGB',(64,64),'#304050');image.paste('#D2DCE6',(32,0,64,64));image.save(path)
    source.add_asset({'id':'palette','name':'Palette.png','path':str(path),'category':'image','hash':file_hash(path),'metadata':{}})
    analysis=analyze_reference(path,source.directory,ReferenceAnalysisRequest(asset_id='palette',expected_sha256=file_hash(path),roles=['style'],fields=['palette']))
    profile=approve_profile(source.directory,ProfileApproval(analysis_id=analysis['id'],title='Archive palette',observations=analysis['observations']))
    binding={'profile_id':profile['id'],'revision':profile['revision'],'digest':profile['digest'],'fields':['palette'],'block_ids':[]}
    config=StoryConfig(script_text='The lamp glows. The gate opens.',generation_count=2,
        story_blocks=[{'block_id':'one','text':'The lamp glows.'},{'block_id':'two','text':'The gate opens.'}],
        language='en',voice='en',image_provider='demo',animation_provider='demo',animated_scene_count=2,
        clip_seconds=3,image_size_mode='custom',image_width=320,image_height=320,output_resolution='480p',orientation='square',thumbnail=False,max_video_budget_usd=0,
        reference_profiles=[binding])
    job=source.enqueue({'mode':'story','config':config.model_dump()})
    config=StoryConfig.model_validate(job['config']) # Worker parses the persisted JSON, including numeric defaults.
    root=source.directory/'jobs'/job['id'];root.mkdir(parents=True)
    atomic_json(root/'config.json',{'mode':'story','kind':'automatic','config':config.model_dump(),'execution_context':{}})
    result=run_story(config,root,JobContext(source.directory,job['id'],source.asset,lambda:False,lambda *_:None))
    source.finish_job(job['id'],'completed',result=result)
    return source,source.job(job['id']),config


def test_native_portable_export_inspection_keeps_exact_bound_baseline_and_used_cache(completed_story,tmp_path):
    source,job,config=completed_story
    private=source.directory/'cache/story/image'/('f'*64);private.mkdir(parents=True)
    (private/'private-user-file.txt').write_text('unrelated bytes must never enter export')
    exported=export_job(source,job['id'],ExportRequest())
    path=source.directory/'cache/story-archives/exports'/(exported['archive_id']+'.zip')
    destination=Store(tmp_path/'fresh')
    report=inspect_job_archive(destination,path)
    assert report['requires_explicit_acceptance'] and report['profiles_included'] and report['paid_calls']==0
    assert not destination.jobs() and not destination.assets()
    assert not (destination.directory/'reference-profiles').exists()
    with zipfile.ZipFile(path) as archive:
        manifest=json.loads(archive.read('revision-manifest.json'))
        assert manifest['job_id']==job['id'] and manifest['portable']['version']==1
        assert not any('private-user' in name for name in archive.namelist())
        assert all(str(source.directory).encode() not in archive.read(name) for name in archive.namelist() if name.endswith('.json'))
        baseline=json.loads(archive.read('blocks.json'))['config_snapshot']
        assert baseline['sha256']==file_hash(source.directory/'jobs'/job['id']/baseline['file'])
        assert archive.read(baseline['file'])==(source.directory/'jobs'/job['id']/baseline['file']).read_bytes()
        groups=[row['directory'].split('/')[0] for row in manifest['portable']['cache']]
        assert groups.count('image')==2 and groups.count('motion')==2 and groups.count('prepared-script')==1
        assert 'image/'+'f'*64 not in [row['directory'] for row in manifest['portable']['cache']]


def test_fresh_import_rebuild_uses_only_imported_media_and_retains_c29_baseline(completed_story,tmp_path,monkeypatch):
    from uuid import uuid4
    from fastapi.testclient import TestClient
    from studio.api import create_app
    from studio.story_job_archives import import_job_archive
    from studio.story_reference_profiles import read_profile
    from autotube import story
    source,job,config=completed_story
    exported=export_job(source,job['id'],ExportRequest())
    path=source.directory/'cache/story-archives/exports'/(exported['archive_id']+'.zip')
    app=create_app(tmp_path/'fresh');destination=app.state.store
    def forbidden(*_a,**_kw):pytest.fail('Fresh import generated or analyzed media')
    monkeypatch.setattr(story,'_local_speech',forbidden)
    monkeypatch.setattr('autotube.local_animation.procedural_animation',forbidden)
    monkeypatch.setattr('autotube.illustrations.render_illustration',forbidden)
    monkeypatch.setattr('studio.story_reference_analysis.analyze_reference',forbidden)
    receipt=import_job_archive(destination,path,expected_sha256=exported['sha256'],accept_external_history=True)
    imported=receipt['job'];root=destination.directory/'jobs'/imported['id']
    assert imported['id']!=job['id'] and imported['status']=='completed'
    assert imported['config']['generation_policy']=='cache_only' and not imported['config']['paid_generation_approved']
    assert not (root/'completion.json').exists() and (root/'archive-evidence/completion.json').exists()
    binding=config.reference_profiles[0]
    assert read_profile(destination.directory,binding.profile_id,binding.revision)['digest']==binding.digest
    client=TestClient(app,headers={'X-Felinema':'1'})
    gallery=client.get('/api/story/jobs/'+imported['id']+'/scenes').json()
    assert all(row['visual_review']['source_available'] for row in gallery['scenes']),gallery
    baseline=json.loads((root/'blocks.json').read_text())['config_snapshot']
    assert file_hash(root/baseline['file'])==baseline['sha256']
    request={'config':imported['config'],'request_id':str(uuid4())}
    response=client.post('/api/story/jobs/'+imported['id']+'/rebuild',json=request)
    assert response.status_code==200,response.text
    rebuilt=response.json();rebuilt_config=StoryConfig.model_validate(rebuilt['config'])
    result=run_story(rebuilt_config,destination.directory/'jobs'/rebuilt['id'],JobContext(destination.directory,rebuilt['id'],destination.asset,lambda:False,lambda *_:None))
    assert result['cache_hits']['images']==result['cache_hits']['motion']==result['cache_hits']['audio']==2
    original=json.loads((source.directory/'jobs'/job['id']/'blocks.json').read_text())
    after=json.loads((destination.directory/'jobs'/rebuilt['id']/'blocks.json').read_text())
    assert [row['narration'] for row in original['scenes']]==[row['narration'] for row in after['scenes']]
    for before,row in zip(original['scenes'],after['scenes']):
        for kind,path_key in (('image','path'),('voice','source')):
            assert file_hash(before[kind][path_key])==file_hash(row[kind][path_key])
        assert [file_hash(part['path']) for part in before['clips']]==[file_hash(part['path']) for part in row['clips']]
    edited=rebuilt_config.model_dump();edited['story_blocks']=gallery['authored_blocks']
    edited['story_blocks'][0]['text']='An entirely different sea appears.'
    edited['script_text']='\n\n'.join(block['text'] for block in edited['story_blocks'])
    from studio.story_visual_review import visual_review_report
    report=visual_review_report(StoryConfig.model_validate(edited),destination.directory)
    assert report['errors'],report
    again=import_job_archive(destination,path,expected_sha256=exported['sha256'],accept_external_history=True)
    assert again['job']['id']==imported['id']


def archive_file(completed_story):
    source,job,_=completed_story
    result=export_job(source,job['id'],ExportRequest())
    return source.directory/'cache/story-archives/exports'/(result['archive_id']+'.zip'),result


def altered_archive(path,target,mutate):
    import hashlib
    from studio.story_job_archives import _portable_digest
    with zipfile.ZipFile(path) as archive:files={name:archive.read(name) for name in archive.namelist()}
    manifest=json.loads(files.pop('revision-manifest.json'))
    mutate(files,manifest)
    # An adversary can recompute unsigned hashes; structural validation must
    # still prevent unrelated jobs, paths and review authority being promoted.
    for row in manifest['files']:
        if row['name'] in files:
            data=files[row['name']];row['sha256']=hashlib.sha256(data).hexdigest();row['bytes']=len(data)
    manifest['portable']['digest']=_portable_digest(manifest)
    files['revision-manifest.json']=json.dumps(manifest).encode()
    with zipfile.ZipFile(target,'w') as archive:
        for name,data in files.items():archive.writestr(name,data)
    return target


@pytest.mark.parametrize('attack',['traversal','blob_sha','missing_cache','foreign_factual','foreign_path','baseline','completion_sha','completion_identity'])
def test_hostile_story_zip_rejected_before_job_cache_profile_promotion(completed_story,tmp_path,attack):
    from studio.story_job_archives import import_job_archive
    path,_=archive_file(completed_story)
    def mutate(files,manifest):
        if attack=='traversal':files['../another-job/private.json']=b'{}'
        elif attack=='blob_sha':
            name=next(name for name in files if name.startswith('portable/blobs/'));files[name]=b'tampered'
        elif attack=='missing_cache':manifest['portable']['cache'].pop()
        elif attack=='completion_sha':manifest['portable']['source_completion_sha256']='0'*64
        else:
            name='blocks.json' if attack=='baseline' else 'completion.json' if attack=='completion_identity' else 'revision-config.json'
            value=json.loads(files[name])
            if attack=='foreign_factual':value['execution_context']['factual_review']={'episode_id':'foreign','verified':True}
            elif attack=='foreign_path':value['config']['title']='/private/another-job/key.txt'
            elif attack=='baseline':value['config_snapshot']['sha256']='0'*64
            else:value['identity']='0'*64
            files[name]=json.dumps(value).encode()
    altered=altered_archive(path,tmp_path/'hostile.zip',mutate);destination=Store(tmp_path/'fresh')
    with pytest.raises(ValueError):import_job_archive(destination,altered,expected_sha256=file_hash(altered),accept_external_history=True)
    assert not destination.jobs() and not destination.assets()
    assert not list((destination.directory/'cache/story').rglob('manifest.json'))
    assert not (destination.directory/'reference-profiles').exists()


@pytest.mark.parametrize('failure',['empty_job_directory','cache_manifest','native_document','after_database'])
def test_import_crash_retry_keeps_origin_and_publishes_only_complete_job(completed_story,tmp_path,monkeypatch,failure):
    import studio.story_job_archives as transfer
    path,exported=archive_file(completed_story);destination=Store(tmp_path/'fresh')
    real=transfer.atomic_json;raised=False
    def crashing(target,value):
        nonlocal raised
        target=__import__('pathlib').Path(target)
        # Deliberately crash after mkdir and before origin, or after a durable
        # publication point. No imported revision may appear locally authored.
        before=failure=='empty_job_directory' and target.name=='archive-import.json'
        after=(failure=='cache_manifest' and target.name=='manifest.json' and '/cache/story/' in target.as_posix()) or (failure=='native_document' and target.name=='blocks.json') or (failure=='after_database' and target.name.endswith('.receipt.json'))
        if before and not raised:raised=True;raise RuntimeError('simulated crash')
        real(target,value)
        if after and not raised:raised=True;raise RuntimeError('simulated crash')
    monkeypatch.setattr(transfer,'atomic_json',crashing)
    with pytest.raises(RuntimeError,match='simulated crash'):transfer.import_job_archive(destination,path,expected_sha256=exported['sha256'],accept_external_history=True)
    assert raised
    for job in destination.jobs():
        assert (destination.directory/'jobs'/job['id']/'archive-import.json').exists()
        assert job['execution_context']['story_archive_import']['authentication']=='external_history_not_authenticated'
    for manifest in (destination.directory/'cache/story').rglob('manifest.json'):
        assert json.loads(manifest.read_text())['imported_archive']['archive_sha256']==exported['sha256']
    monkeypatch.setattr(transfer,'atomic_json',real)
    receipt=transfer.import_job_archive(destination,path,expected_sha256=exported['sha256'],accept_external_history=True)
    assert len(destination.jobs())==1 and receipt['job']['status']=='completed'
    assert (destination.directory/'jobs'/receipt['job']['id']/'output.mp4').exists()


def test_local_changes_are_not_overwritten_by_reimport(completed_story,tmp_path):
    from studio.story_job_archives import import_job_archive
    from studio.store import Conflict
    path,exported=archive_file(completed_story);destination=Store(tmp_path/'fresh')
    receipt=import_job_archive(destination,path,expected_sha256=exported['sha256'],accept_external_history=True)
    root=destination.directory/'jobs'/receipt['job']['id'];local=root/'blocks.json';local.write_text('{"local_edit":true}')
    with pytest.raises(Conflict,match='изменён локально'):import_job_archive(destination,path,expected_sha256=exported['sha256'],accept_external_history=True)
    assert local.read_text()=='{"local_edit":true}'


def test_windows_paths_map_to_portable_tokens_without_cross_drive_or_prefix_match():
    from pathlib import PureWindowsPath
    from studio.story_job_archives import _relative_to_root
    root=PureWindowsPath(r'C:\Users\Alice\Felinema\cache\story')
    assert _relative_to_root(r'C:\Users\Alice\Felinema\cache\story\image\abcd\image.png',root)=='image/abcd/image.png'
    assert _relative_to_root(r'D:\Users\Alice\Felinema\cache\story\image.png',root) is None
    assert _relative_to_root(r'C:\Users\Alice\Felinema\cache\story-other\image.png',root) is None


def test_existing_revision_api_exports_inspects_and_requires_explicit_acceptance(completed_story,tmp_path):
    from fastapi.testclient import TestClient
    from studio.api import create_app
    source,job,_=completed_story
    client=TestClient(create_app(source.directory),headers={'X-Felinema':'1'})
    response=client.post(f'/api/story/jobs/{job["id"]}/history/0/export',json={})
    assert response.status_code==200,response.text
    exported=response.json();data=client.get(exported['url']).content
    target_app=create_app(tmp_path/'api');target=TestClient(target_app,headers={'X-Felinema':'1'})
    inspected=target.post('/api/story/archives/inspect',files={'archive':('story.zip',data,'application/zip')})
    assert inspected.status_code==200,inspected.text
    report=inspected.json();body={key:report[key] for key in ('upload_id',)}|{'expected_sha256':report['archive_sha256']}
    assert target.post('/api/story/archives/import',json=body).status_code==400
    body['accept_external_history']=True
    imported=target.post('/api/story/archives/import',json=body)
    assert imported.status_code==200,imported.text
    assert imported.json()['job']['id']!=job['id'] and len(target_app.state.store.jobs())==1
    assert target.post('/api/story/archives/inspect',files={'archive':('invalid.zip',b'bad','application/zip')}).status_code==400


@pytest.mark.parametrize('name',['completion.json','revision-config.json'])
def test_retry_rejects_tampered_immutable_external_evidence(completed_story,tmp_path,name):
    from studio.story_job_archives import import_job_archive
    from studio.store import Conflict
    path,exported=archive_file(completed_story);destination=Store(tmp_path/'fresh')
    receipt=import_job_archive(destination,path,expected_sha256=exported['sha256'],accept_external_history=True)
    proof=destination.directory/'jobs'/receipt['job']['id']/'archive-evidence'/name;proof.write_text('{}')
    with pytest.raises(Conflict,match='исходная история'):import_job_archive(destination,path,expected_sha256=exported['sha256'],accept_external_history=True)
    assert proof.read_text()=='{}'


@pytest.mark.parametrize('key',['api_key','OPENAI_API_KEY','OAuth-access-token','client_secret','private_key','credentials'])
def test_portable_documents_reject_named_credentials(key,tmp_path):
    from studio.story_job_archives import _transform,_check_tokens
    with pytest.raises(ValueError,match='секрет'):_transform({'nested':{key:'sensitive'}},tmp_path/'cache/story',tmp_path/'jobs/demo')
    with pytest.raises(ValueError,match='секрет'):_check_tokens({'nested':{key:'sensitive'}},set())
