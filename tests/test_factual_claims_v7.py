"""Evidence-integrity contracts plus real local narration/MP4, no truth certification."""
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from autotube.config import Production
from autotube.factual import (SourceSnapshot, ClaimBundle, FactualPolicy, digest, factual_readiness,
                             source_rows, validate_claims, dated_search_sources)
from autotube.models import StoryConfig
from autotube.router import create_router
from autotube.story import run_story
from autotube.workflows import Workflow, WorkflowError, CreativeRejection
from studio.cloud import BudgetLedger
from studio.runtime import JobContext, ffmpeg
from studio.store import Store
from test_writer_repair_v7 import configured, response_transport

TEXT='The measured box has three sides in this drawing. The image is a synthetic illustration of the supplied classroom example.'
EXCERPT='Classroom note dated 2026-09-01. The measured box has three sides in this drawing.'


def source(**changes):
    return SourceSnapshot.model_validate(dict(id='S1',title='Authored classroom example',url='https://example.org/classroom',
        excerpt=EXCERPT,excerpt_sha256=digest(EXCERPT),observed_at='2026-10-16T15:00:00+00:00',
        data_as_of='2026-09-01',date_basis='dated 2026-09-01')|changes)


def claims(script=TEXT,**changes):
    quote='The measured box has three sides in this drawing.'
    return ClaimBundle.model_validate({'schema_version':1,'script_sha256':digest(script),'claims':[
        {'id':'C1','kind':'fact','quote':quote,'script_start':0,'script_end':len(quote),'scene_index':0,
         'support':'supported','citations':[{'source_id':'S1','quote':quote,'excerpt_start':EXCERPT.index(quote),'excerpt_end':len(EXCERPT)}]}]}|changes)


def factual_setup(tmp_path, *, manual_claims=True, minimum_seconds=12, **policy_changes):
    service,config,_,_=configured(tmp_path,count=1,seconds=minimum_seconds,review=True,retries=0)
    raw=config.production.model_dump()|{'fiction':False,'story':config.production.story|{'input_mode':'script','script_source':'user','script_text':TEXT,'adapt_script':False,'idea':'','output_resolution':'480p'}}
    raw['factual']={'source_mode':'provided','sources':[source().model_dump()],
                    'provided_claims':claims().model_dump() if manual_claims else None}|policy_changes
    config.production=Production.model_validate(raw);config.channels[0].production=config.production
    config.channels[0].language='en'
    service.save_config(config.model_dump())
    episode=service._insert_episode('main','manual:factual-evidence','custom',config,config.production)
    return service,config,episode,Workflow(service,episode,config,config.production)


def respondent(prompt):
    data=json.loads(prompt.split('\n',1)[1])
    if data.get('factual_packaging_provenance'):
        baseline=data['factual_packaging_provenance']['baseline']
        return {key:baseline[key] for key in ('title','description','tags','hashtags')}|{'chapter_labels':[row['title'] for row in baseline['chapters']]}
    if prompt.startswith('Return JSON {usable_source_ids'):
        assert data['script_sha256']==digest(data['script'])
        assert data['script']==TEXT or data.get('final_spoken_provenance')
        assert data['sources'][0]['data_as_of']=='2026-09-01'
        return {'usable_source_ids':['S1'],'supported_points':[{'text':'Drawing has three sides','source_ids':['S1']}],
                'claim_bundle':claims(data['script']).model_dump()}
    assert 'accepted:boolean' in prompt
    assert data['claim_ledger']['script_sha256']==digest(data['script'])
    assert data['mandatory_checks'] and data['sources']
    return {'accepted':True,'issues':[]}


def test_dates_are_distinct_and_unknown_is_never_filled_from_capture():
    original=source()
    assert original.data_as_of=='2026-09-01' and original.observed_at.startswith('2026-10-16')
    result=dated_search_sources([{'id':'S1','url':'https://example.org/source','content':'An exact excerpt.'}],observed_at='2026-10-16T16:00:00Z')
    assert result[0]['data_as_of'] is None and result[0]['excerpt_sha256']==digest('An exact excerpt.')
    assert '2026-10-16' in result[0]['observed_at']
    json.dumps(original.model_dump()) # Existing config storage remains JSON-compatible.


