"""Source-grounded film selection and real hook/pipeline regressions."""
import json
from pathlib import Path
import pytest
from studio.models import ProjectConfig,HookConfig,HookCandidate,Clip
from studio.film_index import ensure_film_index,semantic_annotations,_raw_candidates,candidates,_overlap
from studio.hooks import generate_hook_events,evidence_for_editor
from studio.render import execute,preflight
from test_editor import media


def _index(cues):
    return {'id':'a'*64,'asset_id':'video','duration':80,'cues':[{'id':f'c{i}','start':a,'end':b,'text':text,'words':[]} for i,(a,b,text) in enumerate(cues)],'scenes':[{'id':f's{i:05}','start':i*2,'end':i*2+2,'text':' '.join(text for a,b,text in cues if a<i*2+2 and b>i*2),'context_before':'','context_after':'','frame_ids':[]} for i in range(40)],'semantic_annotations':None,'warnings':[]}


def test_index_is_whole_source_cached_and_style_independent(media,monkeypatch):
    root,assets,ctx=media
    cfg=ProjectConfig(mode='edits',clips=[{'asset_id':'video','start':.5,'end':1}],automation={'max_index_frames':0})
    first=ensure_film_index(cfg,ctx,'video');assert first['duration']==pytest.approx(2)
    import studio.analysis
    def unexpected(*a,**k):raise AssertionError('analysis must be reused')
    monkeypatch.setattr(studio.analysis,'analyse_asset',unexpected)
    cfg.subtitles.color='#e8ccaa';cfg.effects.contrast=1.2
    again=ensure_film_index(cfg,ctx,'video');assert again['cache_hit'] and again['id']==first['id']
    cfg.automation.context_seconds=8
    with pytest.raises(AssertionError):ensure_film_index(cfg,ctx,'video')


def test_semantic_model_must_reference_actual_scene_ids_and_quotes(media,monkeypatch):
    _,_,ctx=media;idx=_index([(0,2,'I did not take the money.'),(2,4,'The door was locked.')])
    cfg=ProjectConfig(automation={'planner':'local_model','model':'actual-local-id'})
    import studio.cloud
    monkeypatch.setattr(studio.cloud,'semantic_json',lambda *a,**k:{'arcs':[{'scene_ids':['invented'],'closure':'complete'}]})
    with pytest.raises(ValueError,match='неизвестную сцену'):semantic_annotations(idx,cfg,ctx)
    monkeypatch.setattr(studio.cloud,'semantic_json',lambda *a,**k:{'arcs':[{'scene_ids':['s00000'],'closure':'complete','evidence_quotes':['I took the money.']}]})
    with pytest.raises(ValueError,match='выдумала цитату'):semantic_annotations(idx,cfg,ctx)


def test_negation_irony_and_unanswered_question_not_rewritten():
    idx=_index([(0,2,'I did not take the money.'),(2,4,'Wonderful. Another locked door.'),(4,6,'Who locked it?'),(6,8,'The guard locked it.')])
    cfg=ProjectConfig(mode='autocut',autocut={'min_duration':3,'max_duration':9,'target_duration':6})
    found=_raw_candidates(idx,cfg)
    assert found and all(not x['text'].endswith('?') for x in found)
    assert any('did not take' in x['text'] and 'Wonderful. Another locked door.' in x['text'] for x in found)
    assert all(not x['semantic_verified'] for x in found)
    assert all('LLM' in x['closure_reason'] for x in found)
    # A dangling dependent sentence from the next speaker cannot begin a claimed arc.
    idx=_index([(0,1,'Where did he go?'),(1,2,'He went north.'),(2,4,'Because...')])
    assert not _raw_candidates(idx,cfg)


def test_autocut_legacy_target_does_not_reject_complete_quote_and_montage_is_honest():
    idx=_index([(0,2,'A traveler entered.'),(2,5,'The guard closed the door.')])
    cfg=ProjectConfig(mode='autocut',autocut={'selection':'montage','min_duration':3,'max_duration':7,'target_duration':4,'duration_priority':'strict'})
    found=_raw_candidates(idx,cfg)
    assert found and found[0]['montage_status']=='adjacent_scene_cuts_without_semantic_jump'
    assert found[0]['montage_limitation'] and found[0]['duration']>4
    assert 'target_duration' not in cfg.autocut.model_dump()
    assert 'duration_priority' not in cfg.autocut.model_dump()


