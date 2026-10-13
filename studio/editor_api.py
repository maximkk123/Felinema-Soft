"""Editor adjunct routes: real subtitle preview, durable ASR and conservative styles."""
from __future__ import annotations
import asyncio
import base64
from pathlib import Path
import tempfile
from typing import Literal
from fastapi import APIRouter, HTTPException
from pydantic import Field
from .models import StrictModel, ProjectConfig, Subtitles, Cue
from .runtime import JobContext, ffmpeg
from .timeline import dimensions
from .subtitles import write_subtitles


class SubtitlePreview(StrictModel):
    config: Subtitles = Field(default_factory=Subtitles)
    text: str = Field('Твоя история начинается здесь',min_length=1,max_length=2000)
    time: float = Field(.25,ge=0,le=10)
    format: Literal['9:16','16:9','1:1'] = '9:16'
    resolution: Literal[360,480,720,1080] = 360


# Conservative visual settings; the original reference videos were not supplied.
_STYLES=[
 ('ref_tony','Эмоциональный диалог',{'contrast':1.08,'saturation':.9},{'preset':'clean','bold':True}),
 ('ref_edit2','Действие и пояснение',{'contrast':1.12,'saturation':1.08},{'preset':'yellow'}),
 ('ref_edit3','Диалог и кульминация',{'contrast':1.06},{'preset':'clean','animation':'fade'}),
 ('ref_edit4','Цветная типографика',{'saturation':1.1},{'accent_color':'#e9b19b','animation':'pop'}),
 ('ref_edit5','Тогда и сейчас',{'contrast':1.08,'vignette':.2},{'preset':'box'}),
 ('ref_edit6','Действие и детали',{'contrast':1.12,'saturation':1.05},{'preset':'clean'}),
 ('ref_edit7','Тёмный неон',{'contrast':1.15,'glow':.12,'saturation':1.2},{'accent_color':'#becbaa'}),
 ('ref_edit8','Тёплый диалог',{'saturation':.95,'brightness':.015},{'color':'#e9e3d5','animation':'fade'}),
 ('ref_edit9','Комедийные акценты',{'saturation':1.15},{'preset':'yellow','animation':'pop'}),
 ('ref_movie','Кинореплики',{'contrast':1.12,'saturation':.8,'vignette':.2},{'preset':'clean'}),
 ('ref_race','Контрастный диалог',{'contrast':1.2},{'outline':3,'bold':True}),
 ('ref_general_two','Два взгляда',{'contrast':1.03},{'preset':'clean'}),
 ('ref_general_three','Реакция',{'contrast':1.04},{'preset':'box'}),
 ('ref_faceless_flat','Плоская иллюстрация',{'saturation':1.05},{'color':'#e9e3d5','outline_color':'#151716'}),
]


def style_profiles():
    return [{'id':ident,'name':name,'schema_version':1,'overrides':{'effects':effects,'subtitles':subtitles},'coverage':{'status':'partial_unverified','reference_parity_verified':False,'verified_demo':None},'description':'Консервативный визуальный профиль. Совпадение с исходным видео-референсом не проверено.'} for ident,name,effects,subtitles in _STYLES]


def apply_style(config,ident):
    profile=next((s for s in style_profiles() if s['id']==ident),None)
    if profile is None:raise ValueError('Неизвестный профиль')
    data=config.model_dump()
    for group in ('effects','subtitles'): data[group].update(profile['overrides'][group])
    data['automation']['style_id']=ident;data['automation']['style_applied_id']=ident
    return ProjectConfig.model_validate(data)


def create_router(directory:Path,store,enqueue):
    router=APIRouter(prefix='/api');directory=Path(directory)

    @router.get('/style-profiles')
    def styles():return style_profiles()

    @router.post('/style-profiles/{ident}/apply')
    def style_apply(ident:str,config:ProjectConfig):
        try:return apply_style(config,ident).model_dump()
        except ValueError as exc:raise HTTPException(422,str(exc)) from exc

    @router.post('/automation/plan')
    def automation_plan(config:ProjectConfig):
        return enqueue({'mode':config.mode,'config':config.model_dump(),'kind':'plan'})

    @router.post('/subtitles/transcribe')
    def subtitles_transcribe(config:ProjectConfig):
        config=config.model_copy(deep=True);config.subtitles.source='asr';config.subtitles.export=True
        return enqueue({'mode':config.mode,'config':config.model_dump(),'kind':'transcribe'})

    @router.post('/subtitles/preview')
    async def subtitle_preview(payload:SubtitlePreview):
        def render_preview():
            from .render import _quote_filter
            from PIL import Image
            width,height=dimensions(payload.resolution,payload.format)
            (directory/'cache').mkdir(parents=True,exist_ok=True)
            with tempfile.TemporaryDirectory(dir=directory/'cache',prefix='subtitle-preview-') as folder:
                folder=Path(folder);cfg=payload.config.model_copy(deep=True)
                # Preview renders selected user styles; no recognition/generation happens here.
                cues=cfg.cues or [Cue(start=0,end=max(2,payload.time+.5),text=payload.text)]
                ctx=JobContext(directory,'subtitle-preview',store.asset,lambda:False,lambda *args:None)
                fonts=Path(__file__).resolve().parent.parent/'assets/fonts'
                if cfg.font_asset:
                    import shutil
                    asset=ctx.asset(cfg.font_asset);cfg.font=asset['metadata'].get('family',cfg.font)
                    fonts=folder/'fonts';fonts.mkdir();source=Path(asset['path']);shutil.copyfile(source,fonts/source.name)
                write_subtitles(cues,cfg,folder,width,height)
                output=folder/'preview.png'
                vf=f"ass=filename='{_quote_filter(folder/'captions.ass')}':fontsdir='{_quote_filter(fonts)}'"
                ctx.run([ffmpeg(),'-hide_banner','-loglevel','error','-nostdin','-y','-f','lavfi','-i',f'color=c=0x151716:s={width}x{height}:r=30:d={max(2,payload.time+1)}','-vf',vf,'-ss',str(payload.time),'-frames:v','1','-threads','1',str(output)])
                with Image.open(output) as image:image.verify()
                return {'image':'data:image/png;base64,'+base64.b64encode(output.read_bytes()).decode(),'width':width,'height':height,'renderer':'libass','recognition_performed':False}
        try:return await asyncio.to_thread(render_preview)
        except (ValueError,RuntimeError) as exc:raise HTTPException(422,str(exc)) from exc

    return router
