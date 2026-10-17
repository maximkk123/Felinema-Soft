"""Real decode/PTS/cache/admission contracts; model responses are controlled, not AI acceptance."""
from copy import deepcopy
from fractions import Fraction
import json
from pathlib import Path
import subprocess

import httpx
import pytest
from PIL import Image

from studio.film_index import ensure_film_index, index_path, semantic_annotations, visual_annotations
from studio.film_observations import digest, extract_frame, file_hash, frame_stamp, refinement_plan
from studio.media import probe
from studio.models import ProjectConfig
from studio.runtime import JobContext, ffmpeg, ffprobe
from test_editor import media


def configuration(**overrides):
    automation = {'visual_analyzer': 'local_model', 'visual_model': 'controlled-frame-test',
                  'max_index_frames': 2, 'index_sample_interval': 1,
                  'max_refinement_frames': 4, 'max_refinement_scenes': 2, 'refinement_sample_interval': .25}
    automation.update(overrides)
    return ProjectConfig(mode='edits', clips=[{'asset_id':'video'}], automation=automation,
                         edits={'count':2, 'min_duration':.4, 'max_duration':3, 'target_duration':1})


def controlled_model(calls):
    def answer(prompt, **kwargs):
        meta = json.loads(prompt.split('Metadata:')[1])
        path = kwargs['image_paths'][0]
        with Image.open(path) as image:
            image.load()
            assert image.width == 384
        calls.append({'metadata': meta, 'sha256': file_hash(path), 'stage': kwargs['stage']})
        return {'frames':[{'frame_id':meta['frame_id'], 'scene_id':meta['scene_id'],
                'description':'Controlled description of decoded moving test pattern.',
                'characters':['red test marker'], 'events':['marker visible'],
                'location':'synthetic test frame', 'confidence':.6}]}
    return answer


def test_real_decode_refinement_registry_coverage_and_no_extra_model_calls(media, monkeypatch):
    root, assets, ctx = media
    cfg = configuration()
    index = ensure_film_index(cfg, ctx, 'video')
    calls = []
    monkeypatch.setattr('studio.cloud.semantic_json', controlled_model(calls))
    result = visual_annotations(index, cfg, ctx)
    assert 2 <= len(calls) <= 6
    assert result['coverage']['refined_intervals']
    assert sum(len(p['requested_times']) for p in result['coverage']['refined_intervals']) <= 4
    assert all(not o['human_verified'] for o in result['coverage']['visual_observations'])
    assert result['observation_registry']['identity_verified'] is False
    assert result['observation_registry']['events']
    assert all(e['evidence']['source_sha256']==file_hash(assets['video']['path'])
               for e in result['observation_registry']['events'])
    assert all(e['temporal_extent']=='sample_instant_only' for e in result['observation_registry']['events'])
    assert all(link['status']=='unresolved_not_identity' for link in result['observation_registry']['possible_same_character'])
    gaps = result['coverage']['unobserved_visual_intervals']
    assert sum(gap['end']-gap['start'] for gap in gaps) == pytest.approx(index['duration'])
    assert gaps[0]['start']==0 and gaps[-1]['end']==index['duration']
    assert all(p['status']=='sampled_not_continuously_observed' for p in result['coverage']['refined_intervals'])
    count = len(calls)
    cfg.edits.count = 5  # Count/renderer do not repurchase frame descriptions.
    cfg.renderer.engine = 'after_effects'
    assert visual_annotations(index, cfg, ctx)['observation_registry']==result['observation_registry']
    assert len(calls)==count
    # Scene boundary changes relink the exact same source frame observations.
    remapped = deepcopy(index)
    for n, scene in enumerate(remapped['scenes']):scene['id']='remapped-'+str(n)
    again = visual_annotations(remapped, cfg, ctx)
    assert len(calls)==count
    assert all(o['scene_id'].startswith('remapped-') for o in again['coverage']['visual_observations'])