def test_rules_hook_is_evidence_bound_and_cannot_fake_clips(media):
    _,_,ctx=media;evidence=[{'id':'one','text':'I did not lie.','asset_id':'video','start':0,'end':1,'source':'transcript'}]
    out=generate_hook_events(HookConfig(mode='auto'),evidence,ctx)
    assert out['selected']['text']=='I did not lie.' and out['provenance']['api_calls']==0
    saved=HookConfig(mode='auto',selected_id='bad',candidates=[HookCandidate(id='bad',text='I did not lie.',evidence_ids=['one'],clips=[Clip(asset_id='video',start=1,end=2)],verified_quote=True)])
    with pytest.raises(ValueError,match='Интервал'):generate_hook_events(saved,evidence,ctx)
    cfg=ProjectConfig(mode='autocut',clips=[{'asset_id':'video'}],hook={'mode':'auto','duration_mode':'extend'})
    assert not preflight(cfg,'autocut',ctx)['ok']


def test_real_extended_hook_keeps_speech_time_mapping(media):
    root,_,ctx=media
    cfg=ProjectConfig(clips=[{'asset_id':'video','end':1}],resolution=360,format='16:9',fps=24,subtitles={'enabled':True,'cue_timing':'source','cue_asset_id':'video','cues':[{'start':.1,'end':.8,'text':'Исходная фраза.'}]},hook={'mode':'manual','text':'Начало','duration':.5,'duration_mode':'extend'})
    out=execute(cfg,'export',root/'hook',ctx)
    assert out['verification']['duration']==pytest.approx(1.5,abs=.065)
    timeline=json.loads((root/'hook/timeline.json').read_text(encoding='utf-8'));manifest=json.loads((root/'hook/hook.json').read_text(encoding='utf-8'))
    assert timeline['cues'][0]['start']==pytest.approx(.6)
    assert manifest['time_map']['prefix_seconds']==.5
    assert manifest['source_frame']['asset_id']=='video'
    assert cfg.clips[0].asset_id=='video' and cfg.hook.mode=='manual'


def test_real_drop_with_fade_outside_drop_preserves_total_duration(media):
    root,_,ctx=media
    cfg=ProjectConfig(mode='edits',clips=[{'asset_id':'video','end':.8},{'asset_id':'video','start':1,'end':1.8}],resolution=360,format='16:9',fps=24,transition='fade',transition_duration=.2,edits={'drop':{'enabled':True,'placement':'manual','start':1,'beat_sync':'grid'}},effects={'dynamic_accents':True,'zoom':.03})
    out=execute(cfg,'export',root/'drop-fade',ctx)
    timeline=json.loads((root/'drop-fade/timeline.json').read_text(encoding='utf-8'))
    assert out['verification']['duration']==pytest.approx(timeline['final_duration'],abs=.065)
    assert timeline['drop_plan'] and timeline['drop_plan'][0]['time']>=1


def test_real_local_hook_voice_is_measured_and_mixed(media):
    root,_,ctx=media
    cfg=ProjectConfig(mode='edits',clips=[{'asset_id':'video','end':1}],resolution=360,format='16:9',fps=24,hook={'mode':'manual','text':'Да.','duration':2,'duration_mode':'extend','format':'voice_scene','voice_provider':'local'})
    out=execute(cfg,'export',root/'spoken-hook',ctx)
    assert out['verification']['duration']==pytest.approx(3,abs=.065)
    assert (root/'spoken-hook/hook-voice.wav').stat().st_size>1000
    cfg.hook.text='Очень длинная фраза, которая не может уместиться в половину секунды.';cfg.hook.duration=.5
    with pytest.raises(ValueError,match='речь не обрезается'):execute(cfg,'export',root/'too-long-hook',ctx)
    assert not (root/'too-long-hook/output.mp4').exists()


def test_film_and_hook_routes_use_real_evidence_without_generation(media):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient
    from types import SimpleNamespace
    from studio.editor_api import create_router
    root,assets,_=media;queued=[]
    def enqueue(data):queued.append(data);return {'id':'queued','kind':data['kind']}
    app=FastAPI();app.include_router(create_router(root/'data',SimpleNamespace(asset=assets.get),enqueue));client=TestClient(app)
    cfg=ProjectConfig(mode='edits',clips=[{'asset_id':'video'}],hook={'mode':'manual','text':'Это мой текст.'})
    res=client.post('/api/hooks/propose',json={'config':cfg.model_dump()});assert res.status_code==200,res.text
    assert res.json()['selected']['text']=='Это мой текст.' and not queued
    res=client.post('/api/film/index',json=cfg.model_dump());assert res.json()['kind']=='film_index'
    res=client.post('/api/film/candidates',json=cfg.model_dump());assert res.json()['kind']=='plan'
    assert client.get('/api/film/indexes').json()==[]


