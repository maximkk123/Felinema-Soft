"""Strict, declarative schemas for Felinema's local editing engine."""
from __future__ import annotations
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

TICKS = 48_000

class StrictModel(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False, validate_assignment=True)

class Crop(StrictModel):
    x: float = Field(0, ge=0, le=1)
    y: float = Field(0, ge=0, le=1)
    w: float = Field(1, gt=0, le=1)
    h: float = Field(1, gt=0, le=1)
    @model_validator(mode='after')
    def inside(self):
        if self.x+self.w > 1.00000001 or self.y+self.h > 1.00000001:
            raise ValueError('Crop must fit inside the source frame')
        return self

class SpeedPoint(StrictModel):
    at: float = Field(ge=0, le=1)
    speed: float = Field(ge=.25, le=4)

class Clip(StrictModel):
    asset_id: str = Field(min_length=1, max_length=200)
    start: float = Field(0, ge=0)
    end: float | None = Field(None, gt=0)
    speed: float = Field(1, ge=.25, le=4)
    crop: Crop = Field(default_factory=Crop)
    speed_curve: list[SpeedPoint] = Field(default_factory=list, max_length=16)
    @model_validator(mode='after')
    def interval(self):
        if self.end is not None and self.end <= self.start:
            raise ValueError('Clip end must follow start')
        if self.speed_curve:
            if len(self.speed_curve)<2 or self.speed_curve[0].at!=0 or self.speed_curve[-1].at!=1:
                raise ValueError('Speed curve must contain 2–16 points covering 0 and 1')
            if any(a.at>=b.at for a,b in zip(self.speed_curve,self.speed_curve[1:])):
                raise ValueError('Speed curve positions must increase strictly')
            if any(not .25<=p.speed*self.speed<=4 for p in self.speed_curve):
                raise ValueError('Combined speed must remain 0.25–4')
        return self

class Word(StrictModel):
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    text: str = Field(min_length=1, max_length=1000)
    @model_validator(mode='after')
    def interval(self):
        if self.end<=self.start: raise ValueError('Word end must follow start')
        return self

class Cue(StrictModel):
    start: float = Field(ge=0)
    end: float = Field(gt=0)
    text: str = Field(min_length=1, max_length=10000)
    words: list[Word] = Field(default_factory=list, max_length=1000)
    accent: bool = False
    @model_validator(mode='after')
    def interval(self):
        if self.end<=self.start: raise ValueError('Cue end must follow start')
        if any(w.start<self.start-.001 or w.end>self.end+.001 for w in self.words):
            raise ValueError('Word interval must lie inside its cue')
        return self

class Subtitles(StrictModel):
    enabled: bool = False
    export: bool = False
    source: Literal['manual','file','asr'] = 'manual'
    cue_timing: Literal['timeline','source','final'] = 'timeline'
    cue_asset_id: str | None = None
    asset_id: str | None = None
    cues: list[Cue] = Field(default_factory=list, max_length=100000)
    language: Literal['auto','ru','en'] = 'auto'
    provider: Literal['local','openai','deepgram','assemblyai','elevenlabs'] = 'local'
    model_path: str | None = None
    cloud_model: str | None = None
    approved: bool = False
    budget_usd: float = Field(0, ge=0)
    estimate_usd: float = Field(0, ge=0)
    preset: Literal['clean','yellow','word','karaoke','kinetic','box'] = 'clean'
    font: str = Field('DejaVu Sans', max_length=100)
    font_asset: str | None = None
    size: int = Field(42, ge=8, le=200)
    bold: bool = True
    italic: bool = False
    uppercase: bool = False
    spacing: float = Field(0, ge=-5, le=20)
    color: str = '#ffffff'
    accent_color: str = '#e9b19b'
    outline_color: str = '#151716'
    outline: float = Field(2, ge=0, le=10)
    shadow: float = Field(1, ge=0, le=10)
    background: bool = False
    animation: Literal['none','fade','pop','letters','burst'] = 'none'
    position: Literal['bottom','center','top'] = 'bottom'
    max_words: int = Field(10, ge=1, le=50)
    margin: int = Field(55, ge=0, le=500)
    @field_validator('color','accent_color','outline_color')
    @classmethod
    def color_valid(cls,v):
        import re
        if not re.fullmatch(r'#[0-9a-fA-F]{6}',v): raise ValueError('Use a #RRGGBB color')
        return v

class Effects(StrictModel):
    speed_ramp: Literal['none','impact'] = 'none'
    dynamic_accents: bool = False
    accent_duration: float = Field(.28, ge=.04, le=1)
    motion_blur: bool = False
    lut_id: str | None = None
    zoom: float = Field(0, ge=0, le=.3)
    shake: float = Field(0, ge=0, le=1)
    blur: float = Field(0, ge=0, le=8)
    glow: float = Field(0, ge=0, le=1)
    rgb_split: float = Field(0, ge=0, le=1)
    vignette: float = Field(0, ge=0, le=1)
    grain: float = Field(0, ge=0, le=1)
    flash: bool = False
    contrast: float = Field(1, ge=.5, le=2)
    saturation: float = Field(1, ge=0, le=2)
    brightness: float = Field(0, ge=-.3, le=.3)