@pytest.mark.parametrize('change,message',[
    ({'observed_at':'2026-10-16T15:00:00'},'timezone'),
    ({'data_as_of':'2026-02-30'},'day is out of range'),
    ({'date_basis':'made-up date source'},'date-basis'),
    ({'excerpt':'changed'},'digest'),
    ({'url':'https://secret:password@example.org'},'without credentials'),
    ({'url':None},'attributed URL'),
    ({'asset_id':'missing'},'together'),
    ({'verified':True},'Extra inputs'),
])
def test_source_integrity_rejects_invalid_material(change,message):
    with pytest.raises(ValueError,match=message):source(**change)


def test_actual_imported_asset_bytes_checked_not_database_hash(tmp_path):
    path=tmp_path/'note.txt';path.write_text(EXCERPT, encoding='utf-8')
    Store(tmp_path).add_asset({'id':'note','name':'note','path':str(path),'category':'text','hash':digest(EXCERPT),'metadata':{}})
    policy=FactualPolicy(source_mode='provided',sources=(source(url=None,asset_id='note',asset_sha256=digest(EXCERPT)),))
    assert source_rows(policy,tmp_path)[0]['content']==EXCERPT
    path.write_text('Changed bytes, same database SHA', encoding='utf-8')
    with pytest.raises(ValueError,match='asset changed'):source_rows(policy,tmp_path)


@pytest.mark.parametrize('mutation,message',[
    (lambda raw:raw.update(script_sha256='0'*64),'entire current script'),
    (lambda raw:raw['claims'][0].update(script_start=1),'script quote'),
    (lambda raw:raw['claims'][0].update(scene_index=1),'actual narration scene'),
    (lambda raw:raw['claims'][0]['citations'][0].update(source_id='invented'),'unknown source'),
    (lambda raw:raw['claims'][0]['citations'][0].update(excerpt_start=0),'evidence quote'),
    (lambda raw:raw['claims'][0]['citations'][0].update(excerpt_end=len(EXCERPT)+100),'evidence quote'),
    (lambda raw:raw['claims'][0].update(kind='hypothesis',qualification='might'),'actual spoken quote'),
])
def test_claim_ledger_binds_complete_script_and_exact_scene_and_source_spans(mutation,message):
    raw=claims().model_dump();mutation(raw)
    with pytest.raises(ValueError,match=message):validate_claims(ClaimBundle.model_validate(raw),TEXT,source_rows(FactualPolicy(source_mode='provided',sources=(source(),))))


def test_scene_assignment_requires_complete_narration_and_preserves_unicode_offsets():
    text='Предположительно, это лодка.\n\nIt may be a boat.'
    bundle=ClaimBundle(script_sha256=digest(text),claims=[{'id':'h1','kind':'hypothesis','quote':'It may be a boat.',
        'script_start':text.index('It'),'script_end':len(text),'scene_index':1,'support':'supported','qualification':'may be'}])
    report=validate_claims(bundle,text,[],[{'narration':'Предположительно, это лодка.'},{'narration':'It may be a boat.'}])
    assert report['unsupported_claim_ids']==[]
    with pytest.raises(ValueError,match='complete current script'):validate_claims(bundle,text,[],[{'narration':'It may be a boat.'}])


@pytest.mark.parametrize('category',['children','medical','financial','legal','political','news','other_sensitive'])
def test_sensitive_candidate_blocks_before_any_paid_call_in_workflow_quote_doctor(tmp_path,monkeypatch,category):
    service,config,_,workflow=factual_setup(tmp_path,category=category)
    calls=response_transport(monkeypatch,respondent)
    for action in (workflow.generated_script,lambda:workflow.review(TEXT)):
        with pytest.raises(WorkflowError,match='specialized verification'):action()
    quote=service.test_estimate('main')
    assert not quote['within_budget'] and not quote['factual_readiness']['ready']
    doctor=service.doctor()
    assert any(row['name']=='main:factual_readiness' and not row['ok'] for row in doctor['checks'])
    assert calls==[] and BudgetLedger(tmp_path).summary()['operation_count']==0