def test_model_montage_expands_full_phrases_and_preserves_real_gaps():
    idx=_index([(0,3,'I did not steal the key.'),(7,10,'The door is open.')])
    idx['semantic_annotations']={'arcs':[{'id':'arc','title':'A door','summary':'Two source excerpts.','theme':'door','characters':[],'scene_ids':['s00000','s00004'],'closure':'complete','closure_reason':'Mock model structured contract, not a semantic quality test','annotation_method':'test-local','evidence_quotes':['I did not steal the key.','The door is open.']}]}
    cfg=ProjectConfig(mode='autocut',autocut={'selection':'montage','min_duration':5,'max_duration':8,'target_duration':6})
    found=_raw_candidates(idx,cfg)
    assert found and found[0]['intervals']==[{'start':0,'end':3},{'start':7,'end':10}]
    assert found[0]['montage_status']=='non_contiguous_evidence_selection'
    assert found[0]['selection_used']=='montage'


def test_one_button_edits_distinct_outputs_and_twelve_stage_report(media):
    root,_,ctx=media
    cfg=ProjectConfig(mode='edits',clips=[{'asset_id':'video'}],resolution=360,format='16:9',fps=24,automation={'max_index_frames':0},edits={'count':2,'target_duration':.8,'min_duration':.6,'max_duration':1.05},subtitles={'enabled':True,'cue_timing':'source','cue_asset_id':'video','cues':[{'start':0,'end':.8,'text':'First story ends.'},{'start':1.1,'end':1.9,'text':'Second story finished.'}]})
    out=execute(cfg,'automatic',root/'batch',ctx)
    assert len(out['outputs'])==2 and not out['failures']
    intervals=[]
    for output in out['outputs']:
        folder=(root/'batch'/output['filename']).parent
        report=json.loads((folder/'pipeline-report.json').read_text(encoding='utf-8'))
        assert len(report['stages'])==12 and report['technical_verification']['decoded']
        assert all('parameters' in stage and 'timing_scope' in stage for stage in report['stages'])
        timeline=json.loads((folder/'timeline.json').read_text(encoding='utf-8'));intervals.extend((s['src_in'],s['src_out']) for s in timeline['spans'])
    assert max(intervals[0][0],intervals[1][0])>=min(intervals[0][1],intervals[1][1])


def test_missing_asr_words_never_justify_cutting_audible_material(media):
    from studio.analysis import remove_word_pauses
    root,_,ctx=media
    cfg=ProjectConfig(mode='edits',clips=[{'asset_id':'video','end':2}],edits={'remove_pauses':True,'pause_threshold':.4,'pause_padding':.05},subtitles={'cue_timing':'source','cue_asset_id':'video','cues':[{'start':.1,'end':1.9,'text':'Incomplete ASR.','words':[{'start':.1,'end':.3,'text':'Incomplete'},{'start':1.7,'end':1.9,'text':'ASR.'}]}]})
    clips=remove_word_pauses(cfg,ctx)
    assert len(clips)==1 and clips[0].start==0 and clips[0].end==2
    assert not ctx._pause_observations[0]['removed_intervals']
    assert ctx._pause_observations[0]['unknown_asr_gaps_retained']


def test_visual_analyzer_rejects_unobserved_frame_and_keeps_unknown_scenes(media,monkeypatch):
    from studio.film_index import visual_annotations,index_path
    _,_,ctx=media;idx=_index([])
    idx['frames']=[{'id':'f000','at':1,'file':'frame.jpg','visual_description':None}]
    from PIL import Image
    folder=index_path(ctx,idx['id']);folder.mkdir(parents=True)
    Image.new('RGB',(64,64),'red').save(folder/'frame.jpg')
    cfg=ProjectConfig(automation={'visual_analyzer':'local_model','visual_model':'test-vlm'})
    import studio.cloud
    monkeypatch.setattr(studio.cloud,'semantic_json',lambda *a,**k:{'frames':[{'frame_id':'unobserved','scene_id':'s00000','description':'Impossible'}]})
    with pytest.raises(ValueError,match='неподтверждённый'):visual_annotations(idx,cfg,ctx)
    def observe(*args,**kwargs):
        assert kwargs['image_paths']==[folder/'frame.jpg']
        return {'frames':[{'frame_id':'f000','scene_id':'s00000','description':'A red field.','events':[],'characters':[],'location':'unknown','confidence':.7}]}
    monkeypatch.setattr(studio.cloud,'semantic_json',observe)
    result=visual_annotations(idx,cfg,ctx)
    assert result['scenes'][0]['annotation_status']=='sampled_frame_vlm_unreviewed'
    assert 'visual_observations' not in result['scenes'][1]
    assert not result['visual_annotations']['human_verified']


