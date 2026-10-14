"""SRT/ASS import and safe, Unicode subtitle output. No fabricated ASR timings."""
from __future__ import annotations
import json
import re
import unicodedata
from pathlib import Path
from .models import Cue, Subtitles


def _seconds(stamp):
    h,m,s=stamp.replace(',','.').split(':'); return int(h)*3600+int(m)*60+float(s)


def parse_subtitles(path: Path) -> list[Cue]:
    text=path.read_text(encoding='utf-8-sig')
    cues=[]
    if path.suffix.lower()=='.ass':
        for line in text.splitlines():
            if line.startswith('Dialogue:'):
                fields=line.partition(':')[2].strip().split(',',9)
                if len(fields)==10:
                    start,end=_seconds(fields[1]),_seconds(fields[2])
                    body=re.sub(r'\{[^}]*\}','',fields[9]).replace(r'\N','\n')
                    if body.strip() and end>start: cues.append(Cue(start=start,end=end,text=body))
    else:
        for block in re.split(r'\n\s*\n',text.replace('\r','')):
            lines=block.strip().splitlines()
            stamp=next((i for i,line in enumerate(lines) if '-->' in line),None)
            if stamp is None: continue
            a,b=lines[stamp].split('-->',1)
            body='\n'.join(lines[stamp+1:]).strip()
            if body: cues.append(Cue(start=_seconds(a.strip()),end=_seconds(b.strip().split()[0]),text=body))
    if not cues: raise ValueError('Subtitle file contains no valid cues')
    return cues


def _srt_time(seconds):
    ms=round(seconds*1000); h,ms=divmod(ms,3600000); m,ms=divmod(ms,60000); s,ms=divmod(ms,1000)
    return f'{h:02}:{m:02}:{s:02},{ms:03}'


def _ass_time(seconds):
    cs=round(seconds*100); h,cs=divmod(cs,360000); m,cs=divmod(cs,6000); s,cs=divmod(cs,100)
    return f'{h}:{m:02}:{s:02}.{cs:02}'


def _ass_color(color):
    return '&H00'+color[5:7]+color[3:5]+color[1:3]


def escape_ass(text):
    # Literal ASS control sequences/braces from source text must never become commands.
    return text.replace('\\','＼').replace('{','｛').replace('}','｝').replace('\n',r'\N')


def graphemes(text):
    result=[]
    for char in text:
        if result and (unicodedata.combining(char) or char in {'\u200d','\ufe0f'} or result[-1].endswith('\u200d')):
            result[-1]+=char
        else:
            result.append(char)
    return result


def text_script(text):
    if any(0x3400<=ord(char)<=0x9fff or 0x3040<=ord(char)<=0x30ff or 0xac00<=ord(char)<=0xd7af for char in text):
        return 'cjk'
    if any(0x900<=ord(char)<=0x97f for char in text):
        return 'devanagari'
    if any(0x590<=ord(char)<=0x5ff for char in text):
        return 'hebrew'
    if any(unicodedata.bidirectional(char) in ('R','AL','AN') for char in text):
        return 'rtl'
    return 'latin_cyrillic'


def fallback_font(text, preferred='DejaVu Sans'):
    if preferred not in {'DejaVu Sans','DejaVu Serif','DejaVu Sans Mono','Arial',''}:
        return preferred
    return {'cjk':'Noto Sans CJK SC','rtl':'Noto Sans Arabic','hebrew':'Noto Sans Hebrew',
            'devanagari':'Noto Sans Devanagari'}.get(text_script(text),preferred or 'DejaVu Sans')


from functools import lru_cache


@lru_cache(maxsize=128)
def measure_font(family,size):
    from PIL import ImageFont
    import os,subprocess,shutil
    from .paths import resource_root
    files={'DejaVu Sans':'DejaVuSans.ttf','DejaVu Sans Bold':'DejaVuSans-Bold.ttf','DejaVu Serif':'DejaVuSerif.ttf','DejaVu Sans Mono':'DejaVuSansMono.ttf',
           'Noto Sans CJK SC':'NotoSansCJK-Regular.ttc','Noto Sans Arabic':'NotoSansArabic-Regular.ttf',
           'Noto Sans Hebrew':'NotoSansHebrew-Regular.ttf','Noto Sans Devanagari':'NotoSansDevanagari-Regular.ttf'}
    bundled=resource_root()/'assets'/'fonts'/files.get(family,'missing')
    candidates=[str(bundled)] if bundled.is_file() else []
    if Path(family).is_file(): candidates.append(family)
    if shutil.which('fc-match'):
        try:
            value=subprocess.run(['fc-match','-f','%{file}',family],capture_output=True,text=True,timeout=5)
            if value.returncode==0 and value.stdout.strip(): candidates.append(value.stdout.strip())
        except (OSError,subprocess.TimeoutExpired): pass
    candidates += [family,'DejaVuSans.ttf',str(Path(os.environ.get('WINDIR','C:/Windows'))/'Fonts'/'arial.ttf')]
    for candidate in candidates:
        try: return ImageFont.truetype(candidate,max(8,round(size)))
        except OSError: pass
    raise ValueError('Не найден шрифт для субтитров. Установите Noto/DejaVu или импортируйте шрифт.')


