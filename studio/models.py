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
    transition_before: Literal['inherit','cut'] = 'inherit'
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
    speaker: str = Field('', max_length=120)
    @model_validator(mode='after')
    def interval(self):
        if self.end<=self.start: raise ValueError('Cue end must follow start')
        if any(w.start<self.start-.001 or w.end>self.end+.001 for w in self.words):
            raise ValueError('Word interval must lie inside its cue')
        if any(a.end>b.start+.001 for a,b in zip(self.words,self.words[1:])):
            raise ValueError('Word intervals must be ordered and non-overlapping')
        return self

class Subtitles(StrictModel):
    enabled: bool = False
    export: bool = False
    source: Literal['manual','file','asr'] = 'manual'
    cue_timing: Literal['timeline','source','final'] = 'timeline'
    cue_asset_id: str | None = None
    asset_id: str | None = None
    cues: list[Cue] = Field(default_factory=list, max_length=100000)
    language: str = Field('auto',pattern=r'^(auto|[a-zA-Z]{2,3}(-[a-zA-Z0-9]{2,8})*)$')
    provider: Literal['local','openai','deepgram','assemblyai','elevenlabs'] = 'local'
    model_path: str | None = None
    cloud_model: str | None = None
    audio_channel: Literal['mix','center'] = 'mix'
    approved: bool = False
    budget_usd: float = Field(0, ge=0)
    estimate_usd: float = Field(0, ge=0)
    template_id: str = Field('clean',max_length=100)
    template_version: int = Field(1,ge=1)
    selection_mode: Literal['pinned','auto'] = 'pinned'
    allowed_families: list[Literal['readable','cinematic','story','shorts','animated']] = Field(default_factory=list,max_length=5)
    auto_keywords: bool = False
    style_locks: list[Literal['font','colors','position','size']] = Field(default_factory=list,max_length=4)
    preset: Literal['clean','bold_shorts','karaoke','word_pop','phrase_pop','cinematic','documentary','storybook','neon','box','typewriter','minimal_lower_third','yellow','word','kinetic','cinema_wide','cinema_top','word_highlight','focus_word','keyword_marker','bounce_caption','reveal_phrase','slide_plate','slide_right','dialogue','news_lower_third','comic_burst','minimal_outline','giant_two_line','rise_caption','drop_caption','stretch_caption','soft_focus','tilt_caption','pulse_accent'] = 'clean'
    word_mode: Literal['phrase','single','karaoke','focus','highlight'] = 'phrase'
    keywords: list[str] = Field(default_factory=list, max_length=100)
    show_speaker: bool = False
    exit_animation: Literal['none','fade','slide','shrink'] = 'none'
    font: str = Field('DejaVu Sans', max_length=100)
    font_asset: str | None = None
    size: int = Field(42, ge=8, le=200)
    bold: bool = True
    italic: bool = False
    uppercase: bool = False
    spacing: float = Field(0, ge=-5, le=20)
    line_spacing: float = Field(1.15, ge=.7, le=2)
    color: str = '#ffffff'
    accent_color: str = '#e9b19b'
    outline_color: str = '#151716'
    outline: float = Field(2, ge=0, le=10)
    shadow: float = Field(1, ge=0, le=10)
    background: bool = False
    background_color: str = '#151716'
    background_opacity: float = Field(.6,ge=0,le=1)
    max_lines: int = Field(2,ge=1,le=4)
    margin_horizontal: int = Field(55,ge=0,le=500)
    animation_speed: float = Field(1,ge=.25,le=4)
    animation_intensity: float = Field(1,ge=0,le=2)
    glow: float = Field(0,ge=0,le=10)
    word_timing_fallback: Literal['phrase','error'] = 'phrase'
    font_weight: int = Field(700,ge=100,le=900)
    animation: Literal['none','fade','pop','letters','burst','bounce','slide_left','slide_right','rise','drop','wipe','stretch','blur_reveal','pulse','tilt'] = 'none'
    position: Literal['bottom','center','top'] = 'bottom'
    max_words: int = Field(10, ge=1, le=50)
    margin: int = Field(55, ge=0, le=500)
    @field_validator('color','accent_color','outline_color','background_color')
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
    placement: Literal['end','manual'] = 'end'
    duration: float | None = Field(None,gt=0,le=3600)
    require_distinct_shots: bool = True
    minimum_shot_duration: float = Field(.16,ge=.08,le=5)

