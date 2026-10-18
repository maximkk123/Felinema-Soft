"""Validated, non-secret configuration for the channel automation service."""
from __future__ import annotations

import re
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from .gemini import GeminiTextConfig
from .factual import FactualPolicy
from studio.language_profiles import LanguageProfile
from studio.pronunciation import PronunciationDictionary
from studio.creative_policies import CreativeLayer

ROLES = ('editor', 'researcher', 'writer', 'director', 'quality', 'publisher', 'analyst')
WINDOWS_RESERVED = {'CON', 'PRN', 'AUX', 'NUL'} | {f'{x}{n}' for x in ('COM', 'LPT') for n in range(1,10)}


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False, validate_assignment=True)


class ReviewConfig(ConfigModel):
    enabled: bool = False
    max_retries: int = Field(default=1, ge=0, le=2)


class LLMConfig(ConfigModel):
    provider: Literal['openai_compatible', 'fal', 'gemini', 'local_model'] = 'openai_compatible'
    gemini: GeminiTextConfig = Field(default_factory=GeminiTextConfig)
    base_url: str = 'https://openrouter.ai/api/v1'
    model: str = ''
    api_key_env: str = 'FELINEMA_AUTOTUBE_LLM_KEY'
    reservation_usd_per_call: float = Field(default=0.05, ge=0, le=100)
    max_output_tokens: int = Field(default=2000, ge=64, le=32768)
    timeout_seconds: int = Field(default=90, ge=5, le=600)
    json_mode: bool = True

    @field_validator('base_url')
    @classmethod
    def valid_url(cls, value: str) -> str:
        parsed = urlsplit(value)
        if parsed.username or parsed.password or parsed.query or parsed.fragment:
            raise ValueError('API URL must not contain credentials, query or fragment')
        if parsed.scheme != 'https' and not (parsed.scheme == 'http' and parsed.hostname in {'localhost','127.0.0.1','::1'}):
            raise ValueError('Use HTTPS for remote APIs; HTTP is allowed only for loopback')
        if not parsed.hostname:
            raise ValueError('API host is required')
        return value.rstrip('/')

    @field_validator('api_key_env')
    @classmethod
    def valid_env(cls, value: str) -> str:
        if not re.fullmatch(r'[A-Z][A-Z0-9_]{0,100}', value):
            raise ValueError('Invalid environment variable name')
        return value

    @model_validator(mode='after')
    def remote_reserve(self):
        if self.provider == 'local_model':
            from studio.cloud import local_llm_endpoint
            object.__setattr__(self,'base_url',local_llm_endpoint(self.base_url))
            if not self.json_mode:
                raise ValueError('Local AutoTube roles require JSON output')
            if self.max_output_tokens > 8192:
                raise ValueError('Local AutoTube roles support at most 8192 output tokens per bounded request')
            object.__setattr__(self,'reservation_usd_per_call',0.0)
            return self
        if self.provider == 'gemini':
            # One effective source for model, credential and limits. Gemini's
            # nested profile is explicit; Story settings never overwrite it.
            object.__setattr__(self,'model',self.gemini.model)
            object.__setattr__(self,'api_key_env',self.gemini.key_env)
            object.__setattr__(self,'max_output_tokens',self.gemini.max_output_tokens)
            object.__setattr__(self,'timeout_seconds',self.gemini.timeout_seconds)
            object.__setattr__(self,'base_url','https://generativelanguage.googleapis.com/v1beta')
            return self
        if urlsplit(self.base_url).hostname not in {'localhost','127.0.0.1','::1'} and self.reservation_usd_per_call <= 0:
            raise ValueError('Remote LLM requires a positive conservative reservation')
        return self


