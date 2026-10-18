"""Factual portability: real media with explicitly synthetic editorial contracts."""
import json
from uuid import uuid4
from pathlib import Path
import os
import shutil
import zipfile

import pytest
from fastapi.testclient import TestClient

from autotube.models import StoryConfig
from autotube.story import run_story
from studio.api import create_app
from studio.runtime import JobContext,atomic_json
from studio.store import Store
from studio.story_job_archives import ExportRequest,export_job,import_job_archive,inspect_job_archive
from studio.story_reference_analysis import file_hash
from autotube.factual import digest
from test_factual_spoken_v7 import prepare


def completed_factual(tmp_path,monkeypatch,*,asset=False,search=False):
    directory=tmp_path/'source'
    policy_changes={}
    if asset:
        from test_factual_claims_v7 import source as source_snapshot,EXCERPT
        store=Store(directory);path=directory/'assets/source.txt';path.write_text(EXCERPT,encoding='utf-8')
        store.add_asset({'id':'original-note','name':'classroom note.txt','path':str(path),'category':'text','hash':file_hash(path),'metadata':{}})
        policy_changes={'sources':[source_snapshot(url=None,asset_id='original-note',asset_sha256=file_hash(path)).model_dump()]}
    if search:
        from autotube.factual import FactualPolicy,source_rows
        from test_factual_claims_v7 import source as source_snapshot
        policy_changes={'source_mode':'search','sources':[],'provided_claims':None}
        def saved_search(workflow,query,checkpoint='research-sources.json'):
            rows=source_rows(FactualPolicy(source_mode='provided',sources=(source_snapshot(),)))
            return workflow._write(checkpoint,{'sources':rows,'method':'declared saved search response fixture; no live search performed'})
        monkeypatch.setattr('autotube.workflows.Workflow.search',saved_search)
    service,_,episode,payload,calls=prepare(directory,monkeypatch,policy_changes=policy_changes)
    source=Store(directory);service.enqueue=source.enqueue
    job=service._dispatch(service.episode(episode['id']));settings=StoryConfig.model_validate(job['config'])
    assert job['execution_context']['autotube_episode_id']==episode['id']
    assert job['execution_context']['channel_daily_limit_usd']>0
    root=directory/'jobs'/job['id'];root.mkdir(parents=True)
    atomic_json(root/'config.json',{key:job[key] for key in ('mode','kind','config','execution_context')})
    result=run_story(settings,root,JobContext(directory,job['id'],source.asset,lambda:False,lambda *_:None,execution_context=job['execution_context']))
    source.finish_job(job['id'],'completed',result=result)
    service.get_job=source.job;service._update(episode['id'],state='running',job_id=job['id'])
    service.reconcile();service._finish_metadata()
    original_episode=service.episode(episode['id']);assert original_episode['state']=='ready',original_episode['error']
    original_metadata=json.loads(original_episode['metadata']);assert original_metadata['publication_metadata']
    assert len(calls)==5 # Declared HTTP contract fixtures; no live factual/quality claim.
    proof_root=service.directory/'episodes'/episode['id']
    original_bytes={path.relative_to(proof_root).as_posix():path.read_bytes() for path in proof_root.rglob('*.json')}
    return {'store':source,'job':source.job(job['id']),'settings':settings,'root':root,'proof_root':proof_root,'original_bytes':original_bytes,'metadata':original_metadata,'calls':calls}


@pytest.fixture(scope='module')
def completed_factual_cases(tmp_path_factory):
    monkeypatch=pytest.MonkeyPatch()
    try:
        yield {kind:completed_factual(tmp_path_factory.mktemp('factual-'+kind),monkeypatch,asset=kind=='asset',search=kind=='search') for kind in ('url','asset','search')}
    finally:monkeypatch.undo()


def archive_of(case,*,sources=False):
    source,job=case['store'],case['job']
    exported=export_job(source,job['id'],ExportRequest(include_factual_sources=sources))
    return source.directory/'cache/story-archives/exports'/(exported['archive_id']+'.zip'),exported


def no_requests(monkeypatch):
    def forbidden(*_a,**_kw):pytest.fail('Sealed cache-only transfer invoked a generator or editorial/search API')
    for target in ('autotube.story._local_speech','autotube.agents.RoleRunner.run','autotube.workflows.Workflow.search',
                   'autotube.local_animation.procedural_animation','autotube.illustrations.render_illustration'):
        monkeypatch.setattr(target,forbidden)


