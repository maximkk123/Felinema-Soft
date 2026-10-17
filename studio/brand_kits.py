"""Six original local brand compositions and source-bound export assets.

Only local raster composition lives here. Provider generation and external
YouTube changes are separate explicit operations.
"""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Literal

from PIL import Image, ImageDraw, ImageOps
from pydantic import BaseModel, ConfigDict, Field

from .branding import BrandingConfig, _font, gradient
from .runtime import atomic_json

ART_VERSION = 'six-concepts-v1'
SAFE = (507, 509, 2053, 932)  # 1546 × 423 centred in 2560 × 1440.
CONCEPTS = [
    {'id':'botanical','name':'Живая природа','description':'Слои ландшафта, органические листья и спокойная композиция.', 'colors':['#102F2A','#D5BC76','#F8F3DE'],'font':'DejaVu Sans','topic':'Природа и её скрытые связи','mood':'Спокойное любопытство'},
    {'id':'noir','name':'Архив историй','description':'Кинематографический архив: рама, световой сектор и диагональные метки.', 'colors':['#191923','#DE805C','#FFF2DB'],'font':'DejaVu Serif','topic':'Истории мест и забытые открытия','mood':'Интрига без сенсационности'},
    {'id':'technology','name':'Система знаний','description':'Чертёжная сетка, связанные узлы и орбитальная геометрия.', 'colors':['#071D30','#54D8DC','#EDF9FF'],'font':'DejaVu Sans','topic':'Как устроены технологии','mood':'Ясность и исследование'},
    {'id':'atlas','name':'Полевой атлас','description':'Картографические линии, компас и бумажная редакционная карточка.', 'colors':['#E8DFC5','#B75C38','#263A34'],'font':'DejaVu Serif','topic':'Путешествия через географию и время','mood':'Наблюдательное открытие'},
    {'id':'storybook','name':'Мастерская сказок','description':'Бумажные холмы, облака, звёзды и книжный медальон.', 'colors':['#EFE0CB','#A6534F','#432C42'],'font':'DejaVu Serif','topic':'Авторские истории о маленьких открытиях','mood':'Тепло и воображение'},
    {'id':'editorial','name':'Новый взгляд','description':'Асимметричные цветовые плоскости, крупная рамка и газетный ритм.', 'colors':['#F3F0E7','#D95842','#202723'],'font':'DejaVu Sans','topic':'Идеи, культура и повседневные наблюдения','mood':'Выразительно и по существу'},
]


class BrandArtConfig(BaseModel):
    model_config = ConfigDict(extra='forbid',allow_inf_nan=False)
    concept: Literal['botanical','noir','technology','atlas','storybook','editorial'] = 'botanical'
    background_asset_id: str | None = Field(None,max_length=100)
    avatar_asset_id: str | None = Field(None,max_length=100)
    image_strength: float = Field(.64,ge=0,le=1)
    image_focus_x: float = Field(.5,ge=0,le=1)
    image_focus_y: float = Field(.5,ge=0,le=1)
    title_alignment: Literal['concept','left','center'] = 'concept'


def concept_defaults(ident):
    item=next((row for row in CONCEPTS if row['id']==ident),None)
    if item is None:raise ValueError('Неизвестная концепция оформления.')
    return {'background_color':item['colors'][0],'accent_color':item['colors'][1],
            'text_color':item['colors'][2],'font':item['font']}


def source_image(path):
    with Image.open(path) as image:
        if image.width*image.height>40_000_000:raise ValueError('Изображение слишком велико для оформления (до 40 MP).')
        image.load()
        return ImageOps.exif_transpose(image).convert('RGB')