class AgentProfile(ConfigModel):
    enabled: bool = False
    provider: Literal['openai_compatible','fal','gemini','local_model'] | None = None
    gemini: GeminiTextConfig | None = None
    base_url: str | None = None
    model: str | None = None
    key_ref: Literal['shared','role'] = 'shared'
    reservation_usd_per_call: float | None = Field(default=None, ge=0, le=100)
    max_output_tokens: int | None = Field(default=None, ge=64, le=32768)
    timeout_seconds: int | None = Field(default=None, ge=5, le=600)
    json_mode: bool | None = None


class Transcription(ConfigModel):
    enabled: bool = False
    model: str = 'small'
    language: str = 'ru'


class Production(ConfigModel):
    format: Literal['edits','story','faceless','general','autocut'] = 'story'
    mode: Literal['niche','prompt','sources'] = 'prompt'
    master_prompt: str = Field(default='', max_length=20000)
    kind: Literal['clips','edit','reaction','custom'] = 'clips'
    source_asset_ids: list[str] = Field(default_factory=list, max_length=100)
    reaction_asset_id: str | None = None
    target_duration_seconds: float = Field(default=60, ge=1, le=7200,
        description='Minimum episode duration; preserve a complete ending beyond this value.')
    aspect_ratio: Literal['vertical','horizontal','square'] = 'horizontal'
    subtitles: bool = True
    rights_confirmed: bool = False
    reaction_offset_seconds: float = Field(default=0, ge=-14400, le=14400)
    reaction_audio_source: Literal['main','webcam'] = 'main'
    music_asset_id: str | None = None
    resolution: Literal['360p','480p','720p','1080p','1440p','2160p','4K'] = '1080p'
    visual_analysis: bool = False
    transcription: Transcription = Field(default_factory=Transcription)
    fiction: bool = True
    factual: FactualPolicy = Field(default_factory=FactualPolicy)
    transcript_asset_ids: list[str] = Field(default_factory=list, max_length=100)
    story: dict = Field(default_factory=dict)
    story_output_profiles: dict[Literal['short','long'], CreativeLayer] = Field(default_factory=dict)
    project_config: dict = Field(default_factory=dict)

    @model_validator(mode='before')
    @classmethod
    def legacy_story_duration(cls, value):
        # Source/API presets historically supplied only the nested Story field.
        # An explicit channel value always wins; no requested value is discarded.
        if isinstance(value,dict) and 'target_duration_seconds' not in value and isinstance(value.get('story'),dict):
            raw=value['story']
            mode=raw.get('duration_mode')
            duration=raw.get('duration_min_seconds',1) if mode in {'minimum','range'} else raw.get('target_duration_seconds')
            if mode=='exact' and isinstance(duration,(int,float)):
                tolerance=raw.get('duration_tolerance_seconds',0)
                if isinstance(tolerance,(int,float)):duration=max(1,duration-tolerance)
            if duration is not None:value={**value,'target_duration_seconds':duration}
        return value

    def story_settings(self):
        """Channel duration is a minimum; explicit advanced Story timing survives."""
        from .models import StoryConfig
        raw = self.story.copy()
        if raw.get('duration_mode') not in {'exact', 'range'}:
            raw.update(duration_mode='minimum', duration_min_seconds=self.target_duration_seconds,
                       target_duration_seconds=self.target_duration_seconds)
        return StoryConfig.model_validate(raw)

    @field_validator('story')
    @classmethod
    def valid_creative_policy(cls, value):
        # Legacy partial presets stay partial. New delegation metadata is
        # validated when saving, before any editorial/provider request.
        if value.get('creative_selection'):
            from .models import StoryConfig
            StoryConfig.model_validate(value)
        return value

    @model_validator(mode='after')
    def valid_output_profiles(self):
        if self.story_output_profiles:
            from .models import StoryConfig
            from studio.creative_policies import resolve_layer
            for kind, layer in self.story_output_profiles.items():
                resolve_layer(StoryConfig.model_validate(self.story),layer,source='output_profile:'+kind)
        return self

    @field_validator('source_asset_ids')
    @classmethod
    def unique_assets(cls, value):
        if len(set(value)) != len(value):
            raise ValueError('Source asset IDs must be unique')
        return value


