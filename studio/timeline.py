"""Single, bidirectional timeline map shared by video and captions."""
from __future__ import annotations
import math
from fractions import Fraction
from .models import Clip, Cue, Span, TimelineSpec, TICKS


def ticks(seconds: float) -> int:
    return round(Fraction(str(seconds))*TICKS)


def dimensions(resolution: int, aspect: str) -> tuple[int,int]:
    if aspect=='1:1': return resolution,resolution
    long=round(resolution*16/9/2)*2
    return (resolution,long) if aspect=='9:16' else (long,resolution)


def _points(clip):
    return [(p.at,p.speed*clip.speed) for p in clip.speed_curve] if clip.speed_curve else [(0,clip.speed),(1,clip.speed)]


def elapsed(clip, source_seconds: float, source_length: float) -> float:
    """Integral of 1/speed; linear source-domain curves are integrated analytically."""
    position=max(0,min(source_length,source_seconds)); total=0.
    pts=_points(clip)
    for (pa,va),(pb,vb) in zip(pts,pts[1:]):
        start,end=pa*source_length,pb*source_length
        d=min(position,end)-start
        if d<=0: break
        slope=(vb-va)/(end-start)
        total += d/va if abs(slope)<1e-12 else math.log((va+slope*d)/va)/slope
        if position<=end: break
    return total


def source_elapsed(clip, output_seconds: float, source_length: float) -> float:
    remaining=max(0,output_seconds); pts=_points(clip)
    for (pa,va),(pb,vb) in zip(pts,pts[1:]):
        start,end=pa*source_length,pb*source_length
        slope=(vb-va)/(end-start)
        duration=(end-start)/va if abs(slope)<1e-12 else math.log(vb/va)/slope
        if remaining<=duration:
            return start+(remaining*va if abs(slope)<1e-12 else va*math.expm1(slope*remaining)/slope)
        remaining-=duration
    return source_length


def source_to_output(span: Span, source_time: float) -> float:
    return span.out_in+elapsed(span,source_time-span.src_in,span.src_out-span.src_in)


def output_to_source(span: Span, output_time: float) -> float:
    return span.src_in+source_elapsed(span,output_time-span.out_in,span.src_out-span.src_in)


def content_to_final(timeline: TimelineSpec, seconds: float) -> float:
    return seconds+(timeline.ad_duration if timeline.ad_start is not None and seconds>=timeline.ad_start else 0)


def final_to_content(timeline: TimelineSpec, seconds: float) -> float:
    at=timeline.ad_start
    if at is None or seconds<at: return seconds
    if seconds<at+timeline.ad_duration: return at
    return seconds-timeline.ad_duration


def build_timeline(config, asset_lookup, clips=None, reasons=None) -> TimelineSpec:
    clips=clips if clips is not None else config.clips
    spans=[]; cursor=Fraction(0)
    for i,clip in enumerate(clips):
        asset=asset_lookup(clip.asset_id); meta=asset['metadata']
        source_duration=float(meta.get('duration') or 0)
        is_image=meta.get('type')=='image' or asset.get('category')=='image'
        end=clip.end if clip.end is not None else (5. if is_image else source_duration)
        if not is_image and (clip.start>=source_duration or end>source_duration+.065):
            raise ValueError(f"Clip {asset['name']} interval exceeds source duration {source_duration:.3f}s")
        duration=elapsed(clip,end-clip.start,end-clip.start)
        if duration<1/config.fps: raise ValueError('Clip must last at least one output frame')
        if spans and config.transition!='cut' and clip.transition_before!='cut':
            overlap=min(config.transition_duration,(spans[-1].out_out-spans[-1].out_in)/3,duration/3)
            cursor-=Fraction(math.floor(overlap*config.fps),config.fps)
        start=round(cursor*config.fps)/config.fps; cursor+=Fraction(str(duration))
        spans.append(Span(asset_id=clip.asset_id,src_in=clip.start,src_out=end,out_in=start,out_out=round(cursor*config.fps)/config.fps,speed=clip.speed,crop=clip.crop,speed_curve=clip.speed_curve,reason=(reasons or ['manual']*len(clips))[i]))
    duration=round(cursor*config.fps)/config.fps; ad_duration=0.; ad_start=None
    if config.banners.ad.enabled:
        ad=config.banners.ad; asset=asset_lookup(ad.asset_id); meta=asset['metadata']
        is_image=meta.get('type')=='image' or asset.get('category')=='image'
        ad_duration=ad.image_duration if is_image else (ad.source_end or float(meta['duration']))-ad.source_start
        ad_duration=round(ad_duration*config.fps)/config.fps
        if ad_duration<=0: raise ValueError('Advertisement has no duration')
        if ad.at>duration: raise ValueError('Advertisement starts after the video ends')
        ad_start=round(ad.at*config.fps)/config.fps
    return TimelineSpec(fps=config.fps,content_duration=duration,final_duration=duration+ad_duration,spans=spans,ad_start=ad_start,ad_duration=ad_duration,config=config.model_dump())