@pytest.mark.parametrize('mutation', ['confidence', 'identity', 'image', 'source', 'fields'])
def test_cache_and_source_tampering_cannot_trigger_repurchase(media, monkeypatch, mutation):
    _, assets, ctx = media
    cfg = configuration(max_refinement_frames=0)
    index = ensure_film_index(cfg,ctx,'video')
    calls=[]
    monkeypatch.setattr('studio.cloud.semantic_json',controlled_model(calls))
    visual_annotations(index,cfg,ctx)
    count=len(calls)
    cached=next((ctx.data_dir/'cache/film-observations').glob('*.json'))
    value=json.loads(cached.read_text())
    if mutation=='identity':value['identity']['source_sha256']='0'*64
    elif mutation=='confidence':
        value['observation']['confidence']=float('nan')
        # Non-finite JSON must be refused even if a cache has been hand-edited.
    elif mutation=='fields':
        value['observation']['human_verified']=True
        value['digest']=digest(value['observation'])
    elif mutation=='image':
        path=index_path(ctx,index['id'])/index['frames'][0]['file']
        path.write_bytes(b'changed image')
    else:
        with Path(assets['video']['path']).open('ab') as stream:stream.write(b'changed-source')
    if mutation in ('identity','confidence','fields'):cached.write_text(json.dumps(value))
    with pytest.raises(ValueError):visual_annotations(index,cfg,ctx)
    assert len(calls)==count


def test_partial_observations_resume_without_repeating_completed_frames(media,monkeypatch):
    _,_,ctx=media
    cfg=configuration(max_refinement_frames=0)
    index=ensure_film_index(cfg,ctx,'video');calls=[]
    model=controlled_model(calls)
    def interrupted(prompt,**kwargs):
        if len(calls)==1:raise RuntimeError('controlled interrupted inference')
        return model(prompt,**kwargs)
    monkeypatch.setattr('studio.cloud.semantic_json',interrupted)
    with pytest.raises(RuntimeError):visual_annotations(index,cfg,ctx)
    progress=json.loads((index_path(ctx,index['id'])/'visual-progress.json').read_text())
    assert progress['status']=='failed' and len(progress['visual_observations'])==1
    assert progress['failed_intervals'][0]['operation']=='model_observation'
    monkeypatch.setattr('studio.cloud.semantic_json',model)
    visual_annotations(index,cfg,ctx)
    assert len(calls)==2


def test_refinement_is_automatic_bounded_and_not_confined_to_opening():
    cfg=configuration(max_refinement_frames=6,max_refinement_scenes=3)
    index={'duration':120,'scenes':[{'id':str(i),'start':i*20,'end':(i+1)*20,
           'text':'','event_summary':None,'onsets':[]} for i in range(6)]}
    plan=refinement_plan(index,cfg)
    assert len(plan)==3 and sum(len(p['requested_times']) for p in plan)==6
    assert {'0','5'} <= {p['scene_id'] for p in plan}
    assert all(p['cap_limited'] for p in plan)
    cfg.edits.character='green marker'
    index['scenes'][2]['event_summary']='A green marker is visible.'
    assert refinement_plan(index,cfg)[0]['scene_id']=='2'
    with pytest.raises(ValueError,match='минимум 2'):
        configuration(max_refinement_frames=1)


def test_integer_pts_is_not_ffmpeg_rounded_display_time():
    log='[Parsed_showinfo_3 @ abc] config in time_base: 1/90000, frame_rate: 25/1\n[Parsed_showinfo_3 @ abc] n: 0 pts: 171008101 pts_time:1900.09 fmt:yuv420p'
    pts,base=frame_stamp(log)
    assert pts==171008101 and Fraction(base)==Fraction(1,90000)
    assert float(pts*Fraction(base))==pytest.approx(1900.090011111111)
    assert float(pts*Fraction(base))!=1900.09
    with pytest.raises(ValueError):frame_stamp('n: 0 pts_time:0.1')


def test_actual_short_shot_boundary_uses_same_integer_clock_as_observations(tmp_path):
    from studio.analysis import analyse_asset
    for number,color in enumerate(('red','blue')):Image.new('RGB',(160,90),color).save(tmp_path/f'frame-{number}.png')
    source=tmp_path/'two-shots.mp4'
    subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-y','-framerate','24','-i',
                    str(tmp_path/'frame-%d.png'),'-frames:v','2','-c:v','libx264','-threads','1',str(source)],check=True)
    asset={'id':'video','path':str(source),'metadata':probe(source),'hash':file_hash(source),'name':source.name}
    ctx=JobContext(tmp_path/'data','exact-shot-boundary',lambda _:asset,lambda:False,lambda *args:None)
    measured=analyse_asset(asset,ctx,scene_threshold=.12,minimum_scene_seconds=.04)
    assert len(measured['shots'])==2
    assert measured['shots'][0]['end']==pytest.approx(1/24,abs=1e-12)