class ScheduleRule(ConfigModel):
    weekday: int = Field(ge=0, le=6)
    time: str = '12:00'
    kind: Literal['short','long','custom'] = 'short'

    @field_validator('time')
    @classmethod
    def valid_time(cls, value):
        if not re.fullmatch(r'(?:[01]\d|2[0-3]):[0-5]\d', value):
            raise ValueError('Schedule time must be HH:MM')
        return value




class SchedulerConfig(ConfigModel):
    auto_start: bool = False
    lookahead_days: int = Field(default=7, ge=1, le=35)
    poll_seconds: int = Field(default=60, ge=10, le=3600)
    max_jobs_per_tick: int = Field(default=1, ge=1, le=10)
    min_lead_minutes: int = Field(default=60, ge=10, le=10080)
    max_job_attempts: int = Field(default=2, ge=1, le=5)
    active_channel_ids: list[str] = Field(default_factory=list,max_length=100)
    active_group_limit: int = Field(default=100,ge=1,le=100)
    max_concurrent_renders: int = Field(default=1,ge=1,le=16)
    max_local_model_jobs: int = Field(default=1,ge=1,le=8)
    max_provider_requests: int = Field(default=2,ge=1,le=32)
    max_uploads: int = Field(default=1,ge=1,le=10)
    retry_backoff_seconds: int = Field(default=60,ge=1,le=86400)


class PublishingConfig(ConfigModel):
    enabled: bool = False
    made_for_kids: bool = False
    contains_synthetic_media: bool = True
    category_id: str = '22'
    default_language: str = Field(default='ru',pattern=r'^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$')


class NicheSettings(ConfigModel):
    proposal_method: Literal['local','api'] = 'local'
    research_mode: Literal['off','youtube'] = 'off'
    research_region: str = Field(default='US',pattern=r'^[A-Z]{2}$')
    research_refresh_hours: int = Field(default=24,ge=24,le=168)
    research_scope: Literal['sample','discovery'] = 'sample'
    research_max_queries: int = Field(default=2,ge=1,le=4)
    research_max_quota_units: int = Field(default=203,ge=102,le=405)
    mode: Literal['auto','references'] = 'auto'
    text: str = Field(default='',max_length=20000)
    reference_asset_ids: list[str] = Field(default_factory=list,max_length=20)
    reference_preferences: str = Field(default='',max_length=3000)
    primary_asset_id: str | None = None
    require_initial_approval: bool = True
    trust_auto_selection: bool = False
    free_topic_selection: bool = False


class ChannelBudget(ConfigModel):
    target_per_video_usd: float = Field(default=1.5,ge=0,le=10000)
    hard_per_video_usd: float = Field(default=2,ge=0,le=10000)
    daily_limit_usd: float = Field(default=20,ge=0,le=100000)
    monthly_limit_usd: float = Field(default=60,ge=0,le=1000000)
    baseline: dict | None = None
    allowed_variance_pct: float = Field(default=15,ge=0,le=100)
    economy_policy: Literal['pause','approved_fallbacks'] = 'pause'
    approved_fallbacks: list[dict] = Field(default_factory=list,max_length=20)
    limit_scope: Literal['api','operating','payments'] = 'api'
    selected_scenario_id: str | None = None

    @model_validator(mode='after')
    def ordered_limits(self):
        if self.target_per_video_usd>self.hard_per_video_usd: raise ValueError('Target cost cannot exceed the hard per-video limit')
        return self


class ScheduleExecution(ConfigModel):
    scenario_id: str = Field(min_length=1,max_length=200)
    scenario_month: str = Field(pattern=r'^\d{4}-\d{2}$')
    start_date: str | None = None
    stop_date: str | None = None
    ready_episode_ids: list[str] = Field(default_factory=list,max_length=1000)
    test_videos: int = Field(default=0,ge=0,le=1000)

    @model_validator(mode='after')
    def valid_window(self):
        from datetime import date
        date.fromisoformat(self.scenario_month+'-01')
        begin=date.fromisoformat(self.start_date) if self.start_date else None
        end=date.fromisoformat(self.stop_date) if self.stop_date else None
        if begin and end and end<begin:raise ValueError('Schedule stop date is before its start date')
        if len(self.ready_episode_ids)!=len(set(self.ready_episode_ids)):raise ValueError('Ready episode IDs must be unique')
        return self