def remap_cues(cues: list[Cue], timeline: TimelineSpec, timing='timeline', asset_id=None) -> list[Cue]:
    mapped=[]
    for cue in cues:
        segments=[]
        if timing=='source':
            continuations=[]
            for span in timeline.spans:
                if asset_id and span.asset_id!=asset_id: continue
                lo,hi=max(cue.start,span.src_in),min(cue.end,span.src_out)
                if hi<=lo:continue
                words={}
                for number,word in enumerate(cue.words):
                    a,b=max(word.start,lo),min(word.end,hi)
                    if b>a:words[number]=dict(text=word.text,start=source_to_output(span,a),end=source_to_output(span,b))
                item={'asset_id':span.asset_id,'source_start':lo,'source_end':hi,'start':source_to_output(span,lo),'end':source_to_output(span,hi),'words':words}
                previous=continuations[-1] if continuations else None
                if (previous and previous['asset_id']==item['asset_id'] and
                    item['source_start']>=previous['source_end']-.001 and
                    item['start']<=previous['end']+1.01/timeline.fps):
                    # Scene cuts and removed silence must not restart the same
                    # phrase, especially during a visual crossfade. A replay
                    # starts earlier in source time and remains a separate cue.
                    previous['end']=max(previous['end'],item['end']);previous['source_end']=item['source_end']
                    for number,word in words.items():
                        if number in previous['words']:
                            previous['words'][number]['start']=min(previous['words'][number]['start'],word['start'])
                            previous['words'][number]['end']=max(previous['words'][number]['end'],word['end'])
                        else:previous['words'][number]=word
                else:continuations.append(item)
            for item in continuations:
                words=[word for number,word in sorted(item['words'].items())]
                partial=item['source_start']>cue.start or item['source_end']<cue.end
                segments.append(Cue(**{**cue.model_dump(),'start':item['start'],'end':item['end'],'words':words,'text':' '.join(w['text'] for w in words) if words and partial else cue.text}))
        else: segments=[cue]
        for segment in segments:
            raw=segment.model_dump(); at=timeline.ad_start
            boundaries=[segment.start,segment.end]
            if timing!='final' and at is not None and segment.start<at<segment.end: boundaries.insert(1,at)
            for lo,hi in zip(boundaries,boundaries[1:]):
                shift=timeline.ad_duration if timing!='final' and at is not None and lo>=at else 0
                start,end=lo+shift,min(hi+shift,timeline.final_duration)
                if end<=start: continue
                words=[]
                for word in raw['words']:
                    a,b=max(word['start'],lo),min(word['end'],hi)
                    if b>a: words.append(dict(text=word['text'],start=a+shift,end=b+shift))
                mapped.append(Cue(**{**raw,'start':start,'end':end,'words':words,'text':' '.join(w['text'] for w in words) if words and (lo>segment.start or hi<segment.end) else segment.text}))
    return sorted(mapped,key=lambda c:c.start)