def _wrap(text,font,width,spacing=0):
    lines=[]
    line=''
    def measure(value): return font.getlength(value)+max(0,len(graphemes(value))-1)*spacing
    for token in re.findall(r'\S+\s*',text.replace('\n',' ')):
        candidate=line+token
        if not line or measure(candidate.rstrip())<=width:
            line=candidate
        else:
            lines.append(line.rstrip()); line=token.lstrip()
        if measure(line.rstrip())>width:
            fragment=''
            for char in graphemes(line):
                if fragment and measure(fragment+char)>width:
                    lines.append(fragment.rstrip()); fragment=''
                fragment+=char
            line=fragment
    if line.strip(): lines.append(line.rstrip())
    return lines or [text]


def _resolved(config):
    if config.template_id=='clean' and config.preset not in {'clean','yellow','word','kinetic'}:
        # Legacy callers can still choose only preset. Preserve manual overrides
        # instead of resetting a user's edits whenever a render begins.
        from .subtitle_styles import builtin_templates
        template=next((v for v in builtin_templates() if v['id']==config.preset),None)
        if template:
            defaults=Subtitles().model_dump(); values=config.model_dump()
            for key,value in template['style'].items():
                if values.get(key)==defaults.get(key): values[key]=value
            values['template_id']=template['id']
            return Subtitles.model_validate(values)
    return config


