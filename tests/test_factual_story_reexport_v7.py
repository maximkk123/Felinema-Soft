"""Three-store factual portability keeps prior acceptance as external history."""
import json
import zipfile
import sqlite3
import pytest
from uuid import uuid4
from fastapi.testclient import TestClient
from autotube.models import StoryConfig
from autotube.story import run_story
from studio.api import create_app
from studio.runtime import JobContext
from studio.story_job_archives import ExportRequest,export_job,import_job_archive,_portable_digest
from studio.story_reference_analysis import file_hash
from test_factual_story_archives_v7 import completed_factual,archive_of,no_requests


@pytest.fixture(scope='module')
def three_store(tmp_path_factory):
    with pytest.MonkeyPatch.context() as monkeypatch:
        yield _three_store(tmp_path_factory.mktemp('factual-reexport'),monkeypatch)


def _three_store(tmp_path,monkeypatch):
    case=completed_factual(tmp_path/'original',monkeypatch)
    path,exported=archive_of(case)
    original_proof={key:value for key,value in case['original_bytes'].items()}
    no_requests(monkeypatch)
    final_proofs=[];origins=[];transfers=[]
    for index in range(2):
        app=create_app(tmp_path/f'fresh-{index+1}');store=app.state.store
        imported=import_job_archive(store,path,expected_sha256=exported['sha256'],accept_external_history=True)['job']
        assert imported['execution_context']['publish_policy']=='never'
        client=TestClient(app,headers={'X-Felinema':'1'})
        response=client.post('/api/story/jobs/'+imported['id']+'/rebuild',json={'config':imported['config'],'request_id':str(uuid4())})
        assert response.status_code==200,response.text
        child=response.json();root=store.directory/'jobs'/child['id']
        result=run_story(StoryConfig.model_validate(child['config']),root,JobContext(store.directory,child['id'],store.asset,lambda:False,lambda *_:None,execution_context=child['execution_context']))
        store.finish_job(child['id'],'completed',result=result)
        transfers.append({'store':store,'imported':imported,'child':child,'root':root,'path':path,'exported':exported})
        assert result['cache_hits']['audio']==result['cache_hits']['images']==result['cache_hits']['motion']==1
        final_proofs.append((root/'spoken-review.json').read_bytes())
        origins.append(exported['sha256'])
        if index==0:
            exported=export_job(store,child['id'],ExportRequest())
            path=store.directory/'cache/story-archives/exports'/(exported['archive_id']+'.zip')
    assert final_proofs[0]==final_proofs[1]
    assert {name:(case['proof_root']/name).read_bytes() for name in original_proof}==original_proof
    origin=json.loads((root/'factual-archive-origin.json').read_text())
    assert [item['archive_sha256'] for item in origin['external_history']]==origins
    assert all(item['authentication']=='external_history_not_authenticated' for item in origin['external_history'])
    assert len({item['archive_sha256'] for item in origin['external_history']})==2
    assert file_hash(root/'narration.wav')==file_hash(case['root']/'narration.wav')
    return {'case':case,'transfers':transfers,'path':path,'exported':exported}


def test_native_reexport_to_third_store_keeps_full_external_origin_history(three_store):
    transfers=three_store['transfers']
    for transfer in transfers:
        store=transfer['store']
        with sqlite3.connect(store.directory/'autotube/state.sqlite3') as db:
            assert db.execute('SELECT count(*) FROM episodes').fetchone()[0]==0
        with store.connection() as db:
            # Only the newly issued local child token exists, never the foreign token.
            assert db.execute('SELECT count(*) FROM story_factual_lineage').fetchone()[0]==1
        assert transfer['child']['config']['paid_generation_approved'] is False
    assert transfers[0]['child']['execution_context']['sealed_factual_lineage']['token']!=transfers[1]['child']['execution_context']['sealed_factual_lineage']['token']


def test_imported_c29_source_requires_review_for_changed_words(three_store):
    from studio.story_visual_review import visual_review_report
    transfer=three_store['transfers'][1];store=transfer['store']
    config=StoryConfig.model_validate(transfer['imported']['config'])
    assert config.story_blocks[0].visual_review.approved_for is None
    assert visual_review_report(config,store.directory)['blocks'][0]['status']=='source_unchanged'
    edited=config.model_copy(deep=True)
    edited.story_blocks[0].text+=' The character now opens the window.'
    report=visual_review_report(edited,store.directory)
    assert report['blocks'][0]['status']=='requires_review'
    assert report['errors'] and report['no_generation'] and not report['semantic_ai_verified']


def rewrite_archive(source,target,change):
    with zipfile.ZipFile(source) as archive:files={name:archive.read(name) for name in archive.namelist()}
    manifest=json.loads(files['revision-manifest.json'])
    change(manifest,files)
    manifest['portable']['digest']=_portable_digest(manifest)
    files['revision-manifest.json']=json.dumps(manifest,ensure_ascii=False).encode()
    with zipfile.ZipFile(target,'w') as archive:
        for name,value in files.items():archive.writestr(name,value)
    return target


