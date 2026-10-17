"""Real final voice pipeline; editorial replies are declared HTTP contracts only."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import os
import wave

import numpy as np
import pytest

from autotube.config import Production
from autotube.factual import digest
from autotube.models import StoryConfig
from autotube.story import run_story, voice_phrase_plan
from autotube.workflows import Workflow, WorkflowError
from studio.cloud import BudgetLedger
from studio.runtime import JobContext, ffmpeg
from test_factual_claims_v7 import factual_setup, respondent, TEXT, EXCERPT
from test_writer_repair_v7 import response_transport

DE='Die Box hat drei Seiten in dieser Zeichnung. Das Bild ist eine künstliche Illustration des Unterrichtsbeispiels.'
COMMENT='This is a synthetic classroom illustration.'
COMMENT_DE='Dies ist eine künstliche Unterrichtsillustration.'
HOOK='What does the drawing show?'
HOOK_DE='Was zeigt die Zeichnung?'


def prepare(tmp_path,monkeypatch,*,auto=False,reject=False,publisher_transform=None,policy_changes=None):
    service,config,_,_=factual_setup(tmp_path,**(policy_changes or {}))
    raw=config.production.model_dump()
    raw['story']|={'voice':'de','target_duration_seconds':18,'clip_seconds':6,
        'language_profile':{'script_language':'en','voice_locale':'de','subtitle_language':'de','packaging_language':'de'},
        'story_blocks':[{'block_id':'scene-001','text':TEXT,'heading':'Unterricht','visual_prompt':'An abstract classroom diagram'}],
        'title':'Unterricht',
        'audio':{'commentary':[{'id':'explain','after_block_id':'scene-001','text':COMMENT}]},
        'hook':{'mode':'auto' if auto else 'manual','type':'question','duration':4,'duration_mode':'extend','text':'' if auto else HOOK,
                'executor':'rules','voice_provider':'local','voice_id':'de','format':'voice_scene'},
        'pronunciation':{'id':'spoken','entries':[{'id':'box','term':'Box','value':'Kasten','locale':'de','kind':'alias'}]},
        'translations':{'narration':{'mode':'provided','segments':[
            {'source_id':'scene-001','source_text':TEXT,'text':DE},
            {'source_id':'commentary:explain','source_text':COMMENT,'text':COMMENT_DE},
            *([] if auto else [{'source_id':'hook','source_text':HOOK,'text':HOOK_DE}])]},
            'packaging':{'mode':'provided','segments':[{'source_id':ident,'source_text':'Unterricht','text':'Unterricht'} for ident in ['title','chapter-001']]}}}
    config.production=Production.model_validate(raw);config.channels[0].production=config.production
    service.save_config(config.model_dump())
    episode=service._insert_episode('main','manual:final-spoken-'+str(auto),'custom',config,config.production)
    def reply(prompt):
        data=json.loads(prompt.split('\n',1)[1])
        if data.get('factual_packaging_provenance'):
            response=respondent(prompt)
            if publisher_transform:return publisher_transform(data['factual_packaging_provenance'],response)
            response['description']='Ein illustriertes Unterrichtsbeispiel. '+response['description'];response['hashtags']=['Unterricht']
            return response
        if not data.get('final_spoken_provenance'):return respondent(prompt)
        provenance=data['final_spoken_provenance']['provenance']
        assert len([row for row in provenance['segments'] if row['voiced']])==3
        assert {row['kind'] for row in provenance['segments']}=={'hook','narration','commentary','caption','packaging'}
        main=next(row for row in provenance['segments'] if row['kind']=='narration')
        assert main['source_text']==TEXT and main['display_text']==DE
        assert main['synthesis_text']==DE.replace('Box','Kasten')
        assert main['synthesis_sha256']==digest(main['synthesis_text'])
        if 'usable_source_ids' in prompt.split('\n',1)[0]:
            scene_index=next(i for i,row in enumerate(data['scenes']) if row['kind']=='narration')
            quote=data['scenes'][scene_index]['narration'];start=data['script'].index(quote)
            source_quote='The measured box has three sides in this drawing.'
            return {'usable_source_ids':['S1'],'supported_points':[{'text':'Three sides in the classroom example','source_ids':['S1']}],
                'claim_bundle':{'script_sha256':digest(data['script']),'claims':[{'id':'spoken-C1','kind':'fact','quote':quote,
                    'script_start':start,'script_end':start+len(quote),'scene_index':scene_index,'support':'supported',
                    'citations':[{'source_id':'S1','quote':source_quote,'excerpt_start':EXCERPT.index(source_quote),'excerpt_end':len(EXCERPT)}]}]}}
        assert 'accepted:boolean' in prompt and 'Kasten' in data['script']
        return {'accepted':not reject,'issues':[{'message':reject if isinstance(reject,str) else 'The commentary is unsupported in this synthetic rejection fixture.','scene_indices':[] if isinstance(reject,str) else [2]}] if reject else []}
    calls=response_transport(monkeypatch,reply)
    payload=service._payload(episode)
    return service,config,episode,payload,calls


def context(tmp_path,payload,name='spoken-render'):
    return JobContext(tmp_path,name,lambda _:None,lambda:False,lambda *a:None,execution_context=payload['execution_context'])


def read_pcm(path):
    with wave.open(str(path),'rb') as stream:
        assert stream.getnchannels()==1 and stream.getframerate()==48000 and stream.getsampwidth()==2
        return np.frombuffer(stream.readframes(stream.getnframes()),dtype='<i2').astype(np.float64)


@pytest.mark.parametrize('auto',[False,True])
def test_real_full_translated_speech_hook_commentary_alias_and_cache_only_replay(tmp_path,monkeypatch,auto):
    service,config,episode,payload,calls=prepare(tmp_path,monkeypatch,auto=auto)
    original_path=service.directory/'episodes'/episode['id']/'claim-ledger.json'
    before=original_path.read_bytes();assert len(calls)==2
    out=tmp_path/'jobs'/'spoken-render';settings=StoryConfig.model_validate(payload['config'])
    result=run_story(settings,out,context(tmp_path,payload))
    assert len(calls)==5 and result['duration']>4
    assert original_path.read_bytes()==before
    report=json.loads((out/'spoken-review.json').read_text(encoding='utf-8'))
    rows=[row for row in report['input']['segments'] if row['voiced']];assert [row['kind'] for row in rows]==['hook','narration','commentary']
    assert report['spoken_sha256']==digest('\n\n'.join(row['synthesis_text'] for row in rows))
    assert rows[1]['display_text']==DE and rows[1]['synthesis_text']==DE.replace('Box','Kasten')
    assert rows[2]['synthesis_text']==COMMENT_DE
    blocks=json.loads((out/'blocks.json').read_text(encoding='utf-8'))['scenes']
    segments=blocks[0]['speech_segments'];assert [row['kind'] for row in segments]==['narration','commentary']
    # Compare all decoded PCM samples, including the full final commentary.
    combined=np.concatenate([read_pcm(row['voice']['source']) for row in segments])
    narration=read_pcm(out/'narration.wav')
    assert len(narration)>=len(combined) and len(narration)-len(combined)<48000*.04
    assert np.array_equal(narration[:len(combined)],combined)
    # Full source-language speech is retained as a separate demonstrative PCM.
    source_text=tmp_path/'source.txt';source_text.write_text(TEXT, encoding='utf-8')
    source_raw=tmp_path/'source-raw.wav'
    from studio.languages import espeak_executable
    source_voice=espeak_executable();assert source_voice,'Configured eSpeak is required for the actual source audio proof'
    subprocess.run([source_voice,'-v','en-us','-s',str(settings.speech_speed),'-f',str(source_text),'-w',str(source_raw)],check=True,capture_output=True)
    source_wav=tmp_path/'source-full.wav'
    subprocess.run([ffmpeg(),'-v','error','-y','-i',str(source_raw),'-ar','48000','-ac','1',str(source_wav)],check=True,capture_output=True)
    assert len(read_pcm(source_wav))>48000
    subprocess.run([ffmpeg(),'-v','error','-i',str(out/'output.mp4'),'-f','null','-'],check=True,capture_output=True,timeout=60)
    # Inspect the WHOLE AAC output, not only a favorable beginning or middle.
    from autotube.story import _narration_export_filter
    def floats(path,filters=()):
        raw=subprocess.run([ffmpeg(),'-v','error','-i',str(path),*filters,'-ar','48000','-ac','1','-f','f32le','-'],check=True,capture_output=True).stdout
        return np.frombuffer(raw,dtype='<f4').astype(np.float64)
    final_audio=floats(out/'output.mp4')
    reference=floats(out/'narration-with-hook.wav',['-af',_narration_export_filter(result['duration'])])
    assert len(final_audio)>=len(reference)-1
    correlations=[]
    for start in range(0,len(reference),24000):
        expected=reference[start:start+24000];actual=final_audio[start:start+len(expected)]
        if np.sqrt(np.mean(expected**2))>.003:
            correlations.append(float(np.corrcoef(expected,actual)[0,1]))
    assert len(correlations)>=10 and min(correlations)>.97

    replay=tmp_path/'replay';cache_only=settings.model_copy(update={'generation_policy':'cache_only'})
    run_story(cache_only,replay,context(tmp_path,payload,'spoken-rebuild'))
    assert len(calls)==5
    again=json.loads((replay/'spoken-review.json').read_text(encoding='utf-8'));assert again['input_sha256']==report['input_sha256']
    workflow=Workflow(service,episode,config,config.production)
    metadata=workflow.metadata([],json.loads((out/'metadata.json').read_text(encoding='utf-8')))
    assert metadata['final_spoken_review']['accepted']['spoken_sha256']==report['spoken_sha256']
    assert workflow.evidence_metadata(metadata)==metadata
    assert metadata['description'].startswith('Ein illustriertes Unterrichtsbeispiel.')
    assert metadata['hashtags']==['Unterricht'] and '\n\n#Unterricht\n\n' in metadata['description']
    assert metadata['publication_metadata']['fields']['description']==metadata['description']
    packaging_inputs=json.loads((out/'packaging-inputs.json').read_text(encoding='utf-8'))
    assert packaging_inputs['metadata']['description']==DE+'\n\n'+COMMENT_DE
    assert packaging_inputs['source_languages']['title']=='en' and packaging_inputs['locked_by_factual_review']
    assert packaging_inputs['accepted_content']['description'].startswith('Ein illustriertes Unterrichtsbeispiel.')
    service.get_job=lambda ident:{'id':'spoken-render','status':'completed','mode':'story','config':settings.model_dump(),'result':result}
    service._update(episode['id'],state='running',job_id='spoken-render')
    service.reconcile();service._finish_metadata()
    finalized=service.episode(episode['id'])
    assert finalized['state']=='ready',finalized['error']
    actual_metadata=json.loads(finalized['metadata'])
    assert actual_metadata['description']==metadata['description'] and actual_metadata['hashtags']==['Unterricht']
    assert actual_metadata['metadata_policy']=='publisher_before_final_review' and len(calls)==5
    for field,value in [('title','New unsupported title'),('description','New unsupported description'),('tags',['unsupported'])]:
        with pytest.raises(ValueError,match='packaging words changed'):
            workflow.evidence_metadata(metadata|{field:value})
    for row in report['input']['segments']:
        assert row['source_sha256']==digest(row['source_text']) and row['synthesis_sha256']==digest(row['synthesis_text'])
    ledger=BudgetLedger(tmp_path).summary();assert ledger['operation_count']==5 and not ledger['unknown_operations']
    destination=os.environ.get('FELINEMA_SPOKEN_EVIDENCE')
    if destination:
        folder=Path(destination)/('auto-hook' if auto else 'manual-hook');folder.mkdir(parents=True,exist_ok=True)
        for source,name in [(out/'output.mp4','final.mp4'),(out/'narration.wav','translated-full.wav'),(out/'narration-with-hook.wav','translated-with-hook-full.wav'),(source_wav,'source-full.wav'),(out/'spoken-review.json','spoken-review.json'),(original_path,'original-claim-ledger.json')]:shutil.copy2(source,folder/name)
        (folder/'verification.json').write_text(json.dumps({'decoded':True,'full_narration_pcm_samples':len(narration),'full_reference_pcm_samples':len(combined),'source_pcm_samples':len(read_pcm(source_wav)),
            'full_mux_windows':len(correlations),'minimum_mux_window_correlation':min(correlations),'mux_samples':len(final_audio),'reference_samples':len(reference),
            'video_sha256':hashlib.sha256((out/'output.mp4').read_bytes()).hexdigest(),'spoken_sha256':report['spoken_sha256'],
            'replay_additional_role_calls':0,'late_publisher_calls':0,'actual_metadata_finalized':True,'editorial_contract_calls':5,'external_api_calls':0,
            'scope':'Real local eSpeak/FFmpeg source and translated PCM, all commentary samples preserved; synthetic editorial HTTP contracts, no live truth/translation certification.'},indent=2), encoding='utf-8')

    browser_data=os.environ.get('FELINEMA_SPOKEN_BROWSER_DATA')
    if browser_data and not auto:
        from autotube.service import AutoTubeService
        browser=AutoTubeService(Path(browser_data),lambda _:None,lambda:[],lambda _:None)
        safe=config.model_copy(deep=True);safe.mode='demo';safe.budget.paid_operations_approved=False
        safe.channels[0].name='Окончательный фактический текст';browser.save_config(safe.model_dump())
        item=browser._insert_episode('main','manual:spoken-browser:'+episode['id'],'custom',safe,safe.production)
        browser._update(item['id'],state='blocked',metadata=json.dumps(metadata),topic='Local spoken review evidence',error='Read-only browser evidence; no publication')
        (Path(browser_data)/'factual-browser-receipt.json').write_text(json.dumps({'episode_id':item['id'],'spoken_sha256':report['spoken_sha256'],
            'video_sha256':hashlib.sha256((out/'output.mp4').read_bytes()).hexdigest(),'metadata_policy':metadata['metadata_policy'],'paid_permission':False,'real_media':True}), encoding='utf-8')
    publisher_path=service.directory/'episodes'/episode['id']/'final-preparation'/'publisher.json'
    original_publisher=publisher_path.read_bytes();altered=json.loads(original_publisher);altered['description']+=' Unsupported later assertion.';publisher_path.write_text(json.dumps(altered), encoding='utf-8')
    with pytest.raises(ValueError,match='publisher output changed after checkpoint'):
        run_story(cache_only,tmp_path/'changed-publisher',context(tmp_path,payload,'changed-publisher'))
    assert len(calls)==5
    publisher_path.write_bytes(original_publisher)
    original_report=service.directory/'episodes'/episode['id']/'quality_report.json'
    raw=json.loads(original_report.read_text(encoding='utf-8'));raw['sources'][0]['title']='Changed after accepted output'
    original_report.write_text(json.dumps(raw), encoding='utf-8')
    with pytest.raises(ValueError,match='Original factual evidence changed'):
        run_story(settings,out,context(tmp_path,payload))
    assert len(calls)==5


def test_rejected_final_text_stops_before_first_voice_and_does_not_repair_or_repeat_requests(tmp_path,monkeypatch):
    _,_,_,payload,calls=prepare(tmp_path,monkeypatch,reject=True)
    monkeypatch.setattr('autotube.story._voice',lambda *a,**k:pytest.fail('No voice before accepted final review'))
    for _ in range(2):
        with pytest.raises(WorkflowError,match='Editorial review rejected'):
            run_story(StoryConfig.model_validate(payload['config']),tmp_path/'rejected',context(tmp_path,payload))
    assert len(calls)==5 and not list(tmp_path.glob('cache/story/voice/**/raw.wav'))


@pytest.mark.parametrize('change',['permission','cap','source','commentary','translation','packaging','pronunciation','subtitles'])
def test_changed_authority_or_preparation_cannot_spend_again_before_review(tmp_path,monkeypatch,change):
    service,config,_,payload,calls=prepare(tmp_path,monkeypatch)
    if change in {'permission','cap'}:
        if change=='permission':config.budget.paid_operations_approved=False
        else:
            config.channels[0].budget.target_per_video_usd=.025;config.channels[0].budget.hard_per_video_usd=.025
        service.save_config(config.model_dump())
    else:
        if change=='source':payload['config']['script_text']=payload['config']['script_text'].replace('three','four');payload['config']['story_blocks'][0]['text']=payload['config']['script_text']
        elif change=='commentary':payload['config']['audio']['commentary'][0]['text']='A new unsupported claim.'
        elif change=='translation':payload['config']['translations']['narration']['segments'][0]['text']=DE.replace('drei','vier')
        elif change=='packaging':payload['config']['translations']['packaging']['segments'][0]['text']='Neue Behauptung'
        elif change=='pronunciation':payload['config']['pronunciation']['entries'][0]['value']='Bombe'
        else:payload['config']['subtitle_cues']=[{'start':0,'end':1,'text':'A new unsupported fact.'}]
    if change not in {'permission','cap'}:
        from studio.creative_policies import resolve_creative
        payload['config']['creative_selection']['snapshot']=None
        payload['config']=resolve_creative(StoryConfig.model_validate(payload['config'])).model_dump()
    monkeypatch.setattr('autotube.story._voice',lambda *a,**k:pytest.fail('No voice after revoked authority or stale preparation'))
    with pytest.raises(ValueError,match='permission|remaining episode budget|preparation inputs changed'):
        run_story(StoryConfig.model_validate(payload['config']),tmp_path/'blocked',context(tmp_path,payload))
    assert len(calls)==2


def test_quote_includes_final_pair_with_no_independent_spending_allowance(tmp_path,monkeypatch):
    service,config,_,payload,calls=prepare(tmp_path,monkeypatch)
    quote=service.test_estimate('main')
    rows={row['stage']:row for row in quote['editorial_stages']}
    assert rows['autotube_researcher']['units']==rows['autotube_quality']['units']==2
    assert rows['autotube_publisher']['units']==1 and quote['metadata_policy']=='publisher_before_final_review'
    assert payload['config']['max_video_budget_usd']==pytest.approx(2-.02-.02-.01) # Source review + final pair + one publisher before final review
    assert len(calls)==2


@pytest.mark.parametrize('kind',['subtitles','packaging'])
def test_late_display_change_cannot_complete_output(tmp_path,monkeypatch,kind):
    _,_,_,payload,calls=prepare(tmp_path,monkeypatch)
    import studio.language_profiles as languages
    if kind=='packaging':
        from autotube import factual_spoken
        original=factual_spoken.packaging_segments
        seen=0
        def changed(metadata):
            nonlocal seen
            values=original(metadata)
            if metadata.get('metadata_policy'):values[0]['text']='An unreviewed new factual assertion.'
            return values
        monkeypatch.setattr(factual_spoken,'packaging_segments',changed)
        with pytest.raises(ValueError,match='words differ from the accepted factual'):
            run_story(StoryConfig.model_validate(payload['config']),tmp_path/'tampered',context(tmp_path,payload))
        assert len(calls)==5 and not (tmp_path/'tampered'/'output.mp4').exists()
        return
    name='localize_'+kind;original=getattr(languages,name)
    def tamper(*args,**kwargs):
        value,report=original(*args,**kwargs)
        if kind=='subtitles':value[0]['text']='An unreviewed new factual assertion.'
        else:value['title']='An unreviewed new factual assertion.'
        return value,report
    monkeypatch.setattr(languages,name,tamper)
    with pytest.raises(ValueError,match='words differ from the accepted factual'):
        run_story(StoryConfig.model_validate(payload['config']),tmp_path/'tampered',context(tmp_path,payload))
    assert len(calls)==5 and not (tmp_path/'tampered'/'output.mp4').exists()


def test_revoked_permission_blocks_missing_paid_preparation_but_reuses_cache(tmp_path,monkeypatch):
    service,config,_,payload,calls=prepare(tmp_path,monkeypatch)
    from autotube.story import _cached_stage
    story=StoryConfig.model_validate(payload['config']).model_copy(deep=True)
    story.text_provider='openai';story.openai_text.model='fixture-text';story.openai_text.reservation_usd_per_call=.01
    ctx=context(tmp_path,payload)
    assert _cached_stage(story,ctx,'metadata',{'case':'paid-authority'},lambda:{'cached':True})=={'cached':True}
    config.budget.paid_operations_approved=False;service.save_config(config.model_dump())
    assert _cached_stage(story,ctx,'metadata',{'case':'paid-authority'},lambda:pytest.fail('Cached text cannot call a provider'))=={'cached':True}
    with pytest.raises(ValueError,match='Current paid-operation permission'):
        _cached_stage(story,ctx,'metadata',{'case':'new-paid-authority'},lambda:pytest.fail('Revoked current permission cannot start a request'))
    assert len(calls)==2


def test_measured_chapter_subset_retains_reviewed_order_without_duplicates():
    from autotube.factual_spoken import verify_packaging_metadata
    rows=[{'kind':'packaging','display_id':ident,'display_text':text} for ident,text in [('title','Title'),('description','Body'),('chapter-001','A'),('chapter-002','B'),('chapter-003','C')]]
    metadata={'title':'Title','description':'Body','tags':[],'chapters':[{'start':0,'title':'A'},{'start':20,'title':'C'}]}
    verify_packaging_metadata({'segments':rows},metadata,'Disclosure')
    for titles in [['C','A'],['A','A']]:
        with pytest.raises(ValueError,match='chapter order'):
            verify_packaging_metadata({'segments':rows},metadata|{'chapters':[{'start':i*20,'title':title} for i,title in enumerate(titles)]},'Disclosure')
