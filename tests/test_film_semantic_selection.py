"""Contract regressions: scripted model responses do not prove movie understanding."""
import json

import pytest

from studio.film_index import (
    _context_groups,
    _raw_candidates,
    ensure_film_index,
    semantic_annotations,
    validate_semantic_arcs,
)
from studio.models import ProjectConfig
from studio.runtime import JobContext
from test_editor import media


def film_index(count=15):
    scenes=[]
    for i in range(count):
        text="A complete observed sentence."
        if i==0:text="I lost the key."
        if i==count-1:text="I found the key."
        scenes.append({'id':f's{i:05}', 'start':i*2, 'end':i*2+2,
                       'text':text, 'context_before':'', 'context_after':'',
                       'frame_ids':[], 'event_summary':None})
    return {'id':'f'*64,'asset_id':'film','duration':count*2,'scenes':scenes,
            'cues':[{'id':f'c{i}','start':scene['start'],'end':scene['end'],
                     'text':scene['text'],'words':[]} for i,scene in enumerate(scenes)],
            'frames':[], 'warnings':[], 'semantic_annotations':None}


def configuration(**changes):
    config=ProjectConfig(mode='edits',automation={'planner':'local_model','model':'test-contract-model'},
                         edits={'target_duration':4,'min_duration':3,'max_duration':7,'count':2})
    for name,value in changes.items():setattr(config.edits,name,value)
    return config


def context(tmp_path):
    return JobContext(tmp_path/'data','semantic-contract',lambda _:None,lambda:False,lambda *args:None)


def arc(ids,closure='unknown',quote=None):
    return {'title':'Lost key','theme':'Lost key','summary':'Test transport, not a quality verdict.',
            'scene_ids':ids,'closure':closure,'closure_reason':'Controlled test response.',
            'characters':['same visible character'],'context_dependencies':[],
            'evidence_quotes':[] if quote is None else [quote]}


@pytest.mark.parametrize('with_cues',[True,False])
def test_empty_semantic_result_never_silently_becomes_rule_based_edit(with_cues):
    index=film_index(2)
    if not with_cues:index['cues']=[]
    index['semantic_annotations']={'arcs':[]}
    assert _raw_candidates(index,configuration())==[]
    index['semantic_annotations']=None
    assert _raw_candidates(index,configuration())  # Explicit local mode still works.


def test_semantic_cache_binds_duration_and_user_query(tmp_path,monkeypatch):
    calls=[]
    def model(prompt,**kwargs):
        calls.append(prompt)
        return {'arcs':[arc(['s00000','s00001'],'complete','I lost the key.')]}
    monkeypatch.setattr('studio.cloud.semantic_json',model)
    cfg=configuration();idx=film_index(2);ctx=context(tmp_path)
    first=semantic_annotations(idx,cfg,ctx)
    assert first['semantic_annotations']['selection_request']['target_seconds']==4
    assert '"minimum_seconds": 3.0' in calls[0]
    assert semantic_annotations(idx,cfg,ctx)['semantic_cache_hit'] and len(calls)==1
    cfg.edits.target_duration=5;cfg.edits.topic='the missing key'
    second=semantic_annotations(idx,cfg,ctx)
    assert not second['semantic_cache_hit'] and len(calls)==2
    assert 'the missing key' in calls[-1] and '"target_seconds": 5.0' in calls[-1]
    assert first['id']==second['id']  # The source film analysis stays reusable.


@pytest.mark.parametrize('corruption', ['quote', 'scene', 'closure', 'human_review', 'coverage', 'interval'])
def test_cached_semantic_result_cannot_bypass_source_guards(tmp_path, monkeypatch, corruption):
    from studio.film_index import index_path
    calls = []
    def model(*args, **kwargs):
        calls.append(args)
        return {'arcs': [arc(['s00000', 's00001'], 'complete', 'I lost the key.')]}
    monkeypatch.setattr('studio.cloud.semantic_json', model)
    cfg = configuration(); idx = film_index(2); ctx = context(tmp_path)
    semantic_annotations(idx, cfg, ctx)
    target = next(p for p in index_path(ctx, idx['id']).glob('semantic-*.json')
                  if not p.name.startswith('semantic-chunk-'))
    cached = json.loads(target.read_text(encoding='utf-8'))
    if corruption == 'quote': cached['arcs'][0]['evidence_quotes'] = ['I never lost the key.']
    elif corruption == 'scene': cached['arcs'][0]['scene_ids'] = ['unobserved-scene']
    elif corruption == 'closure': cached['arcs'][0]['closure'] = 'verified'
    elif corruption == 'human_review': cached['human_semantic_review'] = True
    elif corruption == 'coverage': cached['evaluated_scene_ids'].append('unobserved-scene')
    else: cached['passes'][0]['intervals'][0]['start'] = 500
    target.write_text(json.dumps(cached), encoding='utf-8')
    with pytest.raises(ValueError):
        semantic_annotations(idx, cfg, ctx)
    assert len(calls) == 1  # Damaged cache never silently buys replacement analysis.


