"""Actual local FFmpeg production pipeline for all four ordinary editing modes."""
from __future__ import annotations

from .processes import run as run_process
import hashlib
import json
import math
import os
import shutil
import time
from pathlib import Path
from .models import ProjectConfig, Clip, Cue, Span
from .timeline import build_timeline, dimensions, remap_cues, elapsed, output_to_source, apply_drop
from .subtitles import parse_subtitles, write_subtitles
from .analysis import make_plan, autocut_plans, transcribe_asset, remove_word_pauses
from .runtime import Cancelled, atomic_json, ffmpeg
from .media import probe, verify_video

VERSION='native-editor-0.8.0-v2'


def _image(asset):
    return asset['metadata'].get('type')=='image' or asset.get('category')=='image'


def _quote_filter(path):
    return str(path).replace('\\','/').replace(':',r'\:').replace("'",r"\'").replace('[',r'\[').replace(']',r'\]')


def _codec(config, preview=False):
    return ['-r',str(config.fps),'-fps_mode','cfr','-c:v','libx264','-preset','veryfast','-crf',str(27 if preview else {'draft':26,'standard':20,'high':17}[config.quality]),'-threads','2','-pix_fmt','yuv420p','-color_primaries','bt709','-color_trc','bt709','-colorspace','bt709','-c:a','aac','-b:a','192k','-ar','48000','-ac','2','-movflags','+faststart']


def _base():
    return [ffmpeg(),'-hide_banner','-nostdin','-y','-filter_complex_threads','1','-filter_threads','1']


def _run(ctx,command,config):
    return ctx.run(command,timeout=config.renderer.timeout)


def prepared_config(config,kind):
    result=config.model_copy(deep=True)
    if config.mode=='general' and kind in ('export','preview'):
        result.automation.enabled=False
        result.automation.execution_mode='local'; result.automation.planner='local';result.automation.approved=False
        result.subtitles.provider='local';result.subtitles.cloud_model=None;result.subtitles.approved=False
        result.renderer.engine='native'
    if config.mode=='autocut' and config.autocut.selection=='continuous':
        result.transition='cut';result.edits.drop.enabled=False;result.edits.remove_pauses=False
        result.effects.dynamic_accents=False;result.effects.flash=False
    return result


from functools import lru_cache

@lru_cache(maxsize=4)
def _ffmpeg_has_filter(executable,name):
    import subprocess,re
    result=run_process([executable,'-hide_banner','-filters'],capture_output=True,text=True,timeout=20)
    return result.returncode==0 and bool(re.search(r'\b'+re.escape(name)+r'\s',result.stdout))


