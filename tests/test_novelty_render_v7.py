"""Complete owned history fixture → real eSpeak/FFmpeg → free historical rebuild."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

import pytest

from autotube.models import StoryConfig
from autotube.story import run_story
from autotube.novelty_catalog import connect
from studio.runtime import JobContext,ffmpeg,atomic_json
from studio.cloud import BudgetLedger
from test_novelty_catalog_v7 import reservation
from test_writer_repair_v7 import configured,response_transport,Replies,fixture_sources


@pytest.mark.integration
def test_complete_catalog_review_then_real_story_and_cache_only_without_new_authority(tmp_path,monkeypatch):
    service,config,episode,workflow=configured(tmp_path,seconds=6,review=False,retries=0)
    with connect(tmp_path) as db:
        for i in range(81):reservation(db,f'prior-{i:03d}',channel='retired' if i==0 else 'paused')
    calls=response_transport(monkeypatch,Replies(reject=False))
    script,text=workflow.generated_script()
    report=json.loads((workflow.directory/'originality-semantic.json').read_text())
    assert report['comparison_count']==81 and len(report['decisions'])==3
    assert len(calls)==7  # Topic, writer, canonical +3 pages, director.
    settings=StoryConfig.model_validate(config.production.story|{'input_mode':'script','script_source':'generated','script_text':text,
        'channel_id':episode['channel'],'episode_id':episode['id'],'text_provider':'local_rules',
        'story_blocks':[{'block_id':f'scene-{i+1:03d}','heading':scene.heading,'text':scene.narration,'visual_prompt':scene.visual_query,'motion_prompt':scene.motion_prompt} for i,scene in enumerate(script.scenes)]})
    first=tmp_path/'rendered'
    result=run_story(settings,first,JobContext(tmp_path,'owned-media',lambda _:None,lambda:False,lambda *_:None))
    assert result['plan']['narration_script']==text
    current=json.loads((first/'originality.json').read_text())
    assert current['semantic_review']['cache_hit'] and current['semantic_review']['comparison_count']==81
    assert result['paid_api_calls']==0 and len(calls)==7
    subprocess.run([ffmpeg(),'-v','error','-xerror','-i',str(first/'output.mp4'),'-map','0:v:0','-map','0:a:0','-f','null','-'],check=True,capture_output=True)
    with connect(tmp_path) as db:before=db.execute("SELECT value FROM originality_state WHERE key='version'").fetchone()[0]
    monkeypatch.setattr('autotube.courses.reserve_story_plot',lambda *a,**kw:pytest.fail('Historical assembly must not create owned authority'))
    cached=settings.model_copy(update={'generation_policy':'cache_only','paid_generation_approved':False})
    rebuilt=tmp_path/'rebuilt'
    replay=run_story(cached,rebuilt,JobContext(tmp_path,'owned-rebuild',lambda _:None,lambda:False,lambda *_:None))
    historical=json.loads((rebuilt/'originality.json').read_text())
    assert historical['approval_scope']=='historical_assembly_only_no_new_owned_reservation'
    assert replay['paid_api_calls']==0 and len(calls)==7
    with connect(tmp_path) as db:assert db.execute("SELECT value FROM originality_state WHERE key='version'").fetchone()[0]==before
    subprocess.run([ffmpeg(),'-v','error','-xerror','-i',str(rebuilt/'output.mp4'),'-map','0:v:0','-map','0:a:0','-f','null','-'],check=True,capture_output=True)
    if target:=os.environ.get('FELINEMA_NOVELTY_EVIDENCE_DIR'):
        evidence=Path(target);evidence.mkdir(parents=True,exist_ok=True)
        atomic_json(evidence/'managed-novelty-render.json',{'owned_records':81,'comparison_pages':3,
            'fixture_http_calls':len(calls),'live_paid_calls':0,'local_speech_and_ffmpeg':True,
            'source_sha256':hashlib.sha256(text.encode()).hexdigest(),'originality':report,
            'render':json.loads((first/'verification.json').read_text()),
            'rebuild':json.loads((rebuilt/'verification.json').read_text()),
            'video_sha256':hashlib.sha256((first/'output.mp4').read_bytes()).hexdigest(),
            'rebuild_video_sha256':hashlib.sha256((rebuilt/'output.mp4').read_bytes()).hexdigest(),
            'historical_scope':historical['approval_scope'],'renderer_fixture_billing_usd':BudgetLedger(tmp_path).summary(job_id='owned-media')['total_accounted_usd'],
            'limitations':['Semantic HTTP replies are synthetic fixtures; no trained/live model quality or internet-wide uniqueness claim.','Local procedural visuals demonstrate execution, not artistic originality.']})
