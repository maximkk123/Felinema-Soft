"""Measured music selection and a distinct, auditable one-button Edits pipeline."""
from __future__ import annotations
from copy import deepcopy
import time
from .models import Clip
from .timeline import build_timeline,slice_clip

STAGES=['selection','pause_removal','speech_recognition','subtitles','text_layout','effects','face_tracking','color','music','beat_sync','transitions','final_drop']


def prepare_edit(config,plan,indexes,ctx):
    from .analysis import analyse_asset
    cfg=config.model_copy(deep=True);plan=deepcopy(plan);original_candidate_clips=deepcopy(plan['clips']);report=[];started=time.monotonic()
    index=next((i for i in indexes if i['asset_id']==plan['clips'][0]['asset_id']),None)
    if index:
        # A timestamped transcript is reused; changing a visual style never runs ASR again.
        if cfg.subtitles.enabled and not cfg.subtitles.cues and index['cues']:
            from .models import Cue
            cfg.subtitles.cues=[Cue.model_validate({k:v for k,v in c.items() if k!='id'}) for c in index['cues']]
            cfg.subtitles.source='manual';cfg.subtitles.cue_timing='source';cfg.subtitles.cue_asset_id=index['asset_id']
        if cfg.edits.remove_pauses and not any(c.get('words') for c in index['cues']):
            if not index['cues']:
                cfg.edits.remove_pauses=False;plan['warnings'].append('Речь не обнаружена: удаление речевых пауз неприменимо.')
            elif not cfg.subtitles.model_path and cfg.subtitles.provider=='local':
                # Sentence timing cannot safely stand in for word alignment.
                raise ValueError('Для автоматического удаления пауз нужны реальные word timings. Выберите ASR с временными метками слов либо отключите удаление пауз.')
    cfg.clips=[Clip.model_validate(c) for c in plan['clips']]
    if cfg.automation.auto_music and cfg.automation.music_asset_ids:
        options=[]
        duration=build_timeline(cfg,ctx.asset).content_duration
        for asset_id in cfg.automation.music_asset_ids:
            asset=ctx.asset(asset_id)
            if not asset['metadata'].get('has_audio'):continue
            analysis=analyse_asset(asset,ctx,end=min(asset['metadata']['duration'],max(duration,30)))
            gaps=[b-a for a,b in zip(analysis['onsets'],analysis['onsets'][1:]) if .2<b-a<2]
            tempo=60/(sorted(gaps)[len(gaps)//2]) if gaps else None
            score=(1 if asset['metadata']['duration']>=duration else 0)+min(2,len(analysis['onsets'])/max(duration,1))-(abs((tempo or 100)-cfg.edits.drop.bpm)/200)
            options.append((score,asset_id,analysis,tempo))
        if not options:raise ValueError('В выбранной музыкальной библиотеке нет доступной аудиодорожки')
        options.sort(reverse=True,key=lambda x:x[0]);_,cfg.music_id,music,tempo=options[0]
        plan['music_selection']={'asset_id':cfg.music_id,'method':'measured onset density, duration and tempo heuristic','estimated_bpm':tempo,'semantic_mood_verified':False,'onsets':music['onsets']}
    elif cfg.music_id:
        music=analyse_asset(ctx.asset(cfg.music_id),ctx,end=min(ctx.asset(cfg.music_id)['metadata']['duration'],max(30,build_timeline(cfg,ctx.asset).content_duration)))
        plan['music_selection']={'asset_id':cfg.music_id,'method':'user choice','onsets':music['onsets']}
    else:music={'onsets':[]}
    # Preserve user knobs; intensity scales selected effects without turning on disabled ones.
    scale=cfg.edits.effect_intensity
    for name,maximum in [('zoom',.3),('shake',1),('blur',8),('glow',1),('rgb_split',1),('grain',1)]:setattr(cfg.effects,name,min(maximum,getattr(cfg.effects,name)*scale))
    if index and cfg.transition!='cut':
        narrative_cuts=[]
        for clip in cfg.clips:
            boundaries=[clip.start]+[scene['start'] for scene in index['scenes'] if clip.start+1/cfg.fps<scene['start']<(clip.end or index['duration'])-1/cfg.fps]+[clip.end or index['duration']]
            for begin,end in zip(boundaries,boundaries[1:]):narrative_cuts.append(slice_clip(clip,begin,end,clip.end or index['duration']))
        cfg.clips=narrative_cuts;plan['clips']=[c.model_dump() for c in narrative_cuts]
    original=build_timeline(cfg,ctx.asset)
    if cfg.edits.drop.enabled and index:
        drop=cfg.edits.drop;desired=drop.duration or original.content_duration*.3
        drop_start=drop.start if drop.placement=='manual' else max(0,original.content_duration-desired)
        revised=[];shots=[];narrative=[]
        for clip,span in zip(cfg.clips,original.spans):
            if span.out_out<=drop_start:narrative.append(clip);continue
            from .timeline import output_to_source
            source_start=output_to_source(span,max(span.out_in,drop_start))
            if span.out_in<drop_start:narrative.append(slice_clip(clip,clip.start,source_start,clip.end))
            for scene in index['scenes']:
                lo=max(source_start,scene['start']);hi=min(clip.end,scene['end'])
                if hi-lo>=drop.minimum_shot_duration:shots.append((clip,lo,hi,scene['id']))
        unique=set(s[3] for s in shots)
        if len(unique)<2 and drop.require_distinct_shots:
            plan['warnings'].append('Для финального DROP не хватает разных связанных планов: сохранён исходный финал; фильтры не выдаются за динамичную нарезку.')
            cfg.edits.drop.enabled=False;cfg.effects.dynamic_accents=False;cfg.effects.flash=False
            plan['drop_structure']={'status':'insufficient_distinct_shots','distinct_shots':len(unique),'start':drop_start}
        else:
            current=build_timeline(cfg,ctx.asset,narrative).content_duration if narrative else 0;selected=[]
            onsets=[t for t in music['onsets'] if t>=current]
            for number,(clip,lo,hi,scene_id) in enumerate(shots):
                following=next((t for t in onsets if t>=current+drop.minimum_shot_duration),None)
                desired_shot=following-current if following is not None else min(1.2,max(.4,desired/max(1,len(shots))))
                wanted=min(hi-lo,max(drop.minimum_shot_duration,desired_shot*clip.speed))
                # Never end inside a real speech word or imported phrase.
                cuts=[c for c in index['cues'] if c['start']<lo+wanted<c['end'] and c['end']<=hi]
                if cuts:wanted=cuts[-1]['end']-lo
                if any(c['start']<lo+wanted<c['end'] for c in index['cues']):wanted=hi-lo
                if drop.preserve_speech:
                    # A complete but omitted sentence can change the meaning just as
                    # much as a word cut. Keep every spoken portion of this shot.
                    spoken=[min(hi,c['end']) for c in index['cues'] if c['start']<hi and c['end']>lo]
                    if spoken:wanted=max(wanted,max(spoken)-lo)
                chosen=slice_clip(clip,lo,lo+wanted,clip.end);chosen.transition_before='cut'
                selected.append(chosen);current+=wanted/clip.speed
            revised=narrative+selected
            if selected and revised:
                cfg.clips=revised;plan['clips']=[c.model_dump() for c in revised];cfg.edits.drop.placement='manual';cfg.edits.drop.start=build_timeline(cfg,ctx.asset,narrative).content_duration if narrative else 0
                if cfg.music_id:cfg.edits.drop.beat_sync='onsets'
                plan['drop_structure']={'status':'measured_scene_montage','start':cfg.edits.drop.start,'duration':current-cfg.edits.drop.start,'distinct_shots':len(unique),'source_scene_ids':[s[3] for s in shots],'selection':'same narrative candidate, chronological scene order','beat_source':'measured_onsets' if onsets else 'explicit_bpm_grid','speech_boundaries_preserved':True}
    # Completion priority never disguises an aggressive DROP as a met duration target.
    from .film_index import _settings
    settings,target,minimum,maximum,_=_settings(cfg)
    actual=build_timeline(cfg,ctx.asset).content_duration
    if actual<minimum-.1 and cfg.edits.drop.enabled:
        cfg.clips=[Clip.model_validate(c) for c in original_candidate_clips]
        plan['clips']=[c.model_dump() for c in cfg.clips]
        cfg.edits.drop.placement='end';cfg.edits.drop.duration=None
        plan['warnings'].append('Укороченный DROP вышел за минимальную длительность: восстановлена полная выбранная сюжетная последовательность с акцентами в финале.')
        plan['drop_structure']['duration_range_fallback']='preserve original narrative intervals'
    description={
        'selection':('complete',plan['method']),
        'pause_removal':('enabled' if cfg.edits.remove_pauses else 'disabled','word timestamp intervals'),
        'speech_recognition':(('reused_'+index.get('transcript_provenance',{}).get('source','transcript')) if index and index['cues'] else 'not_applicable','source transcript/ASR index'),
        'subtitles':('enabled' if cfg.subtitles.enabled else 'disabled',cfg.subtitles.preset),
        'text_layout':('enabled' if cfg.subtitles.enabled else 'not_applicable','shared libass safe-area fitting'),
        'effects':('enabled' if any(getattr(cfg.effects,k) for k in ('zoom','shake','blur','glow','rgb_split','vignette','grain','flash')) else 'disabled','native FFmpeg; actual source/beat timing'),
        'face_tracking':('enabled' if cfg.edits.face_tracking or cfg.edits.subject_tracking else 'disabled','source-bound local appearance geometry; no identity recognition' if cfg.edits.subject_tracking else 'OpenCV Haar proximity tracker; no identity recognition'),
        'color':('enabled','LUT' if cfg.effects.lut_id else 'SDR contrast/saturation/brightness'),
        'music':('enabled' if cfg.music_id else 'disabled','selected library track' if cfg.music_id else 'no track selected'),
        'beat_sync':('enabled' if cfg.edits.drop.enabled and cfg.music_id else 'disabled','measured energy onsets; grid remains labeled'),
        'transitions':('enabled' if cfg.transition!='cut' else 'cut',cfg.transition),
        'final_drop':(plan.get('drop_structure',{}).get('status','disabled'),'different related source shots, chronological')}
    parameters={'selection':{'candidate':plan.get('candidate',{}),'requested_count':cfg.edits.count},'pause_removal':{'threshold':cfg.edits.pause_threshold,'padding':cfg.edits.pause_padding},'speech_recognition':index.get('transcript_provenance',{}) if index else {},'subtitles':{k:v for k,v in cfg.subtitles.model_dump().items() if k!='cues'},'text_layout':{'format':cfg.format,'resolution':cfg.resolution,'safe_area':cfg.subtitles.margin},'effects':cfg.effects.model_dump(),'face_tracking':{'target_x':cfg.edits.face_target_x,'fit':cfg.fit},'color':{'lut_id':cfg.effects.lut_id,'contrast':cfg.effects.contrast,'saturation':cfg.effects.saturation,'brightness':cfg.effects.brightness},'music':{'asset_id':cfg.music_id,'source_volume':cfg.source_volume,'music_volume':cfg.music_volume,'ducking':cfg.ducking,'selection':plan.get('music_selection')},'beat_sync':cfg.edits.drop.model_dump(),'transitions':{'type':cfg.transition,'duration':cfg.transition_duration},'final_drop':plan.get('drop_structure',{})}
    for stage in STAGES:
        state,performer=description[stage];report.append({'stage':stage,'state':state,'performer':performer,'parameters':parameters[stage],'api_cost':'provider_ledger' if cfg.automation.planner=='cloud' else 0,'input_intervals':plan.get('candidate',{}).get('intervals',[]),'output_duration':build_timeline(cfg,ctx.asset).content_duration})
    plan['pipeline_report']={'stages':report,'preparation_seconds':time.monotonic()-started,'semantic_artistic_review':False}
    return cfg,plan