def preflight(config: ProjectConfig,kind,ctx):
    continuous_changes=config.mode=='autocut' and config.autocut.selection=='continuous' and (config.transition!='cut' or config.edits.drop.enabled or config.edits.remove_pauses)
    config=prepared_config(config,kind);errors=[];warnings=[]
    if config.mode=='faceless' and config.faceless.source_mode=='generated':
        from autotube.models import StoryConfig
        from autotube.story import preflight_story as story_preflight
        generated=StoryConfig.model_validate({**config.faceless.story_config,'mode':'faceless'})
        return story_preflight(generated,data_dir=ctx.data_dir)
    if continuous_changes:warnings.append('Непрерывный AutoCut отключает переходы, DROP и удаление пауз в копии задания, сохраняя один исходный интервал.')
    try: ffmpeg()
    except Exception as exc: errors.append(str(exc))
    if kind not in ('plan','export','preview','automatic','autocut','transcribe','film_index'): errors.append('Неизвестное действие задания')
    if kind in ('automatic','plan','autocut','film_index') and config.automation.planner=='local_model' and not config.automation.model:errors.append('Выберите ID установленной локальной модели для смыслового планирования')
    if kind in ('automatic','plan','autocut','film_index') and config.automation.visual_analyzer!='none':
        if not config.automation.visual_model:errors.append('Выберите модель визуального анализа кадров')
        if config.automation.visual_analyzer=='api' and config.automation.execution_mode=='local':errors.append('Локальный профиль запрещает платный визуальный анализ')
        if not config.automation.max_index_frames:errors.append('Для визуального анализа включите выборочные кадры фильма')
    if kind in ('automatic','plan','autocut','film_index') and config.automation.max_refinement_frames and config.automation.visual_analyzer=='none':
        errors.append('Для углублённого анализа выберите визуальную модель')
    if kind in ('automatic','plan','autocut','film_index') and config.automation.planner=='cloud':
        if config.automation.execution_mode=='local':errors.append('Локальный профиль запрещает облачное планирование')
        if not config.automation.approved:errors.append('Подтвердите отправку данных и бюджет облачного плана')
        if not config.automation.model:errors.append('Выберите точный ID модели облачного плана')
        if config.automation.budget_usd<=0:errors.append('Укажите положительный бюджет облачного плана')
    if config.hook.mode!='off' and config.automation.execution_mode=='local' and (config.hook.executor in ('api','hybrid') or config.hook.voice_provider=='api'):errors.append('Локальный профиль запрещает API для хука; выберите локальные правила/модель/голос либо hybrid/cloud.')
    if config.hook.mode!='off' and config.hook.format=='montage' and config.hook.duration_mode!='extend':errors.append('Монтажный тизер добавляется перед историей: выберите добавочную длительность, чтобы не вырезать исходное начало.')
    if config.hook.mode!='off' and config.hook.format=='voice_scene' and config.hook.voice_provider=='none':errors.append('Для голосового хука выберите локальный или API-голос')
    if config.renderer.engine!='native' and kind not in ('plan','film_index','transcribe'):
        try:
            from .after_effects import preflight_configured,validate_source_config
            preflight_configured(config.renderer)
            if not config.renderer.template:validate_source_config(config)
        except ValueError as exc:errors.append(str(exc))
    if config.mode!='faceless' and not config.clips and not (kind=='plan' and config.automation.storyboard): errors.append('Добавьте хотя бы один исходный клип')
    if config.edits.subject_tracking:
        if config.mode!='edits':errors.append('По наблюдаемому персонажу доступно только в Edits.')
        if config.edits.face_tracking:errors.append('Выберите один режим: Haar или наблюдаемое появление.')
        if config.renderer.engine!='native':errors.append('По наблюдаемому персонажу пока поддерживается только Native.')
        if config.effects.zoom or config.effects.shake:errors.append('По наблюдаемому персонажу не поддерживает post-crop zoom/shake; настройки не изменены.')
        if config.banners.template!='one':errors.append('По наблюдаемому персонажу пока требуется один исходный кадр без составного макета.')
        if kind in ('plan','automatic','film_index') and (not config.automation.index_enabled or config.automation.visual_analyzer=='none' or not config.automation.visual_model):errors.append('Для выбора наблюдаемого появления нужны индекс фильма и явно выбранная VLM; экспорт сохранённого плана модель не вызывает.')
    if config.edits.face_tracking or config.edits.subject_tracking:
        try: import cv2
        except ImportError: errors.append('Для слежения за лицом установите дополнительный пакет Felinema [vision] либо используйте ручной crop')
    if config.effects.speed_ramp=='impact' and (config.source_volume>0 or config.mode=='faceless'): errors.append('Impact speed ramp требует source_volume=0 и недоступен для Faceless')
    if (config.effects.dynamic_accents or config.effects.flash) and not config.edits.drop.enabled: errors.append('Для динамических акцентов и вспышки включите DROP с явными маркерами')
    if config.edits.drop.enabled and config.edits.drop.beat_sync=='onsets' and not config.music_id and not(config.automation.auto_music and config.automation.music_asset_ids): errors.append('Для измеренных атак DROP выберите музыку либо BPM-сетку')
    if config.banners.ad.enabled and not config.banners.ad.asset_id: errors.append('Выберите рекламный материал')
    if config.banners.audio_source=='webcam' and not config.banners.webcam_id: errors.append('Выберите источник речи веб-камеры')
    if config.banners.template!='one' and not config.banners.gameplay_id: errors.append('Для этого шаблона выберите gameplay-видео')
    if config.banners.template=='reaction' and not config.banners.webcam_id: errors.append('Для трёх ярусов выберите видео веб-камеры')
    if config.mode=='autocut' and config.autocut.selection=='continuous':
        if config.hook.mode!='off' and (config.hook.duration_mode=='extend' or config.hook.format=='montage'):errors.append('Цельный AutoCut допускает только хук поверх начала; добавочный тизер требует монтажный режим')
        if config.banners.ad.enabled or config.effects.speed_ramp!='none' or any(c.speed!=1 or c.speed_curve for c in config.clips): errors.append('Непрерывный AutoCut требует обычную скорость и отсутствие рекламных вставок')
        if config.transition!='cut': warnings.append('Непрерывный AutoCut использует один исходный интервал; переходы не применяются')
    available_video_seconds=[]
    for clip in config.clips:
        try:
            asset=ctx.asset(clip.asset_id);meta=asset['metadata']
            if not meta.get('width'): errors.append(f'{asset["name"]}: source is not video/image')
            if config.edits.subject_tracking:
                from .film_subject_crop import validate_source_geometry
                validate_source_geometry(asset,ctx)
            if meta.get('color_transfer') in ('smpte2084','arib-std-b67'): errors.append(f'{asset["name"]}: HDR must be tone mapped to SDR before import')
            if clip.speed_curve and config.source_volume>0: errors.append('Нелинейная скорость требует явно отключённый исходный звук; речь не отключается автоматически')
            if not _image(asset):
                end=clip.end or meta.get('duration',0)
                if end<=clip.start or end>meta.get('duration',0)+.065: errors.append(f'{asset["name"]}: clip interval exceeds source duration')
                elif meta.get('type')=='video':available_video_seconds.append(end-clip.start)
        except Exception as exc: errors.append(str(exc))
    film_selection=config.mode in ('edits','autocut') and config.automation.index_enabled and config.automation.mode!='storyboard' and kind in ('automatic','plan','autocut','film_index')
    analysis_asr=film_selection and config.automation.transcript_required and not config.subtitles.cues and config.subtitles.source=='manual'
    if config.mode=='autocut' and film_selection:
        if kind!='film_index' and available_video_seconds:
            available=max(available_video_seconds) if config.autocut.selection=='continuous' else sum(available_video_seconds)
            if available<config.autocut.min_duration-.05:
                errors.append(f'Исходный материал короче минимума AutoCut: доступно {available:g} с, «Минимум, с» — {config.autocut.min_duration:g}. Уменьшите минимум или добавьте более длинный исходник.')
        has_transcript=bool(config.subtitles.cues) or config.subtitles.source in ('file','asr') or analysis_asr
        if not has_transcript:
            guidance=('Для отбора по речи откройте «Субтитры» → «Источник текста» и выберите файл SRT / ASS '
                      'с исходными таймкодами или локальное распознавание с установленной моделью. '
                      'Показ субтитров можно оставить выключенным.')
            needs_content=bool(config.autocut.topic.strip() or config.autocut.character.strip() or config.autocut.storyline.strip() or config.automation.planner!='local')
            if needs_content and config.automation.visual_analyzer=='none':
                errors.append('Для выбранного смыслового отбора нет расшифровки или визуальных наблюдений. '+guidance)
            else:
                warnings.append('Без расшифровки AutoCut использует целые измеренные сцены. Для видео без речи этого достаточно; содержание и завершённость истории не подтверждены. '+guidance)
        if config.subtitles.cues or config.subtitles.source=='file':
            if config.subtitles.cue_timing!='source':errors.append('Для AutoCut укажите исходные таймкоды расшифровки («Таймкоды текста» → «Исходное видео»).')
    if config.subtitles.enabled or config.subtitles.export or film_selection or kind=='transcribe':
        if config.subtitles.source=='file' and not config.subtitles.asset_id: errors.append('Импортируйте и выберите файл субтитров SRT/ASS')
        if config.subtitles.source=='asr' or analysis_asr or kind=='transcribe':
            if config.subtitles.provider!='local':
                if config.automation.execution_mode=='local': errors.append('Локальный профиль запрещает облачное ASR; выберите локальное распознавание либо hybrid/cloud')
                if not config.subtitles.approved: errors.append('Подтвердите расходы и передачу аудио для облачного ASR')
                if config.subtitles.provider!='openai': errors.append('Облачное ASR пока поддерживает OpenAI Whisper-1')
            else:
                path=Path(config.subtitles.model_path or '')
                if not config.subtitles.model_path or not all((path/x).is_file() for x in ('model.bin','config.json','tokenizer.json')): errors.append('Локальная ASR-модель отсутствует. Установите её в настройках, импортируйте SRT/ASS либо отключите распознавание')
        if config.subtitles.preset in ('word','karaoke') and config.subtitles.source=='manual' and any(not c.words for c in config.subtitles.cues): errors.append('Для word/karaoke требуются настоящие временные метки слов')
    references=[config.music_id,config.banners.webcam_id,config.banners.gameplay_id,config.banners.ad.asset_id if config.banners.ad.enabled else None,config.subtitles.font_asset,config.subtitles.asset_id,config.effects.lut_id,*[o.asset_id for o in config.overlays]]
    for asset_id in filter(None,references):
        try: ctx.asset(asset_id)
        except Exception as exc: errors.append(str(exc))
    if config.transition=='author_mask':
        try:
            from .mask_transitions import inspect_mask
            inspect_mask(config,ctx)
        except Exception as exc: errors.append(str(exc))
    from .overlay_layers import inspect_layer
    layer_width,layer_height=dimensions(config.resolution,config.format)
    for number,overlay in enumerate(config.overlays,1):
        if overlay.keyframes or overlay.role=='author_cutout':
            try: inspect_layer(overlay,ctx.asset(overlay.asset_id),layer_width,layer_height)
            except Exception as exc: errors.append(f'Слой {number}: {exc}')
    if config.mode=='faceless':
        f=config.faceless
        if f.script_mode!='manual' or f.image_mode!='own' or f.voice_mode not in ('own','none','flite'): errors.append('Faceless рендерит собственные сцены и озвучку офлайн. Генеративные истории доступны в Story')
        if f.voice_mode=='flite' and not _ffmpeg_has_filter(ffmpeg(),'flite'):errors.append('В этой сборке FFmpeg нет фильтра Flite. Для бесплатного системного голоса используйте Story/генеративный Faceless с eSpeak NG либо собственную озвучку.')
        if f.voice_mode=='flite' and f.language!='en': errors.append('Flite — демонстрационный английский голос; для русской речи используйте собственную озвучку или бесплатный Story с eSpeak NG')
        if f.voice_mode=='flite' and f.voice_id not in ('','slt','kal','awb','rms'):errors.append('Для Flite выберите голос slt, kal, awb или rms')
        if not f.scenes: errors.append('Добавьте сцены Faceless с изображением и длительностью')
        if f.voice_mode=='own' and not f.audio_id and not all(s.audio_id for s in f.scenes): errors.append('Выберите свою общую озвучку либо аудио каждой сцены')
        for scene in f.scenes:
            if not scene.image_id: errors.append('Для каждой сцены Faceless выберите изображение')
            else:
                try:
                    if not _image(ctx.asset(scene.image_id)): errors.append('Для сцены Faceless требуется статичное изображение')
                except Exception as exc: errors.append(str(exc))
            if f.voice_mode=='none' and scene.duration is None: errors.append('При отключённой озвучке укажите длительность каждой сцены')
    return {'ok':not errors,'errors':list(dict.fromkeys(errors)),'warnings':warnings}


def _fit(width,height,fit,crop=None):
    filters=[]
    if crop and (crop.x or crop.y or crop.w!=1 or crop.h!=1):
        filters.append(f'crop=trunc(iw*{crop.w}/2)*2:trunc(ih*{crop.h}/2)*2:iw*{crop.x}:ih*{crop.y}')
    if fit=='fill': filters += [f'scale={width}:{height}:force_original_aspect_ratio=increase',f'crop={width}:{height}']
    else: filters += [f'scale={width}:{height}:force_original_aspect_ratio=decrease',f'pad={width}:{height}:(ow-iw)/2:(oh-ih)/2:color=0x151716']
    return ','.join(filters)


def _atempo(speed):
    parts=[]
    while speed<.5: parts.append('atempo=0.5');speed/=.5
    while speed>2: parts.append('atempo=2');speed/=2
    parts.append(f'atempo={speed:.12g}');return ','.join(parts)


def _speed_expr(span):
    if not span.speed_curve: return f'(PTS-STARTPTS)/{span.speed:.12g}'
    length=span.src_out-span.src_in; expr='0'; parts=[]; offset=0.
    for a,b in zip(span.speed_curve,span.speed_curve[1:]):
        begin,end=a.at*length,b.at*length; v=a.speed*span.speed; v2=b.speed*span.speed; slope=(v2-v)/(end-begin)
        delta=f'(T-STARTT-{begin:.12g})'
        term=f'{offset:.12g}+{delta}/{v:.12g}' if abs(slope)<1e-12 else f'{offset:.12g}+log(({v:.12g}+{slope:.12g}*{delta})/{v:.12g})/{slope:.12g}'
        parts.append((end,term)); offset+= (end-begin)/v if abs(slope)<1e-12 else math.log(v2/v)/slope
    expr=parts[-1][1]
    for end,term in reversed(parts[:-1]): expr=f'if(lt(T-STARTT,{end:.12g}),{term},{expr})'
    return f'({expr})/TB'


