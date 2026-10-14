"""Google Desktop OAuth and durable resumable YouTube uploads.

No publication is performed without a saved explicit opt-in. Tokens and resumable
session URLs live in the OS keyring, never in public configuration or the journal.
"""
from __future__ import annotations

import base64
import hashlib
import json
import secrets
import time
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urlencode, urlsplit

import httpx

SERVICE='felinema/autotube_youtube'
AUTH_URL='https://accounts.google.com/o/oauth2/auth'
TOKEN_URL='https://oauth2.googleapis.com/token'
API='https://www.googleapis.com/youtube/v3'
UPLOAD='https://www.googleapis.com/upload/youtube/v3'


class PublicationBlocked(ValueError): pass
class UploadUncertain(PublicationBlocked): pass


class SecureStore:
    def __init__(self,namespace=SERVICE): self.namespace=namespace
    def get(self, name: str):
        from studio.providers import _secure_keyring
        backend=_secure_keyring()
        if backend is None: raise PublicationBlocked('Secure OS keyring is unavailable')
        try: raw=backend.get_password(self.namespace,name)
        except Exception as exc: raise PublicationBlocked('Secure OS keyring is unavailable; configure a supported keyring') from exc
        return json.loads(raw) if raw else None
    def set(self, name: str, value: dict):
        from studio.providers import _secure_keyring
        backend=_secure_keyring()
        if backend is None: raise PublicationBlocked('Secure OS keyring is unavailable')
        try: backend.set_password(self.namespace,name,json.dumps(value))
        except Exception as exc: raise PublicationBlocked('Secure OS keyring is unavailable; credentials were not saved') from exc
    def delete(self,name: str):
        from studio.providers import _secure_keyring
        backend=_secure_keyring()
        if backend is None: raise PublicationBlocked('Secure OS keyring is unavailable')
        try: backend.delete_password(self.namespace,name)
        except Exception: pass


def _atomic(path: Path,value:dict):
    from studio.runtime import atomic_json
    atomic_json(path,value)


def file_hash(path: Path) -> str:
    digest=hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda:stream.read(1024*1024),b''): digest.update(chunk)
    return digest.hexdigest()