def _canvas(config,art,size,source=None):
    # Work in a common coordinate system so banner/background/thumbnail share
    # actual geometry, not just the same palette.
    w,h=size
    canvas=gradient((2560,1440),config.background_color,config.background_color)
    if source is not None:
        crop=ImageOps.fit(source,canvas.size,method=Image.Resampling.LANCZOS,centering=(art.image_focus_x,art.image_focus_y))
        canvas=Image.blend(canvas,crop,art.image_strength)
    d=ImageDraw.Draw(canvas);a=config.accent_color;t=config.text_color;b=config.background_color
    kind=art.concept
    if kind=='botanical':
        d.polygon([(0,1440),(0,910),(380,640),(770,1000),(1250,780),(1720,1110),(2120,790),(2560,1010),(2560,1440)],fill=a)
        d.polygon([(0,1440),(0,1190),(510,980),(1000,1230),(1480,1060),(2040,1280),(2560,1100),(2560,1440)],fill=b)
        for x,y,r in [(230,320,170),(2230,260,200),(2210,1100,180)]:
            d.arc((x-r,y-r,x+r,y+r),25,285,fill=a,width=9)
            for n in range(5):
                dy=n*60;d.ellipse((x-58,y-140+dy,x+40,y-90+dy),outline=a,width=5)
        d.ellipse((1850,-380,3000,770),outline=a,width=3)
    elif kind=='noir':
        d.polygon([(1560,0),(2560,0),(2560,1440),(2180,1440)],fill=a)
        d.polygon([(1780,0),(2050,0),(2470,1440),(2200,1440)],fill=b)
        d.rectangle((130,150,2430,1290),outline=t,width=5)
        for x in range(210,2350,130):
            d.rectangle((x,175,x+60,220),fill=a);d.rectangle((x,1220,x+60,1265),fill=a)
        d.line((310,340,1000,340),fill=a,width=12)
        for n in range(12):d.line((100+n*20,950,220+n*20,1070),fill=a,width=5)
    elif kind=='technology':
        for x in range(0,2560,100):d.line((x,0,x,1440),fill='#173748',width=2)
        for y in range(0,1440,100):d.line((0,y,2560,y),fill='#173748',width=2)
        for r in (180,290,390):d.ellipse((2140-r,350-r,2140+r,350+r),outline=a,width=4)
        points=[(100,1050),(300,1050),(500,1190),(850,1190),(1100,1030),(1600,1030)]
        d.line(points,fill=a,width=7)
        for x,y in points:d.ellipse((x-14,y-14,x+14,y+14),fill=t)
        for x,y in [(220,300),(780,230),(1750,1220)]:d.rectangle((x,y,x+130,y+12),fill=a)
    elif kind=='atlas':
        for n in range(13):
            pts=[(x,round(140+n*97+65*math.sin(x/260+n*.8))) for x in range(-20,2580,15)]
            d.line(pts,fill=a,width=2)
        for x in range(100,2560,320):d.line((x,90,x,1350),fill='#C8B994',width=2)
        for y in range(90,1440,240):d.line((100,y,2460,y),fill='#C8B994',width=2)
        cx,cy=2230,300
        d.ellipse((cx-150,cy-150,cx+150,cy+150),outline=t,width=5)
        d.polygon([(cx,cy-125),(cx+42,cy),(cx,cy+125),(cx-42,cy)],fill=t)
        d.polygon([(cx-125,cy),(cx,cy-42),(cx+125,cy),(cx,cy+42)],fill=a)
    elif kind=='storybook':
        for x,y,r in [(210,250,125),(530,230,180),(2170,220,150),(2350,400,120)]:d.ellipse((x-r,y-r/2,x+r,y+r/2),fill='#FFF5DF')
        d.polygon([(0,1440),(0,1110),(430,850),(850,1160),(1270,910),(1760,1160),(2190,920),(2560,1120),(2560,1440)],fill='#B895B0')
        d.polygon([(0,1440),(0,1310),(420,1130),(1020,1370),(1490,1120),(2030,1330),(2560,1210),(2560,1440)],fill=a)
        for x,y in [(700,300),(1730,280),(2050,700),(350,730)]:
            d.polygon([(x,y-24),(x+8,y-7),(x+25,y),(x+8,y+7),(x,y+24),(x-8,y+7),(x-25,y),(x-8,y-7)],fill=t)
    else:
        d.rectangle((0,0,540,1440),fill=a);d.rectangle((2160,0,2560,1440),fill=t)
        d.rectangle((200,200,2310,1240),outline=t,width=14)
        d.ellipse((1900,-400,2980,680),fill=a)
        for y in range(1050,1220,33):d.line((700,y,1470,y),fill=t,width=4)
        d.rectangle((70,850,190,1170),fill=b)
    return canvas.resize((w,h),Image.Resampling.LANCZOS)