def _effects(config,ctx,span,width,height):
    e=config.effects.model_copy(deep=True);filters=[]
    if e.dynamic_accents and not span.effect.startswith('accent'):
        e.zoom=e.shake=e.rgb_split=e.blur=e.glow=0;e.motion_blur=False
    if e.flash and span.effect=='accent-flash': filters.append("eq=brightness='0.7*exp(-30*t)':eval=frame")
    if e.zoom:
        # A zoom effect must move during the shot, not apply one fixed crop.
        # One output frame per input preserves the measured timeline/audio.
        frames=max(2,round((span.out_out-span.out_in)*config.fps))
        amount=f'{e.zoom}*pow(sin(PI*on/{frames-1}),2)'
        filters.append(f"zoompan=z='1+{amount}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d=1:s={width}x{height}:fps={config.fps}")
    if e.shake: filters.append(f'crop=trunc(iw*.96/2)*2:trunc(ih*.96/2)*2:x=(iw-ow)/2*(1+{e.shake}*sin(t*31)):y=(ih-oh)/2*(1+{e.shake}*sin(t*23))')
    if e.blur: filters.append(f'gblur=sigma={e.blur}')
    if e.rgb_split: filters.append(f'rgbashift=rh={round(e.rgb_split*8)}:bh={-round(e.rgb_split*8)}')
    if e.vignette: filters.append(f'vignette=angle={e.vignette*math.pi/4}')
    if e.grain: filters.append(f'noise=alls={round(e.grain*30)}:allf=t+u')
    if e.motion_blur: filters.append("tmix=frames=3:weights='1 2 1'")
    if e.lut_id: filters.append(f"lut3d=file='{_quote_filter(ctx.asset(e.lut_id)['path'])}'")
    if e.contrast!=1 or e.saturation!=1 or e.brightness: filters.append(f'eq=contrast={e.contrast}:saturation={e.saturation}:brightness={e.brightness}')
    return filters


def _render_span(config,span,output,ctx,width,height,preview=False,motion='none',scene_audio=None,subject_track=None):
    asset=ctx.asset(span.asset_id);duration=span.out_out-span.out_in; b=config.banners
    cmd=_base();filters=[];inputs=[]
    def add(source,start=0,loop=False):
        index=len(inputs);inputs.append(source)
        if _image(source): cmd.extend(['-loop','1','-framerate',str(config.fps)])
        elif loop: cmd.extend(['-stream_loop','-1'])
        if start: cmd.extend(['-ss',str(start)])
        cmd.extend(['-i',str(source['path'])]);return index
    add(asset,span.src_in)
    main_height=height if b.template=='one' else max(2,round(height*b.main_height/2)*2)
    webcam_height=max(2,round(height*b.webcam_height/2)*2) if b.template=='reaction' else 0
    tracked_filter=None
    if subject_track is not None:
        from .film_subject_crop import crop_filter
        tracked_filter=crop_filter(subject_track,width,main_height) if subject_track['status']=='tracked_local_geometry' else _fit(width,main_height,'fit',span.crop)
        ctx._face_tracks.append({'asset_id':span.asset_id,'source_start':span.src_in,'source_end':span.src_out,'method':'source_bound_local_geometry',**subject_track})
    elif config.edits.face_tracking and not _image(asset) and config.fit=='fill':
        from .analysis import face_track
        track=face_track(asset,Clip(asset_id=span.asset_id,start=span.src_in,end=span.src_out,crop=span.crop),width/main_height,config.edits.face_target_x,ctx)
        ctx._face_tracks.append({'asset_id':span.asset_id,'source_start':span.src_in,'source_end':span.src_out,**track})
        points=track['points'];expression=str(points[0][1])
        for (ta,xa),(tb,xb) in zip(points,points[1:]): expression+=f'+({xb-xa})*clip((t-{ta})/{tb-ta},0,1)'
        roi=span.crop
        tracked_filter=f"crop=trunc(iw*{roi.w}/2)*2:trunc(ih*{roi.h}/2)*2:iw*{roi.x}:ih*{roi.y},crop=trunc(iw*{track['crop_width_ratio']}/2)*2:trunc(ih*{track['crop_height_ratio']}/2)*2:x='iw*({expression})':y=(ih-oh)/2,scale={width}:{main_height}"
    video=[tracked_filter or _fit(width,main_height,config.fit,span.crop),f"setpts='{_speed_expr(span)}'",f'fps={config.fps}']
    if _image(asset) and motion!='none':
        frames=max(1,round(duration*config.fps))
        zoom="1+0.08*on/"+str(frames) if motion=='zoom_in' else "1.08-0.08*on/"+str(frames)
        x='iw/2-iw/zoom/2';y='ih/2-ih/zoom/2'
        if motion=='pan': zoom='1.08';x=f'(iw-iw/zoom)*on/{frames}'
        video.append(f"zoompan=z='{zoom}':x='{x}':y='{y}':d=1:s={width}x{main_height}:fps={config.fps}")
    video+=_effects(config,ctx,span,width,main_height)
    video+=[f'scale={width}:{main_height}','setsar=1','format=yuv420p','settb=AVTB',f'trim=duration={duration}']
    if config.effects.glow and (not config.effects.dynamic_accents or span.effect.startswith('accent')):
        filters.append('[0:v]'+','.join(video)+'[pre_glow]')
        filters.append('[pre_glow]split=2[sharp][soft]')
        filters.append('[soft]gblur=sigma=12[blurred]')
        filters.append(f'[sharp][blurred]blend=all_mode=screen:all_opacity={config.effects.glow}[main]')
    else: filters.append('[0:v]'+','.join(video)+'[main]')
    visual='main';speech_index=0
    if b.template=='reaction' or b.audio_source=='webcam':
        webcam=ctx.asset(b.webcam_id);begin=span.src_in+b.webcam_offset;end=span.src_out+b.webcam_offset
        if begin<0 or end>webcam['metadata']['duration']+.02: raise ValueError('Смещение веб-камеры выводит синхронный интервал за пределы файла')
        wi=add(webcam,begin);speech_index=wi if b.audio_source=='webcam' else 0
        if b.template=='reaction':
            filters.append(f'[{wi}:v]setpts=PTS-STARTPTS,'+f"setpts='{_speed_expr(span)}',"+_fit(width,webcam_height,config.fit,b.webcam_crop)+f',fps={config.fps},setsar=1,format=yuv420p,settb=AVTB,trim=duration={duration}[webcam]')
    gi=None
    if b.template!='one':
        gameplay=ctx.asset(b.gameplay_id)
        if _image(gameplay) or not gameplay['metadata'].get('width'): raise ValueError('Для gameplay требуется видео')
        if b.gameplay_start>=gameplay['metadata']['duration']: raise ValueError('Начало gameplay находится после конца файла')
        gi=add(gameplay,(b.gameplay_start+span.out_in)%gameplay['metadata']['duration'],True)
        game_height=height-main_height-webcam_height
        filters.append(f'[{gi}:v]setpts=PTS-STARTPTS,'+_fit(width,game_height,config.fit)+f',fps={config.fps},setsar=1,format=yuv420p,settb=AVTB,trim=duration={duration}[game]')
        filters.append(('[webcam][main][game]vstack=inputs=3' if b.template=='reaction' else '[main][game]vstack=inputs=2')+'[layout]');visual='layout'
    if scene_audio:
        speech_index=add(scene_audio);audio_speed=1
    else: audio_speed=span.speed
    if inputs[speech_index]['metadata'].get('has_audio') and config.source_volume>0 and b.audio_source!='none':
        filters.append(f'[{speech_index}:a]asetpts=PTS-STARTPTS,{_atempo(audio_speed)},volume={config.source_volume},aresample=48000,aformat=channel_layouts=stereo,apad,atrim=duration={duration}[speech]')
    else: filters.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={duration}[speech]')
    audio='speech'
    if gi is not None and b.gameplay_volume>0 and inputs[gi]['metadata'].get('has_audio') and not (b.ad.enabled and b.ad.gameplay=='continue'):
        filters.append(f'[{gi}:a]asetpts=PTS-STARTPTS,volume={b.gameplay_volume},aresample=48000,aformat=channel_layouts=stereo,apad,atrim=duration={duration}[ga]')
        filters.append('[speech][ga]amix=inputs=2:duration=first:normalize=0[mix]');audio='mix'
    cmd+=['-filter_complex',';'.join(filters),'-map',f'[{visual}]','-map',f'[{audio}]','-t',str(duration),*_codec(config,preview),str(output)]
    _run(ctx,cmd,config)