def test_drop_keeps_later_full_sentence_when_preserve_speech_is_enabled(media):
    from studio.edits_pipeline import prepare_edit
    _,_,ctx=media
    cfg=ProjectConfig(mode='edits',clips=[{'asset_id':'video','end':2}],edits={'min_duration':.2,'target_duration':2,'max_duration':3,'drop':{'enabled':True,'duration':2,'beat_sync':'grid'}},subtitles={'enabled':True})
    index={'asset_id':'video','duration':2,'scenes':[{'id':'a','start':0,'end':1},{'id':'b','start':1,'end':2}], 'cues':[{'start':.6,'end':.95,'text':'Do not go.','words':[]},{'start':1.6,'end':1.95,'text':'The bridge collapsed.','words':[]}],'transcript_provenance':{'source':'manual'}}
    plan={'clips':[c.model_dump() for c in cfg.clips],'warnings':[],'method':'test','candidate':{'intervals':[{'start':0,'end':2}]}}
    work,out=prepare_edit(cfg,plan,[index],ctx)
    assert out['drop_structure']['distinct_shots']==2
    assert work.clips[0].end>=.95 and work.clips[1].end>=1.95


def test_source_caption_continues_across_shots_and_fades_but_replay_stays_distinct(media):
    from studio.models import Cue
    from studio.timeline import build_timeline,remap_cues
    _,_,ctx=media
    cfg=ProjectConfig(clips=[{'asset_id':'video','end':1},{'asset_id':'video','start':1,'end':2}],transition='fade',transition_duration=.2,fps=24)
    cue=Cue(start=.2,end=1.8,text='One complete sentence.',words=[{'start':.2,'end':.8,'text':'One'},{'start':.8,'end':1.3,'text':'complete'},{'start':1.3,'end':1.8,'text':'sentence.'}])
    result=remap_cues([cue],build_timeline(cfg,ctx.asset),'source','video')
    assert len(result)==1 and result[0].text==cue.text
    assert [w.text for w in result[0].words]==['One','complete','sentence.']
    assert result[0].end==pytest.approx(1.8-4/24)
    cfg.clips=[Clip(asset_id='video',end=1),Clip(asset_id='video',end=1)]
    result=remap_cues([cue],build_timeline(cfg,ctx.asset),'source','video')
    assert len(result)==2


def test_cyrillic_film_cache_survives_windows_cp1252_default(media,monkeypatch):
    _,assets,ctx=media
    assets['video']['name']='Индексация — русский фильм'
    cfg=ProjectConfig(mode='edits',clips=[{'asset_id':'video'}],automation={'max_index_frames':0})
    first=ensure_film_index(cfg,ctx,'video')
    original=Path.read_text
    def windows_read(path,*args,**kwargs):
        if not args:kwargs.setdefault('encoding','cp1252')
        return original(path,*args,**kwargs)
    monkeypatch.setattr(Path,'read_text',windows_read)
    cached=ensure_film_index(cfg,ctx,'video')
    assert cached['cache_hit'] and cached['source_name']==first['source_name']=='Индексация — русский фильм'


def test_semantic_quote_whitespace_normalization_preserves_words_punctuation_and_scene_binding():
    from studio.film_index import validate_semantic_arcs
    group=[{'id':'a','start':0,'text':'I did\n  not take the money.'},{'id':'b','start':2,'text':'The door was locked.'}]
    arc={'scene_ids':['a'],'closure':'unknown','evidence_quotes':['I  did not\t take the money.']}
    result=validate_semantic_arcs([arc],group,model='saved-response')
    assert result[0]['closure']=='unknown' and result[0]['scene_ids']==['a']
    for quote in ['I did take the money.','I did not take the money!','not I did take the money.','The door was locked.']:
        with pytest.raises(ValueError,match='цитату'):validate_semantic_arcs([{**arc,'evidence_quotes':[quote]}],group)
    with pytest.raises(ValueError,match='неизвестную сцену'):validate_semantic_arcs([{**arc,'scene_ids':['invented']}],group)
    with pytest.raises(ValueError,match='цитату'):validate_semantic_arcs([{**arc,'evidence_quotes':'I did not take the money.'}],group)
