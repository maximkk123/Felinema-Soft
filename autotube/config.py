"""Validated, non-secret configuration for the channel automation service."""
from __future__ import annotations

import re
from typing import Literal
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

ROLES = ('editor', 'researcher', 'writer', 'director', 'quality', 'publisher', 'analyst')
WINDOWS_RESERVED = {'CON', 'PRN', 'AUX', 'NUL'} | {f'{x}{n}' for x in ('COM', 'LPT') for n in range(1,10)}


class ConfigModel(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False, validate_assignment=True)


class ReviewConfig(ConfigModel):
    enabled: bool = False
    max_retries: int = Field(default=1, ge=0, le=2)


class LLMConfig(ConfigModel):
    provider: Literal['openai_compatible', 'fal'] = 'openai_compatible'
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
        if urlsplit(self.base_url).hostname not in {'localhost','127.0.0.1','::1'} and self.reservation_usd_per_call <= 0:
            raise ValueError('Remote LLM requires a positive conservative reservation')
        return self


class AgentProfile(ConfigModel):
    enabled: bool = False
    provider: Literal['openai_compatible','fal'] | None = None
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
    format: Literal['edits','story','faceless','general'] = 'story'
    mode: Literal['niche','prompt','sources'] = 'prompt'
    master_prompt: str = Field(default='', max_length=20000)
    kind: Literal['clips','edit','reaction','custom'] = 'clips'
    source_asset_ids: list[str] = Field(default_factory=list, max_length=100)
    reaction_asset_id: str | None = None
    target_duration_seconds: float = Field(default=60, ge=1, le=1800)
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
    transcript_asset_ids: list[str] = Field(default_factory=list, max_length=100)
    story: dict = Field(default_factory=dict)
    project_config: dict = Field(default_factory=dict)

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


class Channel(ConfigModel):
    id: str = 'main'
    name: str = Field(default='Мой канал', min_length=1, max_length=100)
    enabled: bool = True
    youtube_channel_id: str = ''
    production: Production | None = None
    schedule: list[ScheduleRule] = Field(default_factory=lambda: [ScheduleRule(weekday=0)], min_length=1, max_length=28)
    monthly_limit_usd: float | None = Field(default=None, gt=0, le=100000)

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


class SchedulerConfig(ConfigModel):
    auto_start: bool = False
    lookahead_days: int = Field(default=7, ge=1, le=35)
    poll_seconds: int = Field(default=60, ge=10, le=3600)
    max_jobs_per_tick: int = Field(default=1, ge=1, le=10)
    min_lead_minutes: int = Field(default=60, ge=10, le=10080)
    max_job_attempts: int = Field(default=2, ge=1, le=5)


class PublishingConfig(ConfigModel):
    enabled: bool = False
    made_for_kids: bool = False
    contains_synthetic_media: bool = True
    category_id: str = '22'
    default_language: Literal['ru','en'] = 'ru'


class BudgetConfig(ConfigModel):
    monthly_limit_usd: float = Field(default=20, gt=0, le=100000)
    paid_operations_approved: bool = False


class AutoTubeConfig(ConfigModel):
    mode: Literal['demo','live'] = 'demo'
    language: Literal['ru','en'] = 'ru'
    timezone: str = 'Europe/Minsk'
    production: Production = Field(default_factory=Production)
    channels: list[Channel] = Field(default_factory=lambda:[Channel()], min_length=1, max_length=10)
    scheduler: SchedulerConfig = Field(default_factory=SchedulerConfig)
    publishing: PublishingConfig = Field(default_factory=PublishingConfig)
    budget: BudgetConfig = Field(default_factory=BudgetConfig)
    editorial_review: ReviewConfig = Field(default_factory=ReviewConfig)
    llm: LLMConfig = Field(default_factory=LLMConfig)
    agent_profiles: dict[str, AgentProfile] = Field(default_factory=lambda:{role:AgentProfile() for role in ROLES})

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
    return LLMConfig.model_validate(base)
