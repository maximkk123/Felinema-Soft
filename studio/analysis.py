"""Measured local shot/audio analysis and conservative sentence candidates.

These deterministic rules are not a semantic language model. No network is used.
"""
from __future__ import annotations
import json
import hashlib
import math
import re
from pathlib import Path
import numpy as np
from .models import Clip, Cue, Word
from .runtime import ffmpeg, atomic_json


def _asr_input_audio(config,ctx,asset):
    """Explicit center-channel extraction; ordinary stereo is never guessed as FC."""
    if getattr(config,'audio_channel','mix')=='mix':return Path(asset['path'])
    from .runtime import ffprobe
    raw=ctx.run([ffprobe(),'-v','error','-select_streams','a:0','-show_entries','stream=channels,channel_layout','-of','json',str(asset['path'])])
    streams=json.loads(raw.stdout).get('streams',[]);layout=streams[0].get('channel_layout','') if streams else ''
    if not layout or not any(x in layout for x in ('5.1','7.1','3.0','3.1','4.0','5.0','6.1','6.0')):raise ValueError('В исходнике не подтверждён центральный канал FC; выберите обычное смешивание каналов')
    folder=Path(ctx.data_dir)/'cache'/'asr-audio';folder.mkdir(parents=True,exist_ok=True)
    key=hashlib.sha256(json.dumps({'hash':asset.get('hash'),'path':str(asset['path']),'channel':'FC','rate':16000},sort_keys=True).encode()).hexdigest();output=folder/(key+'.wav')
    if not output.is_file():
        partial=folder/(key+'.partial.wav')
        ctx.run([ffmpeg(),'-hide_banner','-loglevel','error','-nostdin','-y','-i',str(asset['path']),'-vn','-sn','-af','pan=mono|c0=FC','-ar','16000','-c:a','pcm_s16le',str(partial)])
        from .media import probe
        info=probe(partial)
        if not info.get('has_audio') or abs(info['duration']-asset['metadata']['duration'])>.3:raise ValueError('Извлечённый канал речи изменил длительность исходника')
        partial.replace(output)
    return output


def transcribe_asset(config, ctx, asset_id):
    if config.provider!='local':
        from .cloud import transcribe_cloud
        return transcribe_cloud(config,ctx,asset_id)
    if not config.model_path: raise ValueError('Local ASR model is not selected. Install a model in Settings, import SRT/ASS, or disable recognition')
    model_path=Path(config.model_path).expanduser()
    from .local_models import validate_model_path
    validate_model_path(model_path)
    if model_path.is_symlink() or not model_path.is_dir() or not all((model_path/p).is_file() for p in ('model.bin','config.json','tokenizer.json')):
        raise ValueError('Local ASR model directory must contain model.bin, config.json and tokenizer.json')
    try: from faster_whisper import WhisperModel
    except ImportError as exc: raise ValueError('Local ASR runtime missing: install Felinema with the asr extra') from exc
    asset=ctx.asset(asset_id)
    if not asset['metadata'].get('has_audio'): raise ValueError('Selected speech source has no audio track')
    cache_dir=Path(ctx.data_dir)/'cache'/'asr';cache_dir.mkdir(parents=True,exist_ok=True)
    ident={'asset':asset.get('hash',str(asset['path'])),'model':str(model_path.resolve()),'mtime':(model_path/'model.bin').stat().st_mtime_ns,'language':config.language,'audio_channel':config.audio_channel,'condition_on_previous_text':False,'version':2}
    cache=cache_dir/(hashlib.sha256(json.dumps(ident,sort_keys=True).encode()).hexdigest()+'.json')
    if cache.is_file():
        try:
            result=[Cue.model_validate(c) for c in json.loads(cache.read_text(encoding='utf-8'))]
            ctx.log('asr','Повторно использована проверенная локальная расшифровка');return result
        except (ValueError,TypeError):pass
    ctx.progress(0,'asr','Распознавание речи локальной моделью')
    model=WhisperModel(str(model_path),device='cpu',compute_type='int8',local_files_only=True,cpu_threads=2,num_workers=1)
    source=_asr_input_audio(config,ctx,asset)
    segments,_=model.transcribe(str(source),language=None if config.language=='auto' else config.language,word_timestamps=True,vad_filter=True,condition_on_previous_text=False)
    result=[]
    for segment in segments:
        ctx.check_cancel()
        words=[Word(start=max(0,w.start),end=w.end,text=w.word.strip()) for w in (segment.words or []) if w.word.strip() and w.end>w.start]
        if segment.text.strip() and segment.end>segment.start:
            result.append(Cue(start=max(0,segment.start),end=segment.end,text=segment.text.strip(),words=words))
    atomic_json(cache,[c.model_dump() for c in result])
    return result


