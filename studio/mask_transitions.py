"""Authored static-mask reveal; no segmentation, tracking or speech inference."""
from __future__ import annotations
import hashlib
from pathlib import Path
import tempfile
import numpy as np
from PIL import Image
from .media import probe
from .runtime import ffmpeg
from .timeline import dimensions

CONTRACT='felinema-native-author-mask-transition-v1'


def inspect_mask(config,ctx):
    if not config.mask_transition.asset_id:
        raise ValueError('Выберите авторскую PNG-маску перехода')
    if config.mode not in ('general','edits'):
        raise ValueError('Авторский масочный переход пока поддержан только в обычном редакторе и Edits')
    if (config.banners.template!='one' or config.banners.ad.enabled or config.banners.audio_source=='webcam'
            or config.hook.mode!='off' or config.edits.drop.enabled or config.edits.remove_pauses
            or config.effects.speed_ramp!='none' or any(c.speed!=1 or c.speed_curve for c in config.clips)):
        raise ValueError('Авторский масочный переход пока не поддерживает retiming, DROP, удаление пауз, hook или составной audio/layout; выберите прямые исходные интервалы')
    asset=ctx.asset(config.mask_transition.asset_id);path=Path(asset['path'])
    width,height=dimensions(config.resolution,config.format)
    with Image.open(path) as image:
        if image.format!='PNG' or getattr(image,'n_frames',1)!=1:
            raise ValueError('Маска перехода должна быть настоящим статическим PNG')
        image.load()
        if abs(image.width*height-image.height*width)>max(width,height):
            raise ValueError('Соотношение сторон PNG-маски должно совпадать с форматом видео')
        rgba=np.asarray(image.convert('RGBA'))
        if config.mask_transition.channel=='alpha':plane=rgba[:,:,3]
        else:
            if not np.array_equal(rgba[:,:,0],rgba[:,:,1]) or not np.array_equal(rgba[:,:,0],rgba[:,:,2]):
                raise ValueError('Для grayscale-канала требуется PNG с одинаковыми R/G/B; для силуэта выберите alpha')
            plane=rgba[:,:,0]
        low,high=int(plane.min()),int(plane.max())
        if low==high:
            raise ValueError('Канал маски постоянный: полностью пустая/непрозрачная маска не задаёт раскрытие')
        return {'contract':CONTRACT,'asset_id':asset['id'],'source_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
                'source_width':image.width,'source_height':image.height,'source_channel_extrema':[low,high],
                'parameters':config.mask_transition.model_dump(),'source_ae':'unsupported',
                'automatic_segmentation':False,'tracking':False}


def guarded_overlaps(config,timeline,ctx):
    """Nonzero means nonzero. No VAD, RMS threshold or automatic source muting."""
    report=inspect_mask(config,ctx);boundaries=[];actual={}
    if config.source_volume!=0 and config.banners.audio_source!='none':
        # Include explicit cut-only spans too: the source renderer uses imported
        # metadata to decide whether to retain the entire span's audio.
        for span in timeline.spans:
            asset=ctx.asset(span.asset_id)
            if asset['id'] not in actual:actual[asset['id']]=probe(Path(asset['path']))
            if bool(actual[asset['id']]['has_audio'])!=bool(asset.get('metadata',{}).get('has_audio')):
                raise ValueError('Сведения об исходной аудиодорожке расходятся с фактическим файлом; заново импортируйте источник перед масочным переходом. Исходный звук не будет отключён автоматически')
    for i,(left,right) in enumerate(zip(timeline.spans,timeline.spans[1:]),1):
        overlap=left.out_out-right.out_in
        if overlap<=.5/config.fps:continue
        frames=round(overlap*config.fps)
        if frames<2 or abs(frames/config.fps-overlap)>1e-6:
            raise ValueError('Масочный переход требует не менее двух целых выходных кадров перекрытия')
        boundary={'incoming_span':i,'start':right.out_in,'duration':overlap,'frames':frames,'windows':[]}
        for side,span,start,end in [('outgoing',left,left.src_in+(right.out_in-left.out_in),left.src_out),
                                    ('incoming',right,right.src_in,right.src_in+overlap)]:
            asset=ctx.asset(span.asset_id)
            if asset['id'] not in actual:actual[asset['id']]=probe(Path(asset['path']))
            info=actual[asset['id']]
            window={'side':side,'asset_id':asset['id'],'source_start':start,'source_end':end}
            if config.source_volume==0 or config.banners.audio_source=='none':
                window['audio_guard']='explicit_source_audio_disabled'
            elif not info['has_audio']:
                window['audio_guard']='actual_source_has_no_audio'
            else:
                if (info.get('audio_start_time') is None or info.get('video_start_time') is None
                        or abs(info['audio_start_time']-info['video_start_time'])>1e-6):
                    raise ValueError('Неизвестное/смещённое source audio mapping для масочного overlap; сохранность речи не подтверждена')
                # Guard a small surrounding interval too, so a word immediately
                # beside a boundary cannot leak into it via codec filter delay.
                padding=max(1/config.fps,2048/max(1,info['sample_rate']))
                decoded_start=max(span.src_in,start-padding);decoded_end=min(span.src_out,end+padding)
                with tempfile.TemporaryDirectory(prefix='mask-audio-',dir=ctx.data_dir/'cache') as folder:
                    pcm=Path(folder)/'decoded.f64'
                    ctx.run([ffmpeg(),'-hide_banner','-nostdin','-y','-ss',str(decoded_start),'-i',str(asset['path']),
                             '-t',str(decoded_end-decoded_start),'-map','0:a:0','-vn','-sn','-c:a','pcm_f64le','-f','f64le',str(pcm)],timeout=config.renderer.timeout)
                    samples=0
                    with pcm.open('rb') as stream:
                        while block:=stream.read(65536):
                            ctx.check_cancel()
                            if len(block)%8:raise ValueError('Неполный PCM при проверке масочного overlap')
                            values=np.frombuffer(block,dtype='<f8');samples+=len(values)
                            if not np.isfinite(values).all() or np.any(values!=0):
                                raise ValueError('Масочный overlap затрагивает ненулевой исходный звук. Речь не будет приглушена автоматически: выберите тихие границы, другой переход либо явно сохраните source_volume=0')
                    if not samples:raise ValueError('Не удалось подтвердить decoded digital silence в масочном overlap')
                window.update(audio_guard='decoded_exact_digital_silence',decoded_start=decoded_start,decoded_end=decoded_end,decoded_samples=samples)
            boundary['windows'].append(window)
        boundaries.append(boundary)
    if not boundaries:raise ValueError('Для масочного перехода нужны два клипа с фактическим перекрытием')
    report['boundaries']=boundaries
    return report