class Drop(StrictModel):
    enabled: bool = False
    bpm: float = Field(120, ge=20, le=300)
    phase: float = Field(0, ge=0)
    start: float = Field(0, ge=0)
    density: Literal['calm','balanced','dense'] = 'balanced'
    allow_repeats: bool = False
    beat_sync: Literal['onsets','grid'] = 'onsets'
    preserve_speech: bool = True

class Edits(StrictModel):
    selection: Literal['all','speech'] = 'all'
    remove_pauses: bool = False
    pause_padding: float = Field(.12, ge=0, le=2)
    pause_threshold: float = Field(.6, ge=.1, le=10)
    face_tracking: bool = False
    face_target_x: float = Field(.5, ge=0, le=1)
    drop: Drop = Field(default_factory=Drop)

class Ad(StrictModel):
    enabled: bool = False
    asset_id: str | None = None
    image_duration: float = Field(5, gt=0, le=3600)
    source_start: float = Field(0, ge=0)
    source_end: float | None = Field(None, gt=0)
    at: float = Field(0, ge=0)
    width: float = Field(.8, gt=0, le=1)
    x: float = Field(.1, ge=0, le=1)
    y: float = Field(.3, ge=0, le=1)
    volume: float = Field(1, ge=0, le=2)
    gameplay: Literal['freeze','continue'] = 'freeze'

class Banners(StrictModel):
    template: Literal['one','simple','reaction'] = 'one'
    webcam_id: str | None = None
    webcam_crop: Crop = Field(default_factory=Crop)
    webcam_offset: float = 0
    webcam_height: float = Field(.25, ge=.05, le=.85)
    main_height: float = Field(.53, ge=.1, le=.9)
    gameplay_id: str | None = None
    gameplay_start: float = Field(0, ge=0)
    gameplay_volume: float = Field(0, ge=0, le=2)
    audio_source: Literal['main','webcam','none'] = 'main'
    ad: Ad = Field(default_factory=Ad)
    @model_validator(mode='after')
    def tiers(self):
        if self.template=='reaction' and self.webcam_height+self.main_height>.9:
            raise ValueError('Webcam and main heights must leave at least 10% for gameplay')
        return self

class Overlay(StrictModel):
    asset_id: str | None = None
    text: str = Field('', max_length=2000)
    start: float = Field(0, ge=0)
    end: float = Field(5, gt=0)
    x: float = Field(.05, ge=0, le=1)
    y: float = Field(.05, ge=0, le=1)
    width: float = Field(.3, gt=0, le=1)
    opacity: float = Field(1, ge=0, le=1)
    font_size: int = Field(40, ge=8, le=200)
    color: str = '#ffffff'
    background: bool = True
    background_color: str = '#151716'
    @model_validator(mode='after')
    def interval(self):
        if self.end<=self.start: raise ValueError('Overlay end must follow start')
        if self.x+self.width>1.00000001: raise ValueError('Overlay lies outside frame')
        return self
    _colors = field_validator('color','background_color')(Subtitles.color_valid.__func__)

class FacelessScene(StrictModel):
    id: str = ''
    text: str = Field('', max_length=10000)
    prompt: str = Field('', max_length=10000)
    image_id: str | None = None
    audio_id: str | None = None
    duration: float | None = Field(None, gt=0, le=3600)
    motion: Literal['none','zoom_in','zoom_out','pan'] = 'zoom_in'

class Faceless(StrictModel):
    target_duration: float = Field(60, gt=0, le=14400)
    strict: bool = True
    tolerance: float = Field(.5, ge=0, le=60)
    topic: str = Field('', max_length=10000)
    language: Literal['ru','en'] = 'ru'
    script: str = Field('', max_length=200000)
    script_mode: Literal['manual','generate'] = 'manual'
    image_mode: Literal['own','generate','mixed'] = 'own'
    voice_mode: Literal['own','elevenlabs','openai','flite','none'] = 'none'
    voice_id: str = ''
    audio_id: str | None = None
    text_provider: str = 'openai'
    image_provider: str = 'openai'
    style_reference_id: str | None = None
    duration_mode: Literal['exact','fit_audio'] = 'fit_audio'
    text_model: str = ''
    image_model: str = ''
    tts_model: str = ''
    style: str = 'Flat illustration, black outlines, ivory, sand and teal, no embedded text'
    sources: str = ''
    scenes: list[FacelessScene] = Field(default_factory=list, max_length=200)
    budget_usd: float = Field(2, ge=0)
    approved: bool = False
    max_images: int = Field(20, ge=1, le=200)

