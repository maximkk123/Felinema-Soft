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
from .course_preview import CandidateRequest, CandidateTestRequest, CoursePreview
from .courses import ActiveCourseRevisionRequest


def create_router(data_dir:Path,enqueue,list_jobs,get_job,*,retry_job=None,list_assets=None):
    router=APIRouter(prefix='/api/autotube',tags=['AutoTube'])
    service=AutoTubeService(data_dir,enqueue,list_jobs,get_job,retry_job=retry_job,list_assets=list_assets)
    router.service=service
    from .channel_setup import ChannelSetup
    setup=ChannelSetup(service)
    from .niche_research import NicheResearch
    research=NicheResearch(service)
    from .creative_presets import create_router as creative_presets_router
    router.include_router(creative_presets_router(service))
    from .onboarding_projects import create_router as onboarding_projects_router
    router.include_router(onboarding_projects_router(service))

    def error(exc):
        from studio.runtime import redact
        return HTTPException(status_code=422,detail=redact(str(exc)))

    @router.get('/config')
    def get_config(): return service.config().model_dump()

    @router.get('/channels')
    def channels():
        config=service.config()
        return {'channels':[c.model_dump()|{'eligibility':service.channel_eligible(c,config)} for c in config.channels],'limit':1000,'connected_limit':100,'active_channel_ids':config.scheduler.active_channel_ids}

    @router.get('/connection-quota')
    def connection_quota():
        from studio.channel_quota import quota_status
        try:return quota_status(service.data_dir,stores={'autotube':service.publisher.secrets})
        except (ValueError,RuntimeError) as exc:return {'connected_limit':100,'verified_distinct_connected':None,'remaining':None,'error':str(exc),'verification':'unavailable'}

    @router.post('/channels')
    def create_channel(body:dict=Body(...)):
        try:return service.save_channel(body)
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.put('/channels/{channel_id}')
    def update_channel(channel_id:str,body:dict=Body(...)):
        try:return service.save_channel(body,channel_id)
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.delete('/channels/{channel_id}')
    def delete_channel(channel_id:str):
        try:return service.delete_channel(channel_id)
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/copy')
    def copy_channel(channel_id:str,body:dict=Body(...)):
        try:return service.copy_channel(channel_id,body['id'],body.get('name'))
        except (ValueError,RuntimeError,KeyError) as exc:raise error(exc) from None

    @router.get('/channels/export')
    def export_channels():
        # OAuth tokens and API secrets are never in these public models.
        return {'schema_version':2,'channels':[c.model_dump() for c in service.config().channels]}

    @router.post('/channels/import')
    def import_channels(body:dict=Body(...)):
        try:
            config=service.config(); existing={c.id for c in config.channels}
            from .config import Channel
            added=[]
            for raw in body.get('channels',[]):
                value=Channel.model_validate(raw).model_dump()
                if value['id'] in existing:raise ValueError('An imported channel ID already exists; choose distinct IDs')
                value.update(operating_mode='manual',scheduler_enabled=False,youtube_channel_id='',active_course_id=None,network_profile_id=None,network_profile_version=None)
                value['publishing']=(value.get('publishing') or {})|{'enabled':False}
                config.channels.append(Channel.model_validate(value));existing.add(value['id']);added.append(value['id'])
            service.save_config(config.model_dump())
            return {'imported':added,'oauth_connected':False,'courses_require_approval':True}
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.get('/channels/{channel_id}/course')
    def course(channel_id:str):
        try:service.channel_config(channel_id);return service.courses.state(channel_id)
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.get('/channels/{channel_id}/course/setup-costs')
    def course_costs(channel_id:str):
        from .course_costs import course_setup_costs
        try:return course_setup_costs(service,channel_id)
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.get('/channels/{channel_id}/niche/research')
    def latest_research(channel_id:str):
        try:return {'report':research.latest(channel_id)}
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/niche/research')
    def collect_research(channel_id:str,body:dict=Body(default={})):
        try:return research.collect(channel_id,query=body.get('query',''),region=body.get('region','US'),language=body.get('language','en'),max_results=body.get('max_results',12))
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.get('/channels/{channel_id}/niche/discovery')
    def latest_discovery(channel_id:str):
        from .niche_discovery import NicheDiscovery
        try:return {'run':NicheDiscovery(service).latest(channel_id)}
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/niche/discovery')
    def discover_niches(channel_id:str,body:dict=Body(...)):
        from .niche_discovery import NicheDiscovery
        try:
            allowed={'request_id','region','language','max_queries','max_results','max_quota_units'}
            if set(body)-allowed:raise ValueError('Неизвестные параметры исследования')
            if 'request_id' not in body:raise ValueError('Нужен стабильный request_id исследования')
            return NicheDiscovery(service).run(channel_id,**body)
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/niche/discovery/{run_id}/cancel')
    def cancel_discovery(channel_id:str,run_id:str):
        from .niche_discovery import NicheDiscovery
        try:return NicheDiscovery(service).cancel(channel_id,run_id)
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/niche/propose')
    def propose(channel_id:str,body:dict=Body(default={})):
        try:return service.courses.propose(channel_id,mode=body.get('mode'),text=body.get('text'),reference_asset_ids=body.get('reference_asset_ids'),method=body.get('method','local'))
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/course/approve')
    def approve_course(channel_id:str,body:dict=Body(...)):
        try:return service.courses.approve(channel_id,body['candidate_id'],body['version'])
        except (ValueError,RuntimeError,KeyError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/course/reject')
    def reject_course(channel_id:str,body:dict=Body(...)):
        try:return service.courses.reject(channel_id,body['candidate_id'],body['version'])
        except (ValueError,RuntimeError,KeyError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/course/edit')
    def edit_course(channel_id:str,body:dict=Body(...)):
        try:return service.courses.edit(channel_id,body['candidate_id'],body['version'],body['profile'])
        except (ValueError,RuntimeError,KeyError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/course/revise-active')
    def revise_active_course(channel_id:str,body:ActiveCourseRevisionRequest):
        try:return service.courses.revise_active(channel_id,**body.model_dump())
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/course/test-estimate')
    def candidate_estimate(channel_id:str,body:CandidateRequest):
        try:return CoursePreview(service).quote(channel_id,**body.model_dump())
        except (ValueError,RuntimeError,LookupError,OSError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/course/test')
    def candidate_test(channel_id:str,body:CandidateTestRequest):
        try:return CoursePreview(service).run(channel_id,**body.model_dump())
        except (ValueError,RuntimeError,LookupError,OSError) as exc:raise error(exc) from None

    @router.get('/channels/{channel_id}/budget')
    def channel_budget(channel_id:str,month:str|None=None):
        try:return service.channel_forecast(channel_id,month)
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.get('/channels/{channel_id}/budget/baseline')
    def original_channel_budget(channel_id:str,original:bool=False):
        try:
            import re
            _,channel=service.channel_config(channel_id);baseline=channel.budget.baseline or {}
            digest=baseline.get('original_forecast_hash' if original else 'forecast_hash','')
            if not re.fullmatch(r'[a-f0-9]{64}',digest):raise ValueError('No accepted budget baseline')
            path=service.directory/'budget_baselines'/(digest+'.json')
            if not path.is_file():raise ValueError('Baseline evidence file is unavailable')
            value=json.loads(path.read_text(encoding='utf-8'))
            if value.get('channel_id')!=channel_id:raise ValueError('Baseline belongs to another channel')
            return value
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/budget/apply-scenario')
    def apply_channel_scenario(channel_id:str,body:dict=Body(...)):
        try:return service.apply_budget_scenario(channel_id,body['scenario_id'])
        except (ValueError,RuntimeError,KeyError) as exc:raise error(exc) from None

    @router.post('/budget/prepare-scenario')
    def prepare_channel_scenario(body:dict=Body(...)):
        try:return service.prepare_budget_scenario(body)
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/budget/accept')
    def accept_channel_budget(channel_id:str,body:dict=Body(...)):
        try:return service.accept_forecast(channel_id,body['forecast_hash'],body.get('month'))
        except (ValueError,RuntimeError,KeyError) as exc:raise error(exc) from None

    @router.get('/channels/{channel_id}/test-estimate')
    def test_estimate(channel_id:str):
        try:return service.test_estimate(channel_id)
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/test')
    def test_episode(channel_id:str,body:dict=Body(default={})):
        try:return service.test_episode(channel_id,preview=body.get('preview',False),approved_cost_usd=body.get('approved_cost_usd'))
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/activate')
    def activate(channel_id:str,body:dict=Body(default={})):
        try:
            config=service.config();channel=next((c for c in config.channels if c.id==channel_id),None)
            if not channel:raise ValueError('Channel not found')
            if not service.courses.state(channel_id)['active']:raise ValueError('Approve the channel course first')
            channel.operating_mode='autotube';channel.scheduler_enabled=True
            if channel_id not in config.scheduler.active_channel_ids:config.scheduler.active_channel_ids.append(channel_id)
            saved=service.save_config(config.model_dump())
            return {'config':saved,'scheduler_running':service.setting('running'),'detail':'Channel selected. Starting the global scheduler is a separate action.'}
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.get('/channels/{channel_id}/setup')
    def setup_status(channel_id:str):
        try:return setup.status(channel_id)
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.put('/channels/{channel_id}/setup')
    def setup_save(channel_id:str,body:dict=Body(...)):
        try:return setup.save(channel_id,body)
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.get('/channels/{channel_id}/setup/current-youtube')
    def setup_read_current(channel_id:str):
        try:return setup.read_current(channel_id)
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/setup/import-current')
    def setup_import_current(channel_id:str,body:dict=Body(...)):
        try:return setup.import_current(channel_id,expected_youtube_channel_id=body['expected_youtube_channel_id'],expected_draft_revision=body['expected_draft_revision'])
        except (ValueError,RuntimeError,KeyError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/bind-account')
    def bind_account(channel_id:str,body:dict=Body(...)):
        # Selecting a label/UC string never supplies OAuth. Bind only credentials
        # already verified by the official manual publishing connection.
        import sqlite3
        from .publisher import SecureStore
        from studio.channel_quota import accept_connection
        source_secrets=SecureStore('felinema.youtube')
        try:
            _,channel=service.channel_config(channel_id)
            database=service.data_dir/'youtube/accounts.sqlite3'
            if not database.is_file():raise ValueError('Подключённый аккаунт не найден.')
            with sqlite3.connect(database.resolve().as_uri()+'?mode=ro',uri=True) as connection:
                connection.row_factory=sqlite3.Row
                found=connection.execute('SELECT * FROM accounts WHERE id=?',(body['account_id'],)).fetchone()
            if not found:raise ValueError('Подключённый аккаунт не найден.')
            account=dict(found);real_id=account['youtube_channel_id'];token=source_secrets.get('token:'+account['id']);client=source_secrets.get('client:'+account['id'])
            if account['status']!='connected' or not token or token.get('youtube_channel_id')!=real_id or not client:raise ValueError('Для этого аккаунта нет подтверждённого OAuth.')
            if body.get('expected_youtube_channel_id')!=real_id:raise ValueError('Выбранный аккаунт изменился; проверьте channelId.')
            target=service.publisher_for(channel);previous_token=target.secrets.get('token:'+channel_id);previous_client=target.secrets.get('client:'+channel_id)
            with accept_connection(service.data_dir,'autotube',channel_id,real_id,stores={'autotube':target.secrets,'manual':source_secrets}):
                if any(c.id!=channel_id and c.youtube_channel_id==real_id for c in service.config().channels):raise ValueError('Этот канал уже связан с другим профилем AutoTube.')
                try:
                    target.secrets.set('client:'+channel_id,client)
                    target.secrets.set('token:'+channel_id,token)
                    service.save_channel({'youtube_channel_id':real_id},channel_id)
                except Exception:
                    if previous_client:target.secrets.set('client:'+channel_id,previous_client)
                    else:target.secrets.delete('client:'+channel_id)
                    if previous_token:target.secrets.set('token:'+channel_id,previous_token)
                    else:target.secrets.delete('token:'+channel_id)
                    raise
            return {'channel':service.channel_config(channel_id)[1].model_dump(),'connected':True,'youtube_channel_id':real_id,'external_changes_applied':False}
        except (ValueError,RuntimeError,KeyError) as exc:raise error(exc) from None

    @router.post('/channels/{channel_id}/setup/apply-branding')
    def setup_apply(channel_id:str,body:dict=Body(...)):
        try:return setup.apply(channel_id,confirm=body.get('confirm',False),expected_youtube_channel_id=body.get('expected_youtube_channel_id'),expected_draft_revision=body.get('expected_draft_revision'))
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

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
        return {'formats':['edits','story','faceless','general','autocut'],'stored_channel_limit':100,'course_approval':True,'niche_local_proposals':True,'channel_tests_never_publish':True,'modes':['niche','prompt','sources'],'roles':list(ROLES),'resolutions':['480p','720p','1080p','1440p','2160p'],'free_demo':True,'demo_animation':'local procedural, not neural character animation','offline_story':True,'publishing':'YouTube OAuth with explicit opt-in, resumable session journal','provider_models':model_catalog(),'editorial_review':True,'niche_discovery':True,'local_llm':{'story':'configured installed local model via Story local_text_endpoint','editor_roles':'explicit local_model loopback JSON or selected cloud adapter; exact per-role profile'},'source_selection':'Edits/AutoCut use the shared full-film planner; General uses unused intervals or explicit semantic transcript direction','limitations':['Editorial research and niche discovery require explicit paid approval, provider keys and exact LLM models. With review off, prompt and source workflows do not call Tavily.','LLM role profiles are validated and available through the provider adapter; default local metadata uses only the measured final timeline.','Native Windows launch, paid provider calls and real YouTube uploads require separate validation.']}

    @router.get('/sources')
    def sources():
        values=list_assets() if list_assets else []
        return [{key:value for key,value in asset.items() if key not in {'path'}} for asset in values]

    @router.get('/status')
    def status(): return service.status()

    @router.post('/channels/{channel_id}/factual/readiness')
    def factual_readiness_report(channel_id:str,body:dict=Body(default={})):
        try:
            from .config import Production
            from .factual import factual_readiness
            config,_=service.channel_config(channel_id)
            production=Production.model_validate(body['production']) if 'production' in body else config.production
            return factual_readiness(production,config.editorial_review,data_dir=service.data_dir)
        except (ValueError,RuntimeError) as exc:raise error(exc) from None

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

    @router.get('/jobs/{ident}/evidence')
    def episode_evidence(ident:str):
        try:episode=service.episode(ident)
        except ValueError as exc:raise HTTPException(404,str(exc)) from exc
        metadata=json.loads(episode['metadata']) if episode.get('metadata') else {}
        return {key:metadata[key] for key in ('editorial_review','final_spoken_review','factual_disclosure','metadata_policy') if key in metadata}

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
            config=service.config(); selected_id=body.get('channel_id') or (config.channels[0].id if config.channels else None)
            channel=next((c for c in config.channels if c.id==selected_id),None)
            if not channel: raise ValueError('Создайте локальный профиль канала перед расчётом выпуска.')
            from .config import Production
            production=Production.model_validate(body['production']) if body.get('production') else (channel.production or config.production)
            return estimate_story(service._story(production,demo=config.mode=='demo'),data_dir=service.data_dir)
        except (ValueError,RuntimeError) as exc: raise error(exc) from None

    @router.post('/story/local-status')
    def local_status():
        from studio.languages import local_voices
        return {'offline_speech':bool(local_voices()),'procedural_demo':True,'neural_animation':'Use Story local model diagnostics; GPU and separately installed model weights are required.'}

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
            service.publisher_for(channel).save_oauth_client(ident,client)
            return {'saved':True,'channel_id':ident}
        except (ValueError,KeyError,RuntimeError) as exc: raise error(exc) from None

    @router.post('/connect')
    def connect(request:Request,body:dict=Body(...)):
        try:
            channel=next((c for c in service.config().channels if c.id==body.get('channel_id')),None)
            if not channel: raise ValueError('Channel not found')
            callback=str(request.base_url).rstrip('/')+'/api/autotube/oauth/callback'
            return service.publisher_for(channel).begin_connect(channel.id,channel.youtube_channel_id,callback,allow_any_channel=not bool(channel.youtube_channel_id),manage_channel=body.get('manage_channel') is True)
        except (ValueError,RuntimeError) as exc: raise error(exc) from None

    @router.get('/oauth/callback')
    def callback(state:str='',code:str=''):
        from studio.channel_quota import connection_lock
        with connection_lock(service.data_dir):
            return finish_callback(state,code)

    def finish_callback(state,code):
        try:
            publisher=next((p for p in [service.publisher,*service._publishers.values()] if state in p.pending),None)
            if not publisher:raise ValueError('OAuth state expired; restart connection')
            previous=publisher.pending[state].get('previous_token')
            result=publisher.finish_connect(state,code)
            ident=result['channel_id'];real_id=result['youtube_channel_id']
            if any(c.id!=ident and c.youtube_channel_id==real_id for c in service.config().channels):
                if previous:publisher.secrets.set('token:'+ident,previous)
                else:publisher.secrets.delete('token:'+ident)
                raise ValueError('This real YouTube channel is already connected to another profile')
            from studio.channel_quota import accept_connection
            try:
                with accept_connection(service.data_dir,'autotube',ident,real_id,stores={'autotube':publisher.secrets}):
                    service.save_channel({'youtube_channel_id':real_id},ident)
            except Exception:
                if previous:publisher.secrets.set('token:'+ident,previous)
                else:publisher.secrets.delete('token:'+ident)
                raise
            return HTMLResponse('<!doctype html><meta charset="utf-8"><title>Felinema</title><h1>YouTube подключён</h1><p>Вернитесь в Felinema. Публикация включается отдельно в настройках.</p>')
        except (ValueError,RuntimeError) as exc: raise error(exc) from None

    return router