class Edits(StrictModel):
    count: int = Field(1,ge=1,le=20)
    target_duration: float | None = Field(None,gt=0,le=14400)
    min_duration: float | None = Field(None,gt=0,le=14400)
    max_duration: float | None = Field(None,gt=0,le=14400)
    duration_priority: Literal['strict','completion'] = 'completion'
    topic: str = Field('',max_length=1000)
    character: str = Field('',max_length=500)
    storyline: str = Field('',max_length=1000)
    concepts: list[str] = Field(default_factory=list,max_length=20)
    allow_reuse: bool = False
    max_overlap: float = Field(.15,ge=0,le=1)
    effect_intensity: float = Field(1,ge=0,le=2)
    selection: Literal['all','speech'] = 'all'
    remove_pauses: bool = False
    pause_padding: float = Field(.12, ge=0, le=2)
    pause_threshold: float = Field(.6, ge=.1, le=10)
    pause_silence_db: float = Field(-42,ge=-80,le=-15)
    preserve_sentence_pauses: bool = True
    face_tracking: bool = False
    subject_tracking: bool = False
    face_target_x: float = Field(.5, ge=0, le=1)
    drop: Drop = Field(default_factory=Drop)

    @model_validator(mode='after')
    def duration_range(self):
        if self.min_duration is not None and self.max_duration is not None and self.min_duration>self.max_duration:raise ValueError('Максимальная длительность Edits должна быть не меньше минимальной')
        return self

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

class OverlayKeyframe(StrictModel):
    at: float = Field(ge=0)
    x: float = Field(ge=0, le=1)
    y: float = Field(ge=0, le=1)
    width: float = Field(gt=0, le=1)
    opacity: float = Field(ge=0, le=1)
    easing: Literal['linear','smoothstep','hold'] = 'linear'

    @model_validator(mode='after')
    def inside(self):
        if self.x+self.width>1.00000001:
            raise ValueError('Overlay keyframe lies outside frame')
        return self


class MaskTransition(StrictModel):
    asset_id: str | None = None
    role: Literal['author_mask'] = 'author_mask'
    channel: Literal['luma','alpha'] = 'luma'
    progress: Literal['linear','smoothstep'] = 'linear'
    feather: float = Field(.1, ge=.01, le=1)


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
    animation: Literal['none','fade','pop'] = 'none'
    animation_intensity: float = Field(1,ge=0,le=2)
    color: str = '#ffffff'
    background: bool = True
    background_color: str = '#151716'
    role: Literal['decoration','author_cutout'] = 'decoration'
    compositing: Literal['before_subtitles','after_subtitles'] = 'before_subtitles'
    keyframes: list[OverlayKeyframe] = Field(default_factory=list, max_length=16)
    @model_validator(mode='after')
    def interval(self):
        if self.end<=self.start: raise ValueError('Overlay end must follow start')
        if self.x+self.width>1.00000001: raise ValueError('Overlay lies outside frame')
        if self.role=='author_cutout' and not self.asset_id:
            raise ValueError('Author cutout requires a PNG asset with nonconstant alpha')
        if self.keyframes:
            if not self.asset_id or self.text.strip():
                raise ValueError('Keyed overlay requires an image asset without text')
            if self.animation!='none':
                raise ValueError('Keyed overlay uses keyframes instead of text animation')
            if len(self.keyframes)<2 or self.keyframes[0].at!=0 or abs(self.keyframes[-1].at-(self.end-self.start))>1e-7:
                raise ValueError('Overlay keys must cover 0 and the layer duration with 2–16 points')
            if any(a.at>=b.at for a,b in zip(self.keyframes,self.keyframes[1:])):
                raise ValueError('Overlay keyframe times must increase strictly')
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
    source_mode: Literal['own','generated'] = 'own'
    story_config: dict = Field(default_factory=dict)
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
    planner: Literal['local','local_model','cloud'] = 'local'
    local_endpoint: str = 'http://127.0.0.1:11434/v1'
    index_enabled: bool = True
    index_sample_interval: float = Field(30,ge=1,le=600)
    scene_threshold: float = Field(.12,ge=.02,le=.8)
    minimum_scene_seconds: float = Field(.2,ge=.04,le=5)
    visual_analyzer: Literal['none','local_model','api'] = 'none'
    visual_model: str = ''
    visual_endpoint: str = 'http://127.0.0.1:11435/v1'
    visual_provider: str = 'openai'
    max_index_frames: int = Field(24,ge=0,le=120)
    max_refinement_frames: int = Field(0,ge=0,le=24)
    max_refinement_scenes: int = Field(3,ge=1,le=6)
    refinement_sample_interval: float = Field(1,ge=.25,le=10)
    context_seconds: float = Field(3,ge=0,le=30)
    transcript_required: bool = False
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

    @model_validator(mode='after')
    def refinement_limit(self):
        if self.max_refinement_frames == 1:
            raise ValueError('Для углубления нужны минимум 2 кадра; 0 выключает дополнительный анализ.')
        return self