@pytest.mark.parametrize('kind',['url','asset','search'])
def test_completed_factual_source_and_final_proof_survive_fresh_immediate_cache_only(completed_factual_cases,tmp_path,monkeypatch,kind):
    case=completed_factual_cases[kind];source,job,root,proof_root,calls=(case[key] for key in ('store','job','root','proof_root','calls'))
    original_bytes=case['original_bytes'];path,exported=archive_of(case,sources=kind=='asset')
    app=create_app(tmp_path/'fresh');destination=app.state.store
    no_requests(monkeypatch)
    receipt=import_job_archive(destination,path,expected_sha256=exported['sha256'],accept_external_history=True)
    imported=receipt['job'];assert imported['id']!=job['id']
    assert imported['execution_context']['factual_review']==job['execution_context']['factual_review']
    assert imported['execution_context']['publish_policy']=='never'
    from studio.story_factual_archives import DISPATCH_FIELDS
    assert not set(imported['execution_context'])&DISPATCH_FIELDS
    assert imported['config']['generation_policy']=='cache_only' and not imported['config']['paid_generation_approved']
    client=TestClient(app,headers={'X-Felinema':'1'})
    response=client.post('/api/story/jobs/'+imported['id']+'/rebuild',json={'config':imported['config'],'request_id':str(uuid4())})
    assert response.status_code==200,response.text
    queued=response.json();out=destination.directory/'jobs'/queued['id']
    rebuilt=run_story(StoryConfig.model_validate(queued['config']),out,JobContext(destination.directory,queued['id'],destination.asset,lambda:False,lambda *_:None,execution_context=queued['execution_context']))
    assert len(calls)==5 and rebuilt['cache_hits']['audio']>=1 and rebuilt['cache_hits']['images']==1
    original=json.loads((root/'spoken-review.json').read_text());again=json.loads((out/'spoken-review.json').read_text())
    assert again==original
    from autotube.factual_spoken import verify_publication_metadata
    metadata=json.loads((out/'metadata.json').read_text());verify_publication_metadata(metadata)
    assert metadata['editorial_review']==case['metadata']['editorial_review']
    assert metadata['publication_metadata']==case['metadata']['publication_metadata']
    assert metadata['description']==case['metadata']['description']
    assert json.loads((out/'factual-archive-origin.json').read_text())['authentication']=='external_history_not_authenticated'
    assert not destination.assets() # Original source IDs remain inert proof labels, never local asset ownership.
    assert json.loads((out/'completion.json').read_text())['files']['metadata.json']==file_hash(out/'metadata.json')
    assert {name:(proof_root/name).read_bytes() for name in original_bytes}==original_bytes
    with __import__('sqlite3').connect(destination.directory/'autotube/state.sqlite3') as db:
        assert db.execute('SELECT COUNT(*) FROM episodes').fetchone()[0]==0

    evidence=os.environ.get('FELINEMA_FACTUAL_TRANSFER_EVIDENCE')
    if evidence:
        import subprocess
        from studio.runtime import ffmpeg
        folder=Path(evidence)/kind;folder.mkdir(parents=True,exist_ok=True)
        for source_path,name in ((path,'completed-factual-story.zip'),(out/'output.mp4','fresh-cache-only.mp4'),(out/'spoken-review.json','spoken-review.json'),(out/'metadata.json','metadata.json')):shutil.copyfile(source_path,folder/name)
        subprocess.run([ffmpeg(),'-v','error','-xerror','-i',str(out/'output.mp4'),'-map','0:v:0','-map','0:a:0','-f','null','-'],check=True,capture_output=True,timeout=60)
        atomic_json(folder/'verification.json',{'scope':'Synthetic editorial response contracts, real eSpeak/FFmpeg; no live truth or artistic quality claim','cache_hits':rebuilt['cache_hits'],
                    'initial_editorial_contract_requests':len(calls),'replay_editorial_requests':0,'original_proof_bytes_unchanged':True,'foreign_episodes_imported':0,
                    'output_sha256':file_hash(out/'output.mp4'),'archive_sha256':exported['sha256'],'full_audio_video_decode':True})
        # Private runtime source fixture for the real browser run; never committed as a data directory.
        fixture=os.environ.get('FELINEMA_FACTUAL_BROWSER_FIXTURE')
        if fixture and kind=='url':
            Path(fixture).mkdir(parents=True,exist_ok=True)
            atomic_json(Path(fixture)/'source-info.json',{'job_id':job['id'],'source_data':str(source.directory),'archive':str(path)})