def _text_layer(base,config,art,title,tagline,*,safe=SAFE):
    image=base.copy();d=ImageDraw.Draw(image)
    left,top,right,bottom=safe
    # A measured, opaque central surface guarantees contrast on arbitrary user
    # or generated imagery. Every essential glyph remains within mobile crop.
    d.rounded_rectangle((left+18,top+16,right-18,bottom-16),radius=20,fill=config.background_color)
    left_aligned=art.title_alignment=='left' or (art.title_alignment=='concept' and art.concept in {'noir','atlas','editorial'})
    x=left+70 if left_aligned else (left+right)/2
    anchor='lm' if left_aligned else 'mm';width=right-left-140
    font=_font(title,config.font,112,width)
    y=top+168 if tagline else (top+bottom)/2
    d.text((x,y),title,font=font,fill=config.text_color,anchor=anchor)
    boxes=[list(d.textbbox((x,y),title,font=font,anchor=anchor))]
    if tagline:
        font=_font(tagline,config.font,43,width);y=bottom-98
        d.text((x,y),tagline,font=font,fill=config.accent_color,anchor=anchor)
        boxes.append(list(d.textbbox((x,y),tagline,font=font,anchor=anchor)))
    if any(box[0]<left or box[1]<top or box[2]>right or box[3]>bottom for box in boxes):
        raise ValueError('Текст не помещается в безопасную область. Сократите название/слоган.')
    return image,boxes


def render_concept_preview(output:Path,config:BrandingConfig,art:BrandArtConfig):
    """Render the same catalog image as a kit without creating unused exports."""
    import tempfile
    output=Path(output);output.parent.mkdir(parents=True,exist_ok=True)
    base=_canvas(config,art,(2560,1440))
    preview,_=_text_layer(base,config,art,config.channel_name.strip() or 'Felinema',
                          config.tagline or 'Felinema',safe=(260,410,2300,1030))
    with tempfile.NamedTemporaryFile(dir=output.parent,suffix='.jpg',delete=False) as stream:
        temporary=Path(stream.name)
    try:
        preview.resize((1280,720),Image.Resampling.LANCZOS).save(temporary,quality=94)
        temporary.replace(output)
    finally:
        temporary.unlink(missing_ok=True)


