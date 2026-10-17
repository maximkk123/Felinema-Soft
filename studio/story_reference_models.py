"""Explicit, bounded local analysis and immutable reference-profile bindings."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, model_validator, model_serializer
from .story_reference_execution_models import ReferenceRhythmExecution


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)


Role = Literal["style", "character", "location", "object", "composition", "motion", "rhythm"]
ProfileField = Literal["palette", "lighting", "texture", "rendering_technique", "genre", "character", "location", "object", "composition", "shot_types", "camera_motion", "object_motion", "rhythm", "transitions", "speech_visual_ratio", "narrative"]
ROLE_FIELDS = {
    "style": {"palette", "lighting", "texture", "rendering_technique", "genre"},
    "character": {"character"}, "location": {"location"}, "object": {"object"},
    "composition": {"composition", "shot_types"},
    "motion": {"camera_motion", "object_motion"},
    "rhythm": {"rhythm", "transitions", "speech_visual_ratio"},
}


class ReferenceAnalysisRequest(Strict):
    asset_id: str = Field(min_length=1, max_length=200)
    expected_sha256: str = Field(pattern=r"^[a-f0-9]{64}$")
    start_seconds: float = Field(default=0, ge=0)
    end_seconds: float | None = Field(default=None, gt=0)
    roles: list[Role] = Field(default_factory=lambda: ["style"], min_length=1, max_length=7)
    fields: list[ProfileField] = Field(default_factory=lambda: ["palette", "lighting"], min_length=1, max_length=16)
    include_narrative: bool = False
    max_frames: int = Field(default=8, ge=2, le=20, strict=True)
    proxy_edge: int = Field(default=480, ge=160, le=960, strict=True)
    scene_threshold: float = Field(default=.30, gt=0, lt=1)
    max_interval_seconds: float = Field(default=300, ge=1, le=7200)
    time_budget_seconds: float = Field(default=120, ge=5, le=600)
    motion_windows: int = Field(default=3, ge=0, le=6, strict=True)
    audio_mode: Literal["off", "energy"] = "off"
    semantic_executor: Literal["none", "local_vlm"] = "none"
    local_endpoint: str = Field(default="http://127.0.0.1:11434/v1", max_length=1000)
    local_model: str = Field(default="", max_length=300)
    semantic_max_tokens: int = Field(default=2048, ge=128, le=8192, strict=True)

    @model_validator(mode="after")
    def selected_scope(self):
        self.roles = sorted(set(self.roles))
        self.fields = sorted(set(self.fields))
        allowed = set().union(*(ROLE_FIELDS[role] for role in self.roles))
        if self.include_narrative:
            allowed.add("narrative")
        if not set(self.fields) <= allowed:
            raise ValueError("Свойства профиля должны соответствовать выбранным ролям; сюжет включается отдельно.")
        if self.end_seconds is not None and self.end_seconds <= self.start_seconds:
            raise ValueError("Конец интервала должен быть позже начала.")
        if self.semantic_executor == "local_vlm":
            from .cloud import local_llm_endpoint
            self.local_endpoint = local_llm_endpoint(self.local_endpoint)
            if not self.local_model.strip():
                raise ValueError("Укажите установленную мультимодальную модель.")
        return self


class ProfileObservation(Strict):
    field: ProfileField
    value: str = Field(min_length=1, max_length=2000)
    evidence_frame_ids: list[str] = Field(default_factory=list, max_length=20)
    limitations: str = Field(default="", max_length=2000)
    provenance: Literal["measured", "model", "user"] = "user"


class ProfileApproval(Strict):
    analysis_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    expected_revision: int = Field(default=0, ge=0, strict=True)
    title: str = Field(min_length=1, max_length=200)
    observations: list[ProfileObservation] = Field(min_length=1, max_length=16)


class StoryReferenceBinding(Strict):
    profile_id: str = Field(pattern=r"^[a-f0-9]{64}$")
    revision: int = Field(ge=1, strict=True)
    digest: str = Field(pattern=r"^[a-f0-9]{64}$")
    fields: list[ProfileField] = Field(min_length=1, max_length=16)
    block_ids: list[str] = Field(default_factory=list, max_length=200)
    # Preserve byte-equivalent legacy binding serialization (including archives).
    execution: ReferenceRhythmExecution | None = None

    @model_serializer(mode="wrap")
    def serialize_execution(self, handler):
        value = handler(self)
        if self.execution is None:
            value.pop("execution", None)
        return value

    @model_validator(mode="after")
    def unique(self):
        self.fields = sorted(set(self.fields))
        self.block_ids = sorted(set(self.block_ids))
        if any(not value or len(value)>80 for value in self.block_ids):
            raise ValueError("Некорректный ID блока референса.")
        return self
