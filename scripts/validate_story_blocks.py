"""Repeatable offline Story renderer acceptance; never a neural quality demo.

Run from any working directory with the application's Python environment.
Artifacts go outside the checkout by default. No API calls or publication.
"""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import platform
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from autotube.models import StoryConfig
from autotube.story import run_story
from studio.runtime import JobContext, atomic_json


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--blocks',type=int,default=20,choices=range(1,201),metavar='1..200')
    parser.add_argument('--resolution',default='480p',choices=['480p','720p','1080p','1440p','2160p'])
    parser.add_argument('--orientation',default='landscape',choices=['landscape','portrait'])
    parser.add_argument('--resume-check',action='store_true')
    args=parser.parse_args()
    destination=args.output.resolve(); destination.mkdir(parents=True,exist_ok=True)
    blocks=[{'block_id':f'event-{i+1:03d}','text':f'Кот заметил {i+1} огоньков у маяка.'} for i in range(args.blocks)]
    config=StoryConfig(title='Проверка полного таймлайна — процедурный тест',script_text=' '.join(b['text'] for b in blocks),
                       generation_count=len(blocks),story_blocks=blocks,animation_provider='demo',animation_resolution='480p',
                       output_resolution=args.resolution,orientation=args.orientation,clip_seconds=3,thumbnail=False,
                       paid_generation_approved=False,max_video_budget_usd=0)
    atomic_json(destination/'config.json',config.model_dump())
    context=JobContext(destination/'data','offline-block-validation',lambda _:None,lambda:False,lambda *a:None)
    start=time.monotonic()
    result=run_story(config,destination/'first',context)
    report={'test_kind':'real_local_procedural_renderer_not_neural_generation','paid_api_calls':0,'published':False,
            'os':platform.platform(),'python':platform.python_version(),'elapsed_seconds':round(time.monotonic()-start,3),
            'config':'config.json','output':str(destination/'first'/'output.mp4'),'result':result,
            'limitations':['No live I2V, GPU, paid API, Adobe or Windows execution is claimed.','Resolution checks do not establish neural or artistic quality.'],
            'code_sha256':hashlib.sha256(Path(__file__).resolve().parents[1].joinpath('autotube/story.py').read_bytes()).hexdigest()}
    if args.resume_check:
        replay=run_story(config,destination/'resumed',context)
        assert replay['cache_hits']=={'audio':args.blocks,'images':args.blocks,'motion':args.blocks}
        report['resume_result']=replay
    atomic_json(destination/'report.json',report)
    print(json.dumps({'output':report['output'],'report':str(destination/'report.json'),'duration':result['duration'],
                      'blocks':len(result['plan']['scenes']),'resolution':result['plan']['output'],'api_cost_usd':0},ensure_ascii=False))


if __name__=='__main__':
    main()