def render_kit(output_dir:Path,config:BrandingConfig,art:BrandArtConfig|None=None,*,background=None,avatar=None,source_identity=None):
    output_dir=Path(output_dir);output_dir.mkdir(parents=True,exist_ok=True)
    art=art or BrandArtConfig();title=config.channel_name.strip() or 'Felinema'
    background_image=source_image(background) if background else None
    base=_canvas(config,art,(2560,1440),background_image)
    base.save(output_dir/'banner-no-text.png')
    banner,boxes=_text_layer(base,config,art,title,config.tagline)
    banner.save(output_dir/'banner.png');banner.save(output_dir/'banner.jpg',quality=94,optimize=True)
    if (output_dir/'banner.png').stat().st_size>6*1024*1024:
        raise ValueError('Шапка PNG превышает 6 MB; используйте меньшую детализацию исходника или JPEG.')
    guide=banner.copy();ImageDraw.Draw(guide).rectangle(SAFE,outline='#FFFFFF',width=4)
    guide.save(output_dir/'banner-safe-area.png')
    # Exports are actual device crops, with no guide drawn into upload originals.
    banner.resize((1280,720),Image.Resampling.LANCZOS).save(output_dir/'preview-tv.jpg',quality=92)
    banner.crop((0,509,2560,932)).resize((1280,212),Image.Resampling.LANCZOS).save(output_dir/'preview-desktop.jpg',quality=92)
    banner.crop(SAFE).save(output_dir/'preview-mobile.jpg',quality=92)
    avatar_image=ImageOps.fit(source_image(avatar),(800,800),method=Image.Resampling.LANCZOS) if avatar else _canvas(config,art,(800,800),background_image)
    if not avatar:
        d=ImageDraw.Draw(avatar_image);d.ellipse((125,125,675,675),fill=config.background_color,outline=config.accent_color,width=8)
        initials=''.join(word[0] for word in title.split()[:2]).upper();font=_font(initials,config.font,210,480)
        d.text((400,400),initials,font=font,anchor='mm',fill=config.text_color)
    avatar_image.save(output_dir/'avatar.png')
    circle=avatar_image.convert('RGBA');mask=Image.new('L',(800,800));ImageDraw.Draw(mask).ellipse((0,0,799,799),fill=255);circle.putalpha(mask);circle.save(output_dir/'avatar-circle.png')
    # Related starting assets share the concept and typography; these are
    # editable previews, never a claim of a rendered Story or generated trailer.
    preview,_=_text_layer(base,config,art,title,config.tagline or 'Felinema',safe=(260,410,2300,1030))
    preview.resize((1280,720),Image.Resampling.LANCZOS).save(output_dir/'thumbnail-example.jpg',quality=94)
    base.resize((1920,1080),Image.Resampling.LANCZOS).save(output_dir/'video-background.jpg',quality=94)
    subtitle=Image.new('RGBA',(1280,720));d=ImageDraw.Draw(subtitle)
    text='Ваш текст / Your story';font=_font(text,config.font,44,1040)
    d.rounded_rectangle((100,560,1180,670),radius=20,fill=config.background_color)
    d.text((640,615),text,font=font,anchor='mm',fill=config.text_color);subtitle.save(output_dir/'subtitle-example.png')
    hook,_=_text_layer(base,config,art,title,config.tagline or 'Новая история',safe=(300,420,2260,1020));hook.resize((1280,720),Image.Resampling.LANCZOS).save(output_dir/'hook-example.jpg',quality=94)
    templates={'thumbnail':{'style':'editorial' if art.concept in {'editorial','atlas'} else 'cinematic','font':config.font,'text_color':config.text_color,'accent_color':config.accent_color},
        'subtitles':{'font_family':config.font,'font_color':config.text_color,'background_color':config.background_color},
        'hook':{'background_color':config.background_color,'text_color':config.text_color,'font':config.font},
        'visual_style':next(row['description'] for row in CONCEPTS if row['id']==art.concept)}
    files=['avatar.png','avatar-circle.png','banner.png','banner.jpg','banner-no-text.png','banner-safe-area.png','preview-tv.jpg','preview-desktop.jpg','preview-mobile.jpg','thumbnail-example.jpg','video-background.jpg','subtitle-example.png','hook-example.jpg','branding.json']
    metadata={'version':ART_VERSION,'files':files,'avatar':{'width':800,'height':800},'banner':{'width':2560,'height':1440,'safe_area':list(SAFE),'text_boxes':boxes,'max_bytes':6*1024*1024},
        'provider':'local_pillow','api_cost_usd':0,'api_cost_scope':'local_composition_only; source_generation_accounted_separately','youtube_changes_applied':False,'platform_logo_used':False,'config':config.model_dump(),'art':art.model_dump(),'sources':source_identity or {},'templates':templates,
        'guidance':{'source':'https://support.google.com/youtube/answer/2972003','reference_date':'2026-10-14','current_live_verification':False,'note':'2560×1440 export; central safe crop scaled from 1546×423. Device crops are illustrative; actual viewport varies.'}}
    metadata['sha256']={name:hashlib.sha256((output_dir/name).read_bytes()).hexdigest() for name in files if name!='branding.json'}
    atomic_json(output_dir/'branding.json',metadata)
    return metadata


def resolve_art_sources(data_dir,art):
    from .store import Store
    from .paths import contained_file
    library=Store(data_dir);paths={};identities={}
    for role,ident in [('background',art.background_asset_id),('avatar',art.avatar_asset_id)]:
        if not ident:continue
        asset=library.asset(ident)
        if asset['category']!='image':raise ValueError('Для оформления выберите изображение из медиатеки.')
        path=contained_file(Path(data_dir)/'assets',Path(asset['path']).name)
        digest=hashlib.sha256(path.read_bytes()).hexdigest()
        if digest!=asset['hash']:raise ValueError('Исходник оформления изменён; импортируйте его снова.')
        source_image(path)
        paths[role]=path;identities[role]={'asset_id':ident,'sha256':digest,'provenance':{key:asset.get('metadata',{}).get(key) for key in ('provider','model','ai_generated','source_project_id','request_id')}}
    return paths,identities
