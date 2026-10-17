"""Durable channel concepts, independent of connected channels and schedules."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import re
import uuid
from datetime import datetime,timezone
from typing import Literal

from fastapi import APIRouter,Body,Query
from pydantic import BaseModel,ConfigDict,Field,field_validator
from filelock import FileLock

from studio.branding import BrandingConfig
from studio.brand_generation import BrandGenerationConfig
from studio.brand_kits import BrandArtConfig,CONCEPTS,concept_defaults
from studio.languages import normalize_locale,base_language
from studio.store import Conflict,NotFound
from .config import ScheduleRule,Production


def stamp():return datetime.now(timezone.utc).isoformat(timespec='seconds')


class BrandProject(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    idea:str=Field('',max_length=3000)
    niche:str=Field('',max_length=500)
    audience:str=Field('',max_length=500)
    mood:str=Field('',max_length=500)
    language:str='ru'
    format:Literal['story','faceless','edits','autocut','general']='story'
    restrictions:list[str]=Field(default_factory=list,max_length=30)
    name:str=Field('Новый проект',min_length=1,max_length=100)
    name_options:list[str]=Field(default_factory=list,max_length=10)
    desired_handle:str=Field('',max_length=100)
    handle_options:list[str]=Field(default_factory=list,max_length=10)
    description:str=Field('',max_length=1000)
    summary:str=Field('',max_length=300)
    keywords:list[str]=Field(default_factory=list,max_length=30)
    first_topics:list[str]=Field(default_factory=list,max_length=30)
    trailer_concept:str=Field('',max_length=2000)
    schedule:list[ScheduleRule]=Field(default_factory=lambda:[ScheduleRule(weekday=0)],min_length=1,max_length=28)
    timezone:str=Field('Europe/Minsk',max_length=100)
    operating_mode:Literal['manual','autotube']='manual'
    network_profile_id:str|None=Field(None,max_length=100)
    network_profile_version:int|None=Field(None,ge=1)
    branding:BrandingConfig=Field(default_factory=BrandingConfig)
    art:BrandArtConfig=Field(default_factory=BrandArtConfig)
    generator:BrandGenerationConfig=Field(default_factory=BrandGenerationConfig)
    starter_production:Production|None=None
    source:dict=Field(default_factory=dict)

    @field_validator('language')
    @classmethod
    def locale(cls,value):return normalize_locale(value)

    @field_validator('timezone')
    @classmethod
    def valid_zone(cls,value):
        from zoneinfo import ZoneInfo
        try:ZoneInfo(value)
        except (KeyError,ValueError):raise ValueError('Неизвестный часовой пояс.') from None
        return value

    @field_validator('name_options','handle_options','keywords','first_topics','restrictions')
    @classmethod
    def bounded_strings(cls,value):
        if any(not text.strip() or len(text)>300 for text in value):raise ValueError('Элементы списка должны содержать 1–300 символов.')
        return value


# A transparent local editorial template, not a claim of LLM research.
_WORDS={
 'ru':('Новый взгляд','Истории рядом','Атлас открытий','Наблюдения и истории о','Почему это устроено именно так?','Неожиданная связь','Путь одного открытия','Смотрите новые истории и наблюдения.'),
 'en':('A closer look','Stories nearby','Atlas of discovery','Observations and stories about','Why does it work this way?','An unexpected connection','The path of a discovery','Explore new stories and observations.'),
 'de':('Ein neuer Blick','Geschichten nebenan','Atlas der Entdeckungen','Beobachtungen und Geschichten über','Warum funktioniert es so?','Eine unerwartete Verbindung','Der Weg einer Entdeckung','Entdecken Sie neue Geschichten und Beobachtungen.'),
 'fr':('Un nouveau regard','Histoires proches','Atlas des découvertes','Observations et histoires sur','Pourquoi cela fonctionne-t-il ainsi ?','Un lien inattendu','Le chemin d’une découverte','Découvrez de nouvelles histoires et observations.'),
 'es':('Una nueva mirada','Historias cercanas','Atlas de descubrimientos','Observaciones e historias sobre','¿Por qué funciona así?','Una conexión inesperada','El camino de un descubrimiento','Descubre nuevas historias y observaciones.'),
 'pt':('Um novo olhar','Histórias próximas','Atlas de descobertas','Observações e histórias sobre','Por que funciona assim?','Uma conexão inesperada','O caminho de uma descoberta','Explore novas histórias e observações.'),
 'ar':('نظرة جديدة','حكايات قريبة','أطلس الاكتشاف','ملاحظات وحكايات عن','لماذا يعمل بهذه الطريقة؟','صلة غير متوقعة','طريق الاكتشاف','اكتشف حكايات وملاحظات جديدة.'),
 'ja':('新しい視点','身近な物語','発見の地図','観察と物語','なぜこのように動くのでしょうか','意外なつながり','発見への道','新しい物語と発見をお楽しみください。'),
 'zh':('新的视角','身边的故事','发现地图','观察与故事','为什么会这样运行？','意想不到的联系','发现之路','探索新的故事与发现。'),
}


def propose_bundle(document):
    project=BrandProject.model_validate(document)
    concept=next(row for row in CONCEPTS if row['id']==project.art.concept)
    words=_WORDS.get(base_language(project.language))
    if words is None:
        raise ValueError('Для этого языка нет готового локального текстового шаблона. Сохраните собственные название, описание и темы; оформление и язык не меняются.')
    theme=project.niche.strip() or project.idea.strip()[:180]
    if not theme:theme=concept['topic'] if base_language(project.language)=='ru' else words[2]
    names=[f'{words[0]} · {theme}'[:100],words[1],words[2]]
    slug=re.sub(r'[^a-z0-9]+','-',theme.lower()).strip('-')[:25] or 'stories-'+hashlib.sha256(theme.encode()).hexdigest()[:6]
    handles=['@'+slug,'@'+slug+'-studio','@'+slug+'-stories']
    description=(words[3]+' '+theme+'. '+words[7])[:1000]
    value=project.model_dump(mode='json')
    value.update(niche=theme,name_options=names,name=names[0],handle_options=handles,desired_handle=handles[0],description=description,summary=theme[:300],
        keywords=[theme[:100]],first_topics=[f'{theme}: {text}'[:300] for text in words[4:7]],
        trailer_concept=description+' '+words[4],source={'method':'local_editorial_template','model':None,'api_cost_usd':0,'name_availability_verified':False,'market_research_performed':False})
    value['branding']={**value['branding'],**concept_defaults(project.art.concept),'channel_name':names[0],'tagline':theme[:120]}
    return BrandProject.model_validate(value).model_dump(mode='json')


class OnboardingProjects:
    def __init__(self,service):
        self.service=service;self.directory=service.data_dir
        with service.db() as db:
            db.executescript('''CREATE TABLE IF NOT EXISTS onboarding_projects(id TEXT PRIMARY KEY,revision INTEGER NOT NULL,document TEXT NOT NULL,kit TEXT,channel_id TEXT,step TEXT NOT NULL DEFAULT 'draft',created TEXT NOT NULL,updated TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS onboarding_project_versions(project_id TEXT NOT NULL,revision INTEGER NOT NULL,document TEXT NOT NULL,created TEXT NOT NULL,PRIMARY KEY(project_id,revision));''')
            if 'promotion_document' not in {row[1] for row in db.execute('PRAGMA table_info(onboarding_projects)')}:
                db.execute('ALTER TABLE onboarding_projects ADD COLUMN promotion_document TEXT')

    @staticmethod
    def ident(value):
        if not isinstance(value,str) or not re.fullmatch(r'brand-[0-9a-f]{24}',value):raise ValueError('Неверный ID проекта канала.')
        return value

    def _public(self,row):
        value=dict(row);value.pop('promotion_document',None);value['document']=json.loads(value['document']);value['kit']=json.loads(value['kit']) if value['kit'] else None
        value['youtube_channel_id']=None;value['oauth_verified']=False;value['state']=value['step']
        value['unfinished_steps']=['official_youtube_creation','oauth_binding','branding_application','schedule_activation']
        expected_brand={**value['document']['branding'],'channel_name':value['document']['name']}
        value['kit_current']=bool(value['kit'] and value['kit'].get('config')==expected_brand and value['kit'].get('art')==value['document']['art'])
        if not value['kit_current']:
            value['unfinished_steps'].insert(0,'brand_assets')
            if value['state']=='brand_ready':value['state']='draft'
        if value['channel_id']:
            try:
                _,channel=self.service.channel_config(value['channel_id'])
                verified=self.service.publisher_for(channel).connected(channel.id,channel.youtube_channel_id) if channel.youtube_channel_id else False
                if verified:
                    value['youtube_channel_id']=channel.youtube_channel_id;value['oauth_verified']=True;value['state']='connected'
                    value['unfinished_steps']=[item for item in value['unfinished_steps'] if item not in {'official_youtube_creation','oauth_binding'}]
                from .channel_setup import ChannelSetup
                setup=ChannelSetup(self.service).status(channel.id)
                if setup['branding_api_verified']:value['state']='branding_applied';value['unfinished_steps'].remove('branding_application')
                if verified and channel.scheduler_enabled:value['state']='configured';value['unfinished_steps']=[x for x in value['unfinished_steps'] if x!='schedule_activation']
            except (ValueError,RuntimeError):pass
        value['real_channel_created_by_api']=False
        return value

    def get(self,ident):
        with self.service.db() as db:row=db.execute('SELECT * FROM onboarding_projects WHERE id=?',(self.ident(ident),)).fetchone()
        if not row:raise NotFound('Проект канала не найден.')
        return self._public(row)

    def list(self):
        with self.service.db() as db:rows=db.execute('SELECT * FROM onboarding_projects ORDER BY updated DESC').fetchall()
        return [self._public(row) for row in rows]

    def create(self,document=None):
        project=BrandProject.model_validate(document or {});ident='brand-'+uuid.uuid4().hex[:24];now=stamp()
        with self.service.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT count(*) FROM onboarding_projects').fetchone()[0]>=1000:raise ValueError('Сохранено 1000 проектов. Удалите ненужный черновик перед созданием нового.')
            db.execute('INSERT INTO onboarding_projects(id,revision,document,created,updated) VALUES(?,1,?,?,?)',(ident,project.model_dump_json(),now,now))
            db.execute('INSERT INTO onboarding_project_versions VALUES(?,1,?,?)',(ident,project.model_dump_json(),now))
        return self.get(ident)

    def save(self,ident,document,expected_revision):
        with FileLock(str(self.service.directory/(self.ident(ident)+'.lock')),timeout=0):
            return self._save(ident,document,expected_revision)

    def _save(self,ident,document,expected_revision):
        project=BrandProject.model_validate(document);ident=self.ident(ident)
        from studio.brand_kits import resolve_art_sources
        resolve_art_sources(self.directory,project.art)
        if project.network_profile_id:
            from studio.network_profiles import NetworkProfileService
            NetworkProfileService(self.directory).snapshot(project.network_profile_id,project.network_profile_version)
        with self.service.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row=db.execute('SELECT * FROM onboarding_projects WHERE id=?',(ident,)).fetchone()
            if not row:raise NotFound('Проект не найден.')
            if row['revision']!=expected_revision:raise Conflict('Проект изменён в другом окне. Обновите сохранённую версию.')
            if row['document']==project.model_dump_json():return self.get(ident)
            revision=row['revision']+1
            db.execute('UPDATE onboarding_projects SET revision=?,document=?,updated=? WHERE id=?',(revision,project.model_dump_json(),stamp(),ident))
            db.execute('INSERT INTO onboarding_project_versions VALUES(?,?,?,?)',(ident,revision,project.model_dump_json(),stamp()))
        return self.get(ident)

    def prepare(self,ident,expected_revision):
        from filelock import FileLock
        from studio.thumbnail import create_brand_kit
        ident=self.ident(ident)
        with FileLock(str(self.service.directory/(ident+'.lock')),timeout=0):
            before=self.get(ident)
            if before['revision']!=expected_revision:raise Conflict('Обновите версию проекта перед подготовкой оформления.')
            project=BrandProject.model_validate(before['document'])
            branding=project.branding.model_copy(update={'channel_name':project.name})
            result=create_brand_kit(self.directory,{'config':branding.model_dump(),'art':project.art.model_dump()})
            result['project_revision']=before['revision']
            with self.service.db() as db:
                changed=db.execute("UPDATE onboarding_projects SET kit=?,step='brand_ready',updated=? WHERE id=? AND revision=?",(json.dumps(result,ensure_ascii=False),stamp(),ident,expected_revision)).rowcount
            if not changed:raise Conflict('Проект изменился. Файлы сохранены, но не присвоены новой версии.')
        return self.get(ident)

    def step(self,ident,step,expected_revision):
        if step not in {'draft','awaiting_youtube_creation','awaiting_oauth'}:raise ValueError('Этот этап подтверждается фактическим подключением, а не ручной отметкой.')
        with self.service.db() as db:
            if not db.execute('UPDATE onboarding_projects SET step=?,updated=? WHERE id=? AND revision=?',(step,stamp(),self.ident(ident),expected_revision)).rowcount:raise Conflict('Версия проекта изменилась.')
        return self.get(ident)

    def promote(self,ident,expected_revision):
        """Explicit local profile creation; never creates YouTube or enables work."""
        from filelock import FileLock
        from .channel_setup import ChannelSetup
        ident=self.ident(ident)
        with FileLock(str(self.service.directory/(ident+'.lock')),timeout=0):
            row=self.get(ident)
            if row['revision']!=expected_revision:raise Conflict('Сначала проверьте актуальную версию проекта.')
            if row['channel_id']:return {'project':row,'channel':self.service.channel_config(row['channel_id'])[1].model_dump(mode='json')}
            project=BrandProject.model_validate(row['document']);channel_id=ident
            # A stable ID reconciles the crash after save_channel before link.
            existing=next((c for c in self.service.config().channels if c.id==channel_id),None)
            with self.service.db() as db:
                intent=db.execute('SELECT promotion_document FROM onboarding_projects WHERE id=?',(ident,)).fetchone()[0]
            if existing is not None and not intent:
                raise Conflict('Этот ID уже занят другим локальным профилем. Проект не присвоен и профиль не изменён.')
            if intent and json.loads(intent)!=row['document']:
                raise Conflict('Создание профиля было начато по другой версии. Сначала восстановите сохранённую версию проекта.')
            if existing is None:
                production=project.starter_production or self.service.config().production.model_copy(deep=True)
                production.format=project.format
                if production.format in {'story','faceless'}:
                    from .models import StoryConfig
                    from studio.language_profiles import LanguageProfile
                    story=StoryConfig.model_validate(production.story or {})
                    data=story.model_dump();data.update(language=project.language,voice=project.language if story.tts_provider=='local' else story.voice,
                        visual_style=next(x['description'] for x in CONCEPTS if x['id']==project.art.concept))
                    data['language_profile']=LanguageProfile(script_language=project.language,voice_locale=project.language,subtitle_language=project.language,packaging_language=project.language).model_dump()
                    production.story=StoryConfig.model_validate(data).model_dump()
                value={'id':channel_id,'name':project.name,'language':project.language,'timezone':project.timezone,'operating_mode':project.operating_mode,'scheduler_enabled':False,
                    'publishing':self.service.config().publishing.model_dump()|{'enabled':False},'schedule':[r.model_dump() for r in project.schedule],
                    'network_profile_id':project.network_profile_id,'network_profile_version':project.network_profile_version,
                    'production':production.model_dump(),'branding':project.branding.model_dump()|{'channel_name':project.name},
                    'niche':{'mode':'references' if project.niche or project.idea else 'auto','text':project.niche or project.idea}}
                with self.service.db() as db:
                    db.execute('UPDATE onboarding_projects SET promotion_document=? WHERE id=?',(json.dumps(row['document'],ensure_ascii=False),ident))
                channel=self.service.save_channel(value)
            else:channel=existing.model_dump(mode='json')
            draft={'name':project.name,'desired_handle':project.desired_handle,'description':project.description,'keywords':project.keywords,'language':project.language}
            if row['kit_current']:draft.update(row['kit']['assets'])
            setup=ChannelSetup(self.service)
            # The deterministic profile belongs to this project. Do not replace
            # a draft already changed after a crash/promotion.
            with self.service.db() as db:existing_setup=db.execute('SELECT 1 FROM channel_setup WHERE channel=?',(channel_id,)).fetchone()
            if not existing_setup:setup.save(channel_id,draft)
            with self.service.db() as db:db.execute('UPDATE onboarding_projects SET channel_id=?,updated=? WHERE id=?',(channel_id,stamp(),ident))
            return {'project':self.get(ident),'channel':channel}

    def delete(self,ident,expected_revision):
        with FileLock(str(self.service.directory/(self.ident(ident)+'.lock')),timeout=0):
            return self._delete(ident,expected_revision)

    def _delete(self,ident,expected_revision):
        with self.service.db() as db:
            row=db.execute('SELECT * FROM onboarding_projects WHERE id=?',(self.ident(ident),)).fetchone()
            if not row:raise NotFound('Проект не найден.')
            if row['revision']!=expected_revision:raise Conflict('Версия проекта изменилась.')
            if row['channel_id']:raise ValueError('Проект уже связан с локальным профилем. Его история сохраняется.')
            if row['promotion_document']:raise ValueError('Начато создание локального профиля. Восстановите его перед изменением истории проекта.')
            if any((self.directory/'brand-generations'/ident).glob('*')):
                raise ValueError('Для проекта уже начата партия фонов. История запросов и расходов сохраняется.')
            db.execute('DELETE FROM onboarding_projects WHERE id=?',(ident,));db.execute('DELETE FROM onboarding_project_versions WHERE project_id=?',(ident,))
        return {'deleted':ident,'youtube_deleted':False}


class CreateProjectRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    document:BrandProject=Field(default_factory=BrandProject)


class DocumentRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    document:BrandProject


class RevisionRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    expected_revision:int=Field(ge=1,strict=True)


class SaveProjectRequest(RevisionRequest):
    document:BrandProject


class StepRequest(RevisionRequest):
    step:Literal['draft','awaiting_youtube_creation','awaiting_oauth']


class QuoteRequest(BaseModel):
    model_config=ConfigDict(extra='forbid')
    probe_runtime:bool=False


class GenerationRequest(RevisionRequest):
    request_id:uuid.UUID
    expected_quote:str=Field(pattern=r'^[0-9a-f]{64}$')


def create_router(service):
    router=APIRouter(prefix='/onboarding-projects',tags=['channel-projects']);projects=OnboardingProjects(service)
    @router.get('')
    def listing():return {'projects':projects.list(),'connected_limit':100,'draft_limit':1000,'drafts_use_connected_quota':False,'concepts':CONCEPTS}
    @router.post('')
    def create(body:CreateProjectRequest=Body(default=CreateProjectRequest())):return projects.create(body.document.model_dump(mode='json'))
    @router.post('/propose')
    def propose(body:DocumentRequest):return {'document':propose_bundle(body.document.model_dump(mode='json')),'external_requests':0}
    @router.get('/{ident}')
    def get(ident:str):return projects.get(ident)
    @router.put('/{ident}')
    def save(ident:str,body:SaveProjectRequest):return projects.save(ident,body.document.model_dump(mode='json'),body.expected_revision)
    @router.post('/{ident}/prepare')
    def prepare(ident:str,body:RevisionRequest):return projects.prepare(ident,body.expected_revision)
    @router.post('/{ident}/step')
    def step(ident:str,body:StepRequest):return projects.step(ident,body.step,body.expected_revision)
    @router.post('/{ident}/promote')
    def promote(ident:str,body:RevisionRequest):return projects.promote(ident,body.expected_revision)
    @router.post('/{ident}/generation-quote')
    def generation_quote(ident:str,body:QuoteRequest=Body(default=QuoteRequest())):
        from studio.brand_generation import quote_generation
        return quote_generation(service,projects.get(ident),probe_runtime=body.probe_runtime)
    @router.get('/{ident}/generations')
    def generations(ident:str):
        from studio.brand_generation import list_generations
        projects.get(ident);return {'batches':list_generations(service,ident)}
    @router.post('/{ident}/generations')
    def generate(ident:str,body:GenerationRequest):
        from studio.brand_generation import generate_backgrounds
        return generate_backgrounds(service,projects.get(ident),str(body.request_id),body.expected_revision,body.expected_quote)
    @router.post('/{ident}/generations/{request_id}/cancel')
    def cancel(ident:str,request_id:uuid.UUID):
        from studio.brand_generation import cancel_generation
        projects.get(ident);return cancel_generation(service,ident,str(request_id))
    @router.delete('/{ident}')
    def delete(ident:str,expected_revision:int=Query(ge=1)):return projects.delete(ident,expected_revision)
    return router
