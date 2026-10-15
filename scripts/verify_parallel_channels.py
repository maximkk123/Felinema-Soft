"""Real two-channel API/worker acceptance with cancellation and restart.

Uses isolated temporary data, local eSpeak/procedural media, no provider API or
publication. Existing repository fixtures/tests are not substituted for rendering.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import socket
import sqlite3
import subprocess
import sys
import tempfile
import time

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
import httpx
from PIL import Image,ImageDraw
from autotube.config import Channel,Production
from autotube.models import StoryConfig
from studio.media import probe
from studio.models import Subtitles
from studio.runtime import atomic_json,ffmpeg


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'docs/demo/v7/parallel-channels')
    args=parser.parse_args();output=args.output.resolve();output.mkdir(parents=True,exist_ok=True)
    data=Path(tempfile.mkdtemp(prefix='felinema-parallel-v7-'))
    with socket.socket() as sock:sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    base=f'http://127.0.0.1:{port}'
    processes=[];streams=[];events=[];start=time.monotonic()
    def event(kind,**values):
        item={'elapsed_seconds':round(time.monotonic()-start,3),'event':kind,**values};events.append(item)
        atomic_json(output/'events.json',events);print(json.dumps(item,ensure_ascii=False),flush=True)
    def spawn(module,label):
        stream=(output/(label+'.log')).open('w');streams.append(stream)
        process=subprocess.Popen([sys.executable,'-m',module,'--data-dir',str(data)]+(['--port',str(port)] if module=='studio.api' else []),
            cwd=ROOT,stdout=stream,stderr=subprocess.STDOUT,env=os.environ.copy())
        processes.append(process);return process
    def stop(process):
        if process.poll() is None:
            process.terminate()
            try:process.wait(timeout=15)
            except subprocess.TimeoutExpired:process.kill();process.wait(timeout=5)
    client=httpx.Client(base_url=base,headers={'X-Felinema':'1'},timeout=60)
    def request(method,path,body=None):
        response=client.request(method,path,json=body)
        if response.status_code>=400:raise RuntimeError(f'{method} {path}: {response.status_code} {response.text}')
        return response.json()
    def ready():
        until=time.monotonic()+30
        while time.monotonic()<until:
            try:
                if client.get('/api/health').is_success:return
            except httpx.HTTPError:pass
            time.sleep(.1)
        raise RuntimeError('Local API startup timed out')
    def states(ids):return [request('GET','/api/jobs/'+ident) for ident in ids]
    try:
        api=spawn('studio.api','api-first');ready()
        config=request('GET','/api/autotube/config');config['mode']='live';config['scheduler']['max_concurrent_renders']=2
        ru=['Вечером кот увидел свет у моря. Он осторожно вышел на тропинку и пошёл к старому маяку.',
            'Огонёк показал безопасную дорогу домой. Кот вернулся к друзьям и рассказал им о своей прогулке.']
        en=['At dusk, the cat noticed a small light across the quiet sea. She followed the path slowly, watching the waves and listening to the wind. Her friends waited near the lighthouse and kept the lantern shining.',
            'The light showed her a safe path home. She crossed the wooden bridge, reached the warm house, and told her friends about the journey. They shared a meal and watched the stars above the sea.']
        channels=[]
        for ident,locale,voice,blocks,orientation,resolution,color in [
            ('ru-landscape','ru','ru',ru,'landscape','720p','#FFD54F'),
            ('en-portrait','en-US','en-us',en,'portrait','1080p','#80DEEA')]:
            story=StoryConfig(title=ident,language=locale,voice=voice,script_text='\n\n'.join(blocks),
                story_blocks=[{'block_id':f'block-{i+1}','text':text,'heading':ident+f' {i+1}'} for i,text in enumerate(blocks)],
                generation_count=2,target_duration_seconds=40,orientation=orientation,output_resolution=resolution,
                animation_resolution='480p',animation_provider='demo',image_provider='demo',text_provider='local_rules',
                clip_seconds=3,thumbnail=False,max_video_budget_usd=0,paid_generation_approved=False,
                subtitle_style=Subtitles(size=44,color=color,background=True,max_lines=2,position='bottom' if locale=='ru' else 'top'))
            production=Production(story=story.model_dump(),aspect_ratio='horizontal' if orientation=='landscape' else 'vertical',resolution=resolution)
            channels.append(Channel(id=ident,name=ident,language=locale,operating_mode='manual',scheduler_enabled=False,production=production).model_dump())
        config['channels']=channels
        saved=request('PUT','/api/autotube/config',config)
        atomic_json(output/'profiles-before.json',saved['channels'])
        jobs=[request('POST',f'/api/autotube/channels/{channel["id"]}/test',{}) for channel in channels]
        ids=[job['id'] for job in jobs];episodes=[job['episode_id'] for job in jobs]
        frozen=states(ids);atomic_json(output/'jobs-enqueued.json',frozen)
        assert all(job['execution_context']['publish_policy']=='never' for job in frozen)
        worker=spawn('studio.worker','worker-first');event('two_real_jobs_enqueued',job_ids=ids,episode_ids=episodes)
        observed_parallel=False;cancelled=False;until=time.monotonic()+180
        while time.monotonic()<until:
            a,b=states(ids)
            if a['status']=='running' and b['status']=='running' and not observed_parallel:
                observed_parallel=True;event('both_running',states=[{'id':j['id'],'status':j['status'],'stage':j['stage']} for j in [a,b]])
                changed=saved['channels'][0].copy();changed['name']='Future profile only'
                changed['production']=json.loads(json.dumps(changed['production']))
                changed['production']['story']['subtitle_style']['color']='#FF00FF'
                after=request('PUT','/api/autotube/channels/ru-landscape',changed)
                atomic_json(output/'profile-after.json',after)
                assert after['profile_version']>saved['channels'][0]['profile_version']
                assert request('GET','/api/autotube/config')['channels'][1]==saved['channels'][1]
                event('future_profile_changed_only',new_profile_version=after['profile_version'])
            if observed_parallel and not cancelled and a['stage']=='render' and b['status']=='running':
                request('POST','/api/jobs/'+ids[0]+'/cancel',{})
                cancelled=True;event('cancel_ru_only',other_status=b['status'],cancelled_stage=a['stage'])
            if cancelled and a['status']=='cancelled' and b['status']=='completed':break
            if any(job['status']=='failed' for job in [a,b]):raise RuntimeError(json.dumps([a['error'],b['error']]))
            if a['status']=='completed' and not cancelled:raise RuntimeError('RU finished before cancellation condition; no cancellation proof claimed')
            time.sleep(.05)
        else:raise RuntimeError('Parallel cancellation/completion timed out')
        assert observed_parallel and cancelled
        first=states(ids);atomic_json(output/'jobs-after-cancel.json',first)
        assert first[0]['status']=='cancelled' and first[1]['status']=='completed'
        stable_b=hashlib.sha256((data/'jobs'/ids[1]/'output.mp4').read_bytes()).hexdigest()
        assert all(job['config']==old['config'] and job['execution_context']==old['execution_context'] for job,old in zip(first,frozen))
        event('en_completed_ru_cancelled',en_sha256=stable_b)
        request('GET','/api/autotube/status') # Reconcile the cancelled episode before its explicit retry.
        stop(worker);stop(api)
        api=spawn('studio.api','api-restarted');ready()
        resumed_profiles=request('GET','/api/autotube/config')['channels']
        assert resumed_profiles[0]['name']=='Future profile only' and resumed_profiles[1]==saved['channels'][1]
        retry=request('POST','/api/autotube/jobs/'+episodes[0]+'/retry',{})
        assert retry['id']==ids[0]
        worker=spawn('studio.worker','worker-restarted');event('api_and_worker_restarted_same_job',job_id=retry['id'])
        until=time.monotonic()+180
        while time.monotonic()<until:
            final=states(ids)
            if final[0]['status']=='completed':break
            if final[0]['status'] in ['failed','cancelled','interrupted']:raise RuntimeError(final[0].get('error'))
            time.sleep(.1)
        else:raise RuntimeError('Resume timed out')
        assert all(j['status']=='completed' for j in final)
        assert len(request('GET','/api/jobs'))==2
        assert all(job['config']==old['config'] and job['execution_context']==old['execution_context'] for job,old in zip(final,frozen))
        assert hashlib.sha256((data/'jobs'/ids[1]/'output.mp4').read_bytes()).hexdigest()==stable_b
        assert final[0]['result']['cache_hits']['audio']==2 and final[0]['result']['cache_hits']['images']>=1
        atomic_json(output/'jobs-completed.json',final)
        status=request('GET','/api/autotube/status');assert not status['running']
        assert all(row['publish_policy']=='never' and row['video_id'] is None for row in status['jobs'])
        atomic_json(output/'autotube-final.json',status)
        with sqlite3.connect(data/'autotube'/'state.sqlite3') as db:
            snapshots=[{'episode_id':ident,'snapshot':json.loads(raw)} for ident,raw in db.execute('SELECT id,config FROM episodes ORDER BY created')]
        atomic_json(output/'frozen-episodes.json',snapshots)
        artifacts=[]
        for index,job in enumerate(final):
            folder=output/channels[index]['id'];folder.mkdir(exist_ok=True)
            source=data/'jobs'/job['id']
            for name in ['output.mp4','plan.json','metadata.json','captions.ass','captions.srt','captions.json','production.json']:
                shutil.copy2(source/name,folder/name)
            measured=probe(folder/'output.mp4')
            subprocess.run([ffmpeg(),'-v','error','-i',str(folder/'output.mp4'),'-map','0:v:0','-map','0:a:0','-f','null','-'],check=True,capture_output=True,timeout=120)
            expected=(1280,720) if index==0 else (1080,1920)
            assert (measured['width'],measured['height'])==expected and measured['has_audio']
            image=folder/'contact.jpg'
            subprocess.run([ffmpeg(),'-v','error','-y','-ss',str(measured['duration']/3),'-i',str(folder/'output.mp4'),'-frames:v','1','-threads','1',str(image)],check=True,capture_output=True)
            artifacts.append({'channel':channels[index]['id'],'job_id':job['id'],'measured':measured,'full_decode':True,
                'language':job['config']['language'],'subtitle_color':job['config']['subtitle_style']['color'],
                'cache_hits':job['result']['cache_hits'],'sha256':hashlib.sha256((folder/'output.mp4').read_bytes()).hexdigest(),
                'video':str((folder/'output.mp4').relative_to(output))})
        sheet=Image.new('RGB',(1280,800),'#121723');draw=ImageDraw.Draw(sheet)
        for index,artifact in enumerate(artifacts):
            picture=Image.open(output/artifact['channel']/'contact.jpg');picture.thumbnail((620,740))
            sheet.paste(picture,(index*640+(640-picture.width)//2,40));draw.text((index*640+15,12),artifact['channel'],fill='white')
        sheet.save(output/'contact-sheet.jpg',quality=92)
        report={'kind':'real_local_http_api_and_restarted_worker','data_directory':str(data),'observed_parallel':observed_parallel,
            'cancel_one_did_not_cancel_other':True,'api_restart':True,'worker_restart':True,'resumed_original_job_id':ids[0],
            'frozen_job_configs_preserved':True,'future_profile_edit_persisted':True,'second_channel_unchanged':True,
            'completed_other_video_unchanged_after_restart':True,'provider_api_calls':0,'published':False,'artifacts':artifacts,
            'limitations':['Procedural local fixtures, not neural animation or niche selection.','No external API, upload, OAuth account or Windows execution.','Audio pronunciation was not audited by native speakers.'],
            'elapsed_seconds':round(time.monotonic()-start,3)}
        atomic_json(output/'verification.json',report);event('verified',outputs=len(artifacts),data_dir=str(data))
    finally:
        for process in reversed(processes):stop(process)
        client.close()
        for stream in streams:stream.close()


if __name__=='__main__':main()