@pytest.mark.parametrize('early_audio',[False,True])
def test_real_vfr_nonzero_pts_matches_independent_ffprobe(tmp_path,early_audio):
    source=tmp_path/'variable-timestamps.mp4'
    subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-y','-f','lavfi','-i',
        'testsrc2=size=160x90:rate=10:duration=3',
        *(['-f','lavfi','-i','sine=frequency=440:duration=8','-c:a','aac'] if early_audio else []),'-vf',
        "select='not(mod(n,3))',setpts=PTS+5/TB",'-fps_mode','vfr','-c:v','libx264','-threads','1',str(source)],check=True)
    measured=probe(source)
    asset={'id':'video','path':str(source),'metadata':measured,'hash':file_hash(source),'name':source.name}
    ctx=JobContext(tmp_path/'data','vfr-pts',lambda _:asset,lambda:False,lambda *args:None)
    folder=tmp_path/'frames';folder.mkdir()
    requested,end=(5.41,7.7) if early_audio else (.41,2.7)
    frame=extract_frame(asset,folder,'actual',requested,end,ctx)
    actual=json.loads(subprocess.check_output([ffprobe(),'-v','error','-select_streams','v:0',
        '-show_frames','-show_entries','frame=pts,best_effort_timestamp_time','-of','json',str(source)]))['frames']
    assert frame['source_pts'] in [f['pts'] for f in actual]
    assert frame['at']==pytest.approx(5.6 if early_audio else .6,abs=.00001)
    assert frame['timestamp_origin_seconds']==(0 if early_audio else 5)
    assert frame['source_pts_seconds']==pytest.approx(5.6,abs=.00001)
    assert frame['at']!=frame['requested_seconds']
    assert extract_frame(asset,folder,'actual',requested,end,ctx)==frame
    index=ensure_film_index(configuration(max_refinement_frames=0),ctx,'video')
    assert index['duration']==measured['duration']
    assert index['coverage']['video_stream_interval']['start']==(5 if early_audio else 0)
    assert index['coverage']['video_stream_interval']['end']==pytest.approx(min(measured['duration'],measured['video_duration']+measured['video_start_time']-measured['format_start_time']))
    assert index['coverage']['container_duration_seconds']==measured['duration']
    assert all(0<=f['at']<index['duration'] for f in index['frames'])


def test_real_excerpt_without_transcript_keeps_unobserved_events_unknown(tmp_path,monkeypatch):
    source=Path(__file__).resolve().parents[1]/'docs/demo/0.8/editor/dialogue-full-pipeline/output.mp4'
    assert source.is_file(), 'Tracked licensed excerpt required for this test.'
    asset={'id':'video','path':str(source),'name':source.name,'metadata':probe(source),'hash':file_hash(source)}
    ctx=JobContext(tmp_path/'data','real-excerpt-observations',lambda _:asset,lambda:False,lambda *args:None)
    cfg=configuration(max_index_frames=2,max_refinement_frames=4)
    index=ensure_film_index(cfg,ctx,'video');calls=[]
    monkeypatch.setattr('studio.cloud.semantic_json',controlled_model(calls))
    result=semantic_annotations(index,cfg,ctx)
    assert not result['cues'] and result['observation_registry']['events']
    assert result['coverage']['measured_intervals'][0]['end']==asset['metadata']['duration']
    assert result['coverage']['refined_intervals'] and result['coverage']['unobserved_visual_intervals']
    assert not result['observation_registry']['identity_verified']


def test_real_provider_admission_does_not_send_unapproved_or_over_budget_frames(media,monkeypatch):
    from studio.cloud import semantic_json as actual_semantic_json, BudgetExceeded
    from studio.providers import ProviderError
    _,_,ctx=media
    cfg=configuration(execution_mode='hybrid',visual_analyzer='api',max_refinement_frames=0,
                      approved=False,budget_usd=.01,request_estimate=.02)
    index=ensure_film_index(cfg,ctx,'video');requests=[]
    def transport(request):
        requests.append(request)
        raise AssertionError('Budget-denied request reached HTTP transport')
    def actual(prompt,**kwargs):
        return actual_semantic_json(prompt,**kwargs,transport=httpx.MockTransport(transport))
    monkeypatch.setattr('studio.cloud.semantic_json',actual)
    monkeypatch.setenv('OPENAI_API_KEY','synthetic-fixture-key')
    monkeypatch.setattr('studio.cloud.socket.getaddrinfo',lambda *a,**k:[(2,1,6,'',('93.184.216.34',443))])
    with pytest.raises(ProviderError,match='подтвер|разреш|одобр'):
        visual_annotations(index,cfg,ctx)
    cfg.automation.approved=True
    with pytest.raises(BudgetExceeded):visual_annotations(index,cfg,ctx)
    assert requests==[]