@pytest.mark.parametrize('change,message',[
    ({'story':{'adapt_script':True}},'adapted after'),
    ({'story':{'input_mode':'idea','idea':'Generate a different episode'}},'exact final script'),
    ({'factual':{'visual_disclosure':'documentary_sources'}},'documentary source footage'),
])
def test_review_cannot_be_bypassed_by_later_adapter_or_false_visual_label(tmp_path,change,message):
    _,config,_,_=factual_setup(tmp_path)
    raw=config.production.model_dump()
    for key,value in change.items():raw[key]|=value
    production=Production.model_validate(raw)
    report=factual_readiness(production,config.editorial_review,data_dir=tmp_path)
    assert not report['ready'] and any(message in error for error in report['errors'])


def test_manual_bundle_quotes_no_search_fee_and_keeps_two_review_roles(tmp_path,monkeypatch):
    service,config,_,workflow=factual_setup(tmp_path)
    quote=service.test_estimate('main')
    rows={row['stage']:row for row in quote['editorial_stages']}
    assert 'autotube_research_search' not in rows
    assert rows['autotube_researcher']['units']==rows['autotube_quality']['units']==2
    calls=response_transport(monkeypatch,respondent)
    monkeypatch.setattr(workflow,'search',lambda *a,**kw:pytest.fail('Provided snapshots must never start Tavily'))
    report=workflow.review(TEXT)
    assert report['claim_ledger']['integrity_checked'] and report['truth_guarantee'] is False
    before=(workflow.directory/'quality_report.json').read_bytes()
    assert workflow.review(TEXT)==report and len(calls)==2
    assert (workflow.directory/'quality_report.json').read_bytes()==before
    metadata=workflow.evidence_metadata({'title':'Classroom example','description':'A technical fixture.'})
    assert 'Synthetic illustrations; not documentary footage.' in metadata['description']
    assert '2026-09-01' in metadata['description'] and '2026-10-16' in metadata['description']
    assert workflow.evidence_metadata(metadata)==metadata # No duplicate source appendix.
    assert len(BudgetLedger(tmp_path).summary()['unknown_operations'])==0


def test_changed_policy_source_dates_cannot_reuse_acceptance(tmp_path,monkeypatch):
    service,config,episode,workflow=factual_setup(tmp_path)
    calls=response_transport(monkeypatch,respondent);workflow.review(TEXT)
    raw=config.production.model_dump();raw['factual']['sources'][0]['observed_at']='2026-10-17T00:00:00+00:00'
    changed=Production.model_validate(raw)
    with pytest.raises(WorkflowError,match='Frozen review inputs changed'):
        Workflow(service,episode,config,changed).review(TEXT)
    assert len(calls)==2


def test_missing_and_unsupported_claims_cannot_reach_media_generation(tmp_path,monkeypatch):
    _,_,_,workflow=factual_setup(tmp_path,manual_claims=False)
    def unsupported(prompt):
        result=respondent(prompt);result['claim_bundle']['claims'][0]['support']='unsupported';return result
    calls=response_transport(monkeypatch,unsupported)
    with pytest.raises(CreativeRejection,match='unsupported'):workflow.review(TEXT)
    assert len(calls)==1
    report=json.loads((workflow.directory/'quality_report.json').read_text(encoding='utf-8'))
    assert report['status']=='unsupported_claims' and report['claim_ledger']['unsupported_claim_ids']==['C1']
    with pytest.raises(WorkflowError,match='no accepted claim ledger'):workflow.evidence_metadata({'description':''})


def test_actual_api_reports_sensitive_block_without_mutation_or_calls(tmp_path):
    router=create_router(tmp_path,lambda _:None,lambda:[],lambda _:None)
    service=router.service;app=FastAPI();app.include_router(router)
    before=service.config().model_dump()
    production=before['production']|{'factual':{'category':'medical'}}
    with TestClient(app) as client:
        response=client.post('/api/autotube/channels/main/factual/readiness',json={'production':production})
    assert response.status_code==200 and not response.json()['ready']
    assert service.config().model_dump()==before and BudgetLedger(tmp_path).summary()['operation_count']==0