class AutoCut(StrictModel):
    @model_validator(mode='before')
    @classmethod
    def remove_legacy_target(cls,value):
        # Saved projects from <=0.9.3 still contain these controls. AutoCut
        # now selects complete source moments within the explicit range only.
        if isinstance(value,dict):
            value={key:item for key,item in value.items() if key not in ('target_duration','duration_priority')}
        return value

    topic: str = Field('',max_length=1000)
    character: str = Field('',max_length=500)
    storyline: str = Field('',max_length=1000)
    allow_reuse: bool = False
    max_overlap: float = Field(.15,ge=0,le=1)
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

class HookCandidate(StrictModel):
    id: str = Field(min_length=1,max_length=100)
    text: str = Field('',max_length=2000)
    evidence_ids: list[str] = Field(default_factory=list,max_length=100)
    clips: list[Clip] = Field(default_factory=list,max_length=20)
    reason: str = Field('',max_length=4000)
    title: str = Field('',max_length=300)
    verified_quote: bool = False

class HookConfig(StrictModel):
    mode: Literal['off','auto','manual'] = 'off'
    type: Literal['intrigue','question','conflict','quote','teaser','promise','visual','text'] = 'quote'
    duration: float = Field(3,ge=.5,le=30)
    variants: int = Field(3,ge=1,le=10)
    executor: Literal['rules','local_model','api','hybrid'] = 'rules'
    format: Literal['text_overlay','scene_text','voice_scene','montage'] = 'text_overlay'
    duration_mode: Literal['within','extend'] = 'within'
    text: str = Field('',max_length=2000)
    selected_id: str | None = None
    candidates: list[HookCandidate] = Field(default_factory=list,max_length=10)
    allow_spoilers: bool = False
    intensity: float = Field(1,ge=0,le=2)
    voice_provider: Literal['none','local','api'] = 'none'
    voice_model: str = 'fal-ai/inworld-tts'
    voice_id: str = ''
    source_volume: float = Field(1,ge=0,le=2)
    music_volume: float = Field(.18,ge=0,le=2)
    provider: str = 'openai'
    model: str = ''
    local_endpoint: str = 'http://127.0.0.1:11434/v1'
    approved: bool = False
    budget_usd: float = Field(2,ge=0)
    request_estimate: float = Field(0,ge=0)
    generation: int = Field(0,ge=0)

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
    transition: Literal['cut','fade','wipeleft','smoothleft','author_mask'] = 'cut'
    transition_duration: float = Field(.25, ge=.01, le=5)
    mask_transition: MaskTransition = Field(default_factory=MaskTransition)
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
    hook: HookConfig = Field(default_factory=HookConfig)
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
