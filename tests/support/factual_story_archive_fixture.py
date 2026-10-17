"""Build a real completed native-dispatch Story for the isolated browser group.

Editorial HTTP replies are declared synthetic fixtures. Media is produced by
actual eSpeak/FFmpeg. No real API key, network request, upload or payment is used.
"""
from __future__ import annotations
import argparse
import json
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[2]
sys.path[:0]=[str(ROOT),str(ROOT/'tests')]


def main():
    import pytest
    from test_factual_story_archives_v7 import completed_factual
    from studio.runtime import atomic_json
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--directory',type=Path,required=True,help='Fresh fixture directory; source/ must not exist')
    parser.add_argument('--reexport',action='store_true',help='Replay once into a fresh store, then expose that completed child as the browser source')
    args=parser.parse_args();directory=args.directory.resolve()
    if (directory/'source').exists():raise ValueError('Refusing to reuse or overwrite existing source fixture data')
    directory.mkdir(parents=True,exist_ok=True)
    with pytest.MonkeyPatch.context() as patches:
        case=completed_factual(directory,patches)
        if args.reexport:
            from test_factual_story_archives_v7 import archive_of,no_requests
            from studio.api import create_app
            from fastapi.testclient import TestClient
            from studio.story_job_archives import import_job_archive
            from studio.runtime import JobContext
            from autotube.models import StoryConfig
            from autotube.story import run_story
            from uuid import uuid4
            archive,exported=archive_of(case)
            no_requests(patches)
            app=create_app(directory/'first-transfer');store=app.state.store
            imported=import_job_archive(store,archive,expected_sha256=exported['sha256'],accept_external_history=True)['job']
            client=TestClient(app,headers={'X-Felinema':'1'})
            response=client.post('/api/story/jobs/'+imported['id']+'/rebuild',json={'config':imported['config'],'request_id':str(uuid4())})
            if response.status_code!=200:raise ValueError(response.text)
            child=response.json();root=store.directory/'jobs'/child['id']
            result=run_story(StoryConfig.model_validate(child['config']),root,JobContext(store.directory,child['id'],store.asset,lambda:False,lambda *_:None,execution_context=child['execution_context']))
            store.finish_job(child['id'],'completed',result=result)
            case={**case,'job':store.job(child['id']),'store':store}
    value={'job_id':case['job']['id'],'source_data':str(case['store'].directory),
           'prior_external_origins':1 if args.reexport else 0,'reexport':args.reexport,
           'scope':'Native _dispatch and actual eSpeak/FFmpeg; five synthetic editorial HTTP contract replies, no live truth or API quality claim'}
    atomic_json(directory/'source-info.json',value)
    print(json.dumps(value,ensure_ascii=False))
    return 0


if __name__=='__main__':raise SystemExit(main())