def test_factual_sources_require_explicit_copy_and_api_forwards_choice(completed_factual_cases,tmp_path):
    case=completed_factual_cases['asset']
    with pytest.raises(ValueError,match='явно включите исходные'):
        archive_of(case)
    client=TestClient(create_app(case['store'].directory),headers={'X-Felinema':'1'})
    reply=client.post('/api/story/jobs/'+case['job']['id']+'/history/0/export',json={'include_factual_sources':True})
    assert reply.status_code==200,reply.text
    value=reply.json();path=case['store'].directory/'cache/story-archives/exports'/(value['archive_id']+'.zip')
    report=inspect_job_archive(Store(tmp_path/'fresh'),path)
    assert report['factual_proof_included'] and report['paid_calls']==0
    with zipfile.ZipFile(path) as archive:
        manifest=json.loads(archive.read('revision-manifest.json'));closure=manifest['portable']['factual']
        assert set(closure['assets'])=={'original-note'}
        assert archive.read('portable/blobs/'+closure['assets']['original-note']['sha256'])==(case['store'].directory/'assets/source.txt').read_bytes()
        assert not any(name.endswith(('.sqlite3','.db','.env')) for name in archive.namelist())
        assert all(str(case['store'].directory).encode() not in archive.read(name) for name in archive.namelist())


def hostile_proof_zip(source,target,mutate):
    from test_story_job_archives_v7 import altered_archive
    from studio.story_factual_archives import closure_digest
    def edit(files,manifest):
        closure=manifest['portable']['factual']
        def document(name,fn):
            part=closure['files'][name];value=json.loads(files['portable/blobs/'+part['sha256']]);fn(value)
            data=json.dumps(value,ensure_ascii=False,sort_keys=True).encode();sha=__import__('hashlib').sha256(data).hexdigest()
            closure['files'][name]={'sha256':sha,'bytes':len(data)};files['portable/blobs/'+sha]=data
        mutate(closure,document)
        closure['digest']=closure_digest(closure)
        used={part['sha256'] for entry in manifest['portable']['cache'] for part in entry['files'].values()}
        used|={part['sha256'] for part in [*closure['files'].values(),*closure['assets'].values()]}
        if manifest['portable']['reference_archive']:used.add(manifest['portable']['reference_archive']['sha256'])
        for name in list(files):
            if name.startswith('portable/blobs/') and name.rsplit('/',1)[1] not in used:files.pop(name)
    return altered_archive(source,target,edit)


@pytest.mark.parametrize('attack',['missing_final','unknown_job','traversal','accepted','publisher','sources_date','foreign_episode','secret','foreign_path','source_asset'])
def test_factual_zip_tamper_rejected_before_any_promotion(completed_factual_cases,tmp_path,monkeypatch,attack):
    path,_=archive_of(completed_factual_cases['asset'],sources=True)
    no_requests(monkeypatch)
    def mutate(closure,document):
        if attack=='missing_final':closure['files'].pop('final-spoken/accepted.json')
        elif attack in {'unknown_job','traversal'}:closure['files']['../foreign/job.json' if attack=='traversal' else 'jobs/foreign.json']=closure['files']['quality.json']
        elif attack=='accepted':document('final-spoken/accepted.json',lambda value:value.update(spoken_sha256='0'*64))
        elif attack=='publisher':document('final-preparation/publisher.json',lambda value:value.update(title='New unchecked title'))
        elif attack=='sources_date':document('quality_report.json',lambda value:value['sources'][0].update(data_as_of='2020-01-01'))
        elif attack=='foreign_episode':closure['episode']['id']='a'*32
        elif attack=='secret':document('final-spoken/quality.json',lambda value:value.update(access_token='external-secret-do-not-import'))
        elif attack=='foreign_path':document('final-spoken/quality.json',lambda value:value.update(path='/private/someone/secret'))
        else:closure['assets'].pop('original-note')
    hostile=hostile_proof_zip(path,tmp_path/'hostile.zip',mutate);destination=Store(tmp_path/'fresh')
    with pytest.raises(ValueError):import_job_archive(destination,hostile,expected_sha256=file_hash(hostile),accept_external_history=True)
    assert not destination.jobs() and not destination.assets()
    assert not list((destination.directory/'cache/story').rglob('manifest.json'))
    assert not list((destination.directory/'cache/story-factual').rglob('manifest.json'))