def analyse_asset(asset: dict, ctx, start=0., end=None,scene_threshold=.30,minimum_scene_seconds=.1):
    duration=float(asset['metadata'].get('duration') or 0)
    end=min(duration,end or duration)
    if end<=start: return {'shots':[],'onsets':[],'method':'local-scene-energy-v1'}
    log=''
    if asset['metadata'].get('width'):
        command=[ffmpeg(),'-hide_banner','-nostdin','-ss',str(start),'-i',str(asset['path']),'-t',str(end-start),'-vf',f"scale=160:-2,select='gt(scene,{scene_threshold})',showinfo",'-an','-f','null','-']
        result=ctx.run(command);log=result.stderr.decode('utf-8','replace')
    boundaries=[start]+[start+float(x) for x in re.findall(r'pts_time:([\d.]+)',log) if 0<float(x)<end-start]+[end]
    ordered=sorted(set(boundaries));boundaries=[ordered[0]]
    for value in ordered[1:-1]:
        if value-boundaries[-1]>=minimum_scene_seconds and end-value>=minimum_scene_seconds:boundaries.append(value)
    boundaries.append(end)
    shots=[{'start':a,'end':b,'reason':'measured scene boundary'} for a,b in zip(boundaries,boundaries[1:]) if b>a]
    onsets=[]
    if asset['metadata'].get('has_audio'):
        # Stream bounded, small audio blocks to a local file; avoid loading long films into RAM.
        pcm_dir=Path(ctx.data_dir)/'cache'; pcm_dir.mkdir(parents=True,exist_ok=True)
        pcm=pcm_dir/f'analysis-{ctx.job_id}-{asset["id"]}.f32'
        ctx.run([ffmpeg(),'-hide_banner','-nostdin','-y','-ss',str(start),'-i',str(asset['path']),'-t',str(end-start),'-vn','-ac','1','-ar','8000','-f','f32le',str(pcm)])
        previous=0.; recent=[]; last=-1.
        with pcm.open('rb') as audio:
            i=0
            while block:=audio.read(800*4):
                ctx.check_cancel(); samples=np.frombuffer(block,dtype='<f4')
                energy=float(np.sqrt(np.mean(samples*samples))) if len(samples) else 0
                recent.append(energy); recent=recent[-30:]
                t=start+i*.1
                baseline=float(np.median(recent))
                if energy>.01 and energy>max(previous*1.8,baseline*1.5) and t-last>.22:
                    onsets.append(round(t,3)); last=t
                previous=energy; i+=1
        pcm.unlink(missing_ok=True)
    return {'shots':shots,'onsets':onsets,'method':'local-scene-energy-v1','semantic_model':None,'warning':'Shot boundaries and energy onsets are measured; narrative meaning is not assessed.'}


def sentence_candidates(cues, min_duration, max_duration):
    """Only complete sentence boundaries; no chopped tail or unresolved final question."""
    sentences=[]; current=[]
    for cue in cues:
        if current and cue.start-current[-1].end>3: current=[]
        current.append(cue)
        if re.search(r'[.!?…][»”\"]?\s*$',cue.text):
            text=' '.join(c.text for c in current)
            sentences.append({'start':current[0].start,'end':cue.end,'text':text}); current=[]
    candidates=[]
    for i,first in enumerate(sentences):
        if re.match(r'^(но|и|он|она|они|это|поэтому|and|but|he|she|they|this)\b',first['text'],re.I): continue
        text=''
        for last in sentences[i:]:
            duration=last['end']-first['start']
            if duration>max_duration: break
            text+=' '+last['text']
            if duration>=min_duration and not re.search(r'(\?|вот почему[.:]?|here is why[.:]?)\s*$',text,re.I):
                candidates.append({'start':first['start'],'end':last['end'],'text':text.strip(),'reason':'complete local ASR sentence window; meaning requires review'})
    selected=[]
    for c in sorted(candidates,key=lambda c:-(c['end']-c['start'])):
        if not any(min(c['end'],s['end'])>max(c['start'],s['start']) for s in selected): selected.append(c)
    return sorted(selected,key=lambda c:c['start'])


