"""Explicit pipeline previews/template saves; no media generation endpoints."""
import copy
import json
import uuid

from fastapi import Body
from pydantic import BaseModel,ConfigDict,Field

from .pipeline_models import PipelineId
from .pipelines import CATALOG,TEMPLATE_FIELDS,_config,recipe,assess_pipeline,compare_pipelines,resolve_pipeline,duration_comparison
from .store import Conflict,NotFound


class PipelineRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    config:dict
    profile_id:PipelineId|None=None
    profiles:list[PipelineId]|None=Field(default=None,max_length=8)
    probe_runtime:bool=False


class TemplateRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    name:str=Field(min_length=1,max_length=120)
    config:dict
    template_id:str|None=Field(default=None,max_length=100)
    expected_version:int|None=Field(default=None,ge=1)


def register_pipeline_api(app,directory,store):
    @app.get('/api/story/pipelines')
    def catalog():return {'profiles':CATALOG,'template_scope':'stage settings only; no paid permission, schedule or publication copied'}

    @app.post('/api/story/pipelines/preview')
    def preview(body:PipelineRequest=Body(...)):
        config=_config(body.config)
        candidate=recipe(config,body.profile_id or config.pipeline.profile_id)
        value=candidate.model_dump(mode='json');value['pipeline']['mode']='manual'
        return {'config':value,'assessment':assess_pipeline(candidate,directory,probe_runtime=body.probe_runtime),
                'changes':{key:{'before':config.model_dump(mode='json').get(key),'after':item} for key,item in value.items() if key!='pipeline' and config.model_dump(mode='json').get(key)!=item},
                'no_generation':True,'permission_preserved':True}

    @app.post('/api/story/pipelines/compare')
    def compare(body:PipelineRequest=Body(...)):
        return compare_pipelines(body.config,directory,profiles=body.profiles,probe_runtime=body.probe_runtime)

    @app.post('/api/story/pipelines/resolve')
    def resolve(body:PipelineRequest=Body(...)):
        config=_config(body.config)
        if config.pipeline.mode!='cheapest':raise ValueError('Включите режим самого дешёвого допустимого конвейера.')
        result,report=resolve_pipeline(config,directory,probe_runtime=True)
        return {'config':result.model_dump(mode='json'),'comparison':report,'no_generation':True,'permission_preserved':True}

    @app.post('/api/story/pipelines/durations')
    def durations(body:PipelineRequest=Body(...)):
        return duration_comparison(body.config,directory,profiles=body.profiles)

    @app.get('/api/story/pipeline-templates')
    def templates():return store.setting('story_pipeline_templates',[])

    @app.post('/api/story/pipeline-templates')
    def save_template(body:TemplateRequest=Body(...)):
        config=_config(body.config).model_dump(mode='json')
        settings={key:copy.deepcopy(value) for key,value in config.items() if key in TEMPLATE_FIELDS and key!='pipeline'}
        # Explicit block IDs and scene overrides belong to that project; a
        # reusable stage recipe retains the ratio/count, never foreign IDs.
        settings.pop('animation_block_ids',None);settings.pop('scene_camera',None)
        with store.connection(write=True) as db:
            row=db.execute("SELECT value FROM settings WHERE name='story_pipeline_templates'").fetchone()
            values=json.loads(row[0]) if row else []
            existing=[item for item in values if item['id']==body.template_id] if body.template_id else []
            if body.template_id and not existing:raise NotFound('Шаблон конвейера не найден.')
            version=max((item['version'] for item in existing),default=0)
            if body.template_id and body.expected_version!=version:raise Conflict('Шаблон изменился; прочитайте последнюю версию.')
            if len(values)>=200:raise ValueError('Достигнут предел 200 сохранённых версий шаблонов.')
            result={'id':body.template_id or uuid.uuid4().hex,'version':version+1,'name':body.name,'settings':settings,'profile_id':config['pipeline']['profile_id']}
            values.append(result)
            db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value',('story_pipeline_templates',json.dumps(values,ensure_ascii=False)))
        return result

    @app.post('/api/story/pipeline-templates/{ident}/{version}/apply')
    def apply_template(ident:str,version:int,body:PipelineRequest=Body(...)):
        selected=next((item for item in templates() if item['id']==ident and item['version']==version),None)
        if not selected:raise NotFound('Версия шаблона не найдена.')
        config=_config(body.config).model_dump(mode='json')
        incoming=copy.deepcopy(selected['settings'])
        if incoming.get('animated_scene_count') is not None:incoming['animated_scene_count']=min(config['generation_count'],incoming['animated_scene_count'])
        config.update(incoming,animation_block_ids=None)
        config['pipeline']={**config['pipeline'],'profile_id':'P6','mode':'manual','template_id':ident,'template_version':version,'snapshot':None}
        value=_config(config)
        return {'config':value.model_dump(mode='json'),'no_generation':True,'permission_preserved':True}
