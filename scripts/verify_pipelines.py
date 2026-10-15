#!/usr/bin/env python3
"""Real P7/P8 exports through API→saved job→worker.

P7 is actual local camera/TTS. P8 exercises fal HTTP contracts with an explicitly
synthetic response video; this is NOT evidence of live AI/provider quality.
"""
from datetime import datetime,timezone
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import httpx
from fastapi.testclient import TestClient
from autotube.models import StoryConfig
from studio.api import create_app
from studio.cloud import ProviderClient,BudgetLedger,set_model_tariff
from studio.media import verify_video
from studio.runtime import atomic_json,ffmpeg
from studio.worker import Worker


def verify(destination):
    destination=Path(destination);destination.mkdir(parents=True,exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='felinema-pipeline-proof-') as temporary:
        data=Path(temporary);calls=[]
        fixture=data/'synthetic-motion.mp4'
        subprocess.run([ffmpeg(),'-v','error','-f','lavfi','-i','testsrc2=s=848x480:r=24:d=3','-c:v','libx264','-preset','ultrafast','-threads','2','-pix_fmt','yuv420p','-an',str(fixture)],check=True)
        video=fixture.read_bytes()
        def handle(request):
            row={'method':request.method,'host':request.url.host,'path':request.url.path}
            if request.headers.get('content-type','').startswith('application/json'):row['body']=json.loads(request.content)
            calls.append(row)
            if request.url.host=='rest.fal.ai':return httpx.Response(200,json={'upload_url':'https://fal.media/upload.png','file_url':'https://fal.media/input.png'})
            if request.url.host=='fal.media':
                assert 'authorization' not in request.headers
                return httpx.Response(200) if request.method=='PUT' else httpx.Response(200,content=video)
            if request.method=='POST':return httpx.Response(200,json={'request_id':'synthetic-fixture-request'})
            if request.url.path.endswith('/status'):return httpx.Response(200,json={'status':'COMPLETED'})
            return httpx.Response(200,json={'video':{'url':'https://fal.media/synthetic-output.mp4'}})
        def provider(*args,**kwargs):return ProviderClient(*args,**kwargs,transport=httpx.MockTransport(handle),poll_interval=0)
        app=create_app(data);worker=Worker(data)
        model='fal-ai/longcat-video/distilled/image-to-video/480p'
        set_model_tariff(data,model,usd=.01,unit='second',source='https://fal.ai/models/'+model,checked_at=datetime.now(timezone.utc).date().isoformat(),reviewed=True,note='SYNTHETIC CONTRACT TEST RATE ONLY')
        source=StoryConfig(script_text='Кот вернулся домой.\n\nУ моря зажёгся маяк.',generation_count=2,
            story_blocks=[{'block_id':'cat','text':'Кот вернулся домой.'},{'block_id':'lighthouse','text':'У моря зажёгся маяк.'}],
            text_provider='local_rules',image_provider='demo',animation_provider='demo',tts_provider='local',
            output_resolution='480p',image_size_mode='custom',image_width=848,image_height=480,
            clip_seconds=3,thumbnail=False,target_duration_seconds=8).model_dump(mode='json')
        results=[]
        with patch.dict(os.environ,{'FAL_KEY':'synthetic-no-live-credential'}),patch('studio.providers.ProviderClient',provider),TestClient(app,headers={'X-Felinema':'1'}) as client:
            for ident in ('P7','P8'):
                before=len(calls)
                preview=client.post('/api/story/pipelines/preview',json={'config':source,'profile_id':ident})
                assert preview.status_code==200,preview.text
                selected=preview.json()['config']
                if ident=='P8':
                    selected['animation_block_ids']=['lighthouse'];selected['animated_scene_count']=1
                    # Permission is explicit only inside this isolated mocked API fixture.
                    selected['paid_generation_approved']=True
                response=client.post('/api/story/run',json=selected)
                assert response.status_code==200,response.text
                job=response.json();worker.execute_job(app.state.store.claim_job())
                saved=app.state.store.job(job['id'])
                assert saved['status']=='completed',saved.get('error')
                path=data/'jobs'/job['id'];blocks=json.loads((path/'blocks.json').read_text())['scenes']
                observed=[row['block_id'] for row in blocks if any(clip['requested_motion_mode']=='fal' for clip in row['clips'])]
                assert observed==(['lighthouse'] if ident=='P8' else [])
                own_calls=calls[before:]
                submit=[call for call in own_calls if call['method']=='POST' and call['host']=='queue.fal.run']
                assert len(submit)==(1 if ident=='P8' else 0)
                output=path/saved['result']['output'];decoded=verify_video(output)
                target=destination/ident;target.mkdir(exist_ok=True)
                shutil.copy2(output,target/'video.mp4')
                for name in ('verification.json','production.json','blocks.json','timeline.json','estimate.json','result.json'):
                    if (path/name).is_file():shutil.copy2(path/name,target/name)
                results.append({'profile':ident,'saved_snapshot':saved['config']['pipeline']['snapshot'],'animated_block_ids':observed,
                    'synthetic_queue_submits':len(submit),'real_external_requests':0,'video':str((target/'video.mp4').resolve()),'decoded':True,
                    'duration':decoded['duration'],'has_audio':decoded['has_audio'],'native_output':[decoded['width'],decoded['height']],
                    'provider_response':'synthetic contract video' if ident=='P8' else 'no I2V calls',
                    'live_ai_quality_verified':False,'synthetic_http_calls':own_calls})
        report={'checks':results,'scope':'API preview/apply → persisted config → actual render/decode; P8 HTTP contract fixture only',
            'paid_live_calls':0,'actual_account_access_verified':False,'ledger':BudgetLedger(data).summary()}
        atomic_json(destination/'report.json',report)
        return report


if __name__=='__main__':
    report=verify(sys.argv[1] if len(sys.argv)>1 else 'docs/demo/v7/pipelines')
    print(json.dumps({'checks':[{key:value for key,value in row.items() if key!='synthetic_http_calls'} for row in report['checks']],'paid_live_calls':0},ensure_ascii=False,indent=2))