class Channel(ConfigModel):
    id: str = 'main'
    name: str = Field(default='Мой канал', min_length=1, max_length=100)
    enabled: bool = True
    operating_mode: Literal['manual','autotube'] = 'manual'
    scheduler_enabled: bool = False
    timezone: str = 'Europe/Minsk'
    language: str = Field(default='ru',pattern=r'^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$')
    language_profile: LanguageProfile = Field(default_factory=LanguageProfile)
    pronunciation: PronunciationDictionary | None = None
    favorite: bool = False
    niche: NicheSettings = Field(default_factory=NicheSettings)
    active_course_id: str | None = None
    network_profile_id: str | None = None
    network_profile_version: int | None = Field(default=None,ge=1)
    budget: ChannelBudget = Field(default_factory=ChannelBudget)
    publishing: PublishingConfig | None = None
    llm: LLMConfig | None = None
    agent_profiles: dict[str,AgentProfile] | None = None
    branding: dict = Field(default_factory=dict)
    profile_version: int = Field(default=1,ge=1)
    media_reuse_policy: Literal['unused_intervals','allow_reviewed_reuse'] = 'unused_intervals'
    pause_reason: str | None = None
    youtube_channel_id: str = ''
    production: Production | None = None
    schedule: list[ScheduleRule] = Field(default_factory=lambda: [ScheduleRule(weekday=0)], min_length=1, max_length=28)
    schedule_execution: ScheduleExecution | None = None
    monthly_limit_usd: float | None = Field(default=None, gt=0, le=100000)

    @field_validator('timezone')
    @classmethod
    def channel_timezone(cls,value):
        try: ZoneInfo(value)
        except ZoneInfoNotFoundError as exc: raise ValueError('Unknown IANA timezone') from exc
        return value

    @field_validator('id')
    @classmethod
    def safe_id(cls, value):
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_-]{0,47}', value) or value.upper() in WINDOWS_RESERVED:
            raise ValueError('Channel ID must be a safe, non-reserved identifier')
        return value

    @field_validator('youtube_channel_id')
    @classmethod
    def valid_youtube_id(cls, value):
        if value and not re.fullmatch(r'UC[A-Za-z0-9_-]{22}', value):
            raise ValueError('YouTube channel ID must contain UC followed by 22 characters')
        return value

    @model_validator(mode='after')
    def unique_slots(self):
        slots = [(rule.weekday,rule.time) for rule in self.schedule]
        if len(slots) != len(set(slots)):
            raise ValueError('A channel cannot have two releases in the same slot')
        return self



class BudgetConfig(ConfigModel):
    monthly_limit_usd: float = Field(default=20, gt=0, le=100000)
    paid_operations_approved: bool = False