def _concat(paths,spans,config,output,ctx,preview=False):
    if len(paths)==1: shutil.copyfile(paths[0],output);return
    if config.transition=='author_mask':
        from .mask_transitions import compose
        compose(config,paths,spans,output,ctx,preview,_base(),_codec(config,preview))
        return
    if config.transition=='cut':
        manifest=output.parent/'concat.txt'
        manifest.write_text(''.join("file '"+str(p.resolve()).replace("'","'\\''")+"'\n" for p in paths),encoding='utf-8')
        _run(ctx,_base()+['-f','concat','-safe','0','-i',str(manifest),'-c','copy','-movflags','+faststart',str(output)],config)
    else:
        cmd=_base()
        for path in paths: cmd+=['-i',str(path)]
        filters=[]
        for i in range(len(paths)): filters.append(f'[{i}:v]settb=AVTB,setpts=PTS-STARTPTS,fps={config.fps}[v{i}];[{i}:a]atrim=duration={spans[i].out_out-spans[i].out_in},asetpts=PTS-STARTPTS[a{i}]')
        v='v0';a='a0'
        for i in range(1,len(paths)):
            overlap=spans[i-1].out_out-spans[i].out_in
            if overlap>.5/config.fps:
                filters.append(f'[{v}][v{i}]xfade=transition={config.transition}:duration={overlap}:offset={spans[i].out_in}[x{i}]')
                filters.append(f'[{a}][a{i}]acrossfade=d={overlap}[s{i}]')
            else:
                filters.append(f'[{v}][v{i}]concat=n=2:v=1:a=0[x{i}]')
                filters.append(f'[{a}][a{i}]concat=n=2:v=0:a=1[s{i}]')
            v=f'x{i}';a=f's{i}'
        _run(ctx,cmd+['-filter_complex',';'.join(filters),'-map',f'[{v}]','-map',f'[{a}]',*_codec(config,preview),str(output)],config)


def _restore_drop_audio(config,base,original_timeline,output,ctx):
    """Encode original contiguous speech once, avoiding AAC seams at every beat."""
    cmd=_base()+['-i',str(base)];filters=[];labels=[];index=1
    b=config.banners
    for i,span in enumerate(original_timeline.spans):
        duration=span.out_out-span.out_in
        asset=ctx.asset(b.webcam_id if b.audio_source=='webcam' else span.asset_id)
        start=span.src_in+(b.webcam_offset if b.audio_source=='webcam' else 0)
        if asset['metadata'].get('has_audio') and config.source_volume>0 and b.audio_source!='none':
            cmd+=['-ss',str(start),'-i',str(asset['path'])]
            filters.append(f'[{index}:a]asetpts=PTS-STARTPTS,{_atempo(span.speed)},volume={config.source_volume},aresample=48000,aformat=channel_layouts=stereo,apad,atrim=duration={duration}[sa{i}]');index+=1
        else:filters.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={duration}[sa{i}]')
        labels.append(f'[sa{i}]')
    audio='sa0'
    for i in range(1,len(labels)):
        overlap=original_timeline.spans[i-1].out_out-original_timeline.spans[i].out_in
        if overlap>.5/config.fps:filters.append(f'[{audio}][sa{i}]acrossfade=d={overlap}[speech{i}]')
        else:filters.append(f'[{audio}][sa{i}]concat=n=2:v=0:a=1[speech{i}]')
        audio=f'speech{i}'
    if b.template!='one' and b.gameplay_volume>0 and not(b.ad.enabled and b.ad.gameplay=='continue'):
        game=ctx.asset(b.gameplay_id)
        if game['metadata'].get('has_audio'):
            cmd+=['-stream_loop','-1','-ss',str(b.gameplay_start),'-i',str(game['path'])]
            filters.append(f'[{index}:a]asetpts=PTS-STARTPTS,volume={b.gameplay_volume},aresample=48000,aformat=channel_layouts=stereo,atrim=duration={original_timeline.content_duration}[gameaudio]')
            filters.append('[speech][gameaudio]amix=inputs=2:normalize=0:duration=first[all_audio]');audio='all_audio'
    cmd+=['-filter_complex',';'.join(filters),'-map','0:v','-map',f'[{audio}]','-c:v','copy','-c:a','aac','-b:a','192k','-ar','48000','-ac','2','-t',str(original_timeline.content_duration),str(output)]
    _run(ctx,cmd,config)


def _ad_insert(config,base,timeline,output,ctx,preview,width,height):
    ad=config.banners.ad; duration=timeline.ad_duration; at=timeline.ad_start
    asset=ctx.asset(ad.asset_id); cmd=_base()+['-i',str(base)]
    if _image(asset): cmd+=['-loop','1','-framerate',str(config.fps)]
    cmd+=['-ss',str(ad.source_start),'-i',str(asset['path'])]
    w=max(2,round(width*ad.width/2)*2)
    graph=[f'[0:v]split=3[beforev][holdv][afterv]',f'[0:a]asplit=2[beforea][aftera]']
    graph += [f'[beforev]trim=end={at},setpts=PTS-STARTPTS[bv]',f'[beforea]atrim=end={at},asetpts=PTS-STARTPTS[ba]',f'[afterv]trim=start={at},setpts=PTS-STARTPTS[ev]',f'[aftera]atrim=start={at},asetpts=PTS-STARTPTS[ea]']
    hold=max(0,at-1/config.fps)
    graph += [f'[holdv]trim=start={hold}:end={hold+1/config.fps},setpts=PTS-STARTPTS,tpad=stop_mode=clone:stop_duration={duration},trim=duration={duration}[hold]',f'[1:v]setpts=PTS-STARTPTS,scale={w}:-2,setsar=1,fps={config.fps}[advert]',f'[hold][advert]overlay=x={round(width*ad.x)}:y={round(height*ad.y)}:shortest=1,trim=duration={duration}[av]']
    if asset['metadata'].get('has_audio'): graph += [f'[1:a]asetpts=PTS-STARTPTS,volume={ad.volume},aresample=48000,aformat=channel_layouts=stereo,apad,atrim=duration={duration}[aa]']
    else: graph += [f'anullsrc=r=48000:cl=stereo,atrim=duration={duration}[aa]']
    concat=[]
    if at>0: concat+=['[bv][ba]']
    else: graph+=['[bv]nullsink','[ba]anullsink']
    concat+=['[av][aa]']
    if at<timeline.content_duration: concat+=['[ev][ea]']
    else: graph+=['[ev]nullsink','[ea]anullsink']
    graph+=[''.join(concat)+f'concat=n={len(concat)}:v=1:a=1[v][a]']
    _run(ctx,cmd+['-filter_complex',';'.join(graph),'-map','[v]','-map','[a]','-t',str(timeline.final_duration),*_codec(config,preview),str(output)],config)


