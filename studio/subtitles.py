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


@lru_cache(maxsize=32)
def fallback_ass_scale(family, preferred):
    """Keep automatic script fallback legible with ASS's cell-based font size.

    libass sizes an em relative to ascent+descent. Noto Arabic's tall cell
    otherwise shrinks visible glyphs to almost half the default Latin height.
    Only automatic bundled script fallbacks are adjusted; explicitly selected
    and imported fonts retain their authored sizing. Measure at a large size
    to avoid integer rounding varying between output resolutions.
    """
    if family == preferred or family not in {'Noto Sans Arabic', 'Noto Sans CJK SC', 'Noto Sans Hebrew', 'Noto Sans Devanagari'}:
        return 1.0
    reference=sum(measure_font('DejaVu Sans',1024).getmetrics())
    actual=sum(measure_font(family,1024).getmetrics())
    return min(2.0,max(1.0,actual/reference))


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
        # Names and numbers stay intact; the final event scales an unbreakable
        # token to fit. CJK has no word separators, so grapheme wrapping is valid.
        if measure(line.rstrip())>width and text_script(line)=='cjk':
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


def _entry_tags(animation, config, duration, width, height, vertical, available, scale, target_y=None):
    """Portable libass animations; all timings are relative to this event."""
    ms=max(1,round(duration*1000))
    fade=min(max(20,round(180/config.animation_speed)),max(1,ms//3))
    x=width/2
    y=target_y if target_y is not None else {'bottom':height-vertical,'center':height/2,'top':vertical}[config.position]
    amount=36*scale*config.animation_intensity
    intensity=config.animation_intensity
    if animation=='fade':
        return r'{\fad('+str(fade)+','+str(fade if config.exit_animation=='fade' else 0)+')}'
    if animation=='pop':
        initial=max(55,100-18*intensity)
        return r'{\fscx'+f'{initial:g}'+r'\fscy'+f'{initial:g}'+r'\t(0,'+str(fade)+r',0.65,\fscx100\fscy100)}'
    if animation=='bounce':
        initial=max(40,100-35*intensity);peak=100+12*intensity
        return ('{\\fscx%.2f\\fscy%.2f\\t(0,%d,0.55,\\fscx%.2f\\fscy%.2f)\\t(%d,%d,1.5,\\fscx100\\fscy100)}'
                %(initial,initial,fade,peak,peak,fade,min(ms,fade*2)))
    if animation in {'slide_left','slide_right','rise','drop'}:
        dx={'slide_left':-amount*2,'slide_right':amount*2}.get(animation,0)
        dy={'rise':amount,'drop':-amount}.get(animation,0)
        return '{\\move(%.2f,%.2f,%.2f,%.2f,0,%d)\\fad(%d,0)}'%(x+dx,y+dy,x,y,fade,fade)
    if animation=='wipe':
        left=max(0,round((width-available)/2));right=round(width-left)
        return '{\\clip(%d,0,%d,%d)\\t(0,%d,0.8,\\clip(%d,0,%d,%d))}'%(left,left,height,fade*2,left,right,height)
    if animation=='stretch':
        initial=max(15,100-60*intensity)
        return '{\\fscx%.2f\\t(0,%d,0.6,\\fscx100)}'%(initial,fade*2)
    if animation=='blur_reveal':
        return '{\\blur%.2f\\alpha&HFF&\\t(0,%d,\\blur%.2f\\alpha&H00&)}'%(max(1,8*scale*intensity),fade*2,config.glow*scale)
    if animation=='pulse':
        peak=100+8*intensity
        return '{\\t(0,%d,0.7,\\fscx%.2f\\fscy%.2f)\\t(%d,%d,1.5,\\fscx100\\fscy100)}'%(fade,peak,peak,fade,min(ms,fade*3))
    if animation=='tilt':
        return '{\\frz%.2f\\t(0,%d,0.6,\\frz0)}'%(8*intensity,fade*2)
    return ''


def _word_groups(words, config, measuring, available, spacing):
    """Partition using supplied words/times without inventing alignments."""
    groups=[];current=[]
    for word in words:
        candidate=current+[word]
        lines=_wrap(' '.join(w.text for w in candidate),measuring,available,spacing)
        if current and (len(candidate)>config.max_words or len(lines)>config.max_lines):
            groups.append(current);current=[]
        current.append(word)
    if current:groups.append(current)
    return groups


def _mark_keywords(body, config):
    keywords={word.casefold() for word in config.keywords if word.strip()}
    if not keywords:return escape_ass(body)
    return ''.join(('{\\1c'+_ass_color(config.accent_color)+'}'+escape_ass(token)+'{\\1c'+_ass_color(config.color)+'}')
                   if token.casefold() in keywords else escape_ass(token)
                   for token in re.findall(r'\w+(?:[-’\']\w+)*|[^\w]+',body,flags=re.UNICODE))


def write_subtitles(cues: list[Cue], config: Subtitles, output_dir: Path, width: int, height: int, *, selection_context=None, font_bundle=None, export_fonts=True):
    from .subtitle_policy import select_subtitle_style
    config,selection=select_subtitle_style(config,cues,width,height,selection_context)
    config=_resolved(config)
    if config.font_asset and (font_bundle is None or font_bundle.asset_id != config.font_asset):
        raise ValueError('Импортированный шрифт должен быть разрешён по исходным байтам выбранного материала до рендера.')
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
    karaoke=config.word_mode=='karaoke'
    primary='#ffff00' if config.preset=='yellow' else config.accent_color if karaoke else config.color
    secondary=config.color if karaoke else config.accent_color
    background_alpha=round(255*(1-config.background_opacity))
    back=f'&H{background_alpha:02X}'+config.background_color[5:7]+config.background_color[3:5]+config.background_color[1:3]
    # ASS's background box is carried by its outline color, allowing an alpha
    # independent from the visible glyphs. BorderStyle1 uses normal outline.
    outline_color=back if config.background else _ass_color(config.outline_color)
    outline=max(4*scale,config.outline*scale) if config.background else config.outline*scale
    bold=(-1 if config.bold and config.font_weight>=600 else 0)
    style=f'Default,{font},{size},{_ass_color(primary)},{_ass_color(secondary)},{outline_color},{back},{bold},{-1 if config.italic else 0},0,0,100,100,{config.spacing*scale},0,{3 if config.background else 1},{outline},{config.shadow*scale},{alignment},{round(horizontal)},{round(horizontal)},{round(vertical)},1'
    header=f'[Script Info]\nScriptType: v4.00+\nPlayResX: {width}\nPlayResY: {height}\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: {style}\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
    warnings=[]; events=[]; renderer_cues=[]; font_families_used=set()

    def add_event(start,end,prefix,body,animation,target_y=None,line_step=None):
        duration=end-start
        if duration<=0:return
        if target_y is None and (config.line_spacing!=1.15 or line_step is not None) and r'\N' in body:
            lines=body.split(r'\N');count=len(lines)
            anchor={'bottom':height-vertical,'center':height/2,'top':vertical}[config.position]
            for index,line in enumerate(lines):
                offset={'bottom':index-count+1,'center':index-(count-1)/2,'top':index}[config.position]
                add_event(start,end,prefix,line,animation,anchor+offset*(line_step or size*config.line_spacing))
            return
        entry=_entry_tags(animation,config,duration,width,height,vertical,available,scale,target_y)
        if target_y is not None and animation not in {'slide_left','slide_right','rise','drop'}:
            prefix+='{\\pos(%.2f,%.2f)}'%(width/2,target_y)
        exit_ms=min(max(20,round(150/config.animation_speed)),max(1,round(duration*1000/3)))
        last=max(0,round(duration*1000)-exit_ms)
        exit_tags=''
        if config.exit_animation=='fade' and animation!='fade':exit_tags=r'{\fad(0,'+str(exit_ms)+')}'
        elif config.exit_animation=='shrink':exit_tags='{\\t(%d,%d,\\fscx65\\fscy65\\alpha&HFF&)}'%(last,round(duration*1000))
        if config.exit_animation=='slide':
            # ASS accepts only one move/pos per event. A separate final event
            # preserves a real outgoing motion even for incoming slide styles.
            cut=end-exit_ms/1000
            events.append(f'Dialogue: 0,{_ass_time(start)},{_ass_time(cut)},Default,,0,0,0,,{prefix}{entry}{body}')
            x=width/2;y=target_y if target_y is not None else {'bottom':height-vertical,'center':height/2,'top':vertical}[config.position]
            moving='{\\move(%.2f,%.2f,%.2f,%.2f,0,%d)\\fad(0,%d)}'%(x,y,x+60*scale*config.animation_intensity,y,exit_ms,exit_ms)
            outgoing_prefix=re.sub(r'\{\\pos\([^}]+\)\}','',prefix)
            events.append(f'Dialogue: 0,{_ass_time(cut)},{_ass_time(end)},Default,,0,0,0,,{outgoing_prefix}{moving}{body}')
        else:
            events.append(f'Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Default,,0,0,0,,{prefix}{entry}{exit_tags}{body}')

    for cue in cues:
        original=cue.text.upper() if config.uppercase else cue.text
        if config.show_speaker and cue.speaker:
            original=cue.speaker+': '+original
        family=fallback_font(original,font)
        layout=None
        if config.font_asset:
            from .subtitle_fonts import ImportedLayout
            layout=ImportedLayout(font_bundle,size)
            family=font_bundle.alias
            measuring=layout
            font_scale=1.0
        else:
            measuring=measure_font(family,size)
            font_scale=fallback_ass_scale(family,font)
        animation=config.animation
        if animation in {'letters','burst'} and text_script(original) in {'rtl','hebrew','devanagari'}:
            animation='fade'
            warnings.append('Посимвольная анимация заменена фразовым fade для сохранения связного письма.')
        preset=config.preset
        word_mode='single' if preset=='word' else config.word_mode
        if word_mode!='phrase' and not cue.words:
            if config.word_timing_fallback=='error':
                raise ValueError('Для пословного стиля нужны реальные word timestamps; выберите фразовый fallback.')
            warnings.append('Нет достоверных word timestamps: вместо пословной подсветки применяется фразовый стиль.')
            preset='phrase_pop' if preset in {'word','word_pop'} else 'clean'
            animation='pop' if preset=='phrase_pop' else 'fade'
            word_mode='phrase'
        chunks=[]
        if word_mode=='single':
            chunks=[(w.start,w.end,w.text.upper() if config.uppercase else w.text,False) for w in cue.words]
        elif word_mode=='karaoke':
            # Word-informed phrases preserve true timestamps. Oversized karaoke
            # cues become successive bounded groups instead of clipping.
            for group in _word_groups(cue.words,config,measuring,available,config.spacing*scale):
                body='';cursor=group[0].start
                for word in group:
                    gap=max(0,round((word.start-cursor)*100))
                    if gap: body+=r'{\k'+str(gap)+'} '
                    body+=r'{\kf'+str(max(1,round((word.end-word.start)*100)))+'}'+escape_ass(word.text.upper() if config.uppercase else word.text)+' '
                    cursor=word.end
                chunks.append((group[0].start,group[-1].end,body,True))
        elif word_mode in {'highlight','focus'}:
            for group in _word_groups(cue.words,config,measuring,available,config.spacing*scale):
                boundaries=sorted({group[0].start,group[-1].end,*[w.start for w in group],*[w.end for w in group]})
                for start,end in zip(boundaries,boundaries[1:]):
                    pieces=[]
                    for word in group:
                        active=word.start<=start<word.end
                        value=word.text.upper() if config.uppercase else word.text
                        color=config.accent_color if active else config.color
                        tag='{\\1c'+_ass_color(color)+'}'
                        if word_mode=='focus':
                            tag+='{\\bord'+f'{(config.outline+(1.5 if active else 0))*scale:.2f}'+'}'
                        pieces.append(tag+escape_ass(value))
                    chunks.append((start,end,' '.join(pieces),True))
        elif cue.words and ' '.join(cue.text.split())==' '.join(word.text.strip() for word in cue.words):
            groups=_word_groups(cue.words,config,measuring,available,config.spacing*scale)
            for index,group in enumerate(groups):
                body=' '.join(word.text.upper() if config.uppercase else word.text for word in group)
                if config.show_speaker and cue.speaker:body=cue.speaker+': '+body
                body='\n'.join(_wrap(body,measuring,available,config.spacing*scale))
                start=cue.start if index==0 else group[0].start
                end=groups[index+1][0].start if index+1<len(groups) else cue.end
                chunks.append((start,end,body,False))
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
            if config.show_speaker and cue.speaker and word_mode!='phrase':
                body=escape_ass(cue.speaker+': ')+body if tagged else cue.speaker+': '+body
            visible=re.sub(r'\{[^}]*\}','',body) if tagged else body
            prefix='{\\fn'+family+'}' if family!=font else ''
            prefix+='{\\b'+str(config.font_weight if config.bold else 400)+'}'
            if karaoke and not cue.words: prefix+='{\\1c'+_ass_color(config.color)+'}'
            largest=max(measuring.getlength(line) for line in visible.split('\n')) if visible else 1
            fitted=max(8,size*available/largest) if largest>available else size
            if largest>available or font_scale!=1:
                prefix+='{\\fs'+f'{fitted*font_scale:.2f}'+'}'
            # Fallback cell normalization must not also enlarge the gaps
            # between lines. Preserve the user's baseline spacing in pixels.
            line_step=fitted*config.line_spacing if font_scale!=1 or layout is not None else None
            if config.glow: prefix+='{\\blur'+f'{config.glow*scale:.2f}'+'}'
            if cue.accent or preset=='bold_shorts': prefix+='{\\1c'+_ass_color(config.accent_color)+'}'
            if animation in {'letters','burst'} and not tagged:
                glyphs=graphemes(body)
                reveal=min((end-start)*.65,max(.08,len(glyphs)*.035/config.animation_speed))
                for index in range(1,len(glyphs)+1):
                    when=start+reveal*(index-1)/max(1,len(glyphs));until=start+reveal*index/max(1,len(glyphs)) if index<len(glyphs) else end
                    partial=escape_ass(''.join(glyphs[:index]))
                    if layout: partial=layout.ass(partial,fitted)
                    tag=r'{\fscx115\fscy115\t(0,80,\fscx100\fscy100)}' if animation=='burst' else ''
                    add_event(when,until,prefix+tag,partial,'none',line_step=line_step)
            else:
                rendered=body if tagged else _mark_keywords(body,config)
                if layout: rendered=layout.ass(rendered,fitted)
                add_event(start,end,prefix,rendered,animation,line_step=line_step)
            if layout: font_families_used.update(layout.used)
            renderer_cues.append({'start':start,'end':end,'text':visible,'font':family,
                                  'font_size':round(fitted*font_scale,2),'automatic_font_scale':round(font_scale,4),
                                  **({'font_families':layout.evidence(),'render_font_families':sorted(layout.used),'imported_font':font_bundle.evidence()} if layout else {})})
    metadata={'cue_timing':'final','cues':[c.model_dump() for c in cues], 'style':config.model_dump(), 'style_selection':selection,
              'renderer':'libass','renderer_cues':renderer_cues,'warnings':sorted(set(warnings)),
              'word_timing_source':'provided' if any(c.words for c in cues) else 'unavailable_phrase_fallback'}
    font_files=[]
    if font_bundle and config.font_asset:
        if export_fonts:
            font_files.append(font_bundle.export(output_dir,font_families_used))
            metadata['font_bundle_file']=font_files[0]
        metadata['imported_font']=font_bundle.evidence()
        if any(row.get('font_families') and row['font_families'] != [font_bundle.family] for row in renderer_cues):
            metadata['warnings'].append('Отсутствующие в выбранном шрифте символы отображаются поставляемыми резервными шрифтами; текст и время сохранены.')
    (output_dir/'captions.json').write_text(json.dumps(metadata,ensure_ascii=False,indent=2),encoding='utf-8')
    (output_dir/'captions.srt').write_text('\n\n'.join(f'{i+1}\n{_srt_time(c.start)} --> {_srt_time(c.end)}\n{c.text}' for i,c in enumerate(cues))+'\n',encoding='utf-8')
    (output_dir/'captions.vtt').write_text('WEBVTT\n\n'+'\n\n'.join(f'{_srt_time(c.start).replace(",",".")} --> {_srt_time(c.end).replace(",",".")}\n{c.text}' for c in cues)+'\n',encoding='utf-8')
    (output_dir/'captions.ass').write_text(header+'\n'.join(events)+'\n',encoding='utf-8')
    return ['captions.json','captions.srt','captions.vtt','captions.ass']+font_files