def mask_expression(parameters,last):
    u=f'min(1,max(0,T/{last}))'
    if parameters.progress=='smoothstep':u=f'({u})*({u})*(3-2*({u}))'
    f=parameters.feather
    # Exact endpoints, independent of input extrema and float rounding.
    return f'if(lte(T,0),0,if(gte(T,{last}),255,255*min(1,max(0,(({u})*(1+{f})-lum(X,Y)/255)/{f}))))'


def compose(config,paths,spans,output,ctx,preview,base,codec):
    width,height=dimensions(360 if preview else config.resolution,config.format)
    mask=ctx.asset(config.mask_transition.asset_id);cmd=list(base)
    for path in paths:cmd+=['-i',str(path)]
    # Each boundary consumes its own finite image stream. This avoids shared
    # split branches retaining an entire long movie in memory.
    mask_inputs={}
    for i in range(1,len(spans)):
        if spans[i-1].out_out-spans[i].out_in>.5/config.fps:
            from .rights_closure import use
            use(ctx,mask,'transition_mask',spans[i].out_in,spans[i-1].out_out)
            mask_inputs[i]=len(paths)+len(mask_inputs)
            cmd+=['-loop','1','-framerate',str(config.fps),'-i',str(mask['path'])]
    filters=[]
    for i,span in enumerate(spans):
        filters.append(f'[{i}:v]settb=AVTB,setpts=PTS-STARTPTS,fps={config.fps}[v{i}]')
        filters.append(f'[{i}:a]atrim=duration={span.out_out-span.out_in},asetpts=PTS-STARTPTS[a{i}]')
    v,a='v0','a0'
    for i in range(1,len(spans)):
        overlap=spans[i-1].out_out-spans[i].out_in
        if i in mask_inputs:
            offset=spans[i].out_in;next_duration=spans[i].out_out-spans[i].out_in
            filters.extend([
                f'[{v}]split=2[prefix{i}][tail{i}]',
                f'[prefix{i}]trim=end={offset},setpts=PTS-STARTPTS[p{i}]',
                f'[tail{i}]trim=start={offset}:end={spans[i-1].out_out},setpts=PTS-STARTPTS,format=gbrp[t{i}]',
                f'[v{i}]split=2[head{i}][suffix{i}]',
                f'[head{i}]trim=end={overlap},setpts=PTS-STARTPTS,format=gbrp[h{i}]',
                f'[suffix{i}]trim=start={overlap}:end={next_duration},setpts=PTS-STARTPTS[suffix0{i}]',
            ])
            extract='alphaextract' if config.mask_transition.channel=='alpha' else 'extractplanes=r'
            expr=mask_expression(config.mask_transition,(round(overlap*config.fps)-1)/config.fps)
            filters.append(f"[{mask_inputs[i]}:v]setpts=PTS-STARTPTS,format=rgba,{extract},scale={width}:{height},setsar=1,geq=lum='{expr}',trim=duration={overlap},settb=AVTB,format=gbrp[m{i}]")
            filters.append(f'[t{i}][h{i}][m{i}]maskedmerge[reveal{i}]')
            filters.append(f'[p{i}][reveal{i}][suffix0{i}]concat=n=3:v=1:a=0[x{i}]')
            filters.append(f'[{a}][a{i}]acrossfade=d={overlap}[s{i}]')
        else:
            filters.append(f'[{v}][v{i}]concat=n=2:v=1:a=0[x{i}]')
            filters.append(f'[{a}][a{i}]concat=n=2:v=0:a=1[s{i}]')
        v,a=f'x{i}',f's{i}'
    cmd+=['-filter_complex',';'.join(filters),'-map',f'[{v}]','-map',f'[{a}]',*codec,str(output)]
    ctx.run(cmd,timeout=config.renderer.timeout)
