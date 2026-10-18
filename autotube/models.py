"""Validated Story project settings. Export never controls generation quality."""
from __future__ import annotations

from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from studio.models import Subtitles, HookConfig
from studio.branding import BrandingConfig
from studio.thumbnail import ThumbnailConfig
from studio.camera import CameraTransform
from studio.openai_images import OpenAIImageConfig
from studio.story_audio import StoryAudioConfig
from studio.story_visual_review import VisualReviewBinding
from studio.pipeline_models import PipelineSelection
from studio.creative_policies import CreativeSelection
from studio.language_profiles import LanguageProfile, TranslationSettings, resolve_languages
from studio.local_images import LocalImageConfig
from studio.pronunciation import PronunciationDictionary
from studio.story_world import StoryWorld
from studio.story_world_extraction import WorldExtractionConfig
from studio.story_reference_models import StoryReferenceBinding
from studio.story_subtitle_delivery import StorySubtitleDelivery
from .gemini import GeminiTextConfig
from .openai_text import OpenAITextConfig

RESOLUTIONS = {"480p": (854, 480), "720p": (1280, 720), "1080p": (1920, 1080),
               "1440p": (2560, 1440), "2160p": (3840, 2160)}


class VisualReference(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True, allow_inf_nan=False)
    asset_id: str = Field(min_length=1, max_length=200)
    role: Literal["style", "character", "location", "object", "composition"] = "style"
    label: str = Field(default="", max_length=200)
    version: int = Field(default=1, ge=1)
    sha256: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")
    block_ids: list[str] = Field(default_factory=list, max_length=200)


class StoryBlock(BaseModel):
    """An authored semantic block; transport chunks never create new blocks."""
    model_config = ConfigDict(extra="forbid", validate_assignment=True, allow_inf_nan=False)
    block_id: str = Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$")
    text: str = Field(min_length=1, max_length=60000)
    heading: str = Field(default="", max_length=500)
    visual_prompt: str = Field(default="", max_length=10000)
    motion_prompt: str = Field(default="", max_length=10000)
    target_duration_seconds: float | None = Field(default=None, ge=.1, le=7200)
    image_revision: int = Field(default=0, ge=0, le=1000000, strict=True)
    motion_revision: int = Field(default=0, ge=0, le=1000000, strict=True)
    voice_revision: int = Field(default=0, ge=0, le=1000000, strict=True)
    visual_review: VisualReviewBinding | None = None
    voice_revision_scope: str | None = Field(default=None, pattern=r"^[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}$")
    image_asset_id: str | None = Field(default=None, min_length=1, max_length=200)
    clip_asset_id: str | None = Field(default=None, min_length=1, max_length=200)
    image_seed: int | None = Field(default=None, ge=0, le=2147483647, strict=True)
    motion_seed: int | None = Field(default=None, ge=0, le=2147483647, strict=True)

    @model_validator(mode="after")
    def explicit_voice_version(self):
        if self.voice_revision and not self.voice_revision_scope:
            raise ValueError("Новая озвучка требует сохранённого UUID версии; создайте её явной командой, чтобы повтор не оплатил другой запрос.")
        return self


class StoryConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True, allow_inf_nan=False)
    mode: Literal["story", "faceless"] = "story"
    title: str = Field(default="Новая история", max_length=160)
    input_mode: Literal["script", "idea"] = "script"
    script_source: Literal["user", "generated"] = "user"
    generation_policy: Literal["allow", "cache_only"] = "allow"
    pipeline: PipelineSelection = Field(default_factory=PipelineSelection)
    creative_selection: CreativeSelection = Field(default_factory=CreativeSelection)
    script_text: str = Field(default="", max_length=1000000)
    idea: str = Field(default="", max_length=8000)
    adapt_script: bool = Field(default=False, strict=True)
    target_duration_seconds: float = Field(default=1800, ge=1, le=7200)
    duration_mode: Literal["natural", "minimum", "exact", "range"] = "natural"
    duration_min_seconds: float = Field(default=1, ge=1, le=7200)
    duration_max_seconds: float = Field(default=7200, ge=1, le=7200)
    duration_tolerance_seconds: float = Field(default=0, ge=0, le=600)
    min_speech_tempo: float = Field(default=.8, ge=.8, le=1)
    max_speech_tempo: float = Field(default=1.2, ge=1, le=1.2)
    story_blocks: list[StoryBlock] = Field(default_factory=list, max_length=200)
    generation_count: int = Field(default=24, ge=1, le=200, strict=True)
    animation_mode: Literal["loop", "continuous"] = "loop"
    animation_provider: Literal["demo", "fal", "local", "camera"] = "demo"
    camera: CameraTransform = Field(default_factory=CameraTransform)
    scene_camera: dict[str, CameraTransform] = Field(default_factory=dict)
    animated_scene_count: int | None = Field(default=None, ge=0, le=200)
    animation_block_ids: list[str] | None = Field(default=None, max_length=200)
    animation_model: str = "fal-ai/longcat-video/distilled/image-to-video/480p"
    animation_resolution: Literal["160p", "480p", "720p", "1080p", "2160p"] = "480p"
    clip_seconds: float = Field(default=5, ge=3, le=10, strict=True)
    image_provider: Literal["demo", "fal", "assets", "openai", "local"] = "demo"
    local_image: LocalImageConfig = Field(default_factory=LocalImageConfig)
    openai_image: OpenAIImageConfig = Field(default_factory=OpenAIImageConfig)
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
    language_profile: LanguageProfile = Field(default_factory=LanguageProfile)
    translations: TranslationSettings = Field(default_factory=TranslationSettings)
    voice: str = "ru"
    pronunciation: PronunciationDictionary | None = None
    speech_speed: int = Field(default=160, ge=80, le=240, strict=True)
    speech_chars_per_second: float = Field(default=13, ge=5, le=30)
    tts_provider: Literal["local", "fal", "elevenlabs", "openai"] = "local"
    tts_model: str = "fal-ai/inworld-tts"
    text_provider: Literal["auto", "fal", "local_rules", "local_model", "gemini", "openai"] = "auto"
    gemini: GeminiTextConfig = Field(default_factory=GeminiTextConfig)
    openai_text: OpenAITextConfig = Field(default_factory=OpenAITextConfig)
    local_text_endpoint: str = "http://127.0.0.1:11434/v1"
    local_text_model: str = ""
    text_model: str = "openai/gpt-4.1-mini"
    visual_style: str = Field(default="cinematic animation", max_length=2000)
    characters: str = Field(default="", max_length=5000)
    character_mode: Literal["auto", "new_per_story", "recurring", "none"] = "auto"
    recurring_characters: list[dict] = Field(default_factory=list, max_length=30)
    style_profile: dict = Field(default_factory=dict)
    world_state: StoryWorld = Field(default_factory=StoryWorld)
    world_extraction: WorldExtractionConfig = Field(default_factory=WorldExtractionConfig)
    reference_profiles: list[StoryReferenceBinding] = Field(default_factory=list, max_length=20)
    visual_references: list[VisualReference] = Field(default_factory=list, max_length=200)
    character_lock: bool = False
    channel_id: str = ""
    episode_id: str = ""
    subtitle_style: Subtitles | None = None
    hook: HookConfig = Field(default_factory=HookConfig)
    audio: StoryAudioConfig = Field(default_factory=StoryAudioConfig)
    branding: BrandingConfig = Field(default_factory=BrandingConfig)
    thumbnail_style: ThumbnailConfig = Field(default_factory=ThumbnailConfig)
    seed: int = Field(default=42, ge=0, le=2147483647, strict=True)
    max_video_budget_usd: float = Field(default=2, ge=0, le=10000)
    budget_override_approved: bool = Field(default=False, strict=True)
    llm_reserve_usd: float = Field(default=.20, ge=0, le=100)
    safety_margin: float = Field(default=.15, ge=0, le=1)
    paid_generation_approved: bool = Field(default=False, strict=True)
    subtitles: bool = Field(default=True, strict=True)
    subtitle_font_size: int = Field(default=48, ge=20, le=100, strict=True)
    subtitle_color: str = Field(default="#FFFFFF", pattern=r"^#[0-9A-Fa-f]{6}$")
    subtitle_position: Literal["bottom", "center", "top"] = "bottom"
    subtitle_cues: list[dict] | None = None
    subtitle_delivery: StorySubtitleDelivery | None = None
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
        if self.adapt_script and len(self.script_text)>60000:
            raise ValueError("Адаптация пока принимает до 60000 символов; длинный готовый сценарий используйте без переписывания.")
        if self.duration_mode != "minimum" and self.duration_min_seconds > self.duration_max_seconds:
            raise ValueError("Минимальная длительность Story превышает максимальную.")
        if self.story_blocks:
            if self.input_mode != "script" or self.adapt_script:
                raise ValueError("Ручные сюжетные блоки требуют готового сценария без автоматической переписи.")
            if len(self.story_blocks) != self.generation_count:
                raise ValueError("Число сюжетных блоков должно совпадать с выбранным числом сцен.")
            if len({block.block_id for block in self.story_blocks}) != len(self.story_blocks):
                raise ValueError("Идентификаторы сюжетных блоков должны быть уникальны.")
            normalize = lambda text: " ".join(text.split())
            if normalize(" ".join(block.text for block in self.story_blocks)) != normalize(self.script_text):
                raise ValueError("Сюжетные блоки должны сохранять весь сценарий в исходном порядке.")
        block_ids = {block.block_id for block in self.story_blocks} or {f"scene-{i+1:03d}" for i in range(self.generation_count)}
        if self.hook.mode == "manual" and "hook" in block_ids:
            raise ValueError("ID блока hook зарезервирован для ручного вступления. Переименуйте этот сюжетный блок.")
        if any(item.after_block_id not in block_ids for item in self.audio.commentary):
            raise ValueError("Авторский комментарий должен ссылаться на существующий сюжетный блок.")
        if self.animation_block_ids is not None:
            if len(set(self.animation_block_ids)) != len(self.animation_block_ids) or not set(self.animation_block_ids) <= block_ids:
                raise ValueError("Выберите уникальные существующие ID блоков для оживления.")
            if self.animation_provider == "camera" and self.animation_block_ids:
                raise ValueError("Режим только камеры не выполняет выбранное оживление блоков.")
            if self.animated_scene_count is not None and self.animated_scene_count != len(self.animation_block_ids):
                raise ValueError("Число оживляемых блоков не совпадает с явным списком ID.")
            object.__setattr__(self, "animated_scene_count", len(self.animation_block_ids))
        prefix = "fal-ai/longcat-video/distilled/image-to-video/"
        if self.animation_model.startswith(prefix) and self.animation_resolution in {"480p", "720p"}:
            object.__setattr__(self, "animation_model", prefix + self.animation_resolution)
        from studio.languages import normalize_locale, base_language, validate_voice
        object.__setattr__(self, "language", normalize_locale(self.language))
        if self.animated_scene_count is not None and self.animated_scene_count > self.generation_count:
            raise ValueError("Число оживляемых сцен не может превышать общее число сцен.")
        voice_language = resolve_languages(self.language_profile, self.language)["voice_locale"]
        if self.tts_provider == "local" and self.voice in {"ru", "en"} and base_language(voice_language) != self.voice:
            raise ValueError("Локальный голос должен соответствовать языку сценария.")
        if self.tts_provider != "local":
            validate_voice(self.tts_provider, self.tts_model, voice_language, self.voice, require_installed=False)
        if self.max_video_budget_usd > 2 and not self.budget_override_approved:
            raise ValueError("Бюджет Story выше $2 требует явного подтверждения нового лимита; разрешение платных запросов задаётся отдельно.")
        from studio.creative_policies import validate_creative_selection
        validate_creative_selection(self)
        return self

    def resolved_text_provider(self) -> str:
        if self.text_provider != "auto":
            return self.text_provider
        return "fal" if self.animation_provider == "fal" or self.image_provider == "fal" or self.input_mode == "idea" or self.adapt_script else "local_rules"

    def narration_part_count(self) -> int:
        import math
        seconds = 90 if self.resolved_text_provider() == "local_model" else 300
        duration = self.duration_min_seconds if self.duration_mode == 'minimum' else self.target_duration_seconds
        return min(self.generation_count, max(math.ceil(duration / seconds), math.ceil(self.generation_count / 12)))

    def animation_indices(self) -> set[int]:
        if self.animation_block_ids is not None:
            block_ids = [block.block_id for block in self.story_blocks] or [f"scene-{i+1:03d}" for i in range(self.generation_count)]
            return {i for i, block_id in enumerate(block_ids) if block_id in self.animation_block_ids}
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
