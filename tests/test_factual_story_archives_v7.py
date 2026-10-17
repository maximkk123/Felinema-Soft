"""Factual portability: real media with explicitly synthetic editorial contracts."""
import json
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient

from autotube.models import StoryConfig
from autotube.story import run_story
from studio.api import create_app
from studio.runtime import JobContext,atomic_json
from studio.store import Store
from studio.story_job_archives import ExportRequest,export_job,import_job_archive
from test_factual_spoken_v7 import prepare


def test_completed_factual_source_and_final_proof_survive_fresh_immediate_cache_only(tmp_path,monkeypatch):
    directory=tmp_path/'source'
    service,_,episode,payload,calls=prepare(directory,monkeypatch)
    source=Store(directory);job=source.enqueue(payload);settings=StoryConfig.model_validate(job['config'])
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
    exported=export_job(source,job['id'],ExportRequest())
    path=directory/'cache/story-archives/exports'/(exported['archive_id']+'.zip')
    app=create_app(tmp_path/'fresh');destination=app.state.store
    def forbidden(*_a,**_kw):pytest.fail('Sealed cache-only transfer invoked a generator or editorial/search API')
    monkeypatch.setattr('autotube.story._local_speech',forbidden)
    monkeypatch.setattr('autotube.agents.RoleRunner.run',forbidden)
    monkeypatch.setattr('autotube.workflows.Workflow.search',forbidden)
    monkeypatch.setattr('autotube.local_animation.procedural_animation',forbidden)
    monkeypatch.setattr('autotube.illustrations.render_illustration',forbidden)
    receipt=import_job_archive(destination,path,expected_sha256=exported['sha256'],accept_external_history=True)
    imported=receipt['job'];assert imported['id']!=job['id']
    assert imported['execution_context']['factual_review']==job['execution_context']['factual_review']
    assert imported['execution_context']['publish_policy']=='never'
    assert imported['config']['generation_policy']=='cache_only' and not imported['config']['paid_generation_approved']
    client=TestClient(app,headers={'X-Felinema':'1'})
    response=client.post('/api/story/jobs/'+imported['id']+'/rebuild',json={'config':imported['config'],'request_id':str(uuid4())})
    assert response.status_code==200,response.text
    queued=response.json();out=destination.directory/'jobs'/queued['id']
    rebuilt=run_story(StoryConfig.model_validate(queued['config']),out,JobContext(destination.directory,queued['id'],destination.asset,lambda:False,lambda *_:None,execution_context=queued['execution_context']))
    assert len(calls)==5 and rebuilt['cache_hits']['audio']>=1 and rebuilt['cache_hits']['images']==1
    original=json.loads((root/'spoken-review.json').read_text());again=json.loads((out/'spoken-review.json').read_text())
    assert again==original
    assert {name:(proof_root/name).read_bytes() for name in original_bytes}==original_bytes
    with __import__('sqlite3').connect(destination.directory/'autotube/state.sqlite3') as db:
        assert db.execute('SELECT COUNT(*) FROM episodes').fetchone()[0]==0