def _finish(config,base,output,ctx,timeline,width,height,preview,voice=None,hook_voice=None,hook_parameters=None):
    cmd=_base()+['-i',str(base)]; filters=[];v='0:v';a='0:a';index=1
    has_visual=False
    b=config.banners
    if b.ad.enabled and b.ad.gameplay=='continue' and b.template!='one':
        gameplay=ctx.asset(b.gameplay_id); game_index=index
        start=b.gameplay_start%gameplay['metadata']['duration']
        cmd+=['-stream_loop','-1','-ss',str(start),'-i',str(gameplay['path'])];index+=1
        game_height=height-round(height*b.main_height/2)*2-(round(height*b.webcam_height/2)*2 if b.template=='reaction' else 0)
        filters.append(f'[{game_index}:v]setpts=PTS-STARTPTS,'+_fit(width,game_height,config.fit)+f',fps={config.fps},setsar=1[continuous_game]')
        filters.append(f'[{v}][continuous_game]overlay=0:{height-game_height}:shortest=1[continuous_layout]');v='continuous_layout';has_visual=True
        if b.gameplay_volume>0 and gameplay['metadata'].get('has_audio'):
            filters.append(f'[{game_index}:a]asetpts=PTS-STARTPTS,volume={b.gameplay_volume},aresample=48000,aformat=channel_layouts=stereo,atrim=duration={timeline.final_duration}[continuous_ga]')
            filters.append(f'[{a}][continuous_ga]amix=inputs=2:normalize=0:duration=first[continuous_audio]');a='continuous_audio'
        # Restore the advertisement above the new bottom layer during its actual interval.
        advert=ctx.asset(b.ad.asset_id)
        if _image(advert):cmd+=['-loop','1','-framerate',str(config.fps)]
        cmd+=['-ss',str(b.ad.source_start),'-i',str(advert['path'])]
        filters.append(f'[{index}:v]setpts=PTS-STARTPTS+{timeline.ad_start}/TB,scale={max(2,round(width*b.ad.width/2)*2)}:-2,setsar=1[continued_ad]');index+=1
        filters.append(f"[{v}][continued_ad]overlay={round(width*b.ad.x)}:{round(height*b.ad.y)}:enable='between(t,{timeline.ad_start},{timeline.ad_start+timeline.ad_duration})':eof_action=pass[continued_ad_layout]");v='continued_ad_layout'
    from .overlay_layers import inspect_layer
    layer_reports=[]
    for i,overlay in enumerate(config.overlays):
        if overlay.keyframes or overlay.role=='author_cutout':
            layer_reports.append({'index':i,'asset_id':overlay.asset_id,
                                  **inspect_layer(overlay,ctx.asset(overlay.asset_id),width,height)})
    if layer_reports:
        atomic_json(output.parent/'overlay-layers.json',{'layers':layer_reports})
    else:
        (output.parent/'overlay-layers.json').unlink(missing_ok=True)
    def compose_layers(order):
        nonlocal v,index,has_visual,cmd
        for i,overlay in enumerate(config.overlays):
            if overlay.compositing!=order: continue
            label=f'ov{i}'
            if overlay.asset_id:
                asset=ctx.asset(overlay.asset_id)
                if _image(asset): cmd+=['-loop','1','-framerate',str(config.fps)]
                else: cmd+=['-stream_loop','-1']
                cmd+=['-i',str(asset['path'])]
                if overlay.keyframes:
                    from .overlay_layers import image_filter,placement_filter
                    filters.append(image_filter(overlay,index,f'layer{i}',width,config.fps))
                    filters.append(placement_filter(overlay,v,f'layer{i}',label,width,height))
                else:
                    filters.append(f'[{index}:v]setpts=PTS-STARTPTS+{overlay.start}/TB,scale={max(2,round(width*overlay.width/2)*2)}:-2,format=rgba,colorchannelmixer=aa={overlay.opacity}[layer{i}]')
                    filters.append(f'[{v}][layer{i}]overlay=x={round(width*overlay.x)}:y={round(height*overlay.y)}:enable=\'between(t,{overlay.start},{overlay.end})\':eof_action=pass[{label}]')
                index+=1
            elif overlay.text:
                from .subtitles import measure_font,_wrap,fallback_font
                font_size=max(8,round(overlay.font_size*min(width,height)/1080));font=measure_font(fallback_font(overlay.text),font_size)
                wrapped='\n'.join(line for paragraph in overlay.text.splitlines() for line in _wrap(paragraph,font,max(20,width*overlay.width-16)))
                textfile=output.parent/f'overlay-{i}.txt';textfile.write_text(wrapped,encoding='utf-8')
                alpha='1';pos_y=str(round(height*overlay.y))
                if overlay.animation!='none':alpha=f'min(1,max(0,(t-{overlay.start})/.15))*min(1,max(0,({overlay.end}-t)/.15))'
                if overlay.animation=='pop':pos_y+=f'+{round(12*overlay.animation_intensity*height/1080)}*exp(-10*(t-{overlay.start}))'
                filters.append(f"[{v}]drawtext=textfile='{_quote_filter(textfile)}':fontfile='{_quote_filter(font.path)}':expansion=none:fontsize={font_size}:fontcolor={overlay.color}@{overlay.opacity}:alpha='{alpha}':x={round(width*overlay.x)}:y='{pos_y}':box={int(overlay.background)}:boxcolor={overlay.background_color}@{overlay.opacity}:boxborderw=8:enable='between(t,{overlay.start},{overlay.end})'[{label}]")
            else: continue
            v=label;has_visual=True
    compose_layers('before_subtitles')
    if config.subtitles.enabled and timeline.cues:
        from .paths import resource_root
        font_bundle=getattr(ctx,'_subtitle_font_bundle',None)
        fonts_dir=font_bundle.directory if font_bundle else resource_root()/'assets/fonts'
        filters.append(f"[{v}]ass=filename='{_quote_filter(output.parent/'captions.ass')}':fontsdir='{_quote_filter(fonts_dir)}'[captions]");v='captions';has_visual=True
    compose_layers('after_subtitles')
    if voice:
        cmd+=['-i',str(voice['path'])];filters.append(f'[{index}:a]asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo,volume={config.source_volume}[voice]');a='voice';index+=1
    if hook_parameters:
        factor=hook_parameters['source_volume']/config.source_volume if config.source_volume else 0
        if hook_voice:factor*=.15
        filters.append(f"[{a}]volume='if(lt(t,{hook_parameters['duration']}),{factor},1)':eval=frame[hookduck]");a='hookduck'
    if hook_voice:
        cmd+=['-i',str(hook_voice['path'])]
        filters.append(f'[{index}:a]asetpts=PTS-STARTPTS,aresample=48000,aformat=channel_layouts=stereo[hookvoice]')
        filters.append(f'[{a}][hookvoice]amix=inputs=2:normalize=0:duration=first[hookmixed]');a='hookmixed';index+=1
    if config.music_id:
        music=ctx.asset(config.music_id)
        if not music['metadata'].get('has_audio'): raise ValueError('В музыкальном файле отсутствует аудиодорожка')
        cmd+=['-stream_loop','-1','-i',str(music['path'])]
        music_volume=str(config.music_volume) if not hook_parameters else f"'if(lt(t,{hook_parameters['duration']}),{hook_parameters['music_volume']},{config.music_volume})':eval=frame"
        filters.append(f'[{index}:a]asetpts=PTS-STARTPTS,volume={music_volume},aresample=48000,aformat=channel_layouts=stereo,atrim=duration={timeline.content_duration},afade=t=in:d=0.08,afade=t=out:st={max(0,timeline.content_duration-.15)}:d=0.15[musicsource]')
        if timeline.ad_start is not None:
            at=timeline.ad_start;dur=timeline.ad_duration
            filters.append('[musicsource]asplit=2[mb][me]')
            filters.append(f'[mb]atrim=end={at},asetpts=PTS-STARTPTS[musicbefore]')
            filters.append(f'[me]atrim=start={at},asetpts=PTS-STARTPTS[musicend]')
            filters.append(f'anullsrc=r=48000:cl=stereo,atrim=duration={dur}[musicpause]')
            joins=[]
            if at>0: joins.append('[musicbefore]')
            else: filters.append('[musicbefore]anullsink')
            joins.append('[musicpause]')
            if at<timeline.content_duration: joins.append('[musicend]')
            else: filters.append('[musicend]anullsink')
            filters.append(''.join(joins)+f'concat=n={len(joins)}:v=0:a=1[music]')
        else: filters.append('[musicsource]anull[music]')
        if config.ducking:
            filters.append(f'[{a}]asplit=2[voiceout][sidechain]');filters.append('[music][sidechain]sidechaincompress=threshold=0.03:ratio=8:attack=20:release=400[ducked]');filters.append('[voiceout][ducked]amix=inputs=2:duration=first:normalize=0[mix]')
        else: filters.append(f'[{a}][music]amix=inputs=2:duration=first:normalize=0[mix]')
        a='mix'
    if config.normalize:
        filters.append(f'[{a}]loudnorm=I=-16:TP=-1.5:LRA=11,alimiter=limit=0.95[normalized]');a='normalized'
    if filters: cmd+=['-filter_complex',';'.join(filters)]
    cmd+=['-map',f'[{v}]' if ':' not in v else v,'-map',f'[{a}]' if ':' not in a else a,'-t',str(timeline.final_duration)]
    if has_visual: cmd+=_codec(config,preview)
    else: cmd+=['-c:v','copy','-c:a','aac','-b:a','192k','-ar','48000','-ac','2','-movflags','+faststart']
    _run(ctx,cmd+[str(output)],config)
    return has_visual