def make_plan(config,ctx):
    if config.automation.mode=='storyboard':
        if not config.automation.storyboard: raise ValueError('Storyboard is empty')
        clips=config.automation.storyboard
        return {'version':1,'method':'manual-storyboard','clips':[c.model_dump() for c in clips],'warnings':[]}
    if config.automation.planner!='local':
        if config.automation.execution_mode=='local':raise ValueError('Локальный профиль запрещает отправку данных: выберите локальный планировщик или явно включите hybrid/cloud')
        from .cloud import cloud_editor_plan
        metadata=[]
        for clip in config.clips:
            asset=ctx.asset(clip.asset_id);analysis=analyse_asset(asset,ctx,clip.start,clip.end)
            candidates=analysis['shots']
            if config.subtitles.source in ('file','asr') or config.subtitles.cues or config.edits.selection=='speech':
                candidates=sentence_candidates(speech_cues(config,ctx,clip.asset_id),1,config.automation.target_duration)
            metadata.append({'asset_id':clip.asset_id,'candidates':candidates})
        result=cloud_editor_plan(config,metadata,ctx)
        if not any(c.get('text') for m in metadata for c in m['candidates']):result['warnings'].append('Без расшифровки модель получила только временные границы сцен; смысл содержимого не анализировался.')
        return result
    if config.automation.mode=='prompt':
        if not config.automation.prompt.strip(): raise ValueError('Editorial prompt is empty')
        raise ValueError('Local shot/energy analysis cannot execute semantic prompts; choose a manual storyboard')
    selected=[]; analyses=[]; left=config.automation.target_duration
    for clip in config.clips:
        ctx.check_cancel(); asset=ctx.asset(clip.asset_id)
        if asset['metadata'].get('type')=='image':
            duration=min(clip.end or 5,left)
            if duration>0: selected.append(clip.model_copy(update={'end':clip.start+duration})); left-=duration
            continue
        analysis=analyse_asset(asset,ctx,clip.start,clip.end); analyses.append({'asset_id':clip.asset_id,**analysis})
        if config.edits.selection=='speech' or config.edits.remove_pauses:
            cues=speech_cues(config,ctx,clip.asset_id)
            candidates=sentence_candidates(cues,1,max(1,left))
        else: candidates=analysis['shots']
        for shot in candidates:
            if left<1/config.fps: break
            duration=min(shot['end']-shot['start'],left*clip.speed)
            if config.edits.selection=='speech' and duration<shot['end']-shot['start']: continue
            selected.append(clip.model_copy(update={'start':shot['start'],'end':shot['start']+duration})); left-=duration/clip.speed
    if not selected: raise ValueError('No complete candidates found in the chosen range. Adjust duration or use manual clips')
    return {'version':1,'method':'local-scene-energy-v1','clips':[c.model_dump() for c in selected],'analysis':analyses,'warnings':['Локальный план использует границы сцен и энергию звука; художественный и смысловой отбор требует проверки.']}


