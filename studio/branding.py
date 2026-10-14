"""Own channel graphics and timed video branding; no platform endorsement."""
from __future__ import annotations
from pathlib import Path
from typing import Literal
from pydantic import BaseModel,ConfigDict,Field
from PIL import Image,ImageDraw
from .subtitles import measure_font,fallback_font


class BrandingConfig(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    enabled:bool=False
    channel_name:str=Field('',max_length=100)
    template:Literal['watermark','frame','lower_third','none']='watermark'
    background_color:str=Field('#14241F',pattern=r'^#[0-9a-fA-F]{6}$')
    accent_color:str=Field('#E9AE94',pattern=r'^#[0-9a-fA-F]{6}$')
    text_color:str=Field('#F2F4EE',pattern=r'^#[0-9a-fA-F]{6}$')
    font:str=Field('DejaVu Sans',max_length=100)
    opacity:float=Field(.7,ge=0,le=1)
    position:Literal['top_left','top_right','bottom_left','bottom_right']='top_right'
    scale:float=Field(.23,ge=.1,le=.45)
    margin:float=Field(.045,ge=.01,le=.2)
    frame_width:int=Field(4,ge=1,le=30)
    start:float=Field(0,ge=0)
    end:float|None=Field(None,gt=0)
    show_play_symbol:bool=False
    tagline:str=Field('',max_length=200)


def _rgb(value): return tuple(int(value[i:i+2],16) for i in (1,3,5))


def _font(text,preferred,size,width):
    size=max(10,round(size))
    while True:
        font=measure_font(fallback_font(text,preferred),size)
        if font.getlength(text)<=width or size<=10: return font
        size-=1


def gradient(size,first,second):
    w,h=size
    strip=Image.new('RGB',(1,h))
    a,b=_rgb(first),_rgb(second)
    strip.putdata([tuple(round(x*(1-y/max(1,h-1))+z*y/max(1,h-1)) for x,z in zip(a,b)) for y in range(h)])
    return strip.resize((w,h))


def brand_label_layout(size,config:BrandingConfig):
    """The actual label box used by both painting and surrounding text layout."""
    if not config.enabled or config.template=='none' or config.opacity<=0 or not config.channel_name.strip():
        return None
    w,h=size;unit=min(w,h);margin=round(unit*config.margin)
    box_width=round(w*config.scale)
    font=_font(config.channel_name.strip(),config.font,unit*.029,box_width*.82)
    box_height=max(round(unit*.055),font.size*2)
    x=margin if config.position.endswith('left') else w-margin-box_width
    y=margin if config.position.startswith('top') else h-margin-box_height
    if config.template=='lower_third':
        box_width=min(w-2*margin,round(w*.6));x=margin;y=round(h*.69)
    return {'box':(x,y,x+box_width,y+box_height),'font':font}


def render_brand_overlay(size,config:BrandingConfig,output:Path):
    output.parent.mkdir(parents=True,exist_ok=True)
    w,h=size;unit=min(w,h);image=Image.new('RGBA',size)
    if not config.enabled or config.template=='none':
        image.save(output);return output
    draw=ImageDraw.Draw(image);alpha=round(config.opacity*255)
    accent=(*_rgb(config.accent_color),alpha)
    margin=round(unit*config.margin)
    if config.template=='frame':
        draw.rectangle((margin,margin,w-margin,h-margin),outline=accent,width=max(1,round(config.frame_width*unit/1080)))
    label=config.channel_name.strip();layout=brand_label_layout(size,config)
    if layout:
        x,y,right,bottom=layout['box'];box_width=right-x;box_height=bottom-y;font=layout['font']
        draw.rounded_rectangle((x,y,x+box_width,y+box_height),radius=max(3,round(unit*.012)),fill=(*_rgb(config.background_color),alpha))
        start=x+box_width*.07
        if config.show_play_symbol:
            side=box_height*.38;cy=y+box_height/2
            draw.polygon([(start,cy-side/2),(start,cy+side/2),(start+side*.8,cy)],fill=accent)
            start+=side*1.3
        draw.text((start,y+box_height/2),label,font=font,anchor='lm',fill=(*_rgb(config.text_color),alpha))
    output.parent.mkdir(parents=True,exist_ok=True);image.save(output)
    return output


def render_brand_kit(output_dir:Path,config:BrandingConfig):
    """Prepare local assets. Upload/applying YouTube settings is another action."""
    from .runtime import atomic_json
    output_dir.mkdir(parents=True,exist_ok=True)
    title=config.channel_name.strip() or 'Felinema'
    avatar=gradient((800,800),config.background_color,'#0B1514')
    draw=ImageDraw.Draw(avatar)
    draw.ellipse((76,76,724,724),outline=config.accent_color,width=12)
    # An original geometric play motif, not a YouTube logo.
    draw.polygon([(310,230),(310,520),(550,375)],fill=config.accent_color)
    initials=''.join(word[0] for word in title.split()[:3])
    font=_font(initials,config.font,96,620)
    draw.text((400,630),initials,font=font,anchor='mm',fill=config.text_color)
    avatar.save(output_dir/'avatar.png')
    banner=gradient((2560,1440),config.background_color,'#091311')
    draw=ImageDraw.Draw(banner)
    for index in range(7):
        x=90+index*420
        draw.arc((x-500,80,x+700,1300),30,300,fill=config.accent_color,width=2)
    # All essential text is inside the standard 1546x423 centered safe region.
    safe=(507,509,2053,931)
    draw.rounded_rectangle((safe[0],safe[1],safe[2],safe[3]),radius=35,fill=config.background_color)
    font=_font(title,config.font,110,1400)
    draw.text((1280,690),title,font=font,anchor='mm',fill=config.text_color)
    if config.tagline:
        tag=_font(config.tagline,config.font,46,1400)
        draw.text((1280,810),config.tagline,font=tag,anchor='mm',fill=config.accent_color)
    banner.save(output_dir/'banner.png')
    preview=banner.copy();d=ImageDraw.Draw(preview);d.rectangle(safe,outline='#FFFFFF',width=3)
    preview.save(output_dir/'banner-safe-area.png')
    meta={'files':['avatar.png','banner.png','banner-safe-area.png'],'avatar':{'width':800,'height':800},
          'banner':{'width':2560,'height':1440,'safe_area':list(safe)},'provider':'local_pillow','api_cost_usd':0,
          'youtube_changes_applied':False,'platform_logo_used':False,'config':config.model_dump()}
    atomic_json(output_dir/'branding.json',meta)
    return meta