def _faceless(config,ctx):
    f=config.faceless;scene_audio={};motions={};clips=[];cues=[];voice=None;warnings=[]
    if f.voice_mode=='own' and f.audio_id: voice=ctx.asset(f.audio_id)
    if voice and not voice['metadata'].get('has_audio'): raise ValueError('В файле озвучки отсутствует аудиодорожка')
    total_voice=float(voice['metadata']['duration']) if voice else None
    if f.script.strip() and not any(scene.text.strip() for scene in f.scenes):
        import re
        chunks=[c for c in re.split(r'(?<=[.!?])\s+|\n\s*\n',f.script.strip()) if c.strip()]
        for index,scene in enumerate(f.scenes):
            begin=index*len(chunks)//len(f.scenes);end=(index+1)*len(chunks)//len(f.scenes)
            scene.text=' '.join(chunks[begin:end])
    weights=sum(max(1,len(s.text)) for s in f.scenes)
    cursor=0.
    for i,scene in enumerate(f.scenes):
        audio=ctx.asset(scene.audio_id) if f.voice_mode=='own' and scene.audio_id and not voice else None
        if f.voice_mode=='flite':
            if not scene.text.strip():raise ValueError('Для Flite укажите текст каждой сцены или заполните сценарий')
            cache=Path(ctx.data_dir)/'cache'/'faceless-voice';cache.mkdir(parents=True,exist_ok=True)
            voice_name=f.voice_id or 'slt'
            key=hashlib.sha256(json.dumps({'text':scene.text,'voice':voice_name,'engine':'flite-v1'},sort_keys=True).encode()).hexdigest()
            wave=cache/(key+'.wav')
            if not wave.is_file():
                textfile=cache/(key+'.txt');textfile.write_text(scene.text,encoding='utf-8')
                partial=cache/(key+'.partial.wav')
                ctx.run([ffmpeg(),'-hide_banner','-nostdin','-y','-f','lavfi','-i',f"flite=textfile='{_quote_filter(textfile)}':voice={voice_name}",'-ar','48000','-ac','2','-c:a','pcm_s16le',str(partial)])
                probe(partial);os.replace(partial,wave)
            audio={'id':'flite-'+key,'name':'Flite '+voice_name,'path':str(wave),'hash':key,'metadata':probe(wave)}
            warnings.append('Озвучка Flite: локальный демонстрационный английский голос, не русская нейросетевая TTS.')
        duration=scene.duration
        if audio:
            if not audio['metadata'].get('has_audio'): raise ValueError('В озвучке сцены отсутствует аудиодорожка')
            measured=float(audio['metadata']['duration'])
            if duration is not None and abs(duration-measured)>max(1/config.fps,.065): raise ValueError(f'Scene {i+1}: narration {measured:.3f}s conflicts with duration {duration:.3f}s')
            duration=measured;scene_audio[i]=audio
        if duration is None and total_voice:
            duration=total_voice*max(1,len(scene.text))/weights
            warnings.append('Длительности сцен распределены по длине текста; это приблизительная визуальная синхронизация, не word alignment.')
        if duration is None: raise ValueError('Укажите длительности сцен либо добавьте озвучку')
        clips.append(Clip(asset_id=scene.image_id,end=duration));motions[i]=scene.motion
        if scene.text: cues.append(Cue(start=cursor,end=cursor+duration,text=scene.text))
        cursor+=duration
    if total_voice is not None and abs(cursor-total_voice)>max(1/config.fps,.065): raise ValueError(f'Scenes total {cursor:.3f}s does not match narration {total_voice:.3f}s. Use fit_audio with unspecified scene durations or correct the timing; speech will not be cut')
    if f.duration_mode=='exact' and abs(cursor-f.target_duration)>(1/config.fps if f.strict else max(1/config.fps,f.tolerance)):
        raise ValueError(f'Exact duration {f.target_duration:.3f}s conflicts with material duration {cursor:.3f}s. Select fit_audio or adjust the scenes')
    config.clips=clips
    if config.transition!='cut': warnings.append('Faceless uses cut transitions to preserve scene/narration timing.');config.transition='cut'
    if config.subtitles.source=='manual' and not config.subtitles.cues:
        config.subtitles.cues=cues;config.subtitles.cue_timing='timeline'
    return motions,scene_audio,voice,list(dict.fromkeys(warnings))


