"""Persisted production choices; selecting a recipe never grants permission."""
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, model_validator

PipelineId = Literal['P1','P2','P3','P4','P5','P6','P7','P8']
Stage = Literal['text','image','animation','tts']
Motion = Literal['i2v_all','mixed','camera','procedural']


class PipelineConstraints(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    allowed_motion:list[Motion]=Field(default_factory=list,max_length=4)
    locked_stages:list[Stage]=Field(default_factory=lambda:['text','image','animation','tts'],max_length=4)
    min_image_pixels:int|None=Field(default=None,ge=1,le=16777216)
    min_animation_pixels:int|None=Field(default=None,ge=1,le=16777216)
    min_export_pixels:int|None=Field(default=None,ge=1,le=16777216)
    preserve_i2v_count:bool=True
    require_live_access_evidence:bool=False

    @model_validator(mode='after')
    def unique(self):
        if len(set(self.allowed_motion))!=len(self.allowed_motion) or len(set(self.locked_stages))!=len(self.locked_stages):
            raise ValueError('Ограничения конвейера не должны содержать повторов.')
        return self


class PipelineSelection(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    profile_id:PipelineId='P6'
    mode:Literal['manual','cheapest']='manual'
    allowed_profiles:list[PipelineId]=Field(default_factory=lambda:['P6'],min_length=1,max_length=8)
    constraints:PipelineConstraints=Field(default_factory=PipelineConstraints)
    template_id:str|None=Field(default=None,max_length=100)
    template_version:int|None=Field(default=None,ge=1)
    snapshot:dict|None=None

    @model_validator(mode='after')
    def unique(self):
        if len(set(self.allowed_profiles))!=len(self.allowed_profiles):raise ValueError('Конвейеры не должны повторяться.')
        return self