class AutoTubeConfig(ConfigModel):
    version: Literal[2] = 2
    mode: Literal['demo','live'] = 'demo'
    language: str = Field(default='ru',pattern=r'^[A-Za-z]{2,3}(?:-[A-Za-z0-9]{2,8})*$')
    timezone: str = 'Europe/Minsk'
    production: Production = Field(default_factory=Production)
    channels: list[Channel] = Field(default_factory=lambda:[Channel()], max_length=1000)
    scheduler: SchedulerConfig = Field(default_factory=SchedulerConfig)
    publishing: PublishingConfig = Field(default_factory=PublishingConfig)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    editorial_review: ReviewConfig = Field(default_factory=ReviewConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    agent_profiles: dict[str, AgentProfile] = Field(default_factory=lambda:{role:AgentProfile() for role in ROLES})

    @model_validator(mode='before')
    @classmethod
    def migrate_legacy(cls,value):
        if not isinstance(value,dict): return value
        if value.get('version',1)==1:
            import copy
            value=copy.deepcopy(value); value['version']=2
            global_production=value.get('production',{})
            channels=[channel.model_dump() if isinstance(channel,Channel) else channel for channel in value.get('channels',[])]
            if 'channels' in value:value['channels']=channels
            if isinstance(value.get('scheduler'),SchedulerConfig):value['scheduler']=value['scheduler'].model_dump()
            if isinstance(global_production,Production):global_production=global_production.model_dump()
            for channel in channels:
                channel.setdefault('operating_mode','autotube')
                channel.setdefault('scheduler_enabled',channel.get('enabled',True))
                channel.setdefault('timezone',value.get('timezone','Europe/Minsk'))
                channel.setdefault('language',value.get('language','ru'))
                if not channel.get('production'): channel['production']=copy.deepcopy(global_production)
                if channel.get('monthly_limit_usd') is not None:
                    channel.setdefault('budget',{})['monthly_limit_usd']=channel['monthly_limit_usd']
            value.setdefault('scheduler',{}).setdefault('active_channel_ids',[channel['id'] for channel in channels if channel.get('enabled',True)])
        return value

    @field_validator('timezone')
    @classmethod
    def valid_timezone(cls, value):
        try: ZoneInfo(value)
        except ZoneInfoNotFoundError as exc: raise ValueError('Unknown IANA timezone') from exc
        return value

    @model_validator(mode='after')
    def validate_config(self):
        ids=[channel.id for channel in self.channels]
        if len(ids)!=len(set(ids)):
            raise ValueError('Channel IDs must be unique')
        real_ids=[channel.youtube_channel_id for channel in self.channels if channel.youtube_channel_id]
        if len(real_ids)!=len(set(real_ids)): raise ValueError('The same real YouTube channel cannot be bound to two profiles')
        selected=self.scheduler.active_channel_ids
        if len(selected)!=len(set(selected)) or not set(selected)<=set(ids): raise ValueError('Active group must contain distinct existing channel IDs')
        if len(selected)>self.scheduler.active_group_limit: raise ValueError('Selected active group exceeds its limit; choose which channels to keep')
        for channel in self.channels:
            if channel.agent_profiles and set(channel.agent_profiles)-set(ROLES):raise ValueError('Unknown channel agent role')
            if channel.llm is not None or channel.agent_profiles is not None:
                from types import SimpleNamespace
                selected_profiles=SimpleNamespace(llm=channel.llm or self.llm,agent_profiles={**self.agent_profiles,**(channel.agent_profiles or {})})
                for role in ROLES:effective_llm_config(selected_profiles,role)
        if set(self.agent_profiles)-set(ROLES):
            raise ValueError('Unknown agent role')
        for role in ROLES:
            effective_llm_config(self, role)
        if self.mode == 'demo' and self.publishing.enabled:
            raise ValueError('Demo cannot publish to YouTube')
        return self


def effective_llm_config(config: AutoTubeConfig, role: str) -> LLMConfig:
    if role not in ROLES: raise ValueError('Unknown agent role')
    base=config.llm.model_dump()
    profile=config.agent_profiles.get(role)
    if profile and profile.enabled:
        for key,value in profile.model_dump().items():
            if key in base and value is not None and value != '': base[key]=value
        if profile.key_ref=='role': base['api_key_env']=f'FELINEMA_AUTOTUBE_{role.upper()}_KEY'
        if base['provider']=='gemini':
            # Explicit generic role overrides remain meaningful for Gemini.
            selected=dict(base['gemini'])
            for name in ('model','max_output_tokens','timeout_seconds'):
                value=getattr(profile,name)
                if value is not None and value!='':selected[name]=value
            if profile.key_ref=='role':selected['key_env']=base['api_key_env']
            base['gemini']=selected
    return LLMConfig.model_validate(base)
