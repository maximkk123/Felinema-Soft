"""Metadata assembled from the measured final timeline, without invented facts."""
from __future__ import annotations
import re
from pathlib import Path


def utf8_limit(text: str, max_bytes: int) -> str:
    return text.encode('utf-8')[:max_bytes].decode('utf-8',errors='ignore')


def tag_cost(tags: list[str]) -> int:
    return sum(len(tag)+(2 if ' ' in tag else 0) for tag in tags)+max(0,len(tags)-1)


def clean_tags(tags: list[str], limit: int=12) -> list[str]:
    result=[]
    seen=set()
    for raw in tags:
        tag=re.sub(r'[<>"\x00-\x1f]','',str(raw)).strip().lstrip('#')
        if not tag or tag.casefold() in seen: continue
        if len(result)>=min(max(limit,0),20): break
        if tag_cost(result+[tag])>500: continue
        result.append(tag); seen.add(tag.casefold())
    return result


def hashtag_footer(tags: list[str]) -> str:
    """Format accepted tokens; never invent a tag by removing spaces or symbols."""
    import unicodedata
    if not isinstance(tags,list) or any(not isinstance(tag,str) for tag in tags) or clean_tags(tags,3)!=tags or any(
        not all(char.isalnum() or char=='_' or unicodedata.category(char).startswith('M') for char in tag) for tag in tags):
        raise ValueError('Hashtags must be at most three distinct complete tokens without spaces, leading # or punctuation; no token was rewritten')
    return ' '.join('#'+tag for tag in tags)


def video_metadata_fields(metadata: dict) -> dict:
    """The exact user text sent to YouTube, checked before token/HTTP access."""
    title=metadata.get('title');description=metadata.get('description','');tags=metadata.get('tags',[])
    if not isinstance(title,str) or not title.strip() or len(title)>100 or re.search(r'[<>\x00-\x1f]',title):
        raise ValueError('Video title is not exportable without changing reviewed text')
    if not isinstance(description,str) or len(description.encode('utf-8'))>5000:
        raise ValueError('Video description exceeds 5000 UTF-8 bytes; shorten it explicitly, no text was truncated')
    if not isinstance(tags,list) or any(not isinstance(tag,str) for tag in tags) or clean_tags(tags,20)!=tags:
        raise ValueError('Video tags are not exportable without changing reviewed text')
    result={'title':title,'description':description,'tags':tags,'defaultLanguage':metadata.get('language','ru')}
    if metadata.get('audio_language'):result['defaultAudioLanguage']=metadata['audio_language']
    return result


def time_label(seconds: float) -> str:
    total=max(0,int(seconds)); h,rest=divmod(total,3600); m,s=divmod(rest,60)
    return f'{h:d}:{m:02d}:{s:02d}' if h else f'{m:02d}:{s:02d}'


def measured_chapters(scene_timings: list[dict], duration: float, kind: str='long') -> list[dict]:
    if kind in {'short','shorts'} or duration<30: return []
    timings=[]
    for scene in scene_timings:
        start=float(scene.get('start',scene.get('output_start',0)))
        if start<0 or start>=duration: continue
        label=str(scene.get('heading') or scene.get('title') or scene.get('narration') or scene.get('text') or f'Сцена {len(timings)+1}').strip()
        timings.append({'start':start,'title':label[:80]})
    timings.sort(key=lambda item:item['start'])
    result=[]
    for scene in timings:
        if not result: result.append({'start':0.0,'title':scene['title']})
        elif scene['start']-result[-1]['start']>=10 and duration-scene['start']>=10: result.append(scene)
    if len(result)<3: return []
    return [dict(item,time=time_label(item['start'])) for item in result]


def prepare_metadata(*, scene_timings: list[dict], duration: float, kind: str='long', title: str='', language: str='ru', attributions: list[str]|None=None, tags:list[str]|None=None, description:str='', strict:bool=False) -> dict:
    selected=[]
    for scene in scene_timings:
        text=str(scene.get('narration') or scene.get('text') or scene.get('heading') or scene.get('title') or '').strip()
        if text and text not in selected: selected.append(text)
    if not title: title=(selected[0] if selected else ('История Felinema' if language=='ru' else 'Felinema Story'))
    safe_title=re.sub(r'[<>\x00-\x1f]','',title).strip()[:100] or 'Felinema'
    if strict and (safe_title!=title or clean_tags(tags or [])!=(tags or [])):
        raise ValueError('Reviewed title/tags cannot be silently changed during metadata assembly')
    title=safe_title
    attribution='\n'.join(str(x).strip() for x in attributions or [] if str(x).strip())
    if len(attribution.encode('utf-8'))>4900: raise ValueError('Required attribution is too long; it must not be discarded')
    chapters=measured_chapters(scene_timings,duration,kind)
    chapter_text='\n'.join(f"{ch['time']} {ch['title']}" for ch in chapters)
    body=description.strip() or '\n\n'.join(selected)
    tail='\n\n'.join(x for x in (chapter_text,attribution) if x)
    if len(tail.encode('utf-8'))>4800:
        if strict:raise ValueError('Reviewed chapter/attribution text exceeds the export budget; no chapters were dropped')
        chapters=[]; tail=attribution
    available=5000-len(tail.encode('utf-8'))-(2 if tail else 0)
    if strict and len(body.encode('utf-8'))>available:
        raise ValueError('Reviewed description plus measured chapters exceeds 5000 UTF-8 bytes; no text was truncated')
    body=body if strict else utf8_limit(body,available)
    description=body+ ('\n\n'+tail if tail else '')
    return {'title':title,'description':description,'tags':clean_tags(tags or []),'hashtags':[], 'chapters':chapters,'language':language,'attributions':attributions or [],'origin':'measured_timeline','editorial_review':{'enabled':False,'status':'disabled_by_user'}}


def canonical_video_path(job_dir: Path, result: dict) -> Path:
    # Do not assume media/video.mp4: every renderer owns its verified output name.
    candidate=result.get('output') or result.get('video_path')
    if not candidate: raise ValueError('This job has no rendered video')
    base=job_dir.resolve(); path=(base/str(candidate)).resolve()
    if not path.is_relative_to(base) or path.suffix.lower()!='.mp4' or not path.is_file():
        raise ValueError('Rendered MP4 is unavailable or outside its job directory')
    return path