def _render(config,output_dir,ctx,kind,plan=None):
    started=time.monotonic();preview=kind=='preview';warnings=[];motions={};scene_audio={};voice=None;hook_manifest=None;hook_voice=None;stage_times={}
    ctx._face_tracks=[];ctx._pause_asr_used=False;ctx._pause_observations=[]
    config=prepared_config(config,kind)
    if config.mode=='faceless': motions,scene_audio,voice,warnings=_faceless(config,ctx)
    if plan is not None:
        if not isinstance(plan,dict) or plan.get('version')!=1 or not plan.get('clips'): raise ValueError('Требуется непустой монтажный план версии 1')
        config.clips=[Clip.model_validate(c) for c in plan['clips']];warnings+=plan.get('warnings',[])
    if config.transition=='author_mask':
        from .mask_transitions import inspect_mask
        inspect_mask(config,ctx)
    execution=getattr(ctx,'execution_context',{})
    if config.mode in ('edits','autocut') and execution.get('autotube_episode_id') and execution.get('channel_id'):
        from autotube.source_pool import reserve_channel_source_clips
        reserve_channel_source_clips(ctx.data_dir,execution['autotube_episode_id'],execution['channel_id'],[c.model_dump() for c in config.clips],allow_reuse=execution.get('media_reuse_policy')=='allow_reviewed_reuse')
    if config.hook.mode!='off':
        from .hooks import apply_editor_hook
        config,plan,hook_manifest=apply_editor_hook(config,plan,ctx,output_dir)
        warnings+=hook_manifest['warnings']
        from .hooks import synthesize_hook_voice
        from .models import HookConfig
        output_dir.mkdir(parents=True,exist_ok=True)
        hook_voice=synthesize_hook_voice(HookConfig.model_validate(hook_manifest['render_parameters']),hook_manifest['selected'],output_dir,ctx,config.subtitles.language)
    if config.edits.remove_pauses and not (config.mode=='autocut' and config.autocut.selection=='continuous'):
        pause_started=time.monotonic();config.clips=remove_word_pauses(config,ctx);stage_times['pause_removal']=time.monotonic()-pause_started
    if config.effects.speed_ramp=='impact':
        from .models import SpeedPoint
        for clip in config.clips:
            if clip.speed_curve: continue
            points=[SpeedPoint(at=t,speed=v) for t,v in [(0,1),(.25,1.6),(.5,.55),(.7,.8),(1,1.2)]]
            sample=Clip(asset_id=clip.asset_id,speed_curve=points)
            factor=elapsed(sample,1,1)
            clip.speed_curve=[SpeedPoint(at=p.at,speed=p.speed*factor) for p in points]
            Clip.model_validate(clip.model_dump())

    timeline=build_timeline(config,ctx.asset)
    mask_report=None
    if config.transition=='author_mask':
        from .mask_transitions import guarded_overlaps
        mask_report=guarded_overlaps(config,timeline,ctx)
    if kind=='automatic' and plan and plan.get('candidate'):
        from .film_index import _settings
        _,target,minimum,maximum,_=_settings(config)
        content_seconds=timeline.content_duration-(hook_manifest.get('duration_delta',0) if hook_manifest else 0)
        if not minimum-.1<=content_seconds<=maximum+.1:raise ValueError(f'После удаления пауз/монтажа длительность {content_seconds:.2f} с вышла за выбранный диапазон {minimum:.2f}–{maximum:.2f} с. Готовые другие фрагменты сохранены.')
    width,height=dimensions(360 if preview else config.resolution,config.format)
    if config.subtitles.enabled or config.subtitles.export or (config.edits.drop.enabled and config.edits.drop.preserve_speech and (config.subtitles.cues or config.subtitles.source in ('asr','file'))):
        s=config.subtitles
        if s.source=='file': cues=parse_subtitles(Path(ctx.asset(s.asset_id)['path']))
        elif s.source=='asr':
            cues=[]
            for selected_asset in dict.fromkeys(span.asset_id for span in timeline.spans):
                speech_asset=config.banners.webcam_id if config.banners.audio_source=='webcam' else selected_asset
                if not ctx.asset(speech_asset)['metadata'].get('has_audio'):continue
                found=transcribe_asset(s,ctx,speech_asset)
                if speech_asset!=selected_asset:
                    offset=config.banners.webcam_offset
                    found=[c.model_copy(update={'start':c.start-offset,'end':c.end-offset,'words':[w.model_copy(update={'start':w.start-offset,'end':w.end-offset}) for w in c.words]}) for c in found if c.start>=offset]
                cues+=remap_cues(found,timeline,'source',selected_asset)
            s.cue_timing='final'
        else: cues=s.cues
        timeline.cues=remap_cues(cues,timeline,s.cue_timing,s.cue_asset_id)
        if s.cue_timing=='source' and s.cue_asset_id is None and len(set(c.asset_id for c in config.clips))>1: raise ValueError('Для субтитров по исходной шкале нескольких файлов укажите cue_asset_id')
    if config.edits.drop.enabled and config.edits.drop.preserve_speech and config.source_volume>0 and not any(c.words for c in timeline.cues):warnings.append('Для DROP нет временных меток слов: сохранение границ речи требует ручной проверки.')
    timeline.warnings=warnings
    original_timeline=timeline.model_copy(deep=True)
    if config.edits.drop.enabled: timeline=apply_drop(timeline,config,ctx)
    output_dir.mkdir(parents=True,exist_ok=True);atomic_json(output_dir/'timeline.json',timeline.model_dump())
    files=['timeline.json'];captions=[]
    if mask_report:
        atomic_json(output_dir/'mask-transitions.json',mask_report);files.append('mask-transitions.json')
    else:
        (output_dir/'mask-transitions.json').unlink(missing_ok=True)
    if hook_manifest:
        atomic_json(output_dir/'hook.json',hook_manifest);files+=['hook.json']+hook_manifest.get('files',[])
        if hook_voice:files.append('hook-voice.wav')
    if timeline.drop_plan:
        atomic_json(output_dir/'drop_plan.json',{'bpm':config.edits.drop.bpm,'phase':config.edits.drop.phase,'markers':timeline.drop_plan,'note':'Source order and total duration preserved; accents do not invent new scenes'})
        files.append('drop_plan.json')
    if config.subtitles.enabled or config.subtitles.export:
        caption_started=time.monotonic();captions=write_subtitles(timeline.cues,config.subtitles,output_dir,width,height,selection_context={**ctx.execution_context,'mode':config.mode},font_bundle=getattr(ctx,'_subtitle_font_bundle',None));files+=captions;stage_times['subtitles']=time.monotonic()-caption_started
    cache_dir=Path(ctx.data_dir)/'cache'/'editor';cache_dir.mkdir(parents=True,exist_ok=True)
    paths=[];cache_hits=0;stages=[]
    for i,span in enumerate(timeline.spans):
        ctx.check_cancel();ctx.progress(i/max(1,len(timeline.spans)), 'segments',f'Клип {i+1}/{len(timeline.spans)}')
        asset=ctx.asset(span.asset_id)
        key_data={'version':VERSION,'effect_recipe_version':2,'span':span.model_dump(),'asset':asset.get('hash',str(asset['path'])),'width':width,'height':height,'fps':config.fps,'quality':config.quality,'preview':preview,'effects':config.effects.model_dump(),'banners':config.banners.model_dump(),'source_volume':config.source_volume,'fit':config.fit,'face_tracking':config.edits.face_tracking,'face_target_x':config.edits.face_target_x,'motion':motions.get(i),'audio':scene_audio.get(i,{}).get('hash')}
        subject_track=None
        if config.edits.subject_tracking:
            from .film_subject_crop import resolve,track,digest
            resolved=resolve(asset,span,config,plan,ctx)
            subject_track=track(asset,span,config,resolved,ctx,width/height) if config.fit=='fill' else {**resolved,'status':'full_context','reason':'contain_selected','detected':False}
            key_data['subject_crop']=digest(subject_track)
        # Every secondary resource participates in the cache key.
        for key in ('webcam_id','gameplay_id'):
            identifier=getattr(config.banners,key)
            if identifier: key_data[key]=ctx.asset(identifier).get('hash',identifier)
        if config.effects.lut_id: key_data['lut_hash']=ctx.asset(config.effects.lut_id).get('hash')
        key=hashlib.sha256(json.dumps(key_data,sort_keys=True).encode()).hexdigest();cached=cache_dir/(key+'.mp4')
        marker=cache_dir/(key+'.json')
        if cached.is_file() and marker.is_file():
            try:
                info=probe(cached)
                if info.get('width')!=width or info.get('height')!=height: raise ValueError('Stale cache')
                saved=json.loads(marker.read_text(encoding='utf-8'))
                if subject_track is not None:
                    from .film_observations import file_hash
                    if saved.get('video_sha256')!=file_hash(cached) or saved.get('subject_trace_digest')!=digest(subject_track):raise ValueError('Changed subject render cache')
                    ctx._face_tracks.append({'asset_id':span.asset_id,'source_start':span.src_in,'source_end':span.src_out,'method':'source_bound_local_geometry',**subject_track})
                else:ctx._face_tracks+=saved.get('face_tracks',[])
                cache_hits+=1
            except Exception: cached.unlink(missing_ok=True);marker.unlink(missing_ok=True)
        if not cached.is_file() or not marker.is_file():
            stage_start=time.monotonic();face_count=len(ctx._face_tracks);partial=cache_dir/(key+'.partial.mp4')
            _render_span(config,span,partial,ctx,width,height,preview,motions.get(i,'none'),scene_audio.get(i),subject_track)
            verify_video(partial,ctx=ctx);os.replace(partial,cached)
            saved={'version':VERSION,'duration':span.out_out-span.out_in,'face_tracks':ctx._face_tracks[face_count:]}
            if subject_track is not None:
                from .film_observations import file_hash
                saved.update(video_sha256=file_hash(cached),subject_trace_digest=digest(subject_track))
            atomic_json(marker,saved)
            stages.append({'stage':f'segment-{i+1}','seconds':time.monotonic()-stage_start,'video_reencoded':True})
        if subject_track is not None:
            from .film_observations import file_hash
            if file_hash(asset['path'])!=subject_track['source_sha256']:raise ValueError('Исходный фильм изменился во время кадрирования.')
        paths.append(cached)
    if not paths: raise ValueError('Монтажный таймлайн пуст')
    ctx.progress(0,'compose','Сборка таймлайна')
    compose_started=time.monotonic();base=output_dir/'timeline-base.mp4';_concat(paths,timeline.spans,config,base,ctx,preview);stage_times['transitions']=time.monotonic()-compose_started
    if config.edits.drop.enabled:
        restored=output_dir/'timeline-drop-audio.mp4';_restore_drop_audio(config,base,original_timeline,restored,ctx);base=restored
    if config.banners.ad.enabled:
        ad_base=output_dir/'timeline-ad.mp4';_ad_insert(config,base,timeline,ad_base,ctx,preview,width,height);base=ad_base
    ctx.progress(0,'finish','Оформление, субтитры и звук')
    finish_started=time.monotonic();partial=output_dir/'output.partial.mp4';visual_pass=_finish(config,base,partial,ctx,timeline,width,height,preview,voice,hook_voice,hook_manifest.get('render_parameters') if hook_manifest else None)
    stage_times['finish']=time.monotonic()-finish_started
    ctx.progress(0,'verify','Полное декодирование результата')
    if (output_dir/'overlay-layers.json').is_file(): files.append('overlay-layers.json')
    verification=verify_video(partial,ctx=ctx)
    actual=probe(partial);duration=float(actual['duration'])
    if abs(duration-timeline.final_duration)>max(1/config.fps+.025,.065): raise ValueError(f'Rendered duration {duration:.3f}s differs from timeline {timeline.final_duration:.3f}s')
    from fractions import Fraction
    if actual.get('video_codec')!='h264' or actual.get('audio_codec')!='aac':raise ValueError('Результат должен содержать H.264 и AAC')
    if abs(float(Fraction(actual.get('fps') or '0'))-config.fps)>.01:raise ValueError('Частота кадров результата не совпала с выбранной')
    if actual['width']!=width or actual['height']!=height: raise ValueError('Разрешение результата не совпало с выбранным')
    final=output_dir/'output.mp4';os.replace(partial,final)
    verification.update({'checks':['ffprobe','full_decode','duration','H264_AAC','resolution','fps'],'actual_seconds':duration,'content_seconds':timeline.content_duration,'final_seconds':timeline.final_duration,'width':width,'height':height,'preview':preview,'source_time_map':[s.model_dump() for s in timeline.spans],'warnings':warnings,'render_performance':{'total_seconds':time.monotonic()-started,'cache_hits':cache_hits,'segment_count':len(paths),'final_video_reencoded':visual_pass,'stages':stages},'human_artistic_review':False})
    if config.mode=='autocut' and config.autocut.selection=='continuous': verification['continuous_source_interval']={'asset_id':timeline.spans[0].asset_id,'start':timeline.spans[0].src_in,'end':timeline.spans[0].src_out}
    if config.edits.subject_tracking:
        verification['subject_crop_observations']=ctx._face_tracks
        from .film_subject_crop import reason_text
        warnings.extend('Сохранён весь исходный ROI с полями. '+reason_text(t['reason']) for t in ctx._face_tracks if t['status']=='full_context')
        from .film_observations import file_hash
        for observation in ctx._face_tracks:
            if file_hash(ctx.asset(observation['asset_id'])['path'])!=observation['source_sha256']:raise ValueError('Исходный фильм изменился до завершения экспорта.')
    atomic_json(output_dir/'verification.json',verification)
    atomic_json(output_dir/'execution.json',{'engine':VERSION,'cloud_requests':'see provider ledger' if config.automation.planner=='cloud' or config.subtitles.provider!='local' else 0,'planner':plan.get('method') if plan else None,'asr':('local faster-whisper' if config.subtitles.provider=='local' else config.subtitles.provider+'/'+str(config.subtitles.cloud_model or 'whisper-1')) if config.subtitles.source=='asr' and (config.subtitles.enabled or config.subtitles.export) else None,'elapsed_seconds':time.monotonic()-started,'warnings':warnings})
    files+=['output.mp4','verification.json','execution.json']
    if plan and plan.get('pipeline_report'):
        report=plan['pipeline_report'];report['render_seconds']=time.monotonic()-started;report['technical_verification']=verification
        report['output_intervals']=[s.model_dump() for s in original_timeline.spans]
        report['face_tracking_observations']=ctx._face_tracks
        report['pause_removal_observations']=getattr(ctx,'_pause_observations',[])
        shared_seconds=sum(s['seconds'] for s in stages)
        for row in report['stages']:
            stage=row['stage'];row['output_duration']=timeline.final_duration
            row['processing_seconds']=stage_times.get(stage,stage_times.get('finish',0) if stage in ('music','text_layout') else shared_seconds if stage in ('effects','face_tracking','color','beat_sync','final_drop') else None)
            row['timing_scope']='shared native segment pass' if stage in ('effects','face_tracking','color','beat_sync','final_drop') else 'shared finishing pass' if stage in ('music','text_layout') else 'independent measured stage' if stage in stage_times else 'index/preparation cache; see preparation_seconds'
            if row['state']=='enabled':row['state']='complete'
            if stage=='speech_recognition' and ctx._pause_asr_used:row['state']='complete_asr_for_pause_guard';row['performer']='ASR words intersected with measured quiet audio; imported caption text retained';row['processing_seconds']=stage_times.get('pause_removal');row['timing_scope']='shared pause analysis/ASR stage'
            if stage=='face_tracking' and config.edits.subject_tracking:
                row['state']='complete_local_geometry' if all(t['status']=='tracked_local_geometry' for t in ctx._face_tracks) else 'full_context_fallback'
                row['performer']='Source-bound rigid pixel association, no identity verification; unknown spans keep complete source ROI.'
            if stage=='face_tracking' and config.edits.face_tracking and not any(x['detected'] for x in ctx._face_tracks):row['state']='not_applicable_no_detected_face';row['performer']='No detected face; crop fallback kept. No identity claim.'
        report['frame_validation']='full_decode, chosen dimensions/fps/duration; semantic quality remains reviewable'
        from .cloud import budget_summary
        report['job_budget']=budget_summary(ctx.data_dir,ctx.job_id)
        atomic_json(output_dir/'pipeline-report.json',report);files.append('pipeline-report.json')
    result={'files':files,'output':'output.mp4','outputs':[{'filename':'output.mp4','duration':duration,'width':width,'height':height}],'warnings':warnings,'verification':verification}
    if config.renderer.engine=='after_effects':
        from .after_effects import render_configured
        adobe=render_configured(config.renderer,final,timeline.model_dump(),output_dir,ctx)
        relative=str(Path(adobe['output']).resolve().relative_to(output_dir.resolve())).replace('\\','/')
        result['native_output']='output.mp4';result['output']=relative;result['outputs'][0]['filename']=relative
        result['files']+= [str(Path(p).resolve().relative_to(output_dir.resolve())).replace('\\','/') for p in adobe['files']]
        result['adobe']=adobe;result['verification']=adobe['verification']
    ctx.progress(1,'complete','Видео проверено: ffprobe и полное декодирование')
    return result