def test_dense_pass_stops_at_actual_ledger_budget_and_resume_does_not_repeat_spend(media,monkeypatch):
    from studio.cloud import semantic_json as actual_semantic_json, BudgetExceeded, BudgetLedger
    _,_,ctx=media
    cfg=configuration(execution_mode='hybrid',visual_analyzer='api',approved=True,
                      budget_usd=.03,request_estimate=.01)
    index=ensure_film_index(cfg,ctx,'video');requests=[]
    def transport(request):
        body=json.loads(request.content)
        content=body['messages'][0]['content']
        assert len(content)==2 and content[1]['image_url']['url'].startswith('data:image/jpeg;base64,')
        metadata=json.loads(content[0]['text'].split('Metadata:')[1])
        requests.append(metadata)
        response={'frames':[{**metadata,'description':'Controlled transport test frame.',
                            'characters':[],'events':[],'location':'unknown','confidence':.5}]}
        return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(response)}}]})
    def actual(prompt,**kwargs):
        return actual_semantic_json(prompt,**kwargs,transport=httpx.MockTransport(transport))
    monkeypatch.setattr('studio.cloud.semantic_json',actual)
    monkeypatch.setenv('OPENAI_API_KEY','synthetic-fixture-key')
    monkeypatch.setattr('studio.cloud.socket.getaddrinfo',lambda *a,**k:[(2,1,6,'',('93.184.216.34',443))])
    for _ in range(2):
        with pytest.raises(BudgetExceeded):visual_annotations(index,cfg,ctx)
        assert len(requests)==3
        ledger=BudgetLedger(ctx.data_dir)
        assert ledger.summary()['total_accounted_usd']==pytest.approx(.03)
    progress=json.loads((index_path(ctx,index['id'])/'visual-progress.json').read_text())
    assert progress['failed_intervals'] and progress['status']=='failed'
    assert len(progress['visual_observations'])==3


def test_cached_frame_pts_consistency_is_checked_even_with_recomputed_digest(media):
    _,assets,ctx=media
    folder=ctx.data_dir/'cache'/'frame-guard';folder.mkdir()
    extract_frame(assets['video'],folder,'guard',.4,1,ctx)
    path=folder/'guard.frame.json';value=json.loads(path.read_text())
    value['frame']['at']+=.1;value['digest']=digest(value['frame'])
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='PTS'):
        extract_frame(assets['video'],folder,'guard',.4,1,ctx)


def test_index_cache_cannot_change_frame_time_before_any_model_call(media,monkeypatch):
    _,_,ctx=media
    cfg=configuration(max_refinement_frames=0)
    index=ensure_film_index(cfg,ctx,'video')
    path=index_path(ctx,index['id'])/'index.json';value=json.loads(path.read_text())
    value['frames'][0]['at']+=.01;path.write_text(json.dumps(value))
    monkeypatch.setattr('studio.cloud.semantic_json',lambda *a,**k:pytest.fail('Invalid source cache reached model'))
    with pytest.raises(RuntimeError,match='PTS'):ensure_film_index(cfg,ctx,'video')


def test_source_digest_invalidates_even_same_size_mtime_and_asset_hash(media,monkeypatch):
    import os
    _,assets,ctx=media
    cfg=configuration(max_index_frames=0,max_refinement_frames=0,visual_analyzer='none')
    ensure_film_index(cfg,ctx,'video')
    source=Path(assets['video']['path']);stat=source.stat();data=bytearray(source.read_bytes())
    data[-1]^=1;source.write_bytes(data);os.utime(source,ns=(stat.st_atime_ns,stat.st_mtime_ns))
    monkeypatch.setattr('studio.analysis.analyse_asset',lambda *a,**k:(_ for _ in ()).throw(AssertionError('fresh measured source required')))
    with pytest.raises(AssertionError,match='fresh measured source required'):
        ensure_film_index(cfg,ctx,'video')