def slice_clip(clip: Clip, start: float, end: float, source_end: float) -> Clip:
    """Crop an existing source-domain speed curve without changing its speed."""
    result=clip.model_copy(deep=True);result.start=start;result.end=end
    if not clip.speed_curve: return result
    length=source_end-clip.start
    def speed_at(t):
        position=(t-clip.start)/length
        for a,b in zip(clip.speed_curve,clip.speed_curve[1:]):
            if a.at<=position<=b.at:
                return a.speed+(b.speed-a.speed)*(position-a.at)/(b.at-a.at)
        return clip.speed_curve[-1].speed
    from .models import SpeedPoint
    points=[SpeedPoint(at=0,speed=speed_at(start))]
    for point in clip.speed_curve:
        time=clip.start+point.at*length
        if start<time<end: points.append(SpeedPoint(at=(time-start)/(end-start),speed=point.speed))
    points.append(SpeedPoint(at=1,speed=speed_at(end)));result.speed_curve=points
    return result


def apply_drop(timeline, config, ctx):
    """Split without changing source order; mark measured onsets separately from a BPM grid."""
    from .analysis import analyse_asset
    drop=config.edits.drop; duration=timeline.content_duration
    step=60/drop.bpm*{'calm':2,'balanced':1,'dense':.5}[drop.density]
    marks=[];onsets=[]
    if drop.beat_sync=='onsets':
        if not config.music_id: raise ValueError('Для DROP по атакам выберите музыкальную дорожку либо режим BPM-сетки')
        onsets=analyse_asset(ctx.asset(config.music_id),ctx,end=duration)['onsets']
    start=drop.start if drop.placement=='manual' else max(0,duration-(drop.duration or duration*.3))
    t=start+drop.phase;last_flash=-2
    while t<duration:
        nearest=min(onsets,key=lambda x:abs(x-t)) if onsets else None
        measured=nearest is not None and abs(nearest-t)<=min(.12,step/3)
        position=nearest if measured else t
        if drop.preserve_speech:
            words=[w for cue in timeline.cues for w in cue.words]
            for word in words:
                if word.start<=position<word.end: position=word.end+.02
        if position<duration and not any(abs(m['time']-position)<1/config.fps for m in marks):
            position=round(position*config.fps)/config.fps
            flash=position-last_flash>=1
            if flash:last_flash=position
            marks.append({'time':position,'kind':'measured_onset' if measured else 'bpm_grid','grid_time':t,'error_seconds':position-t,'flash_allowed':flash})
        t+=step
    protected=[(b.out_in,a.out_out) for a,b in zip(timeline.spans,timeline.spans[1:]) if a.out_out>b.out_in]
    marks=[m for m in marks if not any(m['time']<end and m['time']+config.effects.accent_duration>start for start,end in protected)]
    new=[]
    for span in timeline.spans:
        bounds={span.out_in,span.out_out}
        for mark in marks:
            for bound in (mark['time'],mark['time']+config.effects.accent_duration):
                if span.out_in<bound<span.out_out: bounds.add(round(bound*config.fps)/config.fps)
        bounds=sorted(bounds)
        original=Clip(asset_id=span.asset_id,start=span.src_in,end=span.src_out,speed=span.speed,crop=span.crop,speed_curve=span.speed_curve)
        for a,b in zip(bounds,bounds[1:]):
            if b-a<.5/config.fps: continue
            sliced=slice_clip(original,output_to_source(span,a),output_to_source(span,b),span.src_out)
            active=next((m for m in marks if m['time']<=a<m['time']+config.effects.accent_duration),None)
            new.append(Span(asset_id=span.asset_id,src_in=sliced.start,src_out=sliced.end,out_in=a,out_out=b,speed=sliced.speed,crop=sliced.crop,speed_curve=sliced.speed_curve,effect=('accent-flash' if active['flash_allowed'] else 'accent') if active else '',reason=span.reason))
    timeline.spans=new;timeline.drop_plan=marks
    if drop.beat_sync=='onsets' and not onsets: timeline.warnings.append('В музыке не обнаружены уверенные атаки; маркеры обозначены как BPM-сетка, не как измеренные удары.')
    return timeline
