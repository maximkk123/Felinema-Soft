"""Local Gemini project queue controls; no provider request or quota reset."""
from fastapi import APIRouter
from pydantic import BaseModel, ConfigDict, Field
from autotube.gemini import GeminiTextConfig,project_limit_status,update_project_limits


class ProjectPolicyChange(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    project_id:str=Field(min_length=1,max_length=100)
    requests_per_minute:int=Field(ge=1,le=10000,strict=True)
    max_parallel:int=Field(ge=1,le=16,strict=True)
    expected_revision:int=Field(ge=0,strict=True)
    confirm:bool=Field(default=False,strict=True)


def create_router(directory):
    router=APIRouter(prefix='/api/gemini',tags=['Gemini local queue'])

    @router.get('/project-policy')
    def read_policy(project_id:str):
        config=GeminiTextConfig(project_id=project_id)
        if not config.project_id:raise ValueError('Укажите Google project ID')
        return project_limit_status(config,directory)

    @router.post('/project-policy')
    def change_policy(body:ProjectPolicyChange):
        return update_project_limits(directory,**body.model_dump())

    return router