@pytest.mark.parametrize('attack',['missing_checkpoint','proof_bytes','source_bytes','origin','receipt','foreign_job','paid','auto','publish','changed_words'])
def test_local_factual_replay_fails_before_providers_when_proof_or_authority_changes(completed_factual_cases,tmp_path,monkeypatch,attack):
    from autotube.factual_spoken import check_preparation_binding
    path,exported=archive_of(completed_factual_cases['asset'],sources=True)
    store=Store(tmp_path/'fresh');job=import_job_archive(store,path,expected_sha256=exported['sha256'],accept_external_history=True)['job']
    context=job['execution_context'];config=StoryConfig.model_validate(job['config']);sealed=store.directory/'cache/story-factual'/context['sealed_factual']['digest']
    if attack=='missing_checkpoint':(sealed/'documents/final-spoken/accepted.json').unlink()
    elif attack=='proof_bytes':(sealed/'documents/quality_report.json').write_text('{}')
    elif attack=='source_bytes':next((sealed/'assets').iterdir()).write_text('Same source ID, different actual bytes')
    elif attack=='origin':atomic_json(sealed/'external-origins.json',[])
    elif attack=='receipt':atomic_json(store.directory/'cache/story-archives/imports'/(exported['sha256']+'.json'),{})
    elif attack=='foreign_job':job=store.enqueue({'mode':'story','config':job['config'],'execution_context':context})
    elif attack=='paid':config.paid_generation_approved=True
    elif attack=='auto':config.generation_policy='allow'
    elif attack=='publish':context['publish_policy']='auto'
    else:
        raw=config.model_dump();raw['story_blocks'][0]['text']+=' Unreviewed new words.';raw['script_text']='\n\n'.join(row['text'] for row in raw['story_blocks'])
        config=StoryConfig.model_validate(raw)
    no_requests(monkeypatch)
    with pytest.raises((ValueError,FileNotFoundError)):
        check_preparation_binding(config,JobContext(store.directory,job['id'],store.asset,lambda:False,lambda *_:None,execution_context=context))


@pytest.mark.parametrize('failure',['origin','document','manifest'])
def test_factual_install_crash_keeps_origin_and_retry_converges(completed_factual_cases,tmp_path,monkeypatch,failure):
    from studio import runtime,story_reference_archives
    path,exported=archive_of(completed_factual_cases['url']);store=Store(tmp_path/'fresh')
    real_json=runtime.atomic_json;real_copy=story_reference_archives._copy_new;raised=False
    def atomic(target,value):
        nonlocal raised
        if not raised and 'story-factual' in str(target) and target.name==('external-origins.json' if failure=='origin' else 'manifest.json' if failure=='manifest' else 'no-match'):
            raised=True;raise OSError('Simulated factual publication crash')
        return real_json(target,value)
    def copy(source,target):
        nonlocal raised
        if not raised and failure=='document' and 'story-factual' in str(target) and '/documents/' in Path(target).as_posix():
            raised=True;raise OSError('Simulated factual document crash')
        return real_copy(source,target)
    monkeypatch.setattr(runtime,'atomic_json',atomic);monkeypatch.setattr(story_reference_archives,'_copy_new',copy)
    with pytest.raises(OSError):import_job_archive(store,path,expected_sha256=exported['sha256'],accept_external_history=True)
    assert raised and not store.jobs()
    for published in (store.directory/'cache/story-factual').rglob('manifest.json'):assert (published.parent/'external-origins.json').exists()
    receipt=import_job_archive(store,path,expected_sha256=exported['sha256'],accept_external_history=True)
    assert receipt['job']['status']=='completed'
    sealed=store.directory/'cache/story-factual'/receipt['factual_digest'];assert (sealed/'external-origins.json').exists()
    from studio.store import Conflict
    proof=sealed/'documents/final-spoken/accepted.json';proof.write_text('{}')
    with pytest.raises(Conflict,match='not overwritten'):import_job_archive(store,path,expected_sha256=exported['sha256'],accept_external_history=True)
    assert proof.read_text()=='{}' and len(store.jobs())==1


