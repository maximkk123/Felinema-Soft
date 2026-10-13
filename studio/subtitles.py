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


def write_subtitles(cues: list[Cue], config: Subtitles, output_dir: Path, width: int, height: int):
    output_dir.mkdir(parents=True,exist_ok=True)
    (output_dir/'captions.json').write_text(json.dumps({'cue_timing':'final','cues':[c.model_dump() for c in cues]},ensure_ascii=False,indent=2),encoding='utf-8')
    (output_dir/'captions.srt').write_text('\n\n'.join(f'{i+1}\n{_srt_time(c.start)} --> {_srt_time(c.end)}\n{c.text}' for i,c in enumerate(cues))+'\n',encoding='utf-8')
    scale=min(width,height)/1080; size=max(8,config.size*scale)
    # Strip delimiters in font family to keep the style a single field.
    font=config.font.replace(',',' ').replace('\n',' ').replace('\r',' ')
    alignment={'bottom':2,'center':5,'top':8}[config.position]
    primary='#ffff00' if config.preset=='yellow' else config.color
    style=f'Default,{font},{size},{_ass_color(primary)},{_ass_color(config.accent_color)},{_ass_color(config.outline_color)},&H99000000,{-1 if config.bold else 0},{-1 if config.italic else 0},0,0,100,100,{config.spacing},0,{3 if config.background or config.preset=="box" else 1},{config.outline*scale},{config.shadow*scale},{alignment},20,20,{round(config.margin*scale)},1'
    header=f'[Script Info]\nScriptType: v4.00+\nPlayResX: {width}\nPlayResY: {height}\nWrapStyle: 0\nScaledBorderAndShadow: yes\n\n[V4+ Styles]\nFormat: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\nStyle: {style}\n\n[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n'
    events=[]
    for cue in cues:
        text=escape_ass(cue.text.upper() if config.uppercase else cue.text)
        chunks=[(cue.start,cue.end,text)]
        if config.preset in ('word','karaoke'):
            if not cue.words: raise ValueError('Word/karaoke subtitles require actual word timestamps; choose clean or import timed words')
            if config.preset=='word': chunks=[(w.start,w.end,escape_ass(w.text.upper() if config.uppercase else w.text)) for w in cue.words]
            else:
                pieces=[]; cursor=cue.start
                for word in cue.words:
                    gap=max(0,round((word.start-cursor)*100))
                    if gap: pieces.append(r'{\k'+str(gap)+'} ')
                    pieces.append(r'{\kf'+str(max(1,round((word.end-word.start)*100)))+'}'+escape_ass(word.text)+' '); cursor=word.end
                chunks=[(cue.start,cue.end,''.join(pieces))]
        for start,end,body in chunks:
            words=body.split()
            if len(words)>config.max_words and '\\k' not in body:
                body=r'\N'.join(' '.join(words[i:i+config.max_words]) for i in range(0,len(words),config.max_words))
            prefix=''
            if config.animation=='fade': prefix=r'{\fad(100,100)}'
            elif config.animation=='pop': prefix=r'{\fscx85\fscy85\t(0,130,\fscx100\fscy100)}'
            elif config.animation in ('letters','burst'):
                # Cyrillic/Latin graphemes are revealed together; combining marks never detach.
                # Contextual RTL/Indic shaping cannot be safely split into separate glyph events.
                if any(unicodedata.bidirectional(ch) in ('R','AL','AN') or 0x900<=ord(ch)<=0xdff for ch in cue.text):
                    raise ValueError('Letters/burst поддерживают кириллицу и латиницу; для сложных письменностей выберите fade/pop')
                graphemes=[]
                for char in (cue.text.upper() if config.uppercase else cue.text):
                    if graphemes and (unicodedata.combining(char) or char=='\u200d' or graphemes[-1].endswith('\u200d')): graphemes[-1]+=char
                    else: graphemes.append(char)
                reveal=min(.6,(end-start)*.6); count=max(1,len(graphemes))
                for index in range(1,count+1):
                    when=start+reveal*(index-1)/count
                    until=start+reveal*index/count if index<count else end
                    partial=escape_ass(''.join(graphemes[:index]))
                    tag=r'{\fscx120\fscy120\t(0,80,\fscx100\fscy100)}' if config.animation=='burst' else ''
                    events.append(f'Dialogue: 0,{_ass_time(when)},{_ass_time(until)},Default,,0,0,0,,{tag}{partial}')
                continue
            if cue.accent: prefix+='{\\1c'+_ass_color(config.accent_color)+'}'
            events.append(f'Dialogue: 0,{_ass_time(start)},{_ass_time(end)},Default,,0,0,0,,{prefix}{body}')
    (output_dir/'captions.ass').write_text(header+'\n'.join(events)+'\n',encoding='utf-8')
    return ['captions.json','captions.srt','captions.ass']
