"""Official YouTube onboarding: local draft, browser creation, verified OAuth and read-back."""
from __future__ import annotations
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
        with service.db() as db:db.execute('CREATE TABLE IF NOT EXISTS channel_setup(channel TEXT PRIMARY KEY,draft TEXT NOT NULL,verified TEXT,updated TEXT NOT NULL)')

    def status(self,channel_id):
        _,channel=self.service.channel_config(channel_id)
        with self.service.db() as db:row=db.execute('SELECT * FROM channel_setup WHERE channel=?',(channel_id,)).fetchone()
        draft=json.loads(row['draft']) if row else SetupDraft(name=channel.name,language=channel.language).model_dump()
        connected=bool(channel.youtube_channel_id) and self.service.publisher_for(channel).connected(channel_id,channel.youtube_channel_id)
        readback=json.loads(row['verified']) if row and row['verified'] else None
        return {'channel_id':channel_id,'local_profile':True,'real_channel_created_by_api':False,'draft':draft,'youtube_channel_id':channel.youtube_channel_id or None,'oauth_verified':connected,'branding_readback':readback,'state':'branding_verified' if readback and connected else 'oauth_verified' if connected else 'awaiting_oauth' if draft['browser_creation_completed'] else 'local_draft','official_links':{'create_or_select_channel':'https://www.youtube.com/channel_switcher','studio':'https://studio.youtube.com/','help_create_channel':'https://support.google.com/youtube/answer/1646861','monetization_policy':'https://support.google.com/youtube/answer/1311392'},'steps':['Prepare and approve the local name, description and artwork.','Create or select the real channel in the official YouTube browser interface.','Connect OAuth and verify the real channel ID.','Apply supported branding fields with read-back or finish avatar/handle in YouTube Studio.'],'limitations':['A local profile does not create a YouTube channel. Browser login uses its own network settings.','YouTube controls names, handles, quotas, verification and monetization; no revenue or approval is guaranteed.','Avatar and handle changes require the official YouTube interface.']}

    def save(self,channel_id,value):
        self.service.channel_config(channel_id)
        draft=SetupDraft.model_validate(value)
        from studio.store import Store
        store=Store(self.service.data_dir)
        for ident in [draft.avatar_asset_id,draft.banner_asset_id]:
            if ident and store.asset(ident)['category']!='image':raise ValueError('Branding artwork must be an imported image')
        with self.service.db() as db:db.execute('INSERT INTO channel_setup VALUES(?,?,NULL,?) ON CONFLICT(channel) DO UPDATE SET draft=excluded.draft,updated=excluded.updated',(channel_id,draft.model_dump_json(),datetime.now(timezone.utc).isoformat()))
        return self.status(channel_id)

    def apply(self,channel_id,*,confirm=False):
        if confirm is not True:raise ValueError('Explicit confirmation is required before modifying real YouTube branding')
        _,channel=self.service.channel_config(channel_id)
        if not channel.youtube_channel_id:raise ValueError('Connect and verify the real channel through OAuth first')
        state=self.status(channel_id);draft=state['draft'];publisher=self.service.publisher_for(channel)
        banner=None
        if draft.get('banner_asset_id'):
            from studio.store import Store
            from pathlib import Path
            banner=Path(Store(self.service.data_dir).asset(draft['banner_asset_id'])['path'])
        result=publisher.apply_channel_branding(channel_id,channel.youtube_channel_id,description=draft['description'],keywords=draft['keywords'],language=draft['language'],banner=banner,confirmed=True)
        with self.service.db() as db:db.execute('UPDATE channel_setup SET verified=?,updated=? WHERE channel=?',(json.dumps(result,ensure_ascii=False),datetime.now(timezone.utc).isoformat(),channel_id))
        return self.status(channel_id)
