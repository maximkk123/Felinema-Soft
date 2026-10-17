"""Real decoded markers/audio; controlled localization is not model/identity acceptance."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

import numpy as np
from PIL import Image, ImageDraw
import pytest

from studio.film_index import ensure_film_index, visual_annotations
from studio.film_observations import file_hash, validate_observation
from studio.film_subject_crop import plan_bindings, resolve, track
from studio.media import probe
from studio.models import ProjectConfig
from studio.render import execute, preflight
from studio.runtime import JobContext, ffmpeg
from studio.timeline import build_timeline


@pytest.fixture
def subjects(tmp_path):
    folder=tmp_path/'frames';folder.mkdir()
    for n in range(36):
        image=Image.new('RGB',(640,360),(25,30,35));draw=ImageDraw.Draw(image)
        for x in range(0,640,40):draw.line((x,0,x,359),fill=(32,38,44))
        # A larger different object must never become the requested red target.
        draw.rectangle((460,210,549,329),fill=(15,40,235))
        for dx in range(0,90,8):
            for dy in range(0,120,8):
                if (dx+dy)//8%2:draw.rectangle((460+dx,210+dy,min(549,465+dx),min(329,215+dy)),fill=(80,130,245))
        x=60+10*n
        draw.rectangle((x,70,x+39,149),fill=(235,15,20))
        for dx in range(0,40,8):
            for dy in range(0,80,8):
                if (dx+dy)//8%2:draw.rectangle((x+dx,70+dy,x+dx+4,74+dy),fill=(250,125,130))
        image.save(folder/f'{n:03}.png')
    source=tmp_path/'two-appearances.mp4'
    subprocess.run([ffmpeg(),'-v','error','-y','-framerate','12','-i',str(folder/'%03d.png'),'-f','lavfi','-i','sine=frequency=517:sample_rate=48000','-t','3','-c:v','libx264','-crf','0','-threads','1','-pix_fmt','yuv444p','-c:a','aac',str(source)],check=True)
    asset={'id':'film','name':source.name,'path':str(source),'hash':'stored-not-authoritative','category':'video','metadata':probe(source)}
    ctx=JobContext(tmp_path/'data','selected-subject',lambda ident: asset if ident=='film' else None,lambda:False,lambda *args:None)
    cfg=ProjectConfig(mode='edits',clips=[{'asset_id':'film','end':3}],resolution=360,format='9:16',fps=24,
        edits={'subject_tracking':True,'character':'red marker','min_duration':2,'max_duration':4},
        automation={'visual_analyzer':'local_model','visual_model':'controlled-pixel-localization','max_index_frames':1,'index_sample_interval':10,'minimum_scene_seconds':.4},
        subtitles={'enabled':False,'export':False})
    return tmp_path,asset,ctx,cfg


def localize(calls):
    def answer(prompt,**kwargs):
        meta=json.loads(prompt.split('Metadata:')[1]);pixels=np.array(Image.open(kwargs['image_paths'][0]).convert('RGB'))
        calls.append(file_hash(kwargs['image_paths'][0]))
        subjects=[]
        for index, mask in enumerate(((pixels[:,:,0]>170)&(pixels[:,:,1]<165)&(pixels[:,:,2]<165),
                                      (pixels[:,:,2]>170)&(pixels[:,:,0]<130))):
            ys,xs=np.where(mask)
            box={'x':float(xs.min()/pixels.shape[1]),'y':float(ys.min()/pixels.shape[0]),
                 'w':float((xs.max()-xs.min()+1)/pixels.shape[1]),'h':float((ys.max()-ys.min()+1)/pixels.shape[0])}
            subjects.append({'character_index':index,'bbox':box,'confidence':.99})
        return {'frames':[{'frame_id':meta['frame_id'],'scene_id':meta['scene_id'],'description':'Two colored textured markers visible.',
            'characters':['red marker','blue marker'],'events':['markers visible'],'location':'synthetic frame','confidence':.99,'subjects':subjects}]}
    return answer


def make_plan(subjects,monkeypatch):
    root,asset,ctx,cfg=subjects;calls=[]
    monkeypatch.setattr('studio.cloud.semantic_json',localize(calls))
    index=visual_annotations(ensure_film_index(cfg,ctx,'film'),cfg,ctx)
    plan={'version':1,'clips':[c.model_dump() for c in cfg.clips],'warnings':[],
          'subject_crop':plan_bindings(cfg,cfg.clips,[index])}
    return plan,index,calls


def decode(path):
    info=probe(path)
    raw=subprocess.run([ffmpeg(),'-v','error','-i',str(path),'-map','0:v:0','-f','rawvideo','-pix_fmt','rgb24','-threads','1','-'],check=True,capture_output=True).stdout
    return np.frombuffer(raw,dtype=np.uint8).reshape(-1,info['height'],info['width'],3)


def pcm(path):
    return subprocess.run([ffmpeg(),'-v','error','-i',str(path),'-map','0:a:0','-f','s16le','-acodec','pcm_s16le','-'],check=True,capture_output=True).stdout


def test_actual_selected_object_every_frame_cache_audio_and_query_change(subjects,monkeypatch):
    root,asset,ctx,cfg=subjects;plan,index,calls=make_plan(subjects,monkeypatch)
    assert plan['subject_crop'][0]['status']=='seed_bound'
    result=execute(cfg,'export',root/'tracked',ctx,plan)
    observation=result['verification']['subject_crop_observations'][0]
    assert observation['status']=='tracked_local_geometry',observation
    assert observation['decoded_frames']==36
    assert observation['source_frame_times']==pytest.approx([n/12 for n in range(36)],abs=1e-9)
    frames=decode(root/'tracked/output.mp4');assert len(frames)==72
    bounds=[]
    for frame in frames:
        mask=(frame[:,:,0]>170)&(frame[:,:,1]<165)&(frame[:,:,2]<165)
        ys,xs=np.where(mask)
        assert len(xs)>3500
        assert 8<xs.min()<xs.max()<frame.shape[1]-8
        assert 8<ys.min()<ys.max()<frame.shape[0]-8
        assert (ys.max()-ys.min())/(xs.max()-xs.min())==pytest.approx(2,abs=.12)
        bounds.append([int(xs.min()),int(ys.min()),int(xs.max()),int(ys.max())])
    camera=observation['camera']['points'];assert camera[-1][1]-camera[0][1]>250
    repeat=execute(cfg,'export',root/'repeat',ctx,plan)
    assert repeat['verification']['render_performance']['cache_hits']==1
    assert repeat['verification']['subject_crop_observations']==result['verification']['subject_crop_observations']
    plain=cfg.model_copy(deep=True);plain.edits.subject_tracking=False;plain.fit='fit'
    baseline=execute(plain,'export',root/'baseline',ctx,plan)
    assert pcm(root/'tracked/output.mp4')==pcm(root/'baseline/output.mp4')
    assert result['verification']['source_time_map']==baseline['verification']['source_time_map']
    cfg.edits.character='blue marker'
    stale=execute(cfg,'export',root/'stale',ctx,plan)
    assert stale['verification']['subject_crop_observations'][0]['reason']=='character_selection_changed_requires_new_plan'
    assert stale['verification']['render_performance']['cache_hits']==0
    fresh=deepcopy(plan);fresh['subject_crop']=plan_bindings(cfg,cfg.clips,[index])
    blue=execute(cfg,'export',root/'blue',ctx,fresh)
    assert blue['verification']['subject_crop_observations'][0]['status']=='tracked_local_geometry'
    assert blue['verification']['render_performance']['cache_hits']==0
    for frame in decode(root/'blue/output.mp4'):
        mask=(frame[:,:,2]>170)&(frame[:,:,0]<130);ys,xs=np.where(mask)
        assert len(xs)>25000 and 8<xs.min() and xs.max()<352
    assert len(calls)==1  # Index once; all exports and changed-choice plan reuse observed pixels.
    (root/'evidence.json').write_text(json.dumps({'red_crop_bounds':bounds,'report':observation,'model_calls':len(calls)},indent=2))


@pytest.mark.parametrize('field',['source','observation','frame','binding'])
def test_binding_and_source_guard_before_render_cache_hit(subjects,monkeypatch,field):
    root,asset,ctx,cfg=subjects;plan,index,calls=make_plan(subjects,monkeypatch)
    execute(cfg,'export',root/'first',ctx,plan)
    b=plan['subject_crop'][0]['binding']
    if field=='source':
        with Path(asset['path']).open('ab') as out:out.write(b'changed')
    elif field=='binding':b['appearance_id']='appearance-'+'0'*24
    elif field=='frame':(ctx.data_dir/'cache/film-index'/index['id']/(b['frame_id']+'.jpg')).write_bytes(b'changed')
    else:
        path=ctx.data_dir/'cache/film-observations'/(b['observation_id']+'.json')
        value=json.loads(path.read_text());value['observation']['subjects'][0]['bbox']['x']=.5
        path.write_text(json.dumps(value))
    with pytest.raises(ValueError):execute(cfg,'export',root/'invalid',ctx,plan)
    assert len(calls)==1 and not (root/'invalid/output.mp4').exists()


@pytest.mark.parametrize('setting',['zoom','shake','face_tracking','after_effects'])
def test_unsupported_geometry_rejected_before_any_model_call(subjects,setting):
    _,_,ctx,cfg=subjects
    if setting in ('zoom','shake'):setattr(cfg.effects,setting,.1)
    elif setting=='face_tracking':cfg.edits.face_tracking=True
    else:cfg.renderer.engine='after_effects'
    assert preflight(cfg,'automatic',ctx)['errors']
    assert not (ctx.data_dir/'cache/film-observations').exists()


@pytest.mark.parametrize('bad',[{'character_index':0,'bbox':{'x':.9,'y':0,'w':.2,'h':1},'confidence':.9},
                               {'character_index':0,'bbox':{'x':float('nan'),'w':.1},'confidence':.9},
                               {'character_index':2,'bbox':None,'confidence':.9},
                               {'character_index':0,'bbox':None,'confidence':True}])
def test_boxes_are_strict_unknown_preserved(bad):
    value={'description':'visible','characters':['unknown'],'events':[],'location':'unknown','confidence':.9,'subjects':[bad]}
    with pytest.raises(ValueError):validate_observation(value,subject_boxes=True)
    value['subjects']=[{'character_index':0,'bbox':None,'confidence':0}]
    assert validate_observation(value,subject_boxes=True)['subjects'][0]['bbox'] is None


@pytest.mark.parametrize('scenario',['occlusion','crossing','cut','unknown','ambiguous','roi_excludes_target','seed_outside_trim'])
def test_loss_ambiguity_and_crop_conflicts_keep_actual_complete_roi(subjects,monkeypatch,scenario):
    root,asset,ctx,cfg=subjects
    if scenario in ('occlusion','crossing','cut'):
        for number in range(24,30):
            path=root/'frames'/f'{number:03}.png';image=Image.open(path).convert('RGB');draw=ImageDraw.Draw(image)
            if scenario=='occlusion':draw.rectangle((60+10*number,70,99+10*number,149),fill=(25,30,35))
            elif scenario=='crossing':
                draw.rectangle((460,210,549,329),fill=(25,30,35))
                x=60+10*number-20;draw.rectangle((x,60,x+89,179),fill=(15,40,235))
                for dx in range(0,90,8):
                    for dy in range(0,120,8):
                        if (dx+dy)//8%2:draw.rectangle((x+dx,60+dy,min(x+89,x+5+dx),min(179,65+dy)),fill=(80,130,245))
            else:draw.rectangle((0,0,639,359),fill=(15,120,55))
            image.save(path)
        # Keep unchanged timing/audio; change actual pixels before indexing.
        subprocess.run([ffmpeg(),'-v','error','-y','-framerate','12','-i',str(root/'frames/%03d.png'),'-f','lavfi','-i','sine=frequency=517:sample_rate=48000','-t','3','-c:v','libx264','-crf','0','-threads','1','-pix_fmt','yuv444p','-c:a','aac',asset['path']],check=True)
        asset['metadata']=probe(asset['path'])
    calls=[];model=localize(calls)
    def modified(prompt,**kwargs):
        answer=model(prompt,**kwargs)
        if scenario=='unknown':answer['frames'][0]['subjects'][0]['bbox']=None
        if scenario=='ambiguous':answer['frames'][0]['characters'][1]='another red marker'
        return answer
    monkeypatch.setattr('studio.cloud.semantic_json',modified)
    index=visual_annotations(ensure_film_index(cfg,ctx,'film'),cfg,ctx)
    plan={'version':1,'clips':[c.model_dump() for c in cfg.clips],'warnings':[],'subject_crop':plan_bindings(cfg,cfg.clips,[index])}
    if scenario=='roi_excludes_target':
        plan['clips'][0]['crop']={'x':.7,'y':0,'w':.3,'h':1}
    if scenario=='seed_outside_trim':plan['clips'][0]['end']=1
    result=execute(cfg,'export',root/'fallback',ctx,plan)
    observed=result['verification']['subject_crop_observations'][0]
    assert observed['status']=='full_context',observed
    if scenario in ('occlusion','crossing'):assert observed['reason'] in {'appearance_changed_or_occluded','forward_backward_flow_rejected','insufficient_local_features'}
    if scenario=='cut':assert observed['reason'] in {'multiple_measured_shots','scene_cut_or_large_change','appearance_changed_or_occluded','forward_backward_flow_rejected'}
    if scenario=='unknown':assert observed['reason']=='no_unique_localized_appearance'
    if scenario=='ambiguous':assert observed['reason']=='ambiguous_matching_figures'
    if scenario=='roi_excludes_target':assert observed['reason']=='target_or_path_does_not_fit_safe_crop'
    if scenario=='seed_outside_trim':assert observed['reason']=='seed_outside_edited_interval'
    plain=cfg.model_copy(deep=True);plain.edits.subject_tracking=False;plain.fit='fit'
    execute(plain,'export',root/'baseline',ctx,plan)
    assert np.array_equal(decode(root/'fallback/output.mp4'),decode(root/'baseline/output.mp4'))
    assert pcm(root/'fallback/output.mp4')==pcm(root/'baseline/output.mp4')
    assert len(calls)==1


def test_actual_legacy_crop_loses_selected_smaller_object(subjects):
    root,asset,ctx,cfg=subjects
    cfg.edits.subject_tracking=False;cfg.edits.face_tracking=True
    execute(cfg,'export',root/'legacy',ctx)
    frames=decode(root/'legacy/output.mp4')
    for n in [0,1]:
        frame=frames[n];red=(frame[:,:,0]>170)&(frame[:,:,1]<165)&(frame[:,:,2]<165)
        assert red.sum()==0  # The old center/Haar fallback never consumes the chosen label.


def test_nonzero_trim_exact_pts_and_full_pcm(subjects,monkeypatch):
    root,asset,ctx,cfg=subjects;cfg.clips[0].start=.5;cfg.clips[0].end=2.5
    plan,_,calls=make_plan(subjects,monkeypatch)
    result=execute(cfg,'export',root/'trimmed',ctx,plan)
    observed=result['verification']['subject_crop_observations'][0]
    assert observed['status']=='tracked_local_geometry'
    assert observed['source_frame_times']==pytest.approx([.5+n/12 for n in range(24)],abs=1e-9)
    assert len(decode(root/'trimmed/output.mp4'))==48
    plain=cfg.model_copy(deep=True);plain.edits.subject_tracking=False
    execute(plain,'export',root/'baseline',ctx,plan)
    assert pcm(root/'trimmed/output.mp4')==pcm(root/'baseline/output.mp4')
    assert len(calls)==1


def test_actual_decode_limit_falls_back_without_loading_entire_film(subjects,monkeypatch):
    root,asset,ctx,cfg=subjects
    fast=root/'fast.mp4'
    subprocess.run([ffmpeg(),'-v','error','-y','-i',asset['path'],'-vf','fps=240','-c:v','libx264','-crf','20','-threads','1','-c:a','copy',str(fast)],check=True)
    asset['path']=str(fast);asset['metadata']=probe(fast)
    plan,_,calls=make_plan(subjects,monkeypatch)
    result=execute(cfg,'export',root/'capped',ctx,plan)
    assert result['verification']['subject_crop_observations'][0]['reason']=='span_exceeds_600_frames'
    assert not list((ctx.data_dir/'cache/film-subject-tracks').glob('subject-*'))
    assert len(calls)==1


@pytest.mark.parametrize('recompute_digest',[False,True])
def test_tracking_cache_damage_never_runs_model_again(subjects,monkeypatch,recompute_digest):
    root,_,ctx,cfg=subjects;plan,_,calls=make_plan(subjects,monkeypatch)
    execute(cfg,'export',root/'first',ctx,plan)
    path=next((ctx.data_dir/'cache/film-subject-tracks').glob('*.json'))
    value=json.loads(path.read_text());value['track']['camera']['width']=50
    if recompute_digest:
        from studio.film_observations import digest
        value['digest']=digest(value['track'])
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError,match='Кэш геометрии'):execute(cfg,'export',root/'bad',ctx,plan)
    assert len(calls)==1


def test_optional_boxes_keep_old_cache_and_actual_paid_admission(subjects,monkeypatch):
    import httpx
    from studio.cloud import semantic_json as actual, BudgetLedger, BudgetExceeded
    from studio.providers import ProviderError
    root,_,ctx,cfg=subjects;index=ensure_film_index(cfg,ctx,'film');requests=[]
    monkeypatch.setenv('OPENAI_API_KEY','synthetic-fixture-key')
    monkeypatch.setattr('studio.cloud.socket.getaddrinfo',lambda *a,**k:[(2,1,6,'',('93.184.216.34',443))])
    def paid(prompt,**kwargs):
        response=localize([])(prompt,**kwargs)
        if not cfg.edits.subject_tracking:response['frames'][0].pop('subjects')
        def transport(request):
            body=json.loads(request.content);content=body['messages'][0]['content']
            assert content[1]['image_url']['url'].startswith('data:image/jpeg;base64,')
            requests.append(body)
            return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(response)}}]})
        return actual(prompt,**kwargs,transport=httpx.MockTransport(transport))
    monkeypatch.setattr('studio.cloud.semantic_json',paid)
    cfg.automation.execution_mode='hybrid';cfg.automation.visual_analyzer='api'
    cfg.automation.budget_usd=.02;cfg.automation.request_estimate=.01;cfg.automation.approved=False
    with pytest.raises(ProviderError):visual_annotations(index,cfg,ctx)
    assert not requests
    cfg.automation.approved=True;cfg.edits.subject_tracking=False
    old=visual_annotations(index,cfg,ctx)
    assert 'localization' not in old['observation_registry']['appearances'][0]
    cfg.edits.subject_tracking=True
    enriched=visual_annotations(index,cfg,ctx)
    assert len(requests)==2 and enriched['observation_registry']['appearances'][0]['localization']['bbox']
    assert BudgetLedger(ctx.data_dir).summary()['total_accounted_usd']==pytest.approx(.02)
    assert visual_annotations(index,cfg,ctx)['observation_registry']==enriched['observation_registry']
    cfg.automation.visual_model='another-controlled-model'
    with pytest.raises(BudgetExceeded):visual_annotations(index,cfg,ctx)
    assert len(requests)==2
    plan={'version':1,'clips':[c.model_dump() for c in cfg.clips],'warnings':[],'subject_crop':plan_bindings(cfg,cfg.clips,[enriched])}
    cfg.automation.approved=False  # Saved-source crop export needs no new API authority.
    result=execute(cfg,'export',root/'cache-only',ctx,plan)
    assert result['verification']['subject_crop_observations'][0]['status']=='tracked_local_geometry'
    assert len(requests)==2 and BudgetLedger(ctx.data_dir).summary()['total_accounted_usd']==pytest.approx(.02)


def test_appearance_retrieval_does_not_invent_utterances_or_identity(subjects,monkeypatch):
    from studio.film_index import _raw_candidates
    _,_,_,cfg=subjects;_,index,_=make_plan(subjects,monkeypatch)
    candidates=_raw_candidates(index,cfg)
    assert candidates and candidates[0]['closure']=='unknown'
    evidence=candidates[0]['visual_query_evidence']
    assert evidence['scope']=='sample_instants_only' and evidence['identity_verified'] is False
    assert all(item['evidence']['source_sha256']==index['source_sha256'] for item in evidence['appearances'])
    cfg.edits.character='not visible'
    assert _raw_candidates(index,cfg)==[]


def test_anamorphic_source_refused_before_paid_analysis(subjects):
    root,asset,ctx,cfg=subjects;path=root/'anamorphic.mp4'
    subprocess.run([ffmpeg(),'-v','error','-y','-i',asset['path'],'-vf','setsar=2','-c:v','libx264','-threads','1','-c:a','copy',str(path)],check=True)
    asset['path']=str(path);asset['metadata']=probe(path)
    result=preflight(cfg,'automatic',ctx)
    assert any('square pixels' in error for error in result['errors'])
    assert not (ctx.data_dir/'cache/film-observations').exists()