@pytest.mark.parametrize('damage',['missing_history','wrong_archive','wrong_authentication','wrong_proof','duplicate_origin','missing_visual','wrong_visual_block','visual_projection_sha','visual_path','missing_media'])
def test_reexport_rejects_damaged_external_history_and_c29_closure(three_store,tmp_path,damage):
    from studio.story_reference_analysis import digest
    def change(manifest,files):
        portable=manifest['portable']
        if damage=='missing_history':portable.pop('factual_history')
        elif damage=='wrong_archive':portable['factual_history'][0]['archive_sha256']='a'*64
        elif damage=='wrong_authentication':portable['factual_history'][0]['authentication']='local_human_approved'
        elif damage=='wrong_proof':portable['factual_history'][0]['factual_digest']='b'*64
        elif damage=='duplicate_origin':portable['factual_history']*=2
        elif damage=='missing_visual':portable.pop('visual_sources')
        elif damage=='missing_media':files.pop('portable/blobs/'+portable['visual_sources'][0]['image']['sha256'])
        else:
            row=portable['visual_sources'][0]
            if damage=='wrong_visual_block':row['block_id']='foreign-block'
            elif damage=='visual_projection_sha':row['context_sha256']='c'*64
            elif damage=='visual_path':row['intents']['image']['prompt']='/outside.png'
            if damage!='visual_projection_sha':row['digest']=digest({key:value for key,value in row.items() if key!='digest'})
    path=rewrite_archive(three_store['path'],tmp_path/'damaged.zip',change)
    app=create_app(tmp_path/'target')
    with pytest.raises(ValueError):import_job_archive(app.state.store,path,expected_sha256=file_hash(path),accept_external_history=True)
    assert app.state.store.jobs()==[]


@pytest.mark.parametrize('damage',['source_absent','source_payload','source_rehashed','media_absent','media_changed','origin_absent'])
def test_external_source_missing_or_changed_never_becomes_unreviewed(three_store,tmp_path,damage):
    from studio.story_visual_review import visual_review_report
    import shutil
    transfer=three_store['transfers'][1]
    root=tmp_path/'data';shutil.copytree(transfer['store'].directory/'cache/story/visual-review-external',root/'cache/story/visual-review-external')
    shutil.copytree(transfer['store'].directory/'cache/story-archives/imports',root/'cache/story-archives/imports')
    config=StoryConfig.model_validate(transfer['imported']['config'])
    binding=config.story_blocks[0].visual_review
    source=root/'cache/story/visual-review-external'/(binding.source_id+'.json')
    saved=json.loads(source.read_text());media=saved['source']['image']
    image=root/'cache/story/visual-review-external/blobs'/(media['sha256']+media['suffix'])
    if damage=='source_absent':source.unlink()
    elif damage in {'source_payload','source_rehashed'}:
        saved['source']['text_sha256']='a'*64
        if damage=='source_rehashed':
            from studio.story_reference_analysis import digest
            saved['source']['digest']=digest({key:value for key,value in saved['source'].items() if key!='digest'})
        source.write_text(json.dumps(saved))
    elif damage=='origin_absent':shutil.rmtree(root/'cache/story-archives/imports')
    elif damage=='media_absent':image.unlink()
    else:image.write_bytes(b'changed')
    report=visual_review_report(config,root)
    assert report['blocks'][0]['status']=='source_unavailable'
    assert report['errors']


def test_native_source_hash_is_not_bypassed_by_external_fallback(three_store,tmp_path):
    from studio.story_visual_archives import load_source
    transfer=three_store['transfers'][1]
    config=StoryConfig.model_validate(transfer['imported']['config'])
    ident=config.story_blocks[0].visual_review.source_id
    native=tmp_path/'cache/story/visual-review-sources'/(ident+'.json')
    native.parent.mkdir(parents=True);native.write_text(json.dumps({'payload':{'tampered':True}}))
    with pytest.raises(ValueError,match='повреждено'):load_source(tmp_path,ident)


def test_visual_projection_crash_recovers_only_with_durable_external_origin(three_store,tmp_path,monkeypatch):
    import studio.story_visual_archives as visual
    from studio.story_visual_review import visual_review_report
    store=create_app(tmp_path/'target').state.store
    original=visual.atomic_json
    def crash(path,value):
        if path.parent.name=='visual-review-external':raise OSError('injected-before-visual-source-publication')
        return original(path,value)
    monkeypatch.setattr(visual,'atomic_json',crash)
    with pytest.raises(OSError,match='injected'):
        import_job_archive(store,three_store['path'],expected_sha256=three_store['exported']['sha256'],accept_external_history=True)
    assert store.jobs()==[]
    intents=list((store.directory/'cache/story-archives/imports').glob('*.json'))
    assert len(intents)==1 and json.loads(intents[0].read_text())['visual_sources']
    assert not list((store.directory/'cache/story/visual-review-external').glob('*.json'))
    monkeypatch.setattr(visual,'atomic_json',original)
    imported=import_job_archive(store,three_store['path'],expected_sha256=three_store['exported']['sha256'],accept_external_history=True)['job']
    assert visual_review_report(imported['config'],store.directory)['blocks'][0]['status']=='source_unchanged'
    source=next((store.directory/'cache/story/visual-review-external').glob('*.json'))
    before=source.read_bytes()
    again=import_job_archive(store,three_store['path'],expected_sha256=three_store['exported']['sha256'],accept_external_history=True)['job']
    assert again['id']==imported['id'] and source.read_bytes()==before


def test_human_visual_approval_is_not_imported(three_store,tmp_path):
    # Upfront contract rejects an approval even before proof files or local jobs
    # can be installed. This does not turn a foreign receipt into a human review.
    from studio.story_job_archives import _supported
    with zipfile.ZipFile(three_store['path']) as archive:source=json.loads(archive.read('revision-config.json'))
    source['config']['story_blocks'][0]['visual_review']['approved_for']='a'*64
    with pytest.raises(ValueError,match='C2.9'):_supported(source,factual=True)
