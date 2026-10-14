"""Validated Story project settings. Export never controls generation quality."""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from studio.models import Subtitles, HookConfig
from studio.branding import BrandingConfig
from studio.thumbnail import ThumbnailConfig

RESOLUTIONS = {"480p": (854, 480), "720p": (1280, 720), "1080p": (1920, 1080),
               "1440p": (2560, 1440), "2160p": (3840, 2160)}


class StoryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True, allow_inf_nan=False)
    mode: Literal["story", "faceless"] = "story"
    title: str = Field(default="Новая история", max_length=160)
    input_mode: Literal["script", "idea"] = "script"
    script_text: str = Field(default="", max_length=60000)
    idea: str = Field(default="", max_length=8000)
    adapt_script: bool = Field(default=False, strict=True)
    target_duration_seconds: float = Field(default=1800, ge=1, le=7200)
    duration_mode: Literal["natural", "exact"] = "natural"
    generation_count: int = Field(default=24, ge=1, le=200, strict=True)
    animation_mode: Literal["loop", "continuous"] = "loop"
    animation_provider: Literal["demo", "fal", "local", "camera"] = "demo"
    animated_scene_count: int | None = Field(default=None, ge=0, le=200)
    animation_model: str = "fal-ai/longcat-video/distilled/image-to-video/480p"
    animation_resolution: Literal["160p", "480p", "720p", "1080p"] = "480p"
    clip_seconds: float = Field(default=5, ge=3, le=10, strict=True)
    image_provider: Literal["demo", "fal", "assets"] = "demo"
    image_model: str = "fal-ai/flux/schnell"
    image_size_mode: Literal["auto", "preset", "custom"] = "auto"
    image_width: int = Field(default=1280, ge=256, le=4096, strict=True)
    image_height: int = Field(default=720, ge=256, le=4096, strict=True)
    image_asset_ids: list[str] = Field(default_factory=list, max_length=200)
    output_resolution: Literal["480p", "720p", "1080p", "1440p", "2160p"] = "1080p"
    orientation: Literal["landscape", "portrait", "square"] = "landscape"
    fps: int = Field(default=24, ge=15, le=60, strict=True)
    fit: Literal["pad", "crop"] = "pad"
    language: str = "ru"
    voice: str = "ru"
    speech_speed: int = Field(default=160, ge=80, le=240, strict=True)
    speech_chars_per_second: float = Field(default=13, ge=5, le=30)
    tts_provider: Literal["local", "fal", "elevenlabs", "openai"] = "local"
    tts_model: str = "fal-ai/inworld-tts"
    text_provider: Literal["auto", "fal", "local_rules", "local_model"] = "auto"
    local_text_endpoint: str = "http://127.0.0.1:11434/v1"
    local_text_model: str = ""
    text_model: str = "openai/gpt-4.1-mini"
    visual_style: str = Field(default="cinematic animation", max_length=2000)
    characters: str = Field(default="", max_length=5000)
    character_mode: Literal["auto", "new_per_story", "recurring", "none"] = "auto"
    recurring_characters: list[dict] = Field(default_factory=list, max_length=30)
    style_profile: dict = Field(default_factory=dict)
    channel_id: str = ""
    episode_id: str = ""
    subtitle_style: Subtitles | None = None
    hook: HookConfig = Field(default_factory=HookConfig)
    branding: BrandingConfig = Field(default_factory=BrandingConfig)
    thumbnail_style: ThumbnailConfig = Field(default_factory=ThumbnailConfig)
    seed: int = Field(default=42, ge=0, le=2147483647, strict=True)
    max_video_budget_usd: float = Field(default=2, ge=0, le=2)
    llm_reserve_usd: float = Field(default=.20, ge=0, le=100)
    safety_margin: float = Field(default=.15, ge=0, le=1)
    paid_generation_approved: bool = Field(default=False, strict=True)
    subtitles: bool = Field(default=True, strict=True)
    subtitle_font_size: int = Field(default=48, ge=20, le=100, strict=True)
    subtitle_color: str = Field(default="#FFFFFF", pattern=r"^#[0-9A-Fa-f]{6}$")
    subtitle_position: Literal["bottom", "center", "top"] = "bottom"
    subtitle_cues: list[dict] | None = None
    thumbnail: bool = Field(default=True, strict=True)
    local_python: str = ""
    local_model_dir: str = ""
    local_device: Literal["auto", "cuda", "cpu"] = "auto"

    @model_validator(mode="before")
    @classmethod
    def migrate(cls, value):
        if isinstance(value, dict) and "resolution" in value:
            value = dict(value)
            legacy = value.pop("resolution")
            value.setdefault("animation_resolution", legacy)
            value.setdefault("output_resolution", legacy)
            # Frozen 0.6.1 jobs had continuous animation, before loop existed.
            if "animation_mode" not in value:
                value["animation_mode"] = "continuous"
                value.setdefault("clip_seconds", 10)
        if isinstance(value, dict) and value.get("output_resolution") == "4K":
            value = {**value, "output_resolution": "2160p"}
        return value

    @field_validator("image_width", "image_height")
    @classmethod
    def even_image(cls, value):
        if value % 2:
            raise ValueError("Размер изображения должен быть чётным.")
        return value

    @field_validator("image_model", "animation_model", "text_model")
    @classmethod
    def supported_model(cls, value):
        from studio.providers import get_model, ProviderError
        try:
            get_model(value)
        except ProviderError as exc:
            raise ValueError(str(exc)) from None
        return value

    @model_validator(mode="after")
    def coherent(self):
        prefix = "fal-ai/longcat-video/distilled/image-to-video/"
        if self.animation_model.startswith(prefix) and self.animation_resolution in {"480p", "720p"}:
            object.__setattr__(self, "animation_model", prefix + self.animation_resolution)
        from studio.languages import normalize_locale, base_language, validate_voice
        object.__setattr__(self, "language", normalize_locale(self.language))
        if self.animated_scene_count is not None and self.animated_scene_count > self.generation_count:
            raise ValueError("Число оживляемых сцен не может превышать общее число сцен.")
        if self.tts_provider == "local" and self.voice in {"ru", "en"} and base_language(self.language) != self.voice:
            raise ValueError("Локальный голос должен соответствовать языку сценария.")
        if self.tts_provider != "local":
            validate_voice(self.tts_provider, self.tts_model, self.language, self.voice, require_installed=False)
        if self.max_video_budget_usd > 2:
            raise ValueError("Полный бюджет Story ограничен $2, включая голос, хук и обложку.")
        return self

    def resolved_text_provider(self) -> str:
        if self.text_provider != "auto":
            return self.text_provider
        return "fal" if self.animation_provider == "fal" or self.image_provider == "fal" or self.input_mode == "idea" or self.adapt_script else "local_rules"

    def narration_part_count(self) -> int:
        import math
        seconds = 90 if self.resolved_text_provider() == "local_model" else 300
        return min(self.generation_count, max(math.ceil(self.target_duration_seconds / seconds), math.ceil(self.generation_count / 12)))

    def animation_indices(self) -> set[int]:
        count = self.generation_count if self.animated_scene_count is None else self.animated_scene_count
        if self.animation_provider == "camera":
            return set()
        return {min(self.generation_count-1, i*self.generation_count//count) for i in range(count)} if count else set()

    def output_size(self) -> tuple[int, int]:
        width, height = RESOLUTIONS[self.output_resolution]
        return (height, width) if self.orientation == "portrait" else (height, height) if self.orientation == "square" else (width, height)

    def native_size(self) -> tuple[int, int]:
        width, height = (288,160) if self.animation_resolution=="160p" else RESOLUTIONS[self.animation_resolution]
        return (height, width) if self.orientation == "portrait" else (height, height) if self.orientation == "square" else (width, height)

    def image_size(self) -> tuple[int, int]:
        # Auto follows source animation, never export. Changing 1080p -> 4K
        # therefore reuses the exact same paid images and clips.
        if self.image_size_mode == "auto":
            width, height = (1280, 720)
            return (height, width) if self.orientation == "portrait" else (1024, 1024) if self.orientation == "square" else (width, height)
        return self.image_width, self.image_height