class YouTubePublisher:
    def __init__(self, *, secrets_store=None, transport=None, client=None):
        self.secrets=secrets_store or SecureStore()
        self.client=client or httpx.Client(transport=transport,timeout=60,follow_redirects=False,trust_env=False)
        self.pending: dict[str,dict]={}

    def save_oauth_client(self,channel:str,client_json:dict):
        installed=client_json.get('installed')
        if not isinstance(installed,dict): raise PublicationBlocked('Use a Google Desktop OAuth JSON with an installed section')
        if installed.get('auth_uri')!=AUTH_URL or installed.get('token_uri')!=TOKEN_URL:
            raise PublicationBlocked('Only standard Google OAuth endpoints are permitted')
        if not str(installed.get('client_id','')).endswith('.apps.googleusercontent.com') or not installed.get('client_secret'):
            raise PublicationBlocked('OAuth client_id and client_secret are required')
        old=self.secrets.get('client:'+channel)
        self.secrets.set('client:'+channel, {key:installed[key] for key in ('client_id','client_secret','auth_uri','token_uri')})
        if old and old.get('client_id')!=installed['client_id']: self.secrets.delete('token:'+channel)

    def begin_connect(self,channel:str,youtube_channel_id:str,redirect_uri:str,*,allow_any_channel=False,manage_channel=False)->dict:
        client=self.secrets.get('client:'+channel)
        if not client: raise PublicationBlocked('Upload Google Desktop OAuth JSON first')
        if not youtube_channel_id and not allow_any_channel: raise PublicationBlocked('Set the UC channel ID before connecting')
        parsed=urlsplit(redirect_uri)
        if parsed.scheme!='http' or parsed.hostname not in {'127.0.0.1','localhost','::1'}:
            raise PublicationBlocked('OAuth callback must be a loopback URL')
        state=secrets.token_urlsafe(32); verifier=secrets.token_urlsafe(64)
        challenge=base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        self.pending[state]={'channel':channel,'youtube_channel_id':youtube_channel_id,'redirect_uri':redirect_uri,'verifier':verifier,'created':time.monotonic(),'allow_any_channel':allow_any_channel,'previous_token':self.secrets.get('token:'+channel)}
        query={'client_id':client['client_id'],'redirect_uri':redirect_uri,'response_type':'code','scope':'https://www.googleapis.com/auth/youtube.upload https://www.googleapis.com/auth/youtube.readonly','access_type':'offline','prompt':'consent','state':state,'code_challenge':challenge,'code_challenge_method':'S256'}
        if manage_channel:query['scope']+=' https://www.googleapis.com/auth/youtube'
        return {'authorize_url':AUTH_URL+'?'+urlencode(query),'expires_in':600,'browser_network':'External browser uses its own network configuration; configure it separately if a publishing proxy is required.'}

    def finish_connect(self,state:str,code:str)->dict:
        pending=self.pending.pop(state,None)
        if not pending or time.monotonic()-pending['created']>600: raise PublicationBlocked('OAuth state is invalid or expired')
        client=self.secrets.get('client:'+pending['channel'])
        response=self.client.post(TOKEN_URL,data={'grant_type':'authorization_code','client_id':client['client_id'],'client_secret':client['client_secret'],'code':code,'code_verifier':pending['verifier'],'redirect_uri':pending['redirect_uri']})
        if response.status_code!=200: raise PublicationBlocked(f'Google OAuth exchange failed (HTTP {response.status_code})')
        token=response.json()
        if not token.get('access_token'): raise PublicationBlocked('OAuth response has no access token')
        identity=self.client.get(API+'/channels',params={'part':'id,snippet','mine':'true'},headers={'Authorization':'Bearer '+token['access_token']})
        if identity.status_code!=200: raise PublicationBlocked('Cannot verify the selected YouTube channel')
        items=identity.json().get('items',[])
        matches=[item for item in items if item.get('id')==pending['youtube_channel_id']]
        if not pending['youtube_channel_id'] and pending.get('allow_any_channel') and len(items)==1:
            matches=items; pending['youtube_channel_id']=items[0]['id']
        if not matches: raise PublicationBlocked('The signed-in Google account does not match the configured YouTube channel')
        token['expires_at']=time.time()+int(token.get('expires_in',3600)); token['youtube_channel_id']=pending['youtube_channel_id']
        self.secrets.set('token:'+pending['channel'],token)
        return {'connected':True,'channel_id':pending['channel'],'youtube_channel_id':pending['youtube_channel_id']}

    def connected(self,channel:str,youtube_channel_id:str|None=None)->bool:
        try:
            token=self.secrets.get('token:'+channel)
            return bool(token) and (not youtube_channel_id or token.get('youtube_channel_id')==youtube_channel_id)
        except PublicationBlocked: return False

    def _token(self,channel:str,youtube_channel_id:str)->str:
        token=self.secrets.get('token:'+channel)
        if not token or token.get('youtube_channel_id')!=youtube_channel_id: raise PublicationBlocked('Connect the configured YouTube channel first')
        if float(token.get('expires_at',0))<time.time()+60:
            client=self.secrets.get('client:'+channel)
            if not token.get('refresh_token') or not client: raise PublicationBlocked('Reconnect YouTube to refresh authorization')
            response=self.client.post(TOKEN_URL,data={'grant_type':'refresh_token','client_id':client['client_id'],'client_secret':client['client_secret'],'refresh_token':token['refresh_token']})
            if response.status_code!=200: raise PublicationBlocked('YouTube authorization refresh failed; reconnect the channel')
            token.update(response.json()); token['expires_at']=time.time()+int(token.get('expires_in',3600)); self.secrets.set('token:'+channel,token)
        return token['access_token']

    def apply_channel_branding(self,channel,youtube_channel_id,*,description,keywords,language,banner=None,confirmed=False):
        if confirmed is not True:raise PublicationBlocked('Explicit confirmation is required for channel branding changes')
        if len(description)>1000 or len(' '.join(keywords))>500:raise PublicationBlocked('Channel description or keywords exceed YouTube limits')
        token=self._token(channel,youtube_channel_id);headers={'Authorization':'Bearer '+token}
        before=self.client.get(API+'/channels',params={'part':'brandingSettings','id':youtube_channel_id},headers=headers)
        if before.status_code!=200:raise PublicationBlocked('Cannot read existing channel branding (HTTP '+str(before.status_code)+')')
        items=before.json().get('items',[])
        if len(items)!=1 or items[0].get('id')!=youtube_channel_id:raise PublicationBlocked('YouTube branding read-back belongs to a different channel')
        # Preserve unrelated writable settings. Display title, handle and avatar are
        # deliberately delegated to the official Studio UI.
        existing=items[0].get('brandingSettings',{})
        writable={'description','keywords','defaultLanguage','country','moderateComments','showRelatedChannels','showBrowseView','trackingAnalyticsAccountId','unsubscribedTrailer'}
        channel_settings={key:value for key,value in existing.get('channel',{}).items() if key in writable}
        branding={'channel':channel_settings}
        if existing.get('watch'):branding['watch']=existing['watch']
        banner_url=None
        if banner is not None:
            banner=Path(banner)
            from PIL import Image
            if not banner.is_file() or banner.stat().st_size>6*1024*1024:raise PublicationBlocked('Channel banner must be an image no larger than 6 MiB')
            with Image.open(banner) as picture:
                width,height=picture.size;format=picture.format
            if width<2048 or height<1152 or abs(width/height-16/9)>.02 or format not in {'PNG','JPEG'}:raise PublicationBlocked('Use a PNG/JPEG banner at least 2048×1152 with 16:9 proportions; 2560×1440 is recommended')
            upload=self.client.post(UPLOAD+'/channelBanners/insert',params={'uploadType':'media','channelId':youtube_channel_id},headers={**headers,'Content-Type':'image/png' if format=='PNG' else 'image/jpeg'},content=banner.read_bytes())
            if upload.status_code not in {200,201}:raise PublicationBlocked('Channel banner upload failed (HTTP '+str(upload.status_code)+'). No channel branding was marked applied.')
            banner_url=upload.json().get('url','');parsed=urlsplit(banner_url)
            if parsed.scheme!='https' or not parsed.hostname or not any(parsed.hostname==host or parsed.hostname.endswith('.'+host) for host in ('googleusercontent.com','ggpht.com','youtube.com')):raise PublicationBlocked('YouTube returned an unexpected channel banner URL')
            branding['image']={'bannerExternalUrl':banner_url}
        channel_settings.update(description=description,keywords=' '.join('"'+str(k).replace('"','')+'"' for k in keywords),defaultLanguage=language)
        branding['channel']=channel_settings
        response=self.client.put(API+'/channels',params={'part':'brandingSettings'},headers=headers,json={'id':youtube_channel_id,'brandingSettings':branding})
        if response.status_code!=200:raise PublicationBlocked('YouTube branding update failed (HTTP '+str(response.status_code)+'). Reconnect with channel-management permission or use YouTube Studio.')
        after=self.client.get(API+'/channels',params={'part':'brandingSettings','id':youtube_channel_id},headers=headers)
        if after.status_code!=200:raise PublicationBlocked('Branding was submitted but read-back failed; inspect YouTube Studio before retrying')
        items=after.json().get('items',[])
        returned=next((item.get('brandingSettings',{}) for item in items if item.get('id')==youtube_channel_id),{})
        actual=returned.get('channel',{})
        expected={key:channel_settings[key] for key in ('description','keywords','defaultLanguage')}
        if any(actual.get(key)!=value for key,value in expected.items()):raise PublicationBlocked('YouTube did not confirm all requested branding fields; inspect YouTube Studio')
        if banner_url and returned.get('image',{}).get('bannerExternalUrl')!=banner_url:raise PublicationBlocked('Banner submitted, but YouTube read-back did not confirm its URL. Inspect the channel; no applied status was recorded.')
        return {'verified':True,'youtube_channel_id':youtube_channel_id,'fields':expected,'verified_at':datetime.now(timezone.utc).isoformat(),'avatar':'manual_in_youtube_studio','handle':'manual_in_youtube_studio','name':'manual_in_youtube_studio','banner':'verified_by_readback' if banner_url else 'not_changed'}

    @staticmethod
    def _check_session_url(url:str):
        parsed=urlsplit(url)
        if parsed.scheme!='https' or parsed.hostname not in {'www.googleapis.com','upload.youtube.com'} or parsed.username or parsed.password:
            raise PublicationBlocked('YouTube returned an unexpected upload endpoint')

    def upload(self, *, channel:str,youtube_channel_id:str,video:Path,metadata:dict,journal:Path,publishing_enabled:bool,publish_at:str|None=None,made_for_kids:bool=False,contains_synthetic_media:bool=True,category_id:str='22',chunk_size:int=8*1024*1024)->dict:
        if not publishing_enabled: raise PublicationBlocked('Publication is disabled')
        if not video.is_file(): raise PublicationBlocked('The rendered video is unavailable')
        size=video.stat().st_size; digest=file_hash(video)
        state=json.loads(journal.read_text(encoding='utf-8')) if journal.exists() else None
        if state:
            if state.get('sha256')!=digest or state.get('size')!=size or state.get('metadata')!=metadata or state.get('channel')!=channel:
                raise PublicationBlocked('Video or metadata changed after upload started; restore the frozen files')
            if state.get('state') in {'upload_uncertain','upload_blocked'}:
                raise UploadUncertain('Upload outcome is uncertain. Check YouTube Studio; ordinary retry cannot create another upload')
        token=self._token(channel,youtube_channel_id); headers={'Authorization':'Bearer '+token}
        if not state:
            state={'channel':channel,'youtube_channel_id':youtube_channel_id,'sha256':digest,'size':size,'metadata':metadata,'requested_publish_at':publish_at,'created_at':datetime.now(timezone.utc).isoformat(),'uploaded_bytes':0,'state':'initializing','video_id':None,'thumbnail_status':'pending','thumbnail_attempts':0}
            _atomic(journal,state)
            body={'snippet':{'title':metadata['title'],'description':metadata.get('description',''),'tags':metadata.get('tags',[]),'categoryId':category_id,'defaultLanguage':metadata.get('language','ru')},'status':{'privacyStatus':'private','selfDeclaredMadeForKids':made_for_kids,'containsSyntheticMedia':contains_synthetic_media}}
            try:
                response=self.client.post(UPLOAD+'/videos',params={'uploadType':'resumable','part':'snippet,status'},headers={**headers,'X-Upload-Content-Type':'video/mp4','X-Upload-Content-Length':str(size)},json=body)
            except httpx.HTTPError:
                state['state']='upload_uncertain'; _atomic(journal,state); raise UploadUncertain('Upload session creation outcome is uncertain; check YouTube Studio') from None
            if response.status_code not in {200,201}:
                state['state']='upload_blocked'; _atomic(journal,state); raise PublicationBlocked(f'YouTube session rejected (HTTP {response.status_code})')
            session=response.headers.get('location',''); self._check_session_url(session)
            reference='session:'+secrets.token_urlsafe(24)
            self.secrets.set(reference,{'url':session}); state['session_ref']=reference; state['state']='upload_paused'; _atomic(journal,state)
        if not state.get('video_id'):
            reference=state.get('session_ref'); secret=self.secrets.get(reference) if reference else None
            if not secret: raise UploadUncertain('Upload session is missing; check YouTube Studio before recovery')
            session=secret['url']; self._check_session_url(session)
            # Query the server before resuming; never trust only the local offset.
            try: response=self.client.put(session,headers={**headers,'Content-Length':'0','Content-Range':f'bytes */{size}'},content=b'')
            except httpx.HTTPError: raise PublicationBlocked('Upload is paused; the existing session will be resumed') from None
            self._accept_response(response,state,journal,size,query=True)
            if not state.get('video_id'):
                with video.open('rb') as stream:
                    while state['uploaded_bytes']<size:
                        start=state['uploaded_bytes']; stream.seek(start); chunk=stream.read(chunk_size); end=start+len(chunk)-1
                        if not chunk: raise PublicationBlocked('Video ended before its frozen byte size')
                        try: response=self.client.put(session,headers={**headers,'Content-Type':'video/mp4','Content-Length':str(len(chunk)),'Content-Range':f'bytes {start}-{end}/{size}'},content=chunk)
                        except httpx.HTTPError:
                            state['state']='upload_uncertain' if end+1==size else 'upload_paused'; _atomic(journal,state)
                            if state['state']=='upload_uncertain': raise UploadUncertain('Final upload response was lost; check YouTube Studio before retry') from None
                            raise PublicationBlocked('Upload paused; retry will resume the existing session') from None
                        self._accept_response(response,state,journal,size)
                        if state.get('video_id'): break
                        if state['uploaded_bytes']<=start: raise PublicationBlocked('YouTube did not advance the upload offset')
        video_id=state.get('video_id')
        if not video_id: raise UploadUncertain('YouTube has not confirmed a video ID')
        if publish_at:
            when=datetime.fromisoformat(publish_at.replace('Z','+00:00'))
            if when.tzinfo is None or when<=datetime.now(timezone.utc):
                state['state']='schedule_pending'; _atomic(journal,state); raise PublicationBlocked('Publication slot has expired; choose a future slot without re-uploading')
            current=self.client.get(API+'/videos',params={'part':'status,processingDetails','id':video_id},headers=headers)
            if current.status_code!=200: raise PublicationBlocked('Video uploaded; cannot read scheduling status yet')
            item=next(iter(current.json().get('items',[])),{})
            if item.get('processingDetails',{}).get('processingStatus')=='failed':
                state['state']='processing_failed'; _atomic(journal,state); raise PublicationBlocked('YouTube video processing failed')
            status=item.get('status',{})
            if status.get('privacyStatus')=='public': state['state']='published'
            elif status.get('publishAt'): state['state']='scheduled'
            else:
                response=self.client.put(API+'/videos',params={'part':'status'},headers=headers,json={'id':video_id,'status':{'privacyStatus':'private','publishAt':publish_at,'selfDeclaredMadeForKids':made_for_kids,'containsSyntheticMedia':contains_synthetic_media}})
                if response.status_code!=200:
                    state['state']='schedule_pending'; _atomic(journal,state); raise PublicationBlocked(f'Video uploaded, scheduling pending (HTTP {response.status_code})')
                state['state']='scheduled'
        else: state['state']='uploaded_private'
        _atomic(journal,state); return {key:value for key,value in state.items() if key!='session_ref'}

    @staticmethod
    def _accept_response(response,state,journal,size,query=False):
        if response.status_code in {200,201}:
            video_id=response.json().get('id')
            if not video_id:
                state['state']='upload_uncertain'; _atomic(journal,state); raise UploadUncertain('Upload completed without a reliable video ID')
            state['video_id']=video_id; state['uploaded_bytes']=size; state['state']='schedule_pending'
        elif response.status_code==308:
            received=response.headers.get('range','')
            try: offset=int(received.rsplit('-',1)[1])+1 if received else 0
            except (ValueError,IndexError): raise PublicationBlocked('Invalid server upload range') from None
            if not 0<=offset<=size: raise PublicationBlocked('Server upload range is outside the video')
            state['uploaded_bytes']=offset; state['state']='upload_paused'
        else:
            state['state']='upload_blocked' if response.status_code in {404,410} else 'upload_paused'
            _atomic(journal,state); raise PublicationBlocked(f'Existing YouTube upload cannot advance (HTTP {response.status_code}); no new video was created')
        _atomic(journal,state)

    def upload_thumbnail(self, *,channel:str,youtube_channel_id:str,video_id:str,thumbnail:Path,journal:Path,kind:str='long')->dict:
        state=json.loads(journal.read_text(encoding='utf-8'))
        if state.get('video_id')!=video_id: raise PublicationBlocked('Thumbnail video does not match the upload journal')
        if kind in {'short','shorts'}: state['thumbnail_status']='skipped_short'; _atomic(journal,state); return state
        if state.get('thumbnail_status')=='uploaded': return state
        if state.get('thumbnail_attempts',0)>=3: raise PublicationBlocked('Thumbnail retry limit reached; video remains uploaded')
        state['thumbnail_attempts']=state.get('thumbnail_attempts',0)+1; state['thumbnail_updated_at']=datetime.now(timezone.utc).isoformat(); _atomic(journal,state)
        try:
            response=self.client.post(UPLOAD+'/thumbnails/set',params={'videoId':video_id,'uploadType':'media'},headers={'Authorization':'Bearer '+self._token(channel,youtube_channel_id),'Content-Type':'image/jpeg'},content=thumbnail.read_bytes())
            state['thumbnail_status']='uploaded' if response.status_code==200 else 'failed'
        except httpx.HTTPError: state['thumbnail_status']='failed'
        _atomic(journal,state); return state
