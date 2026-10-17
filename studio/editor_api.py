"""Editor adjunct routes: real subtitle preview, durable ASR and conservative styles."""
from __future__ import annotations
import asyncio
import base64
import hashlib
import json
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
    asset_id: str | None = None
    source_time: float = Field(0,ge=0)
    story_job_id: str | None = Field(default=None,pattern=r'^[a-f0-9]{32}$')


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
    from .reference_profiles import profiles
    measured=profiles();ids={p['id'] for p in measured}
    unverified=[{'id':ident,'name':name,'schema_version':1,'overrides':{'effects':effects,'subtitles':subtitles},'coverage':{'status':'unverified','reference_seen':False,'reference_parity_verified':False,'verified_demo':None},'description':'Исходный референс не предоставлен: общий визуальный профиль без заявления о совпадении.'} for ident,name,effects,subtitles in _STYLES if ident not in ids]
    return measured+unverified


def apply_style(config,ident):
    profile=next((s for s in style_profiles() if s['id']==ident),None)
    if profile is None:raise ValueError('Неизвестный профиль')
    data=config.model_dump()
    for group in ('effects','subtitles'): data[group].update(profile['overrides'][group])
    data['automation']['style_id']=ident;data['automation']['style_applied_id']=ident
    if profile.get('drop_ratio'):
        data['edits']['drop'].update(enabled=True,placement='end',duration=None,beat_sync='onsets' if data['music_id'] else 'grid')
    if data['source_volume']>0 and data['effects'].get('speed_ramp')=='impact':
        # A style never mutes dialogue or stretches speech without approval.
        data['effects']['speed_ramp']='none'
    return ProjectConfig.model_validate(data)


class HookProposal(StrictModel):
    config: dict
    mode: str | None = None
    project_id: str | None = None


def create_router(directory:Path,store,enqueue):
    router=APIRouter(prefix='/api');directory=Path(directory)

    @router.get('/film/indexes')
    def film_indexes():
        values=[]
        for path in (directory/'cache'/'film-index').glob('*/index.json'):
            try:
                item=json.loads(path.read_text(encoding='utf-8'))
                values.append({k:item[k] for k in ('id','asset_id','source_hash','duration','version','warnings') if k in item}|{'scenes':len(item.get('scenes',[])),'cues':len(item.get('cues',[])),'frames':len(item.get('frames',[]))})
            except (OSError,ValueError):continue
        return values

    @router.post('/film/index')
    def film_index(config:ProjectConfig):
        return enqueue({'mode':config.mode,'config':config.model_dump(),'kind':'film_index'})

    @router.post('/film/candidates')
    def film_candidates(config:ProjectConfig):
        return enqueue({'mode':config.mode,'config':config.model_dump(),'kind':'plan'})

    @router.post('/hooks/propose')
    async def hooks_propose(payload:HookProposal):
        from .hooks import evidence_for_editor,evidence_for_story,evidence_for_story_voice,generate_hook_events
        from .models import HookConfig
        def propose():
            mode=payload.mode or payload.config.get('mode','edits')
            identity={'mode':mode,'sources':payload.config.get('clips'),'script':payload.config.get('script_text'),'name':payload.config.get('name',payload.config.get('title'))}
            scope=payload.project_id or hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()[:20]
            ctx=JobContext(directory,'hooks-'+scope,store.asset,lambda:False,lambda *args:None)
            if mode=='story' or (mode=='faceless' and 'input_mode' in payload.config):
                from autotube.models import StoryConfig
                cfg=StoryConfig.model_validate(payload.config)
                hook=cfg.hook
                if hook.mode=='manual':
                    from .language_profiles import resolve_languages
                    language=resolve_languages(cfg.language_profile,cfg.language)['script_language']
                    evidence=evidence_for_story(cfg.model_dump())
                else:evidence,language=evidence_for_story_voice(cfg)
            else:
                cfg=ProjectConfig.model_validate(payload.config);evidence=evidence_for_editor(cfg,ctx);hook=cfg.hook
                language=cfg.faceless.language if cfg.mode=='faceless' else cfg.subtitles.language
                if language=='auto':language='ru'
                if cfg.automation.execution_mode=='local' and hook.executor in ('api','hybrid'):raise ValueError('Локальный профиль запрещает API-хук; выберите локальные правила или локальную модель')
            return generate_hook_events(hook,evidence,ctx,language=language)
        try:return await asyncio.to_thread(propose)
        except (ValueError,RuntimeError) as exc:raise HTTPException(422,str(exc)) from exc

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
                from .paths import resource_root
                from .story_font_lineage import preview_font
                font_bundle=preview_font(cfg,directory,store,payload.story_job_id)
                fonts=font_bundle.directory if font_bundle else resource_root()/'assets/fonts'
                write_subtitles(cues,cfg,folder,width,height,font_bundle=font_bundle,export_fonts=False)
                output=folder/'preview.png'
                vf=f"ass=filename='{_quote_filter(folder/'captions.ass')}':fontsdir='{_quote_filter(fonts)}'"
                inputs=['-f','lavfi','-i',f'color=c=0x151716:s={width}x{height}:r=30:d={max(2,payload.time+1)}']
                if payload.asset_id:
                    asset=ctx.asset(payload.asset_id)
                    if not asset['metadata'].get('width'):raise ValueError('Для предпросмотра выберите видео или изображение')
                    backdrop=folder/'backdrop.png'
                    if asset['metadata'].get('type')=='image':
                        with Image.open(asset['path']) as image:image.convert('RGB').save(backdrop)
                    else:
                        if payload.source_time>=asset['metadata']['duration']:raise ValueError('Время предпросмотра находится после конца исходника')
                        ctx.run([ffmpeg(),'-hide_banner','-loglevel','error','-nostdin','-y','-ss',str(payload.source_time),'-i',str(asset['path']),'-frames:v','1','-threads','1',str(backdrop)])
                    inputs=['-loop','1','-framerate','30','-i',str(backdrop)]
                    vf=f'scale={width}:{height}:force_original_aspect_ratio=increase,crop={width}:{height},'+vf
                ctx.run([ffmpeg(),'-hide_banner','-loglevel','error','-nostdin','-y',*inputs,'-vf',vf,'-ss',str(payload.time),'-frames:v','1','-threads','1',str(output)])
                with Image.open(output) as image:image.verify()
                return {'image':'data:image/png;base64,'+base64.b64encode(output.read_bytes()).decode(),'width':width,'height':height,'renderer':'libass','recognition_performed':False}
        try:return await asyncio.to_thread(render_preview)
        except (ValueError,RuntimeError) as exc:raise HTTPException(422,str(exc)) from exc

    return router