def autocut_plans(config,ctx):
    from .timeline import build_timeline
    if config.automation.planner=='cloud':
        if config.automation.execution_mode=='local': raise ValueError('Локальный профиль запрещает облачный отбор AutoCut')
        from .cloud import cloud_editor_plan
        local=config.model_copy(deep=True);local.automation.planner='local';local.autocut.count=20
        baseline=autocut_plans(local,ctx)
        pool={}
        for candidate in baseline:
            for clip in candidate['clips']:
                key=(clip['asset_id'],clip['start'],clip['end'])
                pool[key]={'start':clip['start'],'end':clip['end']}
        result=[]
        while pool and len(result)<config.autocut.count:
            metadata=[]
            for asset_id in dict.fromkeys(key[0] for key in pool):
                metadata.append({'asset_id':asset_id,'candidates':[value for key,value in pool.items() if key[0]==asset_id]})
            plan=cloud_editor_plan(config,metadata,ctx)
            selected=[Clip.model_validate(c) for c in plan['clips']]
            duration=build_timeline(config,ctx.asset,selected).content_duration
            if config.autocut.selection=='continuous' and len(selected)!=1:raise ValueError('Облачный план непрерывного AutoCut должен содержать ровно один интервал')
            if not config.autocut.min_duration<=duration<=config.autocut.max_duration:raise ValueError('Облачный план не соответствует диапазону длительности AutoCut; платный запрос не повторяется автоматически')
            result.append(plan)
            for clip in selected:
                for key in list(pool):
                    if key[0]==clip.asset_id and min(key[2],clip.end)>max(key[1],clip.start):pool.pop(key)
        if len(result)<config.autocut.count:
            for plan in result:plan['warnings'].append('Подходящих непересекающихся кандидатов меньше запрошенного количества')
        return result
    if config.autocut.selection=='montage':
        # Rank whole measured shots, then retain chronology within each montage.
        # A shot is never repeated across outputs or shortened to pad the requested count.
        pool=[]
        for source_index,clip in enumerate(config.clips):
            asset=ctx.asset(clip.asset_id)
            if asset['metadata'].get('type')=='image': continue
            analysis=analyse_asset(asset,ctx,clip.start,clip.end)
            if config.subtitles.source=='asr' or config.edits.selection=='speech':
                cues=speech_cues(config,ctx,clip.asset_id)
                intervals=sentence_candidates(cues,1,config.autocut.max_duration)
            else: intervals=analysis['shots']
            for interval in intervals:
                output_clip=clip.model_copy(update={'start':interval['start'],'end':interval['end']})
                duration=build_timeline(config,ctx.asset,[output_clip]).content_duration
                if duration>config.autocut.max_duration: continue
                score=sum(interval['start']<=t<interval['end'] for t in analysis['onsets'])/max(duration,1)
                pool.append((score,source_index,output_clip))
        pool.sort(key=lambda item:(-item[0],item[1],item[2].start))
        plans=[]
        while pool and len(plans)<config.autocut.count:
            chosen=[];remaining=[]
            for item in pool:
                trial=sorted(chosen+[item],key=lambda x:(x[1],x[2].start))
                duration=build_timeline(config,ctx.asset,[x[2] for x in trial]).content_duration
                if duration<=config.autocut.max_duration and (not chosen or build_timeline(config,ctx.asset,[x[2] for x in chosen]).content_duration<config.autocut.min_duration): chosen=trial
                else: remaining.append(item)
            if not chosen: break
            duration=build_timeline(config,ctx.asset,[x[2] for x in chosen]).content_duration
            if duration<config.autocut.min_duration: break
            plans.append({'version':1,'method':'local-shot-montage','clips':[x[2].model_dump() for x in chosen],'warnings':['Монтаж собран из целых сцен по измеренным атакам звука; смысловая связность требует просмотра.']})
            pool=remaining
        if not plans: raise ValueError('No complete montage fits the requested duration; widen the range or supply a storyboard')
        if len(plans)<config.autocut.count:
            for plan in plans: plan['warnings'].append(f'Найдено {len(plans)} неповторяющихся монтажей из {config.autocut.count} запрошенных.')
        return plans
    candidates=[]
    for clip in config.clips:
        asset=ctx.asset(clip.asset_id)
        if asset['metadata'].get('type')=='image': continue
        analysis=analyse_asset(asset,ctx,clip.start,clip.end)
        if config.subtitles.source=='asr' or config.edits.selection=='speech':
            cues=speech_cues(config,ctx,clip.asset_id)
            found=sentence_candidates(cues,config.autocut.min_duration,config.autocut.max_duration)
        else:
            found=[]; begin=None; finish=None
            for shot in analysis['shots']:
                if begin is None: begin=shot['start']
                if shot['end']-begin>config.autocut.max_duration:
                    if finish and finish-begin>=config.autocut.min_duration: found.append({'start':begin,'end':finish})
                    begin=shot['start']
                finish=shot['end']
                if finish-begin>=config.autocut.min_duration:
                    if finish-begin<=config.autocut.max_duration: found.append({'start':begin,'end':finish})
                    begin=None;finish=None
        for interval in found:
            output_clip=clip.model_copy(update={'start':interval['start'],'end':interval['end'],'speed':1,'speed_curve':[]})
            candidates.append({'version':1,'method':'local-continuous','clips':[output_clip.model_dump()],'warnings':['Автоматически проверены границы фрагментов; смысловая завершённость требует просмотра.']})
            if len(candidates)>=config.autocut.count: return candidates
    if not candidates: raise ValueError('No candidates meeting the duration range and complete scene/sentence boundaries were found; random fragments were not substituted')
    if len(candidates)<config.autocut.count:
        for c in candidates: c['warnings'].append(f'Найдено {len(candidates)} непересекающихся фрагментов из {config.autocut.count} запрошенных.')
    return candidates