def write_subtitles(cues: list[Cue], config: Subtitles, output_dir: Path, width: int, height: int):
    config=_resolved(config)
    output_dir.mkdir(parents=True,exist_ok=True)
    scale=min(width,height)/1080
    size=max(8,config.size*scale)
    # Reference margins scale with the short side. Never allow all drawable
    # width to disappear when a high-margin landscape preset becomes portrait.
    horizontal=min(width*.20,max(width*.035,config.margin_horizontal*scale))
    vertical=min(height*.3,max(height*.05,config.margin*scale))
    available=width-2*horizontal
    alignment={'bottom':2,'center':5,'top':8}[config.position]
    font=config.font.replace(',',' ').replace('\n',' ').replace('\r',' ')
    primary='#ffff00' if config.preset=='yellow' else config.accent_color if config.preset=='karaoke' else config.color
    secondary=config.color if config.preset=='karaoke' else config.accent_color
    background_alpha=round(255*(1-config.background_opacity))
    back=f'&H{background_alpha:02X}'+config.background_color[5:7]+config.background_color[3:5]+config.background_color[1:3]
    # ASS's background box is carried by its outline color, allowing an alpha
    # independent from the visible glyphs. BorderStyle1 uses normal outline.
    outline_color=back if config.background else _ass_color(config.outline_color)
    outline=max(4*scale,config.outline*scale) if config.background else config.outline*scale
    bold=(-1 if config.bold and config.font_weight>=600 else 0)
    style=f'Default,{font},{size},{_ass_color(primary)},{_ass_color(secondary)},{outline_color},{back},{bold},{-1 if config.italic else 0},0,0,100,100,{config.spacing*scale},0,{3 if config.background else 1},{outline},{config.shadow*scale},{alignment},{round(horizontal)},{round(horizontal)},{round(vertical)},1'
    header=f'[Script Info]\nScriptType: v4.00+\nPlayResX: {width}\nPlayResY: {height}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: {style}\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
    warnings=[]; events=[]; renderer_cues=[]
    for cue in cues:
        original=cue.text.upper() if config.uppercase else cue.text
        family=fallback_font(original,font)
        measuring=measure_font(family,size)
        animation=config.animation
        if animation in {'letters','burst'} and text_script(original) in {'rtl','hebrew','devanagari'}:
            animation='fade'
            warnings.append('Посимвольная анимация заменена фразовым fade для сохранения связного письма.')
        preset=config.preset
        if preset in {'word','word_pop','karaoke'} and not cue.words:
            if config.word_timing_fallback=='error':
                raise ValueError('Для пословного стиля нужны реальные word timestamps; выберите фразовый fallback.')
            warnings.append('Нет достоверных word timestamps: вместо пословной подсветки применяется фразовый стиль.')
            preset='phrase_pop' if preset in {'word','word_pop'} else 'clean'
            animation='pop' if preset=='phrase_pop' else 'fade'
        chunks=[]
        if preset in {'word','word_pop'}:
            chunks=[(w.start,w.end,w.text.upper() if config.uppercase else w.text,False) for w in cue.words]
        elif preset=='karaoke':
            pieces=[];cursor=cue.start
            for word in cue.words:
                gap=max(0,round((word.start-cursor)*100))
                if gap: pieces.append(r'{\k'+str(gap)+'} ')
                pieces.append(r'{\kf'+str(max(1,round((word.end-word.start)*100)))+'}'+escape_ass(word.text.upper() if config.uppercase else word.text)+' ')
                cursor=word.end
            # Word-informed phrases preserve true timestamps. Oversized karaoke
            # cues become successive bounded groups instead of clipping.
            for offset in range(0,len(cue.words),config.max_words):
                group=cue.words[offset:offset+config.max_words]
                body='';cursor=group[0].start
                for word in group:
                    gap=max(0,round((word.start-cursor)*100))
                    if gap: body+=r'{\k'+str(gap)+'} '
                    body+=r'{\kf'+str(max(1,round((word.end-word.start)*100)))+'}'+escape_ass(word.text.upper() if config.uppercase else word.text)+' '
                    cursor=word.end
                chunks.append((group[0].start,group[-1].end,body,True))
        else:
            words=original.split()
            max_words=max(3,config.max_words) if config.preset in {'word','word_pop'} and not cue.words else config.max_words
            groups=[' '.join(words[i:i+max_words]) for i in range(0,len(words),max_words)] if len(words)>max_words else [original]
            pages=[]
            for group in groups:
                lines=_wrap(group,measuring,available,config.spacing*scale)
                pages.extend('\n'.join(lines[i:i+config.max_lines]) for i in range(0,len(lines),config.max_lines))
            weights=[max(1,len(graphemes(p))) for p in pages];total=sum(weights);cursor=cue.start
            for index,(page,weight) in enumerate(zip(pages,weights)):
                end=cue.end if index==len(pages)-1 else cursor+(cue.end-cue.start)*weight/total
                chunks.append((cursor,end,page,False));cursor=end
            if len(pages)>1 and not cue.words:
                warnings.append('Длинная реплика разбита на читаемые фразы внутри её известного интервала; внутренние границы оценочные.')
        for start,end,body,tagged in chunks:
            if end<=start: continue
            visible=re.sub(r'\{[^}]*\}','',body) if tagged else body
            prefix='{\\fn'+family+'}' if family!=font else ''
            prefix+='{\\b'+str(config.font_weight if config.bold else 400)+'}'
            if config.preset=='karaoke' and not cue.words: prefix+='{\\1c'+_ass_color(config.color)+'}'
            largest=max(measuring.getlength(line) for line in visible.split('\n')) if visible else 1
            if largest>available:
                fitted=max(8,size*available/largest)
                prefix+='{\\fs'+f'{fitted:.2f}'+'}'
            if config.glow: prefix+='{\\blur'+f'{config.glow*scale:.2f}'+'}'
            fade=max(20,round(130/config.animation_speed))
            if animation=='fade': prefix+=r'{\fad('+str(fade)+','+str(fade)+')}'
            elif animation=='pop':
                initial=max(55,100-18*config.animation_intensity)
                prefix+=r'{\fscx'+f'{initial:g}'+r'\fscy'+f'{initial:g}'+r'\t(0,'+str(fade)+r',\fscx100\fscy100)}'
            if cue.accent or preset=='bold_shorts': prefix+='{\\1c'+_ass_color(config.accent_color)+'}'
            if animation in {'letters','burst'} and not tagged:
                glyphs=graphemes(body)
                reveal=min((end-start)*.65,max(.08,len(glyphs)*.035/config.animation_speed))
                for index in range(1,len(glyphs)+1):
                    when=start+reveal*(index-1)/max(1,len(glyphs));until=start+reveal*index/max(1,len(glyphs)) if index<len(glyphs) else end
                    partial=escape_ass(''.join(glyphs[:index]))
                    tag=r'{\fscx115\fscy115\t(0,80,\fscx100\fscy100)}' if animation=='burst' else ''
                    events.append(f'Dialogue: 0,{_ass_time(when)},{_ass_time(until)},Default,,0,0,0,,{prefix}{tag}{partial}')
            else:
                rendered=body if tagged else escape_ass(body)
                events.append(f'Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Default,,0,0,0,,{prefix}{rendered}')
            renderer_cues.append({'start':start,'end':end,'text':visible,'font':family})
    metadata={'cue_timing':'final','cues':[c.model_dump() for c in cues], 'style':config.model_dump(),
              'renderer':'libass','renderer_cues':renderer_cues,'warnings':sorted(set(warnings)),
              'word_timing_source':'provided' if any(c.words for c in cues) else 'unavailable_phrase_fallback'}
    (output_dir/'captions.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf-8')
    (output_dir/'captions.srt').write_text('\n\n'.join(f'{i+1}\n{_srt_time(c.start)} --> {_srt_time(c.end)}\n{c.text}' for i,c in enumerate(cues))+'\n',encoding='utf-8')
    (output_dir/'captions.ass').write_text(header+'\n'.join(events)+'\n',encoding='utf-8')
    return ['captions.json','captions.srt','captions.ass']
