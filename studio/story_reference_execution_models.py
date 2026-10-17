"""Explicit montage choices; descriptive reference text is never executable code."""
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field


class ReferenceRhythmExecution(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    mode: Literal["repeat_within_block"] = "repeat_within_block"
    transition: Literal["cut", "crossfade"] = "cut"
    transition_seconds: float = Field(default=.25, ge=.05, le=2)
    accepted_mapping_digest: str | None = Field(default=None, pattern=r"^[a-f0-9]{64}$")