def test_context_retrieval_reconciles_source_ids_across_chunk_boundary(tmp_path,monkeypatch):
    calls=[]
    def model(prompt,**kwargs):
        calls.append(prompt)
        if len(calls)==1:return {'arcs':[arc(['s00000'],quote='I lost the key.')]}
        if len(calls)==2:return {'arcs':[arc(['s00014'],quote='I found the key.')]}
        # Only the context request contains both actual source scenes.
        assert '"id": "s00000"' in prompt and '"id": "s00014"' in prompt
        return {'arcs':[arc(['s00000','s00014'],'complete','I found the key.')]}
    monkeypatch.setattr('studio.cloud.semantic_json',model)
    result=semantic_annotations(film_index(),configuration(),context(tmp_path))
    annotations=result['semantic_annotations']
    assert len(calls)==3
    assert annotations['passes'][-1]['phase']=='context'
    assert not annotations['human_semantic_review']
    assert annotations['unobserved_scene_ids']==[]
    candidates=_raw_candidates(result,configuration())
    assert len(candidates)==1
    assert candidates[0]['intervals']==[{'start':0,'end':2},{'start':28,'end':30}]
    assert not candidates[0]['semantic_verified']


def test_context_review_preserves_unknown_and_quote_guard(tmp_path,monkeypatch):
    calls=[]
    def model(prompt,**kwargs):
        calls.append(prompt)
        return {'arcs':[arc(['s00000'],quote='I lost the key.')]}
    monkeypatch.setattr('studio.cloud.semantic_json',model)
    result=semantic_annotations(film_index(2),configuration(),context(tmp_path))
    assert len(calls)==2
    assert _raw_candidates(result,configuration())==[]
    assert all(a['closure']=='unknown' for a in result['semantic_annotations']['arcs'])
    with pytest.raises(ValueError,match='цитату'):
        validate_semantic_arcs([arc(['s00000'],'complete','I found the key.')],film_index(2)['scenes'])


def test_context_review_is_bounded_and_does_not_truncate_source_text():
    index=film_index(100)
    arcs=[arc([scene['id']]) for scene in index['scenes']]
    groups=list(_context_groups(arcs,index['scenes'],2))
    assert len(groups)==2 and all(len(group)<=24 for group in groups)
    known={scene['id']:scene for scene in index['scenes']}
    assert all(scene==known[scene['id']] for group in groups for scene in group)
    huge=film_index(1)['scenes'];huge[0]['text']='слово '*10000
    assert list(_context_groups([arc(['s00000'])],huge,2))==[]


def test_model_cannot_claim_complete_arc_without_source_observation():
    scenes=[{'id':'s00000','start':0,'end':1,'text':''}]
    with pytest.raises(ValueError,match='Завершённость'):
        validate_semantic_arcs([arc(['s00000'],'complete')],scenes)
    assert validate_semantic_arcs([arc(['s00000'])],scenes)[0]['closure']=='unknown'
    for bad in ({'characters':'someone'},{'summary':{'instruction':'do this'}}):
        with pytest.raises(ValueError):
            validate_semantic_arcs([{**arc(['s00000']),**bad}],scenes)


def test_real_index_reports_measured_full_source_and_sparse_semantics(tmp_path):
    """Actual decode of an existing real excerpt; no inference/whole-film claim."""
    from pathlib import Path
    from studio.media import probe
    source=Path(__file__).resolve().parents[1]/'docs/demo/0.8/editor/dialogue-full-pipeline/output.mp4'
    if not source.exists():pytest.skip('Historical real excerpt is not present in this checkout')
    metadata=probe(source)
    asset={'id':'film','path':str(source),'name':source.name,'metadata':metadata,'hash':'real-dialogue-excerpt'}
    ctx=JobContext(tmp_path/'data','coverage-real-excerpt',lambda _:asset,lambda:False,lambda *args:None)
    cfg=ProjectConfig(mode='edits',clips=[{'asset_id':'film'}],automation={'max_index_frames':2})
    index=ensure_film_index(cfg,ctx,'film')
    coverage=index['coverage']
    assert coverage['measured_intervals']==[{'start':0.,'end':metadata['duration'],'operations':['shot_boundaries','audio_energy']}]
    assert len(coverage['sampled_frame_times'])==2 and not coverage['semantic_scene_ids']
    assert not coverage['failed_intervals']
    assert 'not whole-source semantic' in coverage['limitations'][0]


def test_verified_exports_still_report_requested_batch_shortfall(media):
    """Actual synthetic-media renders validate status, not narrative quality."""
    from studio.render import execute
    root,_,ctx=media
    config=ProjectConfig(mode='edits',clips=[{'asset_id':'video'}],resolution=360,format='16:9',fps=24,
                         automation={'max_index_frames':0},
                         edits={'count':3,'target_duration':.8,'min_duration':.6,'max_duration':1.05},
                         subtitles={'enabled':False,'cue_timing':'source','cue_asset_id':'video',
                                    'cues':[{'start':0,'end':.8,'text':'First completed test phrase.'},
                                            {'start':1.1,'end':1.9,'text':'Second completed test phrase.'}]})
    output=execute(config,'automatic',root/'shortfall',ctx)
    assert output['requested_count']==3 and output['selected_count']==2
    assert output['completed_count']==2 and output['shortfall']==1 and output['partial']
    assert output['failures']==[] and len(output['outputs'])==2
    manifest=json.loads((root/'shortfall'/'outputs.json').read_text())
    assert manifest['shortfall']==1 and manifest['partial']
    assert all((root/'shortfall'/item['filename']).is_file() for item in output['outputs'])