@pytest.mark.parametrize('field',['channel_id','autotube_episode_id','channel_daily_limit_usd','network_snapshot','course_snapshot','publish_policy'])
def test_original_dispatch_context_is_bound_to_exact_frozen_snapshot(completed_factual_cases,tmp_path,field):
    from test_story_job_archives_v7 import altered_archive
    path,_=archive_of(completed_factual_cases['url'])
    def mutate(files,manifest):
        value=json.loads(files['revision-config.json']);context=value['execution_context']
        context[field]={'id':'foreign'} if field.endswith('snapshot') else 99999 if field.endswith('_usd') else 'scheduled' if field=='publish_policy' else 'foreign'
        files['revision-config.json']=json.dumps(value).encode()
    hostile=altered_archive(path,tmp_path/'dispatch.zip',mutate);store=Store(tmp_path/'fresh')
    with pytest.raises(ValueError,match='Historical AutoTube dispatch'):import_job_archive(store,hostile,expected_sha256=file_hash(hostile),accept_external_history=True)
    assert not store.jobs() and not list((store.directory/'cache/story-factual').rglob('manifest.json'))


def test_copied_public_lineage_cannot_create_new_factual_job_and_source_mutation_blocks_replay(completed_factual_cases,tmp_path,monkeypatch):
    from autotube.factual_spoken import check_preparation_binding
    from studio.store import encoded
    from studio.story_factual_archives import LINEAGE_KEY,issue_lineage
    path,exported=archive_of(completed_factual_cases['url'])
    app=create_app(tmp_path/'fresh');store=app.state.store
    source=import_job_archive(store,path,expected_sha256=exported['sha256'],accept_external_history=True)['job']
    client=TestClient(app,headers={'X-Felinema':'1'});request_id=str(uuid4())
    # A receipt persisted before an interrupted enqueue converges on the same nonce.
    pending=issue_lineage(store.directory,source,StoryConfig.model_validate(source['config']),f"story-rebuild:{source['id']}:{request_id}")
    reply=client.post('/api/story/jobs/'+source['id']+'/rebuild',json={'config':source['config'],'request_id':request_id})
    assert reply.status_code==200,reply.text
    child=reply.json();assert child['execution_context'][LINEAGE_KEY]==pending
    duplicate=client.post('/api/story/jobs/'+source['id']+'/rebuild',json={'config':source['config'],'request_id':request_id})
    assert duplicate.status_code==200 and duplicate.json()['id']==child['id']
    no_requests(monkeypatch)
    def checked(job):
        return check_preparation_binding(StoryConfig.model_validate(job['config']),JobContext(store.directory,job['id'],store.asset,lambda:False,lambda *_:None,execution_context=job['execution_context']))
    checked(child)
    # /api/jobs accepts public contexts. A new external ID must not reuse the server receipt.
    forged=client.post('/api/jobs',json={'mode':'story','config':child['config'],'execution_context':child['execution_context'],'external_id':'forged:'+str(uuid4())})
    assert forged.status_code==200,forged.text
    with pytest.raises(ValueError,match='receipt belongs to another job'):checked(forged.json())
    # Copying the older unreceipted public parent pointer is also insufficient.
    context=dict(source['execution_context'],story_rebuild_source_job_id=source['id'])
    unbound=store.enqueue({'mode':'story','config':source['config'],'execution_context':context})
    with pytest.raises(ValueError,match='no server-issued'):checked(unbound)
    with store.connection(write=True) as db:db.execute('UPDATE jobs SET revision=revision+1 WHERE id=?',(source['id'],))
    with pytest.raises(ValueError,match='source revision or context changed'):checked(child)


def test_real_child_and_grandchild_keep_server_owned_lineage_without_generators(completed_factual_cases,tmp_path,monkeypatch):
    path,exported=archive_of(completed_factual_cases['url'])
    app=create_app(tmp_path/'fresh');store=app.state.store
    source=import_job_archive(store,path,expected_sha256=exported['sha256'],accept_external_history=True)['job']
    client=TestClient(app,headers={'X-Felinema':'1'});no_requests(monkeypatch)
    roots=[]
    for _ in range(2):
        response=client.post('/api/story/jobs/'+source['id']+'/rebuild',json={'config':source['config'],'request_id':str(uuid4())})
        assert response.status_code==200,response.text
        child=response.json();root=store.directory/'jobs'/child['id']
        result=run_story(StoryConfig.model_validate(child['config']),root,JobContext(store.directory,child['id'],store.asset,lambda:False,lambda *_:None,execution_context=child['execution_context']))
        assert result['cache_hits']['audio']==1 and result['cache_hits']['images']==1
        store.finish_job(child['id'],'completed',result=result);source=store.job(child['id']);roots.append(root)
    assert (roots[0]/'spoken-review.json').read_bytes()==(roots[1]/'spoken-review.json').read_bytes()
    assert file_hash(roots[0]/'narration.wav')==file_hash(roots[1]/'narration.wav')
