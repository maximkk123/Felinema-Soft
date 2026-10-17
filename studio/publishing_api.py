"""Manual publishing for verified editor outputs. No paid generation by default.

This intentionally uses an independent account/queue namespace from AutoTube.
Google tokens live in the OS keyring. Explicit confirmation is required for each
manual upload; an interrupted upload is never duplicated by clicking again.
"""
from __future__ import annotations
from contextlib import contextmanager
from datetime import datetime,timezone
import json
from pathlib import Path
import sqlite3
import threading
import uuid
from typing import Literal

import httpx

from fastapi import APIRouter,Body,HTTPException,Request
from fastapi.responses import HTMLResponse
from pydantic import BaseModel,ConfigDict,Field,field_validator

from autotube.metadata import prepare_metadata,clean_tags,tag_cost
from autotube.publisher import YouTubePublisher,SecureStore,PublicationBlocked,UploadUncertain
from .paths import contained_file
from .media import probe,verify_video
from .runtime import atomic_json,redact
from .rights_closure import authorize_publication, publication_materials, MaterialAuthorizationError


def timestamp(): return datetime.now(timezone.utc).isoformat()


class UploadRequest(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    account_id:str=Field(min_length=1,max_length=100)
    job_id:str=Field(min_length=1,max_length=100)
    output_index:int=Field(default=0,ge=0,le=100)
    title:str=Field(min_length=1,max_length=100)
    description:str=Field(default='',max_length=5000)
    tags:list[str]=Field(default_factory=list,max_length=20)
    language:str=Field(default='ru',min_length=2,max_length=35)
    audio_language:str|None=Field(default=None,min_length=2,max_length=35)
    privacy:Literal['private','unlisted','public']='private'
    made_for_kids:bool=Field(default=False,strict=True)
    contains_synthetic_media:bool=Field(default=True,strict=True)
    commercial_use:bool=Field(default=False,strict=True)
    thumbnail_asset_id:str|None=None
    confirm:bool=Field(default=False,strict=True)

    @field_validator('description')
    @classmethod
    def byte_limit(cls,value):
        if len(value.encode('utf-8'))>5000: raise ValueError('YouTube description exceeds 5000 UTF-8 bytes')
        return value

    @field_validator('tags')
    @classmethod
    def tags_limit(cls,value):
        if tag_cost(value)>500: raise ValueError('YouTube tags exceed the 500-character accounting limit')
        return clean_tags(value,20)

    @field_validator('language','audio_language')
    @classmethod
    def language_tag(cls,value):
        from .languages import normalize_locale
        return normalize_locale(value) if value is not None else None


class PublishingService:
    def __init__(self,directory:Path,store,*,publisher=None):
        self.directory=Path(directory); self.store=store
        self.root=self.directory/'youtube'; self.root.mkdir(parents=True,exist_ok=True)
        self.database=self.root/'accounts.sqlite3'
        self.publisher=publisher or YouTubePublisher(secrets_store=SecureStore('felinema.youtube'))
        self._lock=threading.RLock(); self._threads=[]; self._publishers={}
        with self.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS accounts(id TEXT PRIMARY KEY,name TEXT NOT NULL,youtube_channel_id TEXT NOT NULL DEFAULT '',status TEXT NOT NULL,created TEXT NOT NULL,error TEXT);
                CREATE TABLE IF NOT EXISTS uploads(id TEXT PRIMARY KEY,account_id TEXT NOT NULL,job_id TEXT NOT NULL,output_index INTEGER NOT NULL,status TEXT NOT NULL,video_id TEXT,error TEXT,request TEXT NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL,UNIQUE(account_id,job_id,output_index));''')
            columns={row['name'] for row in db.execute('PRAGMA table_info(accounts)')}
            if 'network_snapshot' not in columns:db.execute('ALTER TABLE accounts ADD COLUMN network_snapshot TEXT')
            db.execute("UPDATE uploads SET status='unknown',error='The application stopped during upload. Check YouTube Studio before sending this output again.',updated=? WHERE status IN ('queued','running')",(timestamp(),))
            db.execute("UPDATE accounts SET status='disconnected',error='OAuth connection was interrupted; connect again.' WHERE status='connecting'")

    @contextmanager
    def db(self):
        db=sqlite3.connect(self.database,timeout=30); db.row_factory=sqlite3.Row; db.execute('PRAGMA journal_mode=WAL')
        try: yield db; db.commit()
        except Exception: db.rollback(); raise
        finally: db.close()

    def close(self):
        for thread in self._threads:thread.join(timeout=2)
        if any(thread.is_alive() for thread in self._threads):return
        for publisher in self._publishers.values():publisher.client.close()
        self.publisher.client.close()

    def account(self,ident):
        with self.db() as db: row=db.execute('SELECT * FROM accounts WHERE id=?',(ident,)).fetchone()
        if not row: raise ValueError('YouTube account was not found')
        return dict(row)

    def publisher_for(self,account):
        snapshot=account.get('network_snapshot')
        if not snapshot:return self.publisher
        snapshot=json.loads(snapshot) if isinstance(snapshot,str) else snapshot
        key=(account['id'],snapshot['id'],snapshot['version'])
        with self._lock:
            if key not in self._publishers:
                from studio.network_profiles import NetworkProfileService
                client=NetworkProfileService(self.directory).client_for(snapshot,channel_id=account['id'],oauth_binding=account['youtube_channel_id'])
                self._publishers[key]=YouTubePublisher(secrets_store=self.publisher.secrets,client=client)
            return self._publishers[key]

    def accounts(self):
        with self.db() as db: values=[dict(row) for row in db.execute('SELECT * FROM accounts ORDER BY created')]
        return [dict(value,connected=value['status']=='connected' and self.publisher_for(value).connected(value['id'],value['youtube_channel_id'])) for value in values]

    def connect(self,body:dict,callback_url:str):
        with self._lock:return self._connect(body,callback_url)

    def _connect(self,body:dict,callback_url:str):
        ident=body.get('account_id') or uuid.uuid4().hex
        if body.get('account_id'): self.account(ident)
        with self.db() as db:
            if not body.get('account_id') and db.execute('SELECT count(*) FROM accounts').fetchone()[0]>=1000: raise ValueError('Keep at most 1000 pending/local account entries; verified connections are limited separately to 100')
        client=body.get('client_json')
        if isinstance(client,str): client=json.loads(client)
        if not client:
            from .providers import get_key
            client_id=get_key('youtube_client_id'); secret=get_key('youtube_client_secret')
            if not client_id or not secret: raise ValueError('Upload a Google Desktop OAuth client JSON or configure YouTube Client ID and Client Secret in Settings')
            client={'installed':{'client_id':client_id,'client_secret':secret,'auth_uri':'https://accounts.google.com/o/oauth2/auth','token_uri':'https://oauth2.googleapis.com/token'}}
        snapshot=None
        if body.get('network_profile_id'):
            from studio.network_profiles import NetworkProfileService
            snapshot=NetworkProfileService(self.directory).snapshot(body['network_profile_id'],body.get('network_profile_version'))
        elif body.get('account_id'):
            previous=self.account(ident);snapshot=json.loads(previous['network_snapshot']) if previous.get('network_snapshot') else None
        publisher=self.publisher_for({'id':ident,'youtube_channel_id':body.get('youtube_channel_id',''),'network_snapshot':snapshot})
        publisher.save_oauth_client(ident,client)
        channel=body.get('youtube_channel_id','')
        if channel:
            from autotube.config import Channel
            Channel(youtube_channel_id=channel)
        result=publisher.begin_connect(ident,channel,callback_url,allow_any_channel=True)
        with self.db() as db:
            db.execute('INSERT INTO accounts(id,name,youtube_channel_id,status,created,error,network_snapshot) VALUES(?,?,?,?,?,NULL,?) ON CONFLICT(id) DO UPDATE SET status=excluded.status,error=NULL,network_snapshot=excluded.network_snapshot',(ident,str(body.get('name') or 'YouTube')[:100],channel,'connecting',timestamp(),json.dumps(snapshot) if snapshot else None))
        return {'id':ident,'account_id':ident,'status':'pending',**result}

    def callback(self,state,code):
        from .channel_quota import connection_lock
        with connection_lock(self.directory):
            return self._callback_locked(state,code)

    def _callback_locked(self,state,code):
        publisher=next((p for p in [self.publisher,*self._publishers.values()] if state in p.pending),None)
        if not publisher:raise ValueError('OAuth state is invalid or expired')
        pending=publisher.pending.get(state)
        ident=pending.get('channel') if pending else None
        previous=pending.get('previous_token') if pending else None
        try: result=publisher.finish_connect(state,code)
        except (ValueError,RuntimeError) as exc:
            if ident:
                with self.db() as db: db.execute("UPDATE accounts SET status='failed',error=? WHERE id=?",(redact(str(exc)),ident))
            raise
        from .channel_quota import accept_connection
        try:
            with accept_connection(self.directory,'manual',result['channel_id'],result['youtube_channel_id'],stores={'manual':publisher.secrets}):
                with self.db() as db:
                    db.execute('BEGIN IMMEDIATE')
                    if db.execute('SELECT 1 FROM accounts WHERE youtube_channel_id=? AND id<>?',(result['youtube_channel_id'],result['channel_id'])).fetchone():
                        if previous:publisher.secrets.set('token:'+result['channel_id'],previous)
                        else:publisher.secrets.delete('token:'+result['channel_id'])
                        raise ValueError('This real YouTube channel is already connected')
                    db.execute("UPDATE accounts SET status='connected',youtube_channel_id=?,error=NULL WHERE id=?",(result['youtube_channel_id'],result['channel_id']))
        except Exception:
            if previous:publisher.secrets.set('token:'+result['channel_id'],previous)
            else:publisher.secrets.delete('token:'+result['channel_id'])
            raise
        return self.account(result['channel_id'])

    def disconnect(self,ident):
        self.account(ident)
        with self.db() as db:
            if db.execute("SELECT 1 FROM uploads WHERE account_id=? AND status IN ('queued','running') LIMIT 1",(ident,)).fetchone(): raise ValueError('Wait for the active upload before disconnecting this account')
        self.publisher.secrets.delete('token:'+ident); self.publisher.secrets.delete('client:'+ident)
        with self.db() as db: db.execute('DELETE FROM accounts WHERE id=?',(ident,))
        return {'ok':True,'google_access_revoked':False,'detail':'Local credentials removed. Revoke Google access separately in your Google account if required.'}

    def output(self,job_id,index=0):
        job=self.store.job(job_id)
        if job['kind'] not in {'export','automatic','autocut'} or job['status'] not in {'completed','partial'}: raise ValueError('Only a verified completed export can be published; plans and previews cannot be uploaded')
        result=job.get('result') or {}; outputs=result.get('outputs') or ([{'filename':result['output']}] if result.get('output') else [])
        if not 0<=index<len(outputs): raise ValueError('Select an existing successful output from this job')
        name=outputs[index].get('filename')
        if not name or Path(name).suffix.lower()!='.mp4': raise ValueError('Selected output is not an MP4')
        path=contained_file(self.directory/'jobs'/job_id,name)
        if not (path.parent/'verification.json').is_file(): raise ValueError('The selected output has no technical verification report')
        report=json.loads((path.parent/'verification.json').read_text(encoding='utf-8'))
        if report.get('decode_ok') is False or report.get('decodable') is False: raise ValueError('The selected video failed technical verification')
        return job,path

    def metadata(self,job_id,index=0):
        job,path=self.output(job_id,index); measured=probe(path)
        timeline_path=path.parent/'timeline.json'; timeline=json.loads(timeline_path.read_text(encoding='utf-8')) if timeline_path.exists() else {}
        scenes=[]
        for scene in timeline.get('scenes',timeline.get('spans',[])):
            start=scene.get('render_start',scene.get('out_in',scene.get('start',0)))
            end=scene.get('render_end',scene.get('out_out',scene.get('end',measured['duration'])))
            text=scene.get('narration') or scene.get('text')
            if not text:
                text=' '.join(cue['text'] for cue in timeline.get('cues',[]) if cue.get('start',0)>=start and cue.get('end',0)<=end)
            label=scene.get('heading') or text
            if not label and scene.get('asset_id'):
                try: label=self.store.asset(scene['asset_id'])['name']
                except LookupError: label='Сцена'
            scenes.append({'start':start,'end':end,'narration':text or '', 'heading':label or 'Сцена'})
        config=job.get('config',{}); publishing=config.get('publishing',{})
        metadata=prepare_metadata(scene_timings=scenes,duration=measured['duration'],kind='short' if measured['height']>measured['width'] and measured['duration']<=180 else 'long',title=publishing.get('title') or config.get('title') or config.get('name','Felinema'),description=publishing.get('description',''),tags=publishing.get('tags',[]),language=config.get('language','ru'))
        method='local measured timeline'
        story_config=config if job.get('mode')=='story' else config.get('faceless',{}).get('story_config') if job.get('mode')=='faceless' else None
        if story_config is not None:
            from .language_profiles import resolve_languages
            languages=resolve_languages(story_config.get('language_profile'),story_config.get('language','ru'))
            metadata.update(language=languages['packaging_language'],audio_language=languages['voice_locale'])
            saved_path=path.parent/'metadata.json'
            if saved_path.is_file() and saved_path.stat().st_size<=128*1024:
                saved=json.loads(saved_path.read_text(encoding='utf-8'))
                if isinstance(saved,dict):
                    reviewed=UploadRequest(account_id='metadata',job_id=job_id,title=saved.get('title') or metadata['title'],
                        description=saved.get('description',metadata['description']),tags=saved.get('tags',metadata['tags']),
                        language=saved.get('language',metadata['language']),audio_language=saved.get('audio_language',metadata['audio_language']))
                    metadata.update({field:getattr(reviewed,field) for field in ('title','description','tags','language','audio_language')})
                    method='saved production metadata with measured duration'
        metadata.update({'job_id':job_id,'output_index':index,'paid_api_calls':0,'method':method,'duration':measured['duration']})
        try:
            materials=publication_materials(self.store,job_id,path)
            additions=[text for text in materials['attribution'] if text not in metadata['description']]
            description=metadata['description']+('\n\n'+'\n'.join(additions) if additions else '')
            if len(description.encode('utf-8'))>5000:raise ValueError('Описание с обязательной атрибуцией превышает 5000 UTF-8 bytes.')
            metadata['description']=description
            metadata['material_rights']={'status':'declared_permitted',**materials}
        except (ValueError,OSError,KeyError,LookupError) as exc:
            metadata['material_rights']={'status':'unresolved','detail':str(exc),'legal_verification':False}
        return metadata

    def uploads(self):
        with self.db() as db: rows=[dict(row) for row in db.execute('SELECT id,account_id,job_id,output_index,status,video_id,error,created,updated FROM uploads ORDER BY created DESC LIMIT 200')]
        return rows

    def upload_record(self,ident):
        with self.db() as db: row=db.execute('SELECT * FROM uploads WHERE id=?',(ident,)).fetchone()
        if not row: raise ValueError('Upload was not found')
        value=dict(row); value.pop('request',None)
        return value

    def submit(self,request:UploadRequest,*,background=True):
        if not request.confirm: raise ValueError('Confirm sending this video to the selected YouTube account')
        account=self.account(request.account_id)
        if account['status']!='connected' or not self.publisher_for(account).connected(account['id'],account['youtube_channel_id']): raise ValueError('Connect this YouTube account before sending a video')
        job,path=self.output(request.job_id,request.output_index)
        thumbnail=None
        if request.thumbnail_asset_id:
            asset=self.store.asset(request.thumbnail_asset_id)
            if asset['metadata'].get('type')!='image' and asset['category']!='image': raise ValueError('The thumbnail must be an imported image asset')
            thumbnail=str(asset['path'])
        ident=uuid.uuid4().hex
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            existing=db.execute('SELECT * FROM uploads WHERE account_id=? AND job_id=? AND output_index=?',(request.account_id,request.job_id,request.output_index)).fetchone()
            if existing:
                if existing['status'] in {'unknown','upload_uncertain'}: raise ValueError('Check this upload in YouTube Studio; its unknown outcome cannot create a second video')
                journal=self.root/'uploads'/existing['id']/'upload_state.json'
                if existing['status']=='rights_blocked' and not journal.exists():
                    ident=existing['id']
                    db.execute("UPDATE uploads SET request=?,status='queued',error=NULL,updated=? WHERE id=?",(request.model_dump_json(),timestamp(),ident))
                else:return {key:value for key,value in dict(existing).items() if key!='request'}
            else:db.execute('INSERT INTO uploads VALUES(?,?,?,?,?,NULL,NULL,?,?,?)',(ident,request.account_id,request.job_id,request.output_index,'queued',request.model_dump_json(),timestamp(),timestamp()))
        if background:
            thread=threading.Thread(target=self._run,args=(ident,request,account,path,thumbnail),daemon=True,name='youtube-'+ident[:8]); self._threads.append(thread); thread.start()
        else: self._run(ident,request,account,path,thumbnail)
        return self.upload_record(ident)

    def _update(self,ident,status,error=None,video_id=None):
        with self.db() as db: db.execute('UPDATE uploads SET status=?,error=?,video_id=COALESCE(?,video_id),updated=? WHERE id=?',(status,redact(str(error))[:2000] if error else None,video_id,timestamp(),ident))

    def retry(self, ident, *, background=True):
        """Continue only an already identified video under its original request."""
        with self.db() as db:
            row=db.execute('SELECT * FROM uploads WHERE id=?',(ident,)).fetchone()
        if not row:raise ValueError('Upload was not found')
        if row['status'] not in {'metadata_pending','privacy_pending','privacy_failed','thumbnail_pending','thumbnail_failed','failed','unknown','upload_uncertain','rights_blocked'}:
            return self.upload_record(ident)
        journal=self.root/'uploads'/ident/'upload_state.json'
        state=json.loads(journal.read_text(encoding='utf-8')) if journal.is_file() else {}
        safe_preflight_retry=row['status']=='rights_blocked' and not journal.exists()
        if not state.get('video_id') and not safe_preflight_retry:
            raise ValueError('No confirmed video ID is available; inspect YouTube Studio before recovery. A second upload will not be created.')
        request=UploadRequest.model_validate_json(row['request'])
        account=self.account(request.account_id)
        if not safe_preflight_retry and account['youtube_channel_id']!=state.get('youtube_channel_id'):
            raise ValueError('The connected YouTube channel changed; restore the original account before checking this video')
        _,path=self.output(request.job_id,request.output_index)
        thumbnail=str(self.store.asset(request.thumbnail_asset_id)['path']) if request.thumbnail_asset_id else None
        with self.db() as db:
            changed=db.execute('UPDATE uploads SET status=?,updated=? WHERE id=? AND status=?',('queued',timestamp(),ident,row['status'])).rowcount
        if not changed:return self.upload_record(ident)
        if background:
            thread=threading.Thread(target=self._run,args=(ident,request,account,path,thumbnail),daemon=True,name='youtube-recheck-'+ident[:8])
            self._threads.append(thread);thread.start()
        else:self._run(ident,request,account,path,thumbnail)
        return self.upload_record(ident)

    def _run(self,ident,request,account,path,thumbnail):
        from autotube.publisher import API
        with self._lock:
            try:
                publisher=self.publisher_for(account)
                self._update(ident,'running')
                # Verify again immediately before the first byte may leave this machine.
                measured=verify_video(path)
                metadata={'title':request.title,'description':request.description,'tags':request.tags,'language':request.language}
                if request.audio_language:metadata['audio_language']=request.audio_language
                journal=self.root/'uploads'/ident/'upload_state.json'
                previous=json.loads(journal.read_text(encoding='utf-8')) if journal.is_file() else {}
                short=measured.get('height',0)>measured.get('width',0) and measured.get('duration',0)<=180
                def authorize(action):
                    extra=[self.store.asset(request.thumbnail_asset_id)] if request.thumbnail_asset_id and not short else []
                    return authorize_publication(self.store,request.job_id,path,metadata['description'],
                                                 extra_assets=extra,commercial=request.commercial_use)
                if previous.get('video_id'):
                    from autotube.publisher import file_hash
                    if (previous.get('sha256')!=file_hash(path) or previous.get('size')!=path.stat().st_size
                        or previous.get('metadata')!=metadata or previous.get('channel')!=account['id']
                        or previous.get('youtube_channel_id')!=account['youtube_channel_id']):
                        raise PublicationBlocked('Frozen upload files, metadata or account changed; the existing video was not modified')
                    headers={'Authorization':'Bearer '+publisher._token(account['id'],account['youtube_channel_id'])}
                    observed=publisher._video_readback(previous['video_id'],account['youtube_channel_id'],headers)
                    previous['metadata_readback']=publisher._verify_metadata(observed,metadata,'22')
                    if request.privacy=='private' and observed.get('status',{}).get('privacyStatus')!='private':
                        raise PublicationBlocked('The existing video visibility differs from the requested private state; inspect YouTube Studio')
                    atomic_json(journal,previous);result=previous
                else:
                    authorize('video_upload')
                    result=publisher.upload(channel=account['id'],youtube_channel_id=account['youtube_channel_id'],video=path,metadata=metadata,journal=journal,publishing_enabled=request.confirm,made_for_kids=request.made_for_kids,contains_synthetic_media=request.contains_synthetic_media,authorize_mutation=authorize)
                video_id=result['video_id']; self._update(ident,'uploaded_private',video_id=video_id)
                if request.privacy!='private':
                    token=publisher._token(account['id'],account['youtube_channel_id'])
                    headers={'Authorization':'Bearer '+token}
                    state=json.loads(journal.read_text(encoding='utf-8'))
                    privacy=state.get('manual_privacy',{})
                    if privacy.get('state') not in {'submitted','uncertain','verified'}:
                        authorize('change_visibility')
                        state['manual_privacy']={'requested':request.privacy,'state':'uncertain'};atomic_json(journal,state)
                        try:
                            response=publisher.client.put(API+'/videos',params={'part':'status'},headers=headers,json={'id':video_id,'status':{'privacyStatus':request.privacy,'selfDeclaredMadeForKids':request.made_for_kids,'containsSyntheticMedia':request.contains_synthetic_media}})
                            state['manual_privacy']['state']='submitted' if response.status_code==200 else 'failed'
                            atomic_json(journal,state)
                            if response.status_code!=200:
                                self._update(ident,'privacy_failed',f'Existing video privacy update failed (HTTP {response.status_code})',video_id); return
                        except httpx.HTTPError:
                            # A lost response does not authorize another mutation.
                            pass
                    try:
                        observed=publisher._video_readback(video_id,account['youtube_channel_id'],headers)
                        if observed.get('status',{}).get('privacyStatus')!=request.privacy:
                            raise PublicationBlocked('YouTube has not confirmed the requested visibility for this video')
                    except (PublicationBlocked,httpx.HTTPError,ValueError):
                        self._update(ident,'privacy_pending','Visibility read-back is pending; retry checks the existing video without another upload or privacy request.',video_id);return
                    state['manual_privacy']={'requested':request.privacy,'state':'verified','verified_at':timestamp()};atomic_json(journal,state)
                if thumbnail:
                    result=publisher.upload_thumbnail(channel=account['id'],youtube_channel_id=account['youtube_channel_id'],video_id=video_id,thumbnail=Path(thumbnail),journal=journal,kind='short' if short else 'long',authorize_mutation=authorize)
                    if result.get('thumbnail_status') not in {'uploaded','skipped_short'}:
                        self._update(ident,'thumbnail_failed' if result.get('thumbnail_status')=='failed' else 'thumbnail_pending','Video exists; thumbnail read-back is not confirmed. The MP4 will not be uploaded again.',video_id); return
                self._update(ident,'published' if request.privacy=='public' else 'uploaded_'+request.privacy,video_id=video_id)
            except UploadUncertain as exc: self._update(ident,'upload_uncertain',str(exc))
            except MaterialAuthorizationError as exc:
                journal=self.root/'uploads'/ident/'upload_state.json'
                self._update(ident,'rights_blocked' if not journal.exists() else 'failed',str(exc))
            except Exception as exc: self._update(ident,'failed',str(exc))


def create_router(directory:Path,store):
    router=APIRouter(tags=['Publishing'])
    service=PublishingService(directory,store); router.service=service

    def failure(exc,code=422): return HTTPException(code,redact(str(exc)))

    @router.post('/api/publishing/generate')
    def generate(body:dict=Body(...)):
        try: return service.metadata(body['job_id'],int(body.get('output_index',0)))
        except (KeyError,ValueError,LookupError,RuntimeError) as exc: raise failure(exc) from None

    @router.get('/api/youtube/accounts')
    def accounts(): return service.accounts()

    @router.post('/api/youtube/connect')
    def connect(request:Request,body:dict=Body(default={})):
        try: return service.connect(body,str(request.base_url).rstrip('/')+'/api/youtube/oauth/callback')
        except (KeyError,ValueError,LookupError,RuntimeError) as exc: raise failure(exc) from None

    @router.get('/api/youtube/connect/{ident}')
    def connect_status(ident:str):
        try: return service.account(ident)
        except ValueError as exc: raise failure(exc,404) from None

    @router.get('/api/youtube/oauth/callback')
    def callback(state:str='',code:str=''):
        try:
            service.callback(state,code)
            return HTMLResponse('<!doctype html><meta charset="utf-8"><title>Felinema</title><h1>YouTube подключён</h1><p>Вернитесь в Felinema. Отправка видео требует отдельного подтверждения.</p>')
        except (ValueError,RuntimeError) as exc: raise failure(exc) from None

    @router.delete('/api/youtube/accounts/{ident}')
    def disconnect(ident:str):
        try: return service.disconnect(ident)
        except (ValueError,RuntimeError) as exc: raise failure(exc) from None

    @router.get('/api/youtube/uploads')
    def uploads(): return service.uploads()

    @router.post('/api/youtube/uploads')
    def upload(body:UploadRequest):
        try: return service.submit(body)
        except (ValueError,LookupError,RuntimeError) as exc: raise failure(exc) from None

    @router.post('/api/youtube/uploads/{ident}/retry')
    def retry_upload(ident:str):
        try:return service.retry(ident)
        except (ValueError,LookupError,RuntimeError) as exc:raise failure(exc) from None

    return router
