"""AutoTube HTTP boundary. Source and output paths never come from user input."""
from __future__ import annotations

import json
from pathlib import Path

from fastapi import APIRouter, Body, HTTPException, Request
from fastapi.responses import FileResponse, HTMLResponse

from .agents import SECRET_NAMES, save_secrets, secret_present
from .config import AutoTubeConfig, ROLES
from .publisher import PublicationBlocked
from .service import AutoTubeService


def create_router(data_dir:Path,enqueue,list_jobs,get_job,*,retry_job=None,list_assets=None):
    router=APIRouter(prefix='/api/autotube',tags=['AutoTube'])
    service=AutoTubeService(data_dir,enqueue,list_jobs,get_job,retry_job=retry_job,list_assets=list_assets)
    router.service=service

    def error(exc):
        from studio.runtime import redact
        return HTTPException(status_code=422,detail=redact(str(exc)))

    @router.get('/config')
    def get_config(): return service.config().model_dump()

    @router.get('/connections')
    def connections(): return {name:secret_present(name) for name in SECRET_NAMES}

    @router.put('/config')
    def put_config(body:dict=Body(...)):
        try:
            # Schema validation precedes any secret mutation.
            config=AutoTubeConfig.model_validate(body.get('config',body)).model_dump()
            saved=service.save_config(config)
            if body.get('secrets'): save_secrets(body['secrets'])
            return saved
        except (ValueError,RuntimeError) as exc: raise error(exc) from None

    @router.get('/capabilities')
    def capabilities():
        from studio.providers import model_catalog
        return {'formats':['edits','story','faceless','general'],'modes':['niche','prompt','sources'],'roles':list(ROLES),'resolutions':['480p','720p','1080p','1440p','2160p'],'free_demo':True,'demo_animation':'local procedural, not neural character animation','offline_story':True,'publishing':'YouTube OAuth with explicit opt-in, resumable session journal','provider_models':model_catalog(),'editorial_review':True,'niche_discovery':True,'local_llm':False,'source_selection':'unused chronological intervals; explicit editor project supported','limitations':['Editorial research and niche discovery require explicit paid approval, provider keys and exact LLM models. With review off, prompt and source workflows do not call Tavily.','LLM role profiles are validated and available through the provider adapter; default local metadata uses only the measured final timeline.','Native Windows launch, paid provider calls and real YouTube uploads require separate validation.']}

    @router.get('/sources')
    def sources():
        values=list_assets() if list_assets else []
        return [{key:value for key,value in asset.items() if key not in {'path'}} for asset in values]

    @router.get('/status')
    def status(): return service.status()

    @router.post('/doctor')
    def doctor(): return service.doctor()

    @router.post('/start')
    def start():
        try: return service.start()
        except (ValueError,RuntimeError) as exc: raise error(exc) from None

    @router.post('/stop')
    def stop(): return service.stop()

    @router.post('/demo')
    def demo(body:dict=Body(default={})):
        kind=body.get('kind','short')
        if kind not in {'short','long'}: raise HTTPException(422,'Demo kind must be short or long')
        try: return service.demo(kind,body.get('config'))
        except (ValueError,RuntimeError) as exc: raise error(exc) from None

    @router.get('/jobs/{ident}/video')
    def video(ident:str):
        try: path=service.video_file(ident)
        except (ValueError,LookupError,FileNotFoundError): raise HTTPException(404,'Rendered video is not available') from None
        return FileResponse(path,media_type='video/mp4',filename='felinema-story.mp4',content_disposition_type='inline')

    @router.get('/jobs/{ident}/thumbnail')
    def thumbnail(ident:str):
        try: path=service.thumbnail_file(ident)
        except (ValueError,LookupError,FileNotFoundError): raise HTTPException(404,'Thumbnail is not available') from None
        return FileResponse(path,media_type='image/png' if path.suffix=='.png' else 'image/jpeg')

    @router.get('/demo/{kind}/video')
    def demo_video(kind:str):
        job=next((item for item in service.status()['demo_videos'] if item['kind']==kind),None)
        if not job: raise HTTPException(404,'This demo has not been rendered yet')
        return video(job['id'])

    @router.post('/jobs/{ident}/retry')
    def retry(ident:str):
        try: return service.retry(ident)
        except (ValueError,RuntimeError) as exc: raise error(exc) from None

    @router.post('/story/start')
    def story_start(body:dict=Body(default={})):
        try: return service.start_story(body.get('channel_id'),body.get('config'))
        except (ValueError,RuntimeError) as exc: raise error(exc) from None

    @router.post('/story/estimate')
    def story_estimate(body:dict=Body(default={})):
        from .story import estimate_story
        from .models import StoryConfig
        try:
            if body.get('config'): return estimate_story(StoryConfig.model_validate(body['config']),data_dir=service.data_dir)
            config=service.config(); channel=next((c for c in config.channels if c.id==body.get('channel_id',config.channels[0].id)),None)
            if not channel: raise ValueError('Channel not found')
            from .config import Production
            production=Production.model_validate(body['production']) if body.get('production') else (channel.production or config.production)
            return estimate_story(service._story(production,demo=config.mode=='demo'),data_dir=service.data_dir)
        except (ValueError,RuntimeError) as exc: raise error(exc) from None

    @router.post('/story/local-status')
    def local_status():
        import shutil
        return {'offline_speech':bool(shutil.which('espeak') or shutil.which('espeak-ng')),'procedural_demo':True,'neural_animation':'Use Story local model diagnostics; GPU and separately installed model weights are required.'}

    @router.post('/story/preset')
    def story_preset(body:dict=Body(...)):
        from .story import demo_config
        from .models import StoryConfig
        try:
            config=service.config(); channel=next((c for c in config.channels if c.id==body.get('channel_id')),None)
            if not channel: raise ValueError('Channel not found')
            production=(channel.production or config.production).model_copy(deep=True)
            story=StoryConfig.model_validate(body['config']) if body.get('config') else demo_config()
            production.format='story'; production.story=story.model_dump(); production.resolution=story.output_resolution
            channel.production=production
            return service.save_config(config.model_dump())
        except (ValueError,RuntimeError) as exc: raise error(exc) from None

    @router.post('/discover')
    def discover(body:dict=Body(...)):
        try: return service.discover(body.get('channel_id'))
        except (ValueError,RuntimeError) as exc: raise error(exc) from None

    @router.post('/oauth-client')
    def oauth_client(body:dict=Body(...)):
        try:
            ident=body['channel_id']; channel=next((c for c in service.config().channels if c.id==ident),None)
            if not channel: raise ValueError('Channel not found')
            client=body['client_json']; client=json.loads(client) if isinstance(client,str) else client
            service.publisher.save_oauth_client(ident,client)
            return {'saved':True,'channel_id':ident}
        except (ValueError,KeyError,RuntimeError) as exc: raise error(exc) from None

    @router.post('/connect')
    def connect(request:Request,body:dict=Body(...)):
        try:
            channel=next((c for c in service.config().channels if c.id==body.get('channel_id')),None)
            if not channel: raise ValueError('Channel not found')
            callback=str(request.base_url).rstrip('/')+'/api/autotube/oauth/callback'
            return service.publisher.begin_connect(channel.id,channel.youtube_channel_id,callback)
        except (ValueError,RuntimeError) as exc: raise error(exc) from None

    @router.get('/oauth/callback')
    def callback(state:str='',code:str=''):
        try:
            service.publisher.finish_connect(state,code)
            return HTMLResponse('<!doctype html><meta charset="utf-8"><title>Felinema</title><h1>YouTube подключён</h1><p>Вернитесь в Felinema. Публикация включается отдельно в настройках.</p>')
        except (ValueError,RuntimeError) as exc: raise error(exc) from None

    return router