def speech_cues(config,ctx,asset_id):
    s=config.subtitles
    if s.source=='file':
        from .subtitles import parse_subtitles
        if s.cue_timing!='source': raise ValueError('Для отбора речи импортированные титры должны иметь исходные таймкоды')
        return parse_subtitles(Path(ctx.asset(s.asset_id)['path']))
    if s.source=='manual' and s.cues:
        if s.cue_timing!='source' or s.cue_asset_id not in (None,asset_id): raise ValueError('Для речевого анализа нужны титры выбранного исходника с cue_timing=source')
        return s.cues
    return transcribe_asset(s,ctx,asset_id)


def remove_word_pauses(config,ctx):
    """Remove only gaps confirmed BOTH by word timings and measured quiet audio.

    An ASR omission never establishes silence. Leading/trailing source context
    and sentence-ending pauses remain intact by default.
    """
    from .timeline import slice_clip
    result=[];observations=[]
    for clip in config.clips:
        asset=ctx.asset(clip.asset_id);end=clip.end or asset['metadata']['duration']
        if not asset['metadata'].get('has_audio'):
            result.append(clip);observations.append({'asset_id':clip.asset_id,'status':'no_audio_kept'});continue
        cues=speech_cues(config,ctx,clip.asset_id)
        words=sorted((w for c in cues for w in c.words if w.end>clip.start and w.start<end),key=lambda w:w.start)
        if not words and (config.subtitles.model_path or config.subtitles.provider!='local'):
            recognized=transcribe_asset(config.subtitles,ctx,clip.asset_id);ctx._pause_asr_used=True
            words=sorted((w for c in recognized for w in c.words if w.end>clip.start and w.start<end),key=lambda w:w.start)
        if not words and getattr(ctx,'_pause_asr_used',False):
            result.append(clip);observations.append({'asset_id':clip.asset_id,'status':'no_confident_asr_words_source_retained','removed_intervals':[]});continue
        if not words:raise ValueError('Удаление пауз требует настоящих временных меток слов; импортируйте их или установите ASR-модель')
        measured=ctx.run([ffmpeg(),'-hide_banner','-nostdin','-ss',str(clip.start),'-i',str(asset['path']),'-t',str(end-clip.start),'-vn','-sn','-af',f'silencedetect=noise={config.edits.pause_silence_db}dB:d={config.edits.pause_threshold}','-f','null','-'])
        diagnostic=measured.stderr.decode('utf-8','replace');quiet=[];pending=None
        for match in re.finditer(r'silence_(start|end):\s*([0-9.eE+-]+)',diagnostic):
            kind,at=match.group(1),clip.start+float(match.group(2))
            if kind=='start':pending=at
            elif pending is not None:quiet.append((pending,min(end,at)));pending=None
        if pending is not None:quiet.append((pending,end))
        cuts=[];padding=config.edits.pause_padding
        for previous,word in zip(words,words[1:]):
            if word.start-previous.end<=config.edits.pause_threshold:continue
            if config.edits.preserve_sentence_pauses and re.search(r'[.!?…]["»”]*$',previous.text.strip()):continue
            for qa,qb in quiet:
                lo=max(clip.start,previous.end+padding,qa+padding);hi=min(end,word.start-padding,qb-padding)
                if hi-lo>=1/config.fps:cuts.append((lo,hi))
        merged=[]
        for lo,hi in sorted(cuts):
            if merged and lo<=merged[-1][1]:merged[-1]=(merged[-1][0],max(hi,merged[-1][1]))
            else:merged.append((lo,hi))
        cursor=clip.start
        for lo,hi in merged:
            if lo-cursor>=1/config.fps:result.append(slice_clip(clip,cursor,lo,end))
            cursor=hi
        if end-cursor>=1/config.fps:result.append(slice_clip(clip,cursor,end,end))
        observations.append({'asset_id':clip.asset_id,'source_interval':[clip.start,end],'measured_quiet_intervals':quiet,'removed_intervals':merged,'silence_threshold_db':config.edits.pause_silence_db,'sentence_endings_preserved':config.edits.preserve_sentence_pauses,'unknown_asr_gaps_retained':True})
    ctx._pause_observations=observations
    return result