def test_real_local_render_and_durable_claim_report(tmp_path,monkeypatch):
    # This short authored evidence fixture tests claim integrity and a complete
    # render; it does not contain twelve seconds of speech to meet that minimum.
    service,config,episode,workflow=factual_setup(tmp_path,minimum_seconds=1)
    calls=response_transport(monkeypatch,respondent)
    payload=service._payload(episode)
    assert payload['config']['script_text']==TEXT and len(calls)==2
    # The configured publisher is reviewed before voice; no late rewrite is allowed.
    with pytest.raises(WorkflowError,match='Final spoken factual review is not accepted'):
        workflow.metadata([],{'title':'Classroom evidence fixture','description':'Technical local demonstration.'})
    job_dir=tmp_path/'render';job_dir.mkdir()
    result=run_story(StoryConfig.model_validate(payload['config']),job_dir,JobContext(tmp_path,'claims-render',lambda _:None,lambda:False,lambda *args:None,execution_context=payload['execution_context']))
    metadata=workflow.metadata([],json.loads((job_dir/'metadata.json').read_text(encoding='utf-8')))
    assert metadata['editorial_review']['claim_ledger']['script_sha256']==digest(TEXT)
    assert metadata['final_spoken_review']['accepted']['spoken_sha256']==digest(TEXT)
    mp4=Path(result['output_path']) if 'output_path' in result else job_dir/'output.mp4'
    assert mp4.is_file(),result
    subprocess.run([ffmpeg(),'-v','error','-i',str(mp4),'-f','null','-'],capture_output=True,check=True,timeout=60)
    blocks=json.loads((job_dir/'blocks.json').read_text(encoding='utf-8'))
    assert ' '.join((scene.get('source_narration') or scene['narration']) for scene in blocks['scenes']).split()==TEXT.split()
    assert len(calls)==5
    target=os.environ.get('FELINEMA_FACTUAL_EVIDENCE')
    if target:
        folder=Path(target);folder.mkdir(parents=True,exist_ok=True)
        shutil.copy2(mp4,folder/'factual-local.mp4')
        shutil.copy2(workflow.directory/'claim-ledger.json',folder/'claim-ledger.json')
        shutil.copy2(workflow.directory/'quality_report.json',folder/'quality-report.json')
        (folder/'render-evidence.json').write_text(json.dumps({'video_sha256':hashlib.sha256(mp4.read_bytes()).hexdigest(),'script':TEXT,
            'script_sha256':digest(TEXT),'blocks':blocks,'metadata':metadata,'decoded':True,'external_api_calls':0,
            'scope':'Actual local eSpeak/FFmpeg MP4, synthetic local graphics; editorial HTTP contract fixtures only, not factual truth or live model quality.'},ensure_ascii=False,indent=2), encoding='utf-8')


def test_real_api_loads_factual_evidence_lazily_without_spending(tmp_path,monkeypatch):
    service,_,episode,workflow=factual_setup(tmp_path)
    calls=response_transport(monkeypatch,respondent);report=workflow.review(TEXT)
    metadata=workflow.evidence_metadata({'title':'Evidence','description':'Classroom fixture.'})
    service._update(episode['id'],state='blocked',metadata=json.dumps(metadata))
    router=create_router(tmp_path,lambda _:None,lambda:[],lambda _:None)
    app=FastAPI();app.include_router(router)
    with TestClient(app) as client:
        status=client.get('/api/autotube/status').json()
        item=next(row for row in status['jobs'] if row['id']==episode['id'])
        assert item['factual_evidence_available'] and 'metadata' not in item
        result=client.get('/api/autotube/jobs/'+episode['id']+'/evidence')
        assert result.status_code==200 and result.json()['editorial_review']==report
        assert client.get('/api/autotube/jobs/missing/evidence').status_code==404
    assert len(calls)==2 and BudgetLedger(tmp_path).summary()['operation_count']==2