def execute(config:ProjectConfig,kind:str,output_dir:Path,ctx,plan:dict|None=None)->dict:
    output_dir=Path(output_dir);output_dir.mkdir(parents=True,exist_ok=True)
    config=ProjectConfig.model_validate(config.model_dump() if isinstance(config,ProjectConfig) else config)
    status=preflight(config,kind,ctx)
    if not status['ok']: raise ValueError('\n'.join(status['errors']))
    from .subtitle_fonts import prepare_imported_font
    ctx._subtitle_font_bundle=prepare_imported_font(config.subtitles,ctx)
    if kind=='transcribe':
        s=config.subtitles;asset_id=s.cue_asset_id or (config.banners.webcam_id if config.banners.audio_source=='webcam' else config.clips[0].asset_id)
        cues=transcribe_asset(s,ctx,asset_id)
        width,height=dimensions(config.resolution,config.format)
        files=write_subtitles(cues,s,output_dir,width,height,font_bundle=ctx._subtitle_font_bundle)
        transcript={'cue_timing':'source','cue_asset_id':asset_id,'cues':[c.model_dump() for c in cues]}
        atomic_json(output_dir/'transcript.json',transcript)
        atomic_json(output_dir/'captions.json',transcript)
        return {'files':files+['transcript.json'],'transcript':{'cue_timing':'source','cue_asset_id':asset_id,'cues':[c.model_dump() for c in cues]},'warnings':[]}
    if config.mode=='faceless' and config.faceless.source_mode=='generated':
        from autotube.models import StoryConfig
        from autotube.story import run_story
        generated=StoryConfig.model_validate({**config.faceless.story_config,'mode':'faceless'})
        return run_story(generated,output_dir,ctx)
    if kind=='film_index':
        from .film_index import ensure_film_index,semantic_annotations
        indexes=[semantic_annotations(ensure_film_index(config,ctx,ident),config,ctx) for ident in dict.fromkeys(c.asset_id for c in config.clips)]
        atomic_json(output_dir/'film-index.json',{'indexes':indexes})
        return {'files':['film-index.json'],'indexes':indexes,'warnings':[w for i in indexes for w in i['warnings']]}
    if kind=='plan':
        if config.mode=='faceless':
            work=config.model_copy(deep=True);_faceless(work,ctx);plan={'version':1,'method':'own-faceless-scenes','clips':[c.model_dump() for c in work.clips],'warnings':[]}
        elif config.mode in ('edits','autocut') and config.automation.index_enabled and config.automation.mode!='storyboard':
            from .film_index import plans as film_plans
            planned,selection=film_plans(config,ctx);plan=planned[0]
            atomic_json(output_dir/'plans.json',{'plans':planned,'candidates':selection['candidates']})
        else:plan=make_plan(config,ctx)
        build_timeline(config,ctx.asset,[Clip.model_validate(c) for c in plan['clips']])
        atomic_json(output_dir/'plan.json',plan);ctx.progress(1,'plan','План готов. Рендер ещё не выполнен.')
        result={'files':['plan.json'],'plan':plan,'warnings':plan.get('warnings',[])}
        if (output_dir/'plans.json').exists():result.update(files=['plan.json','plans.json'],plans=planned,candidates=selection['candidates'])
        return result
    batching=kind=='autocut' or (kind=='automatic' and config.mode in ('edits','autocut') and config.automation.mode!='storyboard')
    if batching:
        selection={'indexes':[]}
        if config.automation.index_enabled:
            from .film_index import plans as film_plans
            planned,selection=film_plans(config,ctx)
        else:planned=autocut_plans(config,ctx) if config.mode=='autocut' else [make_plan(config,ctx)]
        outputs=[];failures=[];files=[];warnings=[]
        requested_count=config.edits.count if config.mode=='edits' else config.autocut.count
        def batch_status():
            shortfall=max(0,requested_count-len(outputs))
            return {'requested_count':requested_count,'selected_count':len(planned),
                    'completed_count':len(outputs),'shortfall':shortfall,
                    'partial':bool(failures or shortfall)}
        atomic_json(output_dir/'plans.json',{'plans':planned,'index_ids':[i['id'] for i in selection['indexes']]})
        for i,p in enumerate(planned):
            ctx.check_cancel();folder=output_dir/f'clip-{i+1:02}'
            try:
                work=config
                if config.mode=='edits':
                    from .edits_pipeline import prepare_edit
                    work,p=prepare_edit(config,p,selection['indexes'],ctx)
                folder.mkdir(parents=True,exist_ok=True);atomic_json(folder/'plan.json',p)
                result=_render(work,folder,ctx,'automatic',p);result['files'].append('plan.json')
                outputs += [{**item,'filename':f'clip-{i+1:02}/'+item['filename'],'title':p.get('title',f'Результат {i+1}'),'summary':p.get('summary',''),'storyline':p.get('storyline',''),'completion':p.get('completion'),'selection_used':p.get('candidate',{}).get('selection_used')} for item in result['outputs']]
                files += [f'clip-{i+1:02}/'+f for f in result['files']];warnings+=result['warnings']
            except Cancelled:
                atomic_json(output_dir/'outputs.json',{'outputs':outputs,'failures':failures,'cancelled':True,**batch_status()});raise
            except Exception as exc:failures.append({'index':i,'error':str(exc)})
            atomic_json(output_dir/'outputs.json',{'outputs':outputs,'failures':failures,**batch_status()})
        if not outputs:raise ValueError('Экспорт всех выбранных фрагментов завершился ошибкой: '+str(failures))
        status=batch_status()
        if status['shortfall']:warnings.append(f'Готово {len(outputs)} из {requested_count} запрошенных результатов; нехватка {status["shortfall"]}. Пакет выполнен частично, готовые файлы сохранены.')
        return {'files':files+['outputs.json','plans.json'],'output':outputs[0]['filename'],'outputs':outputs,'plans':planned,'failures':failures,**status,'warnings':list(dict.fromkeys(warnings))}
    if kind=='automatic' and plan is None and config.mode!='faceless': plan=make_plan(config,ctx)
    if plan is not None: atomic_json(output_dir/'plan.json',plan)
    result=_render(config,output_dir,ctx,kind,plan)
    result['warnings']=list(dict.fromkeys(status['warnings']+result['warnings']))
    if plan is not None: result['files'].append('plan.json');result['plan']=plan
    return result