def face_track(asset, clip, aspect, target_x, ctx):
    """Conservative Haar face tracking inside the user ROI, with a manual-crop fallback.

    Identity is proximity-based, not face recognition. Scene changes reset the track.
    """
    try: import cv2
    except ImportError as exc: raise ValueError('Для слежения за лицом установите дополнительный пакет Felinema [vision]; пока доступен ручной crop') from exc
    cascade=cv2.CascadeClassifier(cv2.data.haarcascades+'haarcascade_frontalface_default.xml')
    if cascade.empty(): raise ValueError('Не найден локальный детектор лиц OpenCV')
    capture=cv2.VideoCapture(str(asset['path']))
    if not capture.isOpened(): raise ValueError('OpenCV не смог прочитать источник для слежения')
    source_width=asset['metadata']['width'];source_height=asset['metadata']['height'];c=clip.crop
    roi_width=source_width*c.w;roi_height=source_height*c.h
    crop_width=min(roi_width,roi_height*aspect);crop_height=min(roi_height,roi_width/aspect)
    if crop_width>=roi_width-.1:
        capture.release();return {'points':[(0,0)],'crop_width_ratio':1,'crop_height_ratio':crop_height/roi_height,'detected':False,'note':'Горизонтальный crop уже включает весь кадр'}
    end=clip.end or asset['metadata']['duration'];length=end-clip.start;step=max(.4,length/120)
    points=[];last=None;previous_gray=None;detected=0;time=clip.start
    try:
        while time<end:
            ctx.check_cancel();capture.set(cv2.CAP_PROP_POS_MSEC,time*1000);ok,frame=capture.read()
            if not ok: break
            x,y,w,h=round(source_width*c.x),round(source_height*c.y),round(roi_width),round(roi_height)
            frame=frame[y:y+h,x:x+w]
            if not frame.size: raise ValueError('Пустая область ручного crop')
            small=cv2.resize(frame,(320,max(2,round(320*frame.shape[0]/frame.shape[1]))))
            gray=cv2.cvtColor(small,cv2.COLOR_BGR2GRAY)
            cut=previous_gray is not None and float(np.mean(np.abs(gray.astype('float32')-previous_gray.astype('float32'))))>45
            if cut:last=None
            faces=cascade.detectMultiScale(gray,scaleFactor=1.1,minNeighbors=4,minSize=(20,20))
            if len(faces):
                if last is None: face=max(faces,key=lambda f:f[2]*f[3])
                else:face=min(faces,key=lambda f:abs((f[0]+f[2]/2)/320-last))
                center=(face[0]+face[2]/2)/320;detected+=1
                wanted=max(0,min(1-crop_width/roi_width,center-target_x*crop_width/roi_width))
                last=center
            else: wanted=points[-1][1] if points and not cut else (1-crop_width/roi_width)/2
            if points and not cut: wanted=.65*points[-1][1]+.35*wanted
            points.append((round(time-clip.start,4),float(wanted)));previous_gray=gray;time+=step
    finally:capture.release()
    if not points:points=[(0,(1-crop_width/roi_width)/2)]
    if not detected:ctx.log('face_tracking','Лицо не найдено: сохранён центральный crop внутри выбранной области.')
    return {'points':points,'crop_width_ratio':crop_width/roi_width,'crop_height_ratio':crop_height/roi_height,'detected':bool(detected),'note':'Haar detection with proximity tracking; identity and artistic quality not verified'}
