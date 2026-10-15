"""Official YouTube onboarding: local draft, browser creation, verified OAuth and read-back."""
from __future__ import annotations
import hashlib
import json
from datetime import datetime,timezone
from pydantic import BaseModel,ConfigDict,Field


class SetupDraft(BaseModel):
    model_config=ConfigDict(extra='forbid')
    name:str=Field(default='',max_length=100)
    desired_handle:str=Field(default='',max_length=100)
    description:str=Field(default='',max_length=1000)
    keywords:list[str]=Field(default_factory=list,max_length=30)
    language:str=Field(default='ru',pattern=r'^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$')
    avatar_asset_id:str|None=None
    banner_asset_id:str|None=None
    browser_creation_completed:bool=False
    manual_branding_completed:bool=False


class ChannelSetup:
    def __init__(self,service):
        self.service=service
        with service.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS channel_setup(channel TEXT PRIMARY KEY,draft TEXT NOT NULL,verified TEXT,updated TEXT NOT NULL,revision INTEGER NOT NULL DEFAULT 1)')
            db.execute('CREATE TABLE IF NOT EXISTS channel_setup_imports(channel TEXT PRIMARY KEY,result TEXT NOT NULL,updated TEXT NOT NULL)')
            if 'revision' not in {row['name'] for row in db.execute('PRAGMA table_info(channel_setup)')}:
                db.execute('ALTER TABLE channel_setup ADD COLUMN revision INTEGER NOT NULL DEFAULT 1')

    @staticmethod
    def _binding(draft,youtube_channel_id):
        value=json.dumps({'draft':draft,'youtube_channel_id':youtube_channel_id},sort_keys=True,ensure_ascii=False,separators=(',',':'))
        return hashlib.sha256(value.encode()).hexdigest()

    @staticmethod
    def _confirmed(result,draft,youtube_channel_id):
        """A successful request alone is not proof of the requested field values."""
        if not isinstance(result,dict) or result.get('verified') is not True or result.get('youtube_channel_id')!=youtube_channel_id:
            return False
        expected={'description':draft['description'],'keywords':' '.join('"'+str(k).replace('"','')+'"' for k in draft['keywords']),'defaultLanguage':draft['language']}
        fields=result.get('fields')
        if not isinstance(fields,dict) or any(fields.get(key)!=value for key,value in expected.items()):
            return False
        return not draft.get('banner_asset_id') or result.get('banner')=='verified_by_readback'

    def status(self,channel_id):
        _,channel=self.service.channel_config(channel_id)
        with self.service.db() as db:row=db.execute('SELECT * FROM channel_setup WHERE channel=?',(channel_id,)).fetchone()
        draft=json.loads(row['draft']) if row else SetupDraft(name=channel.name,language=channel.language).model_dump()
        connected=bool(channel.youtube_channel_id) and self.service.publisher_for(channel).connected(channel_id,channel.youtube_channel_id)
        readback=json.loads(row['verified']) if row and row['verified'] else None
        current=bool(isinstance(readback,dict) and readback.get('draft_binding')==self._binding(draft,channel.youtube_channel_id) and readback.get('draft_revision')==row['revision'])
        verified=current and self._confirmed(readback,draft,channel.youtube_channel_id)
        return {'channel_id':channel_id,'local_profile':True,'real_channel_created_by_api':False,'draft':draft,'draft_revision':row['revision'] if row else 0,'youtube_channel_id':channel.youtube_channel_id or None,'oauth_verified':connected,'branding_readback':readback if current else None,'branding_readback_stale':bool(readback and not current),'branding_api_verified':bool(verified and connected),'branding_verification_scope':'description_keywords_language_and_requested_banner','manual_branding_verification':{'name':'not_verified','handle':'not_verified','avatar':'not_verified','user_reported_completed':draft['manual_branding_completed']},'state':'branding_verified' if verified and connected else 'branding_unverified' if current and connected else 'oauth_verified' if connected else 'awaiting_oauth' if draft['browser_creation_completed'] else 'local_draft','official_links':{'create_or_select_channel':'https://www.youtube.com/channel_switcher','studio':'https://studio.youtube.com/','help_create_channel':'https://support.google.com/youtube/answer/1646861','monetization_policy':'https://support.google.com/youtube/answer/1311392'},'steps':['Prepare and approve the local name, description and artwork.','Create or select the real channel in the official YouTube browser interface.','Connect OAuth and verify the real channel ID.','Apply supported branding fields with read-back or finish avatar/handle in YouTube Studio.'],'limitations':['A local profile does not create a YouTube channel. Browser login uses its own network settings.','YouTube controls names, handles, quotas, verification and monetization; no revenue or approval is guaranteed.','Name, avatar and handle changes require the official YouTube interface; the manual completion checkbox is not API verification.','Branding verification records a past read-back of supported API fields; later changes made on YouTube are not continuously monitored.']}

    def save(self,channel_id,value):
        self.service.channel_config(channel_id)
        draft=SetupDraft.model_validate(value)
        from studio.store import Store
        store=Store(self.service.data_dir)
        for ident in [draft.avatar_asset_id,draft.banner_asset_id]:
            if ident and store.asset(ident)['category']!='image':raise ValueError('Branding artwork must be an imported image')
        with self.service.db() as db:
            db.execute('INSERT INTO channel_setup(channel,draft,verified,updated) VALUES(?,?,NULL,?) ON CONFLICT(channel) DO UPDATE SET draft=excluded.draft,verified=NULL,revision=channel_setup.revision+1,updated=excluded.updated WHERE channel_setup.draft!=excluded.draft',(channel_id,draft.model_dump_json(),datetime.now(timezone.utc).isoformat()))
        return self.status(channel_id)

    def read_current(self,channel_id):
        _,channel=self.service.channel_config(channel_id)
        if not channel.youtube_channel_id:raise ValueError('Сначала подключите конкретный канал через OAuth.')
        result=self.service.publisher_for(channel).read_channel_branding(channel.id,channel.youtube_channel_id)
        with self.service.db() as db:
            db.execute('INSERT INTO channel_setup_imports VALUES(?,?,?) ON CONFLICT(channel) DO UPDATE SET result=excluded.result,updated=excluded.updated',(channel_id,json.dumps(result,ensure_ascii=False),datetime.now(timezone.utc).isoformat()))
        return result

    def import_current(self,channel_id,*,expected_youtube_channel_id,expected_draft_revision):
        # Import changes the local draft only. CAS protects an edit made while
        # the read-only HTTP request is in flight.
        import shlex
        before=self.status(channel_id)
        if before['youtube_channel_id']!=expected_youtube_channel_id or before['draft_revision']!=expected_draft_revision:raise ValueError('Подключение или черновик изменились; обновите данные перед импортом.')
        result=self.read_current(channel_id)
        try:keywords=shlex.split(result.get('keywords') or '')[:30]
        except ValueError:keywords=[result.get('keywords','')[:100]]
        draft={**before['draft'],'name':result['name'][:100],'desired_handle':result['desired_handle'][:100],
            'description':result['description'][:1000],'keywords':keywords,'language':result.get('language') or before['draft']['language']}
        # Imported metadata does not silently replace selected artwork files.
        value=SetupDraft.model_validate(draft)
        with self.service.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT revision FROM channel_setup WHERE channel=?',(channel_id,)).fetchone()
            if (row['revision'] if row else 0)!=expected_draft_revision:raise ValueError('Черновик изменился во время чтения YouTube; импорт не применён.')
            _,channel=self.service.channel_config(channel_id)
            if channel.youtube_channel_id!=expected_youtube_channel_id:raise ValueError('Подключённый аккаунт изменился; импорт не применён.')
            db.execute('INSERT INTO channel_setup(channel,draft,updated) VALUES(?,?,?) ON CONFLICT(channel) DO UPDATE SET draft=excluded.draft,verified=NULL,revision=channel_setup.revision+1,updated=excluded.updated',(channel_id,value.model_dump_json(),datetime.now(timezone.utc).isoformat()))
        return self.status(channel_id)

    def apply(self,channel_id,*,confirm=False,expected_youtube_channel_id=None,expected_draft_revision=None):
        if confirm is not True:raise ValueError('Explicit confirmation is required before modifying real YouTube branding')
        _,channel=self.service.channel_config(channel_id)
        if not channel.youtube_channel_id:raise ValueError('Connect and verify the real channel through OAuth first')
        if expected_youtube_channel_id is not None and expected_youtube_channel_id!=channel.youtube_channel_id:
            raise ValueError('YouTube account changed since confirmation; review the current account before applying')
        # Persist even an untouched default draft, then freeze its revision. Never
        # overwrite a concurrent save with an implicit draft created by apply.
        default=SetupDraft(name=channel.name,language=channel.language).model_dump_json()
        with self.service.db() as db:
            db.execute('INSERT OR IGNORE INTO channel_setup(channel,draft,verified,updated) VALUES(?,?,NULL,?)',(channel_id,default,datetime.now(timezone.utc).isoformat()))
            row=db.execute('SELECT * FROM channel_setup WHERE channel=?',(channel_id,)).fetchone()
        draft=json.loads(row['draft']);revision=row['revision'];publisher=self.service.publisher_for(channel)
        if expected_draft_revision is not None and expected_draft_revision!=revision:
            raise ValueError('Channel draft changed since confirmation; review the current draft before applying')
        banner=None
        if draft.get('banner_asset_id'):
            from studio.store import Store
            from pathlib import Path
            banner=Path(Store(self.service.data_dir).asset(draft['banner_asset_id'])['path'])
        with self.service.db() as db:
            current=db.execute('UPDATE channel_setup SET verified=NULL WHERE channel=? AND revision=?',(channel_id,revision)).rowcount
        if not current:raise ValueError('Channel draft changed before branding apply; review the current draft')
        result=publisher.apply_channel_branding(channel_id,channel.youtube_channel_id,description=draft['description'],keywords=draft['keywords'],language=draft['language'],banner=banner,confirmed=True)
        if not isinstance(result,dict):raise ValueError('Branding response has no field-level read-back; inspect YouTube Studio')
        result={**result,'provider_reported_verified':result.get('verified') is True,'verified':self._confirmed(result,draft,channel.youtube_channel_id),'draft_binding':self._binding(draft,channel.youtube_channel_id),'draft_revision':revision,'verification_scope':'supported_api_fields'}
        with self.service.db() as db:
            saved=db.execute('UPDATE channel_setup SET verified=?,updated=? WHERE channel=? AND revision=?',(json.dumps(result,ensure_ascii=False),datetime.now(timezone.utc).isoformat(),channel_id,revision)).rowcount
        _,current_channel=self.service.channel_config(channel_id)
        if not saved or current_channel.youtube_channel_id!=channel.youtube_channel_id:
            raise ValueError('Channel draft or YouTube account changed during branding apply; inspect YouTube Studio before applying the current draft')
        if not self._confirmed(result,draft,channel.youtube_channel_id):
            raise ValueError('Branding read-back did not confirm every requested API field; inspect YouTube Studio')
        return self.status(channel_id)