class Automation(StrictModel):
    execution_mode: Literal['local','hybrid','cloud'] = 'local'
    planner: Literal['local','cloud'] = 'local'
    style_id: str = ''
    style_applied_id: str = ''
    reuse_analysis: bool = True
    enabled: bool = False
    mode: Literal['auto','prompt','storyboard'] = 'auto'
    prompt: str = Field('', max_length=10000)
    provider: str = 'openai'
    model: str = ''
    target_duration: float = Field(30, gt=0, le=14400)
    storyboard: list[Clip] = Field(default_factory=list, max_length=10000)
    auto_music: bool = False
    music_asset_ids: list[str] = Field(default_factory=list, max_length=200)
    visual_analysis: bool = True
    approved: bool = False
    budget_usd: float = Field(0, ge=0)
    approved_estimate_usd: float = Field(0, ge=0)
    request_estimate: float = Field(0, ge=0)

class AutoCut(StrictModel):
    kind: Literal['short','long'] = 'short'
    selection: Literal['continuous','montage'] = 'continuous'
    count: int = Field(3, ge=1, le=20)
    min_duration: float = Field(15, gt=0, le=14400)
    max_duration: float = Field(60, gt=0, le=14400)
    @model_validator(mode='after')
    def interval(self):
        if self.max_duration<self.min_duration: raise ValueError('Maximum duration must be at least minimum')
        return self

class Chapter(StrictModel):
    time: float = Field(ge=0)
    title: str = Field(min_length=1, max_length=200)

class Publishing(StrictModel):
    title: str = Field('', max_length=100)
    description: str = Field('', max_length=5000)
    thumbnail_text: str = Field('', max_length=500)
    prompt: str = Field('', max_length=10000)
    asset_id: str | None = None
    chapters: list[Chapter] = Field(default_factory=list, max_length=500)

class Renderer(StrictModel):
    engine: Literal['native','after_effects'] = 'native'
    afterfx: str = ''
    aerender: str = ''
    template: str = ''
    template_comp: str = ''
    placeholder_layer: str = 'FELINEMA_EDIT'
    required_effects: list[str] = Field(default_factory=list)
    minimum_ae_version: str = ''
    allow_template_resize: bool = False
    timeout: float | None = Field(None, gt=0)
    output_module: str = ''

class ProjectConfig(StrictModel):
    version: Literal[2] = 2
    name: str = Field('Новый проект', min_length=1, max_length=200)
    mode: Literal['edits','general','faceless','autocut'] = 'general'
    clips: list[Clip] = Field(default_factory=list, max_length=10000)
    format: Literal['9:16','16:9','1:1'] = '9:16'
    resolution: Literal[360,480,720,1080,1440,2160] = 1080
    fps: Literal[24,25,30,60] = 30
    quality: Literal['draft','standard','high'] = 'standard'
    fit: Literal['fit','fill'] = 'fill'
    source_volume: float = Field(1, ge=0, le=2)
    music_id: str | None = None
    music_volume: float = Field(.18, ge=0, le=2)
    ducking: bool = True
    normalize: bool = True
    transition: Literal['cut','fade','wipeleft','smoothleft'] = 'cut'
    transition_duration: float = Field(.25, ge=.01, le=5)
    subtitles: Subtitles = Field(default_factory=Subtitles)
    effects: Effects = Field(default_factory=Effects)
    edits: Edits = Field(default_factory=Edits)
    banners: Banners = Field(default_factory=Banners)
    faceless: Faceless = Field(default_factory=Faceless)
    automation: Automation = Field(default_factory=Automation)
    autocut: AutoCut = Field(default_factory=AutoCut)
    overlays: list[Overlay] = Field(default_factory=list, max_length=100)
    publishing: Publishing = Field(default_factory=Publishing)
    renderer: Renderer = Field(default_factory=Renderer)
    @model_validator(mode='before')
    @classmethod
    def migrate(cls,data):
        if isinstance(data,dict):
            data=dict(data)
            if data.get('version')==1: data['version']=2
            if data.get('mode')=='banners': data['mode']='general'
        return data

class Span(StrictModel):
    asset_id: str
    src_in: float
    src_out: float
    out_in: float
    out_out: float
    speed: float = 1
    crop: Crop = Field(default_factory=Crop)
    speed_curve: list[SpeedPoint] = Field(default_factory=list)
    effect: str = ''
    reason: str = 'manual'

class TimelineSpec(StrictModel):
    version: Literal[1] = 1
    fps: int
    ticks_per_second: Literal[48000] = 48000
    content_duration: float
    final_duration: float
    spans: list[Span]
    ad_start: float | None = None
    ad_duration: float = 0
    cues: list[Cue] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)
    drop_plan: list[dict] = Field(default_factory=list)
    layers: list[dict] = Field(default_factory=list)
    config: dict = Field(default_factory=dict)
