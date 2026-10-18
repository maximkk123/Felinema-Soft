"""Persistent channel automation using Felinema's shared independent render worker."""
from __future__ import annotations

from studio.processes import run as run_process

from contextlib import contextmanager
from datetime import datetime, timezone, timedelta
import hashlib
import json
import math
from pathlib import Path
import shutil
import sqlite3
import threading
import time
import uuid
import httpx

from .config import AutoTubeConfig, Channel, Production
from .metadata import canonical_video_path, prepare_metadata
from .publisher import YouTubePublisher, PublicationBlocked, UploadUncertain, PublicationConnectionDeferred
from studio.network_profiles import NetworkProfileError
from .scheduling import future_slots, next_available_slot
from studio.providers import ProviderDeferred

UTC=timezone.utc
_CURRENT_COURSE=object()


def now_iso(): return datetime.now(UTC).isoformat(timespec='seconds')


@contextmanager
def process_lock(path:Path):
    """Held by the OS, automatically released after process death."""
    stream=path.open('a+b')
    try:
        if __import__('os').name=='nt':
            import msvcrt
            stream.seek(0); stream.write(b'0'); stream.flush(); stream.seek(0)
            try: msvcrt.locking(stream.fileno(),msvcrt.LK_NBLCK,1)
            except OSError: yield False; return
        else:
            import fcntl
            try: fcntl.flock(stream,fcntl.LOCK_EX|fcntl.LOCK_NB)
            except BlockingIOError: yield False; return
        yield True
    finally: stream.close()


class AutoTubeService:
    def __init__(self,data_dir:Path,enqueue,list_jobs,get_job,*,retry_job=None,list_assets=None,publisher=None):
        self.data_dir=Path(data_dir); self.directory=self.data_dir/'autotube'; self.directory.mkdir(parents=True,exist_ok=True)
        self.db_path=self.directory/'state.sqlite3'
        self.enqueue=enqueue; self.list_jobs=list_jobs; self.get_job=get_job; self.retry_job=retry_job; self.list_assets=list_assets
        self.publisher=publisher or YouTubePublisher()
        self._shutdown=threading.Event(); self._wake=threading.Event(); self._thread=None; self._mutex=threading.RLock()
        with self.db() as db:
            db.executescript('''
                CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS episodes(id TEXT PRIMARY KEY,channel TEXT NOT NULL,slot TEXT NOT NULL,kind TEXT NOT NULL,format TEXT NOT NULL,state TEXT NOT NULL,job_id TEXT,attempts INTEGER NOT NULL DEFAULT 0,topic TEXT NOT NULL DEFAULT '',content_hash TEXT,config TEXT NOT NULL,payload TEXT,metadata TEXT,video_id TEXT,error TEXT,created TEXT NOT NULL,updated TEXT NOT NULL,UNIQUE(channel,slot));
                CREATE UNIQUE INDEX IF NOT EXISTS content_per_channel ON episodes(channel,content_hash) WHERE content_hash IS NOT NULL;
                CREATE TABLE IF NOT EXISTS budget(id INTEGER PRIMARY KEY,month TEXT NOT NULL,channel TEXT NOT NULL,amount REAL NOT NULL,label TEXT NOT NULL UNIQUE,created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS logs(id INTEGER PRIMARY KEY,at TEXT NOT NULL,level TEXT NOT NULL,message TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS niches(channel TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS source_intervals(episode TEXT NOT NULL,channel TEXT NOT NULL,asset_hash TEXT NOT NULL,start REAL NOT NULL,end REAL NOT NULL,UNIQUE(episode,asset_hash,start,end));
            ''')
            columns={row['name'] for row in db.execute('PRAGMA table_info(episodes)')}
            if 'next_attempt_at' not in columns:
                db.execute('ALTER TABLE episodes ADD COLUMN next_attempt_at REAL NOT NULL DEFAULT 0')
            if 'started_at' not in columns:
                db.execute('ALTER TABLE episodes ADD COLUMN started_at TEXT')
                db.execute('UPDATE episodes SET started_at=created WHERE attempts>0 OR job_id IS NOT NULL')
            db.execute('CREATE INDEX IF NOT EXISTS episodes_due ON episodes(state,next_attempt_at)')
            if not db.execute("SELECT 1 FROM settings WHERE key='config'").fetchone():
                db.execute('INSERT INTO settings VALUES(?,?)',('config',AutoTubeConfig().model_dump_json()))
            db.execute("INSERT OR IGNORE INTO settings VALUES('running','false')")
        from .courses import CourseRepository
        self.courses=CourseRepository(self)
        self._publishers={}
        # Root enqueue has a unique external_id, so replaying an interrupted handoff
        # retrieves the existing shared job instead of producing a second episode.
        with self.db() as db:
            db.execute("UPDATE episodes SET state='queued',updated=? WHERE state IN ('submitting','running') AND job_id IS NULL",(now_iso(),))

    @contextmanager
    def db(self):
        connection=sqlite3.connect(self.db_path,timeout=30); connection.row_factory=sqlite3.Row
        connection.execute('PRAGMA journal_mode=WAL'); connection.execute('PRAGMA foreign_keys=ON')
        try:
            yield connection; connection.commit()
        except Exception:
            connection.rollback(); raise
        finally: connection.close()

    def setting(self,key,default=None):
        with self.db() as db: row=db.execute('SELECT value FROM settings WHERE key=?',(key,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_setting(self,key,value):
        with self.db() as db: db.execute('INSERT INTO settings VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value',(key,json.dumps(value,ensure_ascii=False)))

    def config(self)->AutoTubeConfig:
        config=AutoTubeConfig.model_validate(self.setting('config'))
        from .models import StoryConfig
        with self.db() as db:active_courses={row['channel']:row['course_id'] for row in db.execute('SELECT channel,course_id FROM course_active')}
        for channel in config.channels:
            if channel.production is None: channel.production=config.production.model_copy(deep=True)
            if channel.publishing is None: channel.publishing=config.publishing.model_copy(deep=True)
            channel.active_course_id=active_courses.get(channel.id)
        for production in [config.production]+[c.production for c in config.channels if c.production]:
            raw=production.story.copy()
            # Older channel forms displayed the nested Story target. Preserve
            # that displayed choice when migrating their natural timing.
            if raw.get('duration_mode','natural')=='natural' and raw.get('target_duration_seconds') is not None:
                production.target_duration_seconds=raw['target_duration_seconds']
            if 'output_resolution' not in raw and production.resolution!='360p': raw['output_resolution']='2160p' if production.resolution=='4K' else production.resolution
            if 'orientation' not in raw: raw['orientation']={'horizontal':'landscape','vertical':'portrait','square':'square'}[production.aspect_ratio]
            production.story=production.model_copy(update={'story':raw}).story_settings().model_dump()
        return config

    def log(self,message,level='info'):
        from studio.runtime import redact
        import re
        message=re.sub(r'https://[^\s]*upload[^\s]*','[upload endpoint redacted]',redact(str(message)))
        with self.db() as db:
            db.execute('INSERT INTO logs(at,level,message) VALUES(?,?,?)',(now_iso(),level,message[:2000]))
            db.execute('DELETE FROM logs WHERE id NOT IN (SELECT id FROM logs ORDER BY id DESC LIMIT 500)')

    def save_config(self,value:dict)->dict:
        validated=AutoTubeConfig.model_validate(value)
        # Validate nested render data with the authoritative schemas, not a UI-only dict.
        from .models import StoryConfig
        from studio.models import ProjectConfig
        old=self.config()
        current=[validated.production]+[c.production for c in validated.channels if c.production]
        previous=[old.production]+[next((c.production for c in old.channels if c.id==channel.id),old.production) for channel in validated.channels if channel.production]
        for index,production in enumerate(current):
            if production.story:
                story=production.story_settings()
                old_story=previous[index].story if index<len(previous) else {}
                if story.output_resolution!=old_story.get('output_resolution',story.output_resolution): production.resolution=story.output_resolution
                elif production.resolution!='360p': story=story.model_copy(update={'output_resolution':'2160p' if production.resolution=='4K' else production.resolution})
                if story.orientation!=old_story.get('orientation',story.orientation): production.aspect_ratio={'landscape':'horizontal','portrait':'vertical','square':'square'}[story.orientation]
                else: story=story.model_copy(update={'orientation':{'horizontal':'landscape','vertical':'portrait','square':'square'}[production.aspect_ratio]})
                production.story=story.model_dump()
            if production.project_config: ProjectConfig.model_validate(production.project_config)
        with self._mutex:
            from studio.cloud import set_channel_limits
            retired=set(self.setting('retired_channel_ids',[]))
            prior_ids={c.id for c in old.channels};next_ids={c.id for c in validated.channels}
            if next_ids&retired:raise ValueError('This stable channel ID was retired; use a new ID. Its budget and episode history remain preserved.')
            retired.update(prior_ids-next_ids)
            self.set_setting('retired_channel_ids',sorted(retired))
            for channel in validated.channels:
                active=self.courses.state(channel.id)['active']
                channel.active_course_id=active['id'] if active else None
                if channel.production is None: channel.production=validated.production.model_copy(deep=True)
                if channel.publishing is None: channel.publishing=validated.publishing.model_copy(deep=True)
                prior=next((c for c in old.channels if c.id==channel.id),None)
                channel.profile_version=(prior.profile_version+1) if prior and prior.model_dump(exclude={'profile_version'})!=channel.model_dump(exclude={'profile_version'}) else (prior.profile_version if prior else 1)
                set_channel_limits(self.data_dir,channel.id,daily_limit_usd=channel.budget.daily_limit_usd,monthly_limit_usd=channel.budget.monthly_limit_usd,timezone_name=channel.timezone)
            from studio.store import Store
            Store(self.data_dir).set_setting('render_concurrency',min(4,validated.scheduler.max_concurrent_renders))
            Store(self.data_dir).set_setting('provider_concurrency',validated.scheduler.max_provider_requests)
            Store(self.data_dir).set_setting('upload_concurrency',validated.scheduler.max_uploads)
            Store(self.data_dir).set_setting('local_model_concurrency',validated.scheduler.max_local_model_jobs)
            self.set_setting('config',validated.model_dump())
        return validated.model_dump()

    def channel_config(self,channel_id,config=None):
        config=(config or self.config()).model_copy(deep=True)
        config.mode='live'
        channel=next((c for c in config.channels if c.id==channel_id),None)
        if not channel: raise ValueError('Channel not found')
        base_production=config.production
        config.production=(channel.production or config.production).model_copy(deep=True)
        if channel.production and base_production.format in {'story','faceless'} and config.production.format in {'story','faceless'} and base_production.story.get('creative_selection',{}).get('policies'):
            from studio.creative_policies import inherit_profile
            config.production.story=inherit_profile(base_production.story,config.production.story,source='channel_profile:'+channel.id).model_dump()
        config.publishing=(channel.publishing or config.publishing).model_copy(deep=True)
        config.language=channel.language; config.timezone=channel.timezone
        if channel.llm:config.llm=channel.llm.model_copy(deep=True)
        if channel.agent_profiles is not None:config.agent_profiles={**config.agent_profiles,**channel.agent_profiles}
        return config,channel

    def save_channel(self,value,channel_id=None):
        with self._mutex:
            config=self.config(); ids={c.id for c in config.channels}
            if channel_id:
                prior=next((c for c in config.channels if c.id==channel_id),None)
                if not prior:raise ValueError('Channel not found')
                if value.get('id',channel_id)!=channel_id:raise ValueError('Channel IDs cannot be renamed; history and budgets use the stable ID')
                channel=Channel.model_validate(prior.model_dump()|value)
                config.channels=[channel if c.id==channel_id else c for c in config.channels]
            else:
                channel=Channel.model_validate(value)
                if channel.id in ids:raise ValueError('Channel ID already exists')
                if len(ids)>=1000:raise ValueError('A workspace supports at most 1000 local channel profiles; verified YouTube connections are limited separately to 100')
                if channel.production is None:channel.production=config.production.model_copy(deep=True)
                if channel.publishing is None:channel.publishing=config.publishing.model_copy(deep=True)
                config.channels.append(channel)
            self.save_config(config.model_dump())
            return next(c.model_dump() for c in self.config().channels if c.id==channel.id)

    def delete_channel(self,channel_id):
        with self._mutex:
            config=self.config()
            if channel_id not in {c.id for c in config.channels}:raise ValueError('Channel not found')
            config.scheduler.active_channel_ids=[ident for ident in config.scheduler.active_channel_ids if ident!=channel_id]
            config.channels=[c for c in config.channels if c.id!=channel_id]
            self.save_config(config.model_dump())
            with self.db() as db:
                db.execute("UPDATE episodes SET state='superseded',error='Local channel profile removed; new production is disabled',updated=? WHERE channel=? AND job_id IS NULL AND state IN ('queued','waiting_quota')",(now_iso(),channel_id))
            return {'removed':channel_id,'history_preserved':True,'active_render':'allowed_to_finish','future_publications':'disabled','accepted_youtube_schedules':'unchanged_in_youtube_studio'}

    def copy_channel(self,channel_id,new_id,name=None):
        _,channel=self.channel_config(channel_id)
        value=channel.model_dump()|{'id':new_id,'name':name or channel.name+' (копия)','operating_mode':'manual','scheduler_enabled':False,'youtube_channel_id':'','active_course_id':None,'profile_version':1,'pause_reason':None}
        value['publishing']['enabled']=False
        return self.save_channel(value)

    def channel_eligible(self,channel,config=None):
        config=config or self.config(); reasons=[]
        if not channel.enabled:reasons.append('disabled')
        if channel.operating_mode!='autotube':reasons.append('manual_mode')
        if not channel.scheduler_enabled:reasons.append('scheduler_disabled')
        if channel.id not in config.scheduler.active_channel_ids:reasons.append('outside_active_group')
        if channel.pause_reason:reasons.append('paused: '+channel.pause_reason)
        if not channel.active_course_id:reasons.append('course_approval_required')
        production=channel.production or config.production
        if production.format not in {'story','faceless'} and not production.source_asset_ids:reasons.append('source_materials_required')
        return {'eligible':not reasons,'reasons':reasons}

    def publisher_for(self,channel,snapshot=None):
        if not channel.network_profile_id and not snapshot:return self.publisher
        from studio.network_profiles import NetworkProfileService
        network=NetworkProfileService(self.data_dir)
        snapshot=snapshot or network.snapshot(channel.network_profile_id,channel.network_profile_version)
        # Expiry/credential availability may change while this HTTP client is
        # cached. Reusing a client must not bypass the frozen route policy.
        network.assert_ready(snapshot)
        key=(channel.id,snapshot['id'],snapshot['version'])
        with self._mutex:
            if key not in self._publishers:
                self._publishers[key]=YouTubePublisher(client=network.client_for(snapshot,channel_id=channel.id,oauth_binding=channel.youtube_channel_id))
            return self._publishers[key]

    def test_episode(self,channel_id,*,preview=False,approved_cost_usd=None):
        config,channel=self.channel_config(channel_id); config.mode='live'; config.publishing.enabled=False
        production=config.production.model_copy(deep=True)
        if production.format not in {'story','faceless'} and not production.source_asset_ids:raise ValueError('This format requires imported source materials')
        course_state=self.courses.state(channel_id)
        test_course=course_state['active'] or course_state['candidate']
        if not test_course and not production.story.get('script_text') and not production.master_prompt:
            if getattr(channel.niche,'proposal_method','local')!='local':
                raise ValueError('Create and review the API niche proposal before this test; an unpaid test action does not authorize a paid niche request')
            course_state=self.courses.propose(channel_id,method='local',approve_if_trusted=False)
            test_course=course_state['active'] or course_state['candidate']
        if preview:
            from .models import StoryConfig
            story=StoryConfig.model_validate(production.story)
            updates={'target_duration_seconds':min(30,story.target_duration_seconds),'generation_count':min(4,story.generation_count)}
            if story.duration_mode=='minimum':
                updates['duration_min_seconds']=min(30,story.duration_min_seconds)
                production.target_duration_seconds=updates['duration_min_seconds']
            if story.story_blocks:
                blocks=story.story_blocks[:updates['generation_count']]
                updates.update(story_blocks=[block.model_dump() for block in blocks],script_text='\n\n'.join(block.text for block in blocks),duration_mode='natural')
            if story.input_mode=='script' and not story.adapt_script:
                # An explicitly requested excerpt previews supplied content,
                # not the full channel length. Keep the saved profile unchanged.
                updates.update(duration_mode='minimum',duration_min_seconds=1,target_duration_seconds=1)
                production.target_duration_seconds=1
            production.story=StoryConfig.model_validate(story.model_dump()|updates).model_dump()
        estimate=self.test_estimate(channel_id,production=production)
        if estimate['requires_paid_approval']:
            if approved_cost_usd is None or not math.isfinite(approved_cost_usd) or approved_cost_usd<estimate['estimated_usd']:raise ValueError('Review the test estimate and explicitly approve its expected cost first')
            if approved_cost_usd>channel.budget.hard_per_video_usd:raise ValueError('Approved test amount exceeds the channel per-video hard cap')
        episode=self._insert_episode(channel_id,'test:'+uuid.uuid4().hex,'custom',config,production,course_override=test_course)
        return self._dispatch(episode)|{'test':True,'preview':preview,'publishing':'never','estimate':estimate,'course_id':test_course['id'] if test_course else None,'course_approved':bool(course_state['active']),'preview_scene_count':production.story.get('generation_count') if preview else None}

    def _output_production(self,production,kind):
        """Apply the same optional output layer for forecasts and frozen jobs."""
        if production.format not in {'story','faceless'} or production.mode=='sources' or kind not in production.story_output_profiles:
            return production
        from studio.creative_policies import resolve_layer
        parent=self._story(production)
        layer=production.story_output_profiles[kind]
        if parent.duration_mode=='minimum' and layer.values.get('duration_mode','minimum')=='minimum' and 'target_duration_seconds' in layer.values and 'duration_min_seconds' not in layer.values:
            layer=layer.model_copy(update={'values':{**layer.values,'duration_min_seconds':layer.values['target_duration_seconds']}})
        selected=resolve_layer(parent,layer,source='output_profile:'+kind)
        # This is one effective episode, not a new parent for its sibling layer.
        # Retaining sibling overrides would revalidate long voice settings
        # against the already-resolved short locale (or vice versa).
        updates={'story':selected.model_dump(),'story_output_profiles':{}}
        if selected.duration_mode in {'minimum','range'}:updates['target_duration_seconds']=selected.duration_min_seconds
        elif selected.duration_mode=='exact':updates['target_duration_seconds']=max(1,selected.target_duration_seconds-selected.duration_tolerance_seconds)
        return production.model_copy(deep=True,update=updates)

    def _forecast_production(self,channel_id,production,*,scheduled=False,course=_CURRENT_COURSE,language=None):
        """Mirror scheduled course regeneration without changing saved user text."""
        if not scheduled or production.format not in {'story','faceless'} or production.mode=='sources':return production
        if course is _CURRENT_COURSE:course=self.courses.state(channel_id)['active']
        if not course:return production
        result=production.model_copy(deep=True)
        story=self._story(production)
        from studio.creative_policies import apply_approved_course
        result.story=apply_approved_course(story,course,language=language,scheduled=True,instruction=production.master_prompt).model_dump()
        return result

    def _language_production(self,channel,production):
        """Resolve nullable channel/episode languages into an immutable snapshot."""
        if production.format not in {'story','faceless'}:return production
        from studio.language_profiles import LanguageProfile,merge_language_profiles,resolve_languages
        result=production.model_copy(deep=True)
        story=self._story(result)
        merged=merge_language_profiles(channel.language_profile,story.language_profile)
        pronunciation=story.pronunciation if story.pronunciation is not None else channel.pronunciation
        story=story.model_copy(update={'pronunciation':pronunciation})
        base_rule=story.creative_selection.policies.get('language')
        languages=resolve_languages(merged,story.language if base_rule and base_rule.mode=='pinned' else channel.language)
        from studio.creative_policies import resolve_creative
        result.story=resolve_creative(story,{'language_profile.'+name:languages[name] for name in LanguageProfile.model_fields},
            source='channel_language:'+channel.id).model_dump()
        return result

    def test_estimate(self,channel_id,production=None,config_override=None,scheduled=False,_pipeline_resolved=False,course=_CURRENT_COURSE):
        config,channel=self.channel_config(channel_id,config_override); production=production or config.production
        production=self._language_production(channel,production)
        if scheduled and course is _CURRENT_COURSE:course=self.courses.state(channel_id)['active']
        production=self._forecast_production(channel_id,production,scheduled=scheduled,course=course,language=channel.language)
        if not _pipeline_resolved and production.format in {'story','faceless'} and production.mode!='sources':
            choice=self._story(production)
            if choice.pipeline.mode=='cheapest' and choice.generation_policy!='cache_only':
                from studio.pipelines import compare_pipelines
                from .config import effective_llm_config
                writer=effective_llm_config(config,'writer')
                def cost(candidate):
                    proposal=production.model_copy(deep=True);proposal.story=candidate.model_dump()
                    return self.test_estimate(channel_id,production=proposal,config_override=config,scheduled=scheduled,_pipeline_resolved=True,course=course)
                comparison=compare_pipelines(choice,self.data_dir,probe_runtime=True,estimate_fn=cost,
                    prepared_text_profile=writer if writer.model else None,prepared_text_paid_approved=config.budget.paid_operations_approved)
                selected=next((row for row in comparison['candidates'] if row['id']==comparison['selected_id']),None)
                raw=selected['quote'] if selected else self.test_estimate(channel_id,production=production,config_override=config,scheduled=scheduled,_pipeline_resolved=True,course=course)
                from studio.pipelines import freeze_pipeline_comparison
                from studio.creative_policies import resolve_creative
                effective_story=resolve_creative(freeze_pipeline_comparison(choice,comparison)).model_dump() if selected else raw.get('effective_story')
                return raw|{'within_budget':bool(selected) and raw['within_budget'],'pipeline_comparison':comparison,'effective_story':effective_story}
        estimate={'total':0,'within_budget':True,'warnings':[]}
        effective_story=None
        from .config import effective_llm_config
        from .novelty_quotes import request_plan,editor_covers_final_story
        story_workflow=production.format in {'story','faceless'} and production.mode!='sources'
        generated_workflow=bool(story_workflow and (not production.story.get('script_text') or production.story.get('input_mode')=='idea') and effective_llm_config(config,'writer').model)
        novelty=request_plan(self.data_dir) if generated_workflow else {'required_calls':0,'errors':[],'coverage_status':'not_requested'}
        if production.format in {'story','faceless'}:
            from .story import estimate_story
            from studio.creative_policies import resolve_creative
            forecast_story=resolve_creative(self._story(production).model_copy(update={'channel_id':channel_id}))
            effective_story=forecast_story.model_dump()
            estimate=estimate_story(forecast_story,data_dir=self.data_dir,for_channel=True,
                novelty_calls_override=0 if generated_workflow and editor_covers_final_story(forecast_story) else None)
        else:
            from studio.budget import video_estimate
            estimate=video_estimate(production.project_config,production.format,data_dir=self.data_dir)
            estimate['within_budget']=estimate.get('prices_verified',False)
        amount=float(estimate.get('total',estimate.get('total_usd',0)))
        from .config import effective_llm_config
        roles=[]
        if generated_workflow:
            from .writer_plan import generated_role_counts
            from .models import StoryConfig
            counts=generated_role_counts(config,self._story(production),novelty_calls=0)
            roles=[role for role,count in counts.items() for _ in range(count)]
        elif not story_workflow and production.format not in {'edits','autocut'} and effective_llm_config(config,'director').model:
            roles=['director']
        if config.editorial_review.enabled and 'quality' not in roles:roles+=['researcher','quality']
        if not production.fiction and production.format in {'story','faceless'} and production.mode!='sources':
            roles+=['researcher','quality']  # One bounded final-spoken review, separately from the original script.
        final_text_review=not production.fiction and story_workflow
        if effective_llm_config(config,'publisher').model:roles+=['publisher']
        from .agents import role_reservation
        from collections import Counter
        from urllib.parse import urlsplit
        editorial_stages=[]
        stage_counts=[(role,role,count) for role,count in Counter(roles).items()]
        if generated_workflow:stage_counts.append(('novelty','editor',novelty['required_calls']*(1+config.editorial_review.max_retries)))
        for stage_name,role,count in stage_counts:
            profile=effective_llm_config(config,role)
            if not profile.model:continue
            cost=role_reservation(config,role,self.data_dir)*count
            provider=profile.provider
            if provider=='local_model':provider='local'
            elif provider=='openai_compatible':
                hostname=urlsplit(profile.base_url).hostname
                provider='local' if hostname in {'localhost','127.0.0.1','::1'} else 'openai' if hostname=='api.openai.com' else 'openai_compatible'
            if provider=='gemini' and profile.gemini.billing_tier=='paid':
                from .gemini import gemini_estimate
                parts=gemini_estimate(profile.gemini,calls=count,input_characters=120000)['components']
                for index,part in enumerate(parts):
                    editorial_stages.append({'stage':'autotube_'+stage_name+('' if index==0 else '_output_tokens' if index==1 else '_count_tokens'),
                        'provider':'gemini',**{key:value for key,value in part.items() if key!='unit_price_usd'},
                        'price_verified':True,'price_status':'user_confirmed_paid_tariff','source':profile.gemini.price_source})
                continue
            editorial_stages.append({'stage':'autotube_'+stage_name,'provider':provider,'model':profile.model,'units':count,'unit':'reserved_call','estimated_usd':cost,'price_verified':True,'price_status':'local_no_external_api_cost' if profile.provider=='local_model' else 'conservative_workflow_reservation','source':profile.gemini.price_source if provider=='gemini' else profile.base_url})
        if config.editorial_review.enabled and production.factual.source_mode=='search':
            editorial_stages.append({'stage':'autotube_research_search','provider':'tavily','model':'search/basic','units':1,'unit':'reserved_call','estimated_usd':max(.05,config.llm.reservation_usd_per_call),'price_verified':True,'price_status':'conservative_workflow_reservation','source':'https://docs.tavily.com/documentation/api-credits'})
        editorial=sum(stage['estimated_usd'] for stage in editorial_stages)
        amount+=editorial
        from .factual import factual_readiness
        factual=factual_readiness(production,config.editorial_review,data_dir=self.data_dir)
        readiness_errors=list(factual['errors'])+novelty['errors']
        if generated_workflow and not effective_llm_config(config,'editor').model:readiness_errors.append('Complete owned novelty review requires a configured editor model.')
        if generated_workflow and not editor_covers_final_story(forecast_story) and forecast_story.resolved_text_provider()=='local_rules':
            readiness_errors.append('Translated or commentary narration requires a configured Story semantic model; the writer-source approval cannot certify changed words.')
        return {'effective_story':effective_story,'estimated_usd':amount,'editorial_reservation_usd':editorial,'editorial_stages':editorial_stages,

                'metadata_policy':('publisher_before_final_review' if effective_llm_config(config,'publisher').model else 'reviewed_packaging') if final_text_review else 'configured_publisher',
                'editorial_profiles':{role:effective_llm_config(config,role).model_dump() for role in set(roles) if effective_llm_config(config,role).model},
                'hard_cap_usd':channel.budget.hard_per_video_usd,'requires_paid_approval':amount>0,
                'within_budget':not readiness_errors and estimate.get('within_budget',False) and amount<=channel.budget.hard_per_video_usd,
                'readiness_errors':readiness_errors,'factual_readiness':factual,'novelty_plan':novelty,'story':estimate,'publishing':'never','scheduler_started':False}

    def _forecast_schedule_groups(self,channel,month):
        from zoneinfo import ZoneInfo
        zone=ZoneInfo(channel.timezone)
        execution=channel.schedule_execution
        beginning=datetime.fromisoformat(month+'-01').replace(tzinfo=zone)
        slots={item['slot']:item for item in future_slots(channel,channel.timezone,beginning-timedelta(minutes=1),32,0)
               if datetime.fromisoformat(item['local']).strftime('%Y-%m')==month}
        stock={}
        if execution:
            with self.db() as db:
                for ident in execution.ready_episode_ids:
                    row=db.execute('SELECT slot,kind FROM episodes WHERE id=? AND channel=?',(ident,channel.id)).fetchone()
                    if row and row['slot'] in slots and slots[row['slot']]['kind']==row['kind']:
                        day=datetime.fromisoformat(slots[row['slot']]['local']).weekday()
                        key=(row['kind'],day);stock[key]=stock.get(key,0)+1
        groups=[]
        for kind in dict.fromkeys(rule.kind for rule in channel.schedule):
            counts={day:sum(rule.weekday==day and rule.kind==kind for rule in channel.schedule) for day in range(7)}
            for count in sorted(set(counts.values())-{0}):
                weekdays=[day for day,total in counts.items() if total==count]
                schedule={'videos_per_day':count,'weekdays':weekdays}
                if execution:
                    schedule.update(start_date=execution.start_date,stop_date=execution.stop_date,
                        ready_stock=sum(stock.get((kind,day),0) for day in weekdays),
                        test_videos=execution.test_videos if not groups and execution.scenario_month==month else 0)
                groups.append({'kind':kind,'count':count,'schedule':schedule})
        return groups


    def prepare_budget_scenario(self,value):
        """Quote edited calculator plans with the same channel workflow as execution.

        A standalone Story estimate intentionally excludes AutoTube research and
        packaging. The channel calculator must explicitly bind those stages
        before calculate/save/apply; neither user settings nor saved versions
        are changed by this read-only preparation.
        """
        from studio.budget import BudgetScenario,SupplementaryStage
        from .models import StoryConfig
        scenario=BudgetScenario.model_validate(value).model_copy(deep=True)
        reports=[]
        for item in scenario.channels:
            if not item.enabled:continue
            config,channel=self.channel_config(item.channel_id)
            course=self.courses.state(item.channel_id)['active']
            for plan in item.formats:
                production=config.production.model_copy(deep=True)
                production.format=plan.format
                if plan.format in {'story','faceless'}:
                    story=StoryConfig.model_validate(plan.config)
                    production.story=story.model_dump()
                    production.resolution=story.output_resolution
                    production.target_duration_seconds=story.target_duration_seconds
                    production.aspect_ratio={'landscape':'horizontal','portrait':'vertical','square':'square'}[story.orientation]
                else:production.project_config=plan.config
                quote=self.test_estimate(item.channel_id,production=production,scheduled=True,course=course)
                if quote.get('effective_story'):plan.config=quote['effective_story']
                plan.planning_context='autotube'
                plan.supplementary_stages=[stage for stage in plan.supplementary_stages if not stage.stage.startswith('autotube_')]
                plan.supplementary_stages.extend(SupplementaryStage.model_validate(stage) for stage in quote['editorial_stages'])
                plan.per_video_budget_usd=min(plan.per_video_budget_usd,channel.budget.hard_per_video_usd) if plan.per_video_budget_usd is not None else channel.budget.hard_per_video_usd
                reports.append({'channel_id':item.channel_id,'channel_name':channel.name,'plan_id':plan.id,'editorial_stages':quote['editorial_stages'],
                    'editorial_reservation_usd':quote['editorial_reservation_usd'],'readiness_errors':quote.get('readiness_errors',[])})
        return {'scenario':scenario.model_dump(mode='json'),'plans':reports,'no_paid_requests':True}

    def channel_forecast(self,channel_id,month=None):
        from .models import StoryConfig
        from studio.budget import calculate_budget
        from zoneinfo import ZoneInfo
        config,channel=self.channel_config(channel_id)
        month=month or datetime.now(ZoneInfo(channel.timezone)).strftime('%Y-%m')
        groups=self._forecast_schedule_groups(channel,month)
        kinds=list(dict.fromkeys(group['kind'] for group in groups))
        estimates={}
        course=self.courses.state(channel_id)['active']
        formats=[]
        plan_kinds={}
        for kind in kinds:
            production=self._output_production(config.production,kind)
            estimates[kind]=self.test_estimate(channel_id,production=production,scheduled=True,course=course)
        for group in groups:
            kind=group['kind'];production=self._output_production(config.production,kind)
            quote=estimates[kind]
            ident=('schedule-' if len(kinds)==1 else 'schedule-'+kind+'-')+str(group['count'])
            plan_kinds[ident]=kind
            formats.append({'id':ident,'format':production.format,
                'config':quote['effective_story'] if quote.get('effective_story') else production.project_config,
                'planning_context':'autotube','supplementary_stages':quote['editorial_stages'],
                'per_video_budget_usd':channel.budget.hard_per_video_usd,'schedule':group['schedule']})
        scope={'api':'api','operating':'operational','payments':'cash_payment'}[channel.budget.limit_scope]
        scenario={'month':month,'channels':[{'channel_id':channel_id,'name':channel.name,'timezone':channel.timezone,'formats':formats,'monthly_budget_usd':channel.budget.monthly_limit_usd,'budget_scope':scope,'network_profile_id':channel.network_profile_id,'network_profile_version':channel.network_profile_version}],'workspace_monthly_limit_usd':config.budget.monthly_limit_usd}
        if channel.schedule_execution:
            scenario['channels'][0].update({'scenario_id':channel.schedule_execution.scenario_id,'ready_episode_ids':channel.schedule_execution.ready_episode_ids})
        if channel.budget.selected_scenario_id:
            from studio.budget import load_scenario
            saved=load_scenario(self.data_dir,channel.budget.selected_scenario_id)['scenario']
            selected=next((item for item in saved['channels'] if item['channel_id']==channel_id),None)
            if selected:
                scenario['accounts']=[account|{'annual_payment_due':bool(account.get('annual_payment_due')) and saved['month']==month} for account in saved.get('accounts',[])]
                current=scenario['channels'][0]
                for key in ('include_tax','tax_percent','available_production_hours','available_gpu_hours'):
                    if key in saved:scenario[key]=saved[key]
                for key in ('billing_accounts','fixed_monthly_usd','setup_cost_usd'):
                    if key in selected:current[key]=selected[key]
                current['include_setup']=bool(selected.get('include_setup')) and saved['month']==month
                costs=('expected_paid_retries','production_minutes_per_video','gpu_hours_per_video','power_watts','electricity_usd_per_kwh','proxy_gb_per_video','proxy_usd_per_gb')
                candidates=[item for item in selected['formats'] if item['format']==config.production.format]
                distinct={json.dumps({key:item[key] for key in costs if key in item},sort_keys=True) for item in candidates}
                if len(distinct)>1:raise ValueError('Saved formats have different operating costs; select one execution format before forecasting this channel')
                assumptions=json.loads(next(iter(distinct))) if distinct else {}
                for plan in current['formats']:plan.update(assumptions)
                scenario['channels']=[current if item['channel_id']==channel_id else item|{'include_setup':bool(item.get('include_setup')) and saved['month']==month} for item in saved['channels']]
        forecast=calculate_budget(scenario,data_dir=self.data_dir)
        own=next(row for row in forecast['channels'] if row['channel_id']==channel_id)
        counts_by_kind={kind:0 for kind in kinds}
        for plan in own['formats']:counts_by_kind[plan_kinds[plan['id']]]+=plan['schedule']['new_productions']
        extra=sum(estimates[kind]['editorial_reservation_usd']*count for kind,count in counts_by_kind.items())
        rates={kind:quote['estimated_usd'] for kind,quote in estimates.items()}
        baseline={'per_video_usd':max(rates.values(),default=0),'per_kind_usd':rates,'new_productions_by_kind':counts_by_kind,'monthly_usd':own['conservative_api_usd'],'operational_monthly_usd':own['operational_usd'],'cash_payment_monthly_usd':own['cash_payment_usd'],'setup_usd':own['setup_usd'],'month':month,'editorial_reservation_monthly_usd':round(extra,6),'prices_known':forecast['prices_known'],'profile_version':channel.profile_version}
        # A fresh local capability probe has a new observation time, not a new
        # price/choice. Keep it in the report, but do not invalidate consent
        # solely because the same deterministic selection was rechecked.
        identity=json.loads(json.dumps(scenario))
        for item in identity['channels']:
            for plan in item['formats']:
                snapshot=plan.get('config',{}).get('pipeline',{}).get('snapshot')
                if snapshot:snapshot.pop('checked_at',None)
        digest=hashlib.sha256(json.dumps({'scenario':identity,'baseline':baseline,'network':forecast['network']},sort_keys=True).encode()).hexdigest()
        return {'forecast':forecast,'baseline':baseline,'scenario':scenario,'forecast_hash':digest,'no_paid_requests':True}

    def apply_budget_scenario(self,channel_id,scenario_id):
        from studio.budget import load_scenario
        from .models import StoryConfig
        from .config import ScheduleRule,ScheduleExecution
        record=load_scenario(self.data_dir,scenario_id)
        selected=next((item for item in record['scenario']['channels'] if item['channel_id']==channel_id),None)
        if not selected:raise ValueError('The saved scenario does not contain this channel ID')
        if len(selected['formats'])!=1:raise ValueError('This profile executes one format; keep mixed-format comparison in the calculator and save a single-format execution scenario to apply')
        plan=selected['formats'][0];config,channel=self.channel_config(channel_id)
        production=(channel.production or config.production).model_copy(deep=True);production.format=plan['format']
        if plan['format'] in {'story','faceless'}:
            story=StoryConfig.model_validate(plan['config'])
            production.story=story.model_dump();production.resolution=story.output_resolution;production.target_duration_seconds=story.target_duration_seconds
            production.aspect_ratio={'landscape':'horizontal','portrait':'vertical','square':'square'}[story.orientation]
            if story.max_video_budget_usd>channel.budget.hard_per_video_usd:raise ValueError('The scenario exceeds the existing hard per-video cap; change the cap explicitly before applying')
        else:production.project_config=plan['config']
        days=plan['schedule'].get('weekdays',list(range(7)));per_day=plan['schedule'].get('videos_per_day',1)
        if not days or per_day==0:raise ValueError('A zero-production scenario can be saved in the calculator; disable this channel scheduler to apply zero production')
        if len(days)*per_day>28:raise ValueError('This execution profile supports at most 28 weekly slots; the larger volume remains a calculator forecast')
        rules=[]
        for day in days:
            existing=[rule for rule in channel.schedule if rule.weekday==day]
            for index in range(per_day):
                minutes=round((index+.5)*1440/per_day)%1440
                rules.append(existing[index] if index<len(existing) else ScheduleRule(weekday=day,time=f'{minutes//60:02d}:{minutes%60:02d}',kind='custom'))
        execution=ScheduleExecution(scenario_id=scenario_id,scenario_month=record['scenario']['month'],start_date=plan['schedule'].get('start_date'),stop_date=plan['schedule'].get('stop_date'),test_videos=plan['schedule'].get('test_videos',0))
        ready_count=plan['schedule'].get('ready_stock',0)
        if ready_count:
            from zoneinfo import ZoneInfo
            from studio.media import probe
            selected_channel=channel.model_copy(update={'schedule':rules,'schedule_execution':execution})
            beginning=datetime.fromisoformat(record['scenario']['month']+'-01').replace(tzinfo=ZoneInfo(selected['timezone']))
            slots={item['slot'] for item in future_slots(selected_channel,selected['timezone'],beginning-timedelta(minutes=1),32,0) if datetime.fromisoformat(item['slot']).astimezone(ZoneInfo(selected['timezone'])).strftime('%Y-%m')==record['scenario']['month']}
            with self.db() as db:
                ready=[dict(row) for row in db.execute("SELECT * FROM episodes WHERE channel=? AND format=? AND state='ready' AND job_id IS NOT NULL AND video_id IS NULL ORDER BY slot",(channel_id,plan['format']))]
            verified=[]
            for episode in ready:
                if episode['slot'] not in slots or json.loads(episode['config']).get('publish_policy')!='scheduled':continue
                job=self.get_job(episode['job_id'])
                try:
                    if not job or job.get('status')!='completed':continue
                    path=canonical_video_path(self.data_dir/'jobs'/job['id'],job.get('result') or {})
                    media=probe(path)
                    if not media.get('duration') or not media.get('has_audio'):continue
                except (ValueError,FileNotFoundError,RuntimeError):continue
                verified.append(episode['id'])
            if len(verified)<ready_count:raise ValueError('Ready stock requires that many completed, verified, unpublished scheduled videos in this channel, format and execution calendar; demo/test files never count as publication stock')
            execution.ready_episode_ids=verified[:ready_count]
        budget=channel.budget.model_dump()|{'selected_scenario_id':scenario_id,'monthly_limit_usd':selected['monthly_budget_usd'],'limit_scope':{'api':'api','operational':'operating','cash_payment':'payments'}[selected.get('budget_scope','api')]}
        result=self.save_channel({'production':production.model_dump(),'timezone':selected['timezone'],'schedule':[rule.model_dump() for rule in rules],'schedule_execution':execution.model_dump(),'budget':budget},channel_id)
        return {'channel':result,'scenario_id':scenario_id,'scheduler_started':False,'publication_started':False,'baseline_preserved':True,'next_step':'Review and accept the current forecast; the original baseline is never silently replaced.'}

    def accept_forecast(self,channel_id,forecast_hash,month=None):
        forecast=self.channel_forecast(channel_id,month)
        if forecast_hash!=forecast['forecast_hash']:raise ValueError('Forecast changed; review the current calculation before accepting')
        if not forecast['baseline']['prices_known']:raise ValueError('Unknown tariffs cannot be accepted as a fixed cost baseline; review current prices first')
        _,channel=self.channel_config(channel_id)
        selected={'api':forecast['baseline']['monthly_usd'],'operating':forecast['baseline']['operational_monthly_usd'],'payments':forecast['baseline']['cash_payment_monthly_usd']}[channel.budget.limit_scope]
        if selected is None:raise ValueError('The selected budget scope has unknown operating costs; complete its traffic, energy and renewal assumptions first')
        old=channel.budget.baseline or {}
        baseline=forecast['baseline']|{'accepted_at':now_iso(),'forecast_hash':forecast_hash,'original_forecast_hash':old.get('original_forecast_hash',old.get('forecast_hash',forecast_hash))}
        from studio.runtime import atomic_json
        atomic_json(self.directory/'budget_baselines'/(forecast_hash+'.json'),{'channel_id':channel_id,'baseline':baseline,'scenario':forecast['scenario'],'forecast':forecast['forecast']})
        self.save_channel({'budget':channel.budget.model_dump()|{'baseline':baseline}},channel_id)
        return baseline

    def _economy_preflight(self,channel,production,*,scheduled=False,config_override=None,kind=None,course=_CURRENT_COURSE):
        production=self._language_production(channel,production)
        pipeline_selection=None
        if production.format in {'story','faceless'} and production.mode!='sources':
            from studio.pipelines import resolve_pipeline
            from .config import effective_llm_config
            effective,_=self.channel_config(channel.id,config_override)
            story=self._story(production)
            def quote(candidate):
                projected=production.model_copy(deep=True);projected.story=candidate.model_dump()
                return self.test_estimate(channel.id,production=projected,config_override=effective,scheduled=scheduled,_pipeline_resolved=True,course=course)
            extras=[]
            if channel.budget.economy_policy=='approved_fallbacks' and story.pipeline.mode=='cheapest':
                allowed={'image_provider','image_model','animation_provider','animation_model','tts_provider','tts_model','text_provider','text_model','voice'}
                for fallback in channel.budget.approved_fallbacks:
                    changes=fallback.get('changes',{})
                    if changes and not set(changes)-allowed:
                        try:extras.append({'id':'approved:'+fallback.get('id','fallback'),'config':type(story).model_validate(story.model_dump()|changes)})
                        except ValueError:continue
            writer=effective_llm_config(effective,'writer')
            selected,pipeline_selection=resolve_pipeline(story,self.data_dir,probe_runtime=True,estimate_fn=quote,extra_candidates=extras,
                prepared_text_profile=writer if writer.model else None,prepared_text_paid_approved=effective.budget.paid_operations_approved,
                reuse_snapshot=bool(story.pipeline.snapshot))
            production=production.model_copy(deep=True);production.story=selected.model_dump()
        estimate=self.test_estimate(channel.id,production=production,config_override=config_override,scheduled=scheduled,_pipeline_resolved=True,course=course)
        if estimate.get('effective_story'):
            production=production.model_copy(deep=True);production.story=estimate['effective_story']
        baseline=channel.budget.baseline
        ceiling=channel.budget.hard_per_video_usd
        monthly_ceiling=None
        if scheduled and baseline and baseline.get('monthly_usd') is not None:
            from zoneinfo import ZoneInfo
            from studio.budget import scheduled_dates,Schedule
            month=datetime.now(ZoneInfo(channel.timezone)).strftime('%Y-%m')
            groups=self._forecast_schedule_groups(channel,month)
            counts={}
            for group in groups:
                counts[group['kind']]=counts.get(group['kind'],0)+scheduled_dates(month,Schedule.model_validate(group['schedule']))['new_productions']
            permitted=float(baseline['monthly_usd'])*(1+channel.budget.allowed_variance_pct/100)
            rates=baseline.get('per_kind_usd')
            if rates and kind is not None:
                if kind not in rates or any(name not in rates for name,count in counts.items() if count):
                    raise ValueError('Schedule output kinds changed; review and accept the current channel forecast before production')
                weighted=sum(float(rates[name])*count for name,count in counts.items())
                monthly_ceiling=permitted*float(rates[kind])/weighted if weighted else ceiling
            else:
                count=sum(counts.values())
                monthly_ceiling=permitted/count if count else ceiling
            ceiling=min(ceiling,monthly_ceiling)
        rate=(baseline.get('per_kind_usd',{}).get(kind) if baseline and kind is not None else None)
        if rate is None and baseline:rate=baseline.get('per_video_usd')
        if rate is not None:ceiling=min(ceiling,float(rate)*(1+channel.budget.allowed_variance_pct/100))
        if estimate['within_budget'] and estimate['estimated_usd']<=ceiling:
            if scheduled and estimate['requires_paid_approval'] and not baseline:raise ValueError('Accept a current channel budget forecast before recurring paid production')
            return production,estimate,('pipeline:'+pipeline_selection['selected_id']) if pipeline_selection else None
        if production.story.get('pipeline',{}).get('mode')=='cheapest':
            raise ValueError('Selected pipeline exceeds the accepted channel baseline; review the candidate comparison and budget. No hidden fallback applied.')
        if channel.budget.economy_policy=='approved_fallbacks':
            allowed={'image_provider','image_model','animation_provider','animation_model','tts_provider','tts_model','text_provider','text_model','voice'}
            options=[]
            from .models import StoryConfig
            for fallback in channel.budget.approved_fallbacks:
                changes=fallback.get('changes',{})
                if not changes or set(changes)-allowed:continue
                candidate=production.model_copy(deep=True)
                try:
                    candidate_value=production.story|changes
                    candidate_value['pipeline']={**candidate_value.get('pipeline',{}),'profile_id':'P6','template_id':None,'template_version':None,'snapshot':None}
                    candidate.story=StoryConfig.model_validate(candidate_value).model_dump()
                    price=self.test_estimate(channel.id,production=candidate,config_override=config_override,scheduled=scheduled,course=course)
                except (ValueError,RuntimeError):continue
                if price['within_budget'] and price['estimated_usd']<=ceiling:options.append((price['estimated_usd'],candidate,price,fallback.get('id','approved')))
            if options:
                _,candidate,price,ident=min(options,key=lambda item:item[0])
                if scheduled and price['requires_paid_approval'] and not baseline:raise ValueError('Accept a channel cost baseline before recurring paid production')
                from studio.pipelines import resolve_pipeline
                resolved,_=resolve_pipeline(candidate.story,self.data_dir)
                candidate.story=resolved.model_dump()
                candidate.story['pipeline']['snapshot']['approved_fallback_id']=ident
                return candidate,price,ident
        raise ValueError('Production forecast exceeds the channel budget/baseline or has unverified prices. Paused before paid requests; no quality, scene count or duration was reduced.')

    def active_episodes(self):
        with self.db() as db: return bool(db.execute("SELECT 1 FROM episodes WHERE state IN ('running','submitting') LIMIT 1").fetchone())

    def budget_summary(self,channel=None):
        month=datetime.now(UTC).strftime('%Y-%m')
        with self.db() as db:
            if channel: total=db.execute('SELECT COALESCE(SUM(amount),0) FROM budget WHERE month=? AND channel=?',(month,channel)).fetchone()[0]
            else: total=db.execute('SELECT COALESCE(SUM(amount),0) FROM budget WHERE month=?',(month,)).fetchone()[0]
        config=self.config(); cap=config.budget.monthly_limit_usd
        if channel:
            selected=next((c for c in config.channels if c.id==channel),None)
            if selected: cap=min(cap,selected.budget.monthly_limit_usd,selected.monthly_limit_usd if selected.monthly_limit_usd is not None else cap)
        return {'month':month,'timezone':'UTC','reserved_usd':round(total,6),'limit_usd':cap,'remaining_usd':max(0,round(cap-total,6)),'accounting':'conservative local reservations, not provider billing'}

    def reserve(self,amount:float,label:str,channel:str):
        if not math.isfinite(amount) or amount<0: raise ValueError('Budget reservation must be finite and nonnegative')
        config=self.config(); month=datetime.now(UTC).strftime('%Y-%m')
        selected=next((c for c in config.channels if c.id==channel),None)
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            if db.execute('SELECT 1 FROM budget WHERE label=?',(label,)).fetchone(): return
            total=db.execute('SELECT COALESCE(SUM(amount),0) FROM budget WHERE month=?',(month,)).fetchone()[0]
            own=db.execute('SELECT COALESCE(SUM(amount),0) FROM budget WHERE month=? AND channel=?',(month,channel)).fetchone()[0]
            if total+amount>config.budget.monthly_limit_usd+1e-9: raise ValueError('Monthly AutoTube budget exhausted; reserved requests remain counted after network failures')
            if selected:
                from zoneinfo import ZoneInfo
                local=datetime.now(ZoneInfo(selected.timezone)); day_start=local.replace(hour=0,minute=0,second=0,microsecond=0).astimezone(UTC).isoformat(timespec='seconds')
                month_start=local.replace(day=1,hour=0,minute=0,second=0,microsecond=0).astimezone(UTC).isoformat(timespec='seconds')
                daily=db.execute('SELECT COALESCE(SUM(amount),0) FROM budget WHERE channel=? AND created>=?',(channel,day_start)).fetchone()[0]
                own=db.execute('SELECT COALESCE(SUM(amount),0) FROM budget WHERE channel=? AND created>=?',(channel,month_start)).fetchone()[0]
                cap=min(selected.budget.monthly_limit_usd,selected.monthly_limit_usd if selected.monthly_limit_usd is not None else float('inf'))
                if own+amount>cap+1e-9: raise ValueError('Monthly channel budget exhausted')
                if daily+amount>selected.budget.daily_limit_usd+1e-9: raise ValueError('Daily channel budget exhausted')
            db.execute('INSERT INTO budget(month,channel,amount,label,created) VALUES(?,?,?,?,?)',(month,channel,amount,label,now_iso()))

    def _insert_episode(self,channel,slot,kind,config,production,*,payload=None,course_override=None,expected_candidate=None):
        with self.db() as db:
            existing=db.execute('SELECT * FROM episodes WHERE channel=? AND slot=?',(channel,slot)).fetchone()
        if expected_candidate is None and existing and (existing['state'] not in {'queued','superseded'} or existing['job_id'] is not None or existing['attempts']>0 or existing['started_at']):
            return dict(existing)
        ident=uuid.uuid4().hex
        production=self._output_production(production,kind)
        if production.format in {'story','faceless'} and production.story.get('visual_references'):
            from studio.store import Store
            from studio.visual_references import snapshot_reference_bindings
            production=production.model_copy(deep=True)
            production.story['visual_references']=snapshot_reference_bindings(production.story['visual_references'],Store(self.data_dir).asset)
        selected=next((c for c in config.channels if c.id==channel),None)
        if selected:production=self._language_production(selected,production)
        course=self.courses.state(channel)['active'] if selected else None
        if course_override is not None:
            if not slot.startswith('test:') or course_override.get('channel')!=channel:
                raise ValueError('An unapproved course snapshot is allowed only in a nonpublishing test for its own channel')
            course=course_override
        policy='never' if slot.startswith(('demo:','manual:','test:')) else 'scheduled'
        frozen_config=config.model_dump()
        if selected:
            frozen_config['channels']=[selected.model_dump()]
            frozen_config['scheduler']['active_channel_ids']=[channel] if channel in frozen_config['scheduler']['active_channel_ids'] else []
        snapshot={'config':frozen_config,'production':production.model_dump(),'publish_policy':policy,'course':course,'channel_profile':selected.model_dump() if selected else None}
        if selected:
            from studio.network_profiles import NetworkProfileService
            snapshot['network_profile']=NetworkProfileService(self.data_dir).snapshot(selected.network_profile_id,selected.network_profile_version)
        with self.db() as db:
            if expected_candidate is not None:
                db.execute('BEGIN IMMEDIATE')
                candidate_id,version,settings_json=expected_candidate
                row=db.execute("SELECT id FROM courses WHERE id=? AND channel=? AND version=? AND state='candidate'",(candidate_id,channel,version)).fetchone()
                current_settings=db.execute("SELECT value FROM settings WHERE key='config'").fetchone()[0]
                if not row or current_settings!=settings_json:
                    raise ValueError('Candidate or production changed; calculate a new candidate estimate before starting')
            db.execute('INSERT OR IGNORE INTO episodes(id,channel,slot,kind,format,state,config,payload,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)',(ident,channel,slot,kind,production.format,'queued',json.dumps(snapshot,ensure_ascii=False),json.dumps(payload) if payload else None,now_iso(),now_iso()))
            # Future calendar entries have not incurred work yet. Refresh those
            # on the next tick; a started/retried job always retains its snapshot.
            db.execute("UPDATE episodes SET kind=?,format=?,config=?,payload=?,state='queued',updated=? WHERE channel=? AND slot=? AND state IN ('queued','superseded') AND job_id IS NULL AND attempts=0 AND started_at IS NULL",(kind,production.format,json.dumps(snapshot,ensure_ascii=False),json.dumps(payload) if payload else None,now_iso(),channel,slot))
            row=db.execute('SELECT * FROM episodes WHERE channel=? AND slot=?',(channel,slot)).fetchone()
        return dict(row)

    def episode(self,ident):
        with self.db() as db: row=db.execute('SELECT * FROM episodes WHERE id=?',(ident,)).fetchone()
        if not row: raise ValueError('AutoTube episode was not found')
        return dict(row)

    def _update(self,ident,**fields):
        allowed={'state','job_id','attempts','topic','content_hash','payload','metadata','video_id','error','slot','next_attempt_at','started_at'}
        if set(fields)-allowed: raise ValueError('Unsupported episode fields')
        fields['updated']=now_iso()
        with self.db() as db: db.execute('UPDATE episodes SET '+','.join(key+'=?' for key in fields)+' WHERE id=?',(*fields.values(),ident))

    def _story(self,production,*,demo=False,kind='short',global_config=None):
        from .models import StoryConfig
        from .story import demo_config
        if demo:
            story=demo_config()
            if kind=='long': story=story.model_copy(update={'orientation':'landscape'})
            elif kind=='short': story=story.model_copy(update={'orientation':'portrait'})
            return story
        story=production.story_settings()
        lower=story.target_duration_seconds-story.duration_tolerance_seconds if story.duration_mode=='exact' else story.duration_min_seconds if story.duration_mode=='range' else production.target_duration_seconds
        if lower<production.target_duration_seconds:
            raise ValueError('Дополнительный точный режим/диапазон Story допускает выпуск короче минимума канала. Согласуйте настройки длительности; текст и режим не изменены автоматически.')
        updates={'output_resolution':story.output_resolution,'orientation':story.orientation,'mode':'faceless' if production.format=='faceless' else 'story'}
        if updates['output_resolution']=='360p': raise ValueError('Story export starts at 480p')
        if production.master_prompt and not story.script_text and not story.idea:
            updates.update(input_mode='idea',idea=production.master_prompt)
        return StoryConfig.model_validate(story.model_dump()|updates)

    def _payload(self,episode):
        if episode.get('payload'): return json.loads(episode['payload'])
        frozen=json.loads(episode['config']); config=AutoTubeConfig.model_validate(frozen['config']); production=Production.model_validate(frozen['production'])
        from .workflows import Workflow
        from .config import effective_llm_config
        course=frozen.get('course')
        original_instruction=production.master_prompt
        if course:
            profile=course['profile']
            production=production.model_copy(update={'master_prompt':json.dumps({'approved_channel_course':profile,'episode_instruction':production.master_prompt},ensure_ascii=False)})
        elif production.mode=='niche':
            raise ValueError('Approve a channel course before automatic niche production')
        selected=next((c for c in config.channels if c.id==episode['channel']),None)
        if course and production.format in {'story','faceless'} and production.mode!='sources' and config.mode=='live':
            from studio.creative_policies import apply_approved_course
            production=production.model_copy(deep=True)
            production.story=apply_approved_course(self._story(production),course,language=selected.language if selected else None,
                scheduled=frozen.get('publish_policy')=='scheduled',instruction=original_instruction).model_dump()
        if config.mode=='live' and selected:
            # The frozen course was applied above. Never re-read today's active
            # course or wrap its instruction again while estimating a retry.
            production,preflight,fallback=self._economy_preflight(selected,production,scheduled=frozen.get('publish_policy')=='scheduled',config_override=config,kind=episode['kind'],course=None)
            if preflight['requires_paid_approval'] and (not config.budget.paid_operations_approved or not self.config().budget.paid_operations_approved):raise ValueError('Paid operations are not approved; no request sent')
            # Freeze the selected stages before the first editorial/provider request.
            # A technical retry reuses this choice while current caps still apply.
            frozen['production']=production.model_dump()
            with self.db() as db:db.execute('UPDATE episodes SET config=? WHERE id=?',(json.dumps(frozen,ensure_ascii=False),episode['id']))
            if fallback:
                from studio.runtime import atomic_json
                atomic_json(self.directory/'episodes'/episode['id']/'economy_selection.json',{'approved_fallback_id':fallback,'estimate':preflight,'original_settings_preserved':{'resolution':production.resolution,'target_duration_seconds':production.target_duration_seconds}})
        workflow=Workflow(self,episode,config,production)
        if production.format in {'story','faceless'} and production.mode!='sources' or config.mode=='demo':
            story=self._story(production,demo=config.mode=='demo',kind=episode['kind'],global_config=config)
            selected=next((c for c in config.channels if c.id==episode['channel']),None)
            if selected: story=story.model_copy(update={'max_video_budget_usd':min(story.max_video_budget_usd,selected.budget.hard_per_video_usd)})
            if course:
                from studio.creative_policies import apply_approved_course
                story=apply_approved_course(story,course,language=selected.language if selected else None)
            story=story.model_copy(update={'channel_id':episode['channel'],'episode_id':episode['id']})
            if course and frozen.get('publish_policy')=='scheduled':
                if story.image_provider=='demo' or story.animation_provider=='demo':raise ValueError('Automatic production requires real image/animation providers; use Free Demo for procedural fixtures')
                from studio.creative_policies import apply_approved_course
                story=apply_approved_course(story,course,language=selected.language if selected else None,scheduled=True,instruction=original_instruction)
            if config.mode=='live':
                if (not story.script_text or story.input_mode=='idea') and effective_llm_config(config,'writer').model:
                    if not production.master_prompt: production.master_prompt=story.idea
                    script,narration=workflow.generated_script()
                    if len(script.scenes)!=story.generation_count:
                        raise ValueError('Generated story does not match the selected scene count; no visual generation was started')
                    blocks=[{'block_id':f'scene-{index+1:03d}','text':scene.narration,'heading':scene.heading,'visual_prompt':scene.visual_query,'motion_prompt':scene.motion_prompt} for index,scene in enumerate(script.scenes)]
                    story=type(story).model_validate(story.model_dump()|{'input_mode':'script','script_source':'generated','script_text':narration,'adapt_script':False,'title':script.title,'story_blocks':blocks})
                elif story.script_text:
                    claim_scenes=[{'narration':block.text,'heading':block.heading} for block in story.story_blocks] if story.story_blocks else None
                    workflow.review(story.script_text,scenes=claim_scenes)
                from studio.cloud import budget_summary
                editorial_cost=budget_summary(self.data_dir,'autotube:'+episode['id'])['total_accounted_usd']
                publisher=effective_llm_config(config,'publisher')
                from .agents import role_reservation
                binding_path=workflow.directory/'factual-render-binding.json'
                legacy_factual=not production.fiction and binding_path.exists() and json.loads(binding_path.read_text(encoding='utf-8')).get('version',1)==1
                future_reserve=role_reservation(config,'publisher',self.data_dir) if publisher.model and not legacy_factual else 0
                if not production.fiction:
                    future_reserve+=sum(role_reservation(config,role,self.data_dir) for role in ('researcher','quality'))
                remaining=story.max_video_budget_usd-editorial_cost-future_reserve
                if remaining<0:raise ValueError('Story budget cannot cover original editorial work and the quoted final review/metadata roles')
                story=story.model_copy(update={'max_video_budget_usd':remaining})
            from .story import estimate_story
            estimate=estimate_story(story,data_dir=self.data_dir)
            total=float(estimate.get('total',estimate.get('total_usd',0)))
            if total and not config.budget.paid_operations_approved: raise ValueError('Paid AutoTube operations require explicit approval in Production')
            if selected and total>selected.budget.hard_per_video_usd:raise ValueError('Channel per-video hard cap exceeded')
            if estimate.get('within_budget') is False: raise ValueError('Story estimate exceeds the budget or has unverified required prices')
            if total: self.reserve(total,'episode:'+episode['id'],episode['channel'])
            if story.pipeline.snapshot:
                from studio.pipelines import validate_pipeline_snapshot
                issues=validate_pipeline_snapshot(story)
                if issues:raise ValueError(' '.join(issues))
            from studio.creative_policies import resolve_creative
            story=resolve_creative(story)
            execution={'pipeline_frozen':bool(story.pipeline.snapshot)}
            if config.mode=='live' and not production.fiction:
                from .factual_spoken import render_binding
                execution['factual_review']=render_binding(workflow,story)
            return {'mode':'story','kind':'automatic','config':story.model_dump(),'execution_context':execution}
        from studio.models import ProjectConfig
        if production.format in {'edits','autocut','general'} or production.mode=='sources':
            self._freeze_assets(episode,production)
            if not production.source_asset_ids: raise ValueError('Select source videos in the media library')
            if config.publishing.enabled and not production.rights_confirmed: raise ValueError('Confirm rights to the selected source materials before enabling publication')
            base=production.project_config.copy()
            base.update(mode=production.format,resolution=2160 if production.resolution=='4K' else int(production.resolution.rstrip('p')),format={'horizontal':'16:9','vertical':'9:16','square':'1:1'}[production.aspect_ratio])
            film_pipeline=production.format in {'edits','autocut'}
            if production.format=='edits':
                edits=base.get('edits',{})
                maximum=edits.get('max_duration') or 14400
                if maximum<production.target_duration_seconds:
                    raise ValueError('The explicit Edits maximum is shorter than the channel minimum; review these duration settings before rendering.')
                base['edits']={**edits,'target_duration':None,
                    'min_duration':production.target_duration_seconds,'max_duration':maximum,'duration_priority':'completion'}
                base['automation']={**base.get('automation',{}),'target_duration':production.target_duration_seconds}
            semantic=bool(effective_llm_config(config,'director').model) and not film_pipeline
            if not base.get('clips'):base['clips']=self._select_sources(episode,production,all_available=semantic or film_pipeline,reserve=not semantic and not film_pipeline)
            elif not semantic and not film_pipeline:self._reserve_source_clips(episode,base['clips'])
            if any(clip['asset_id'] not in production.source_asset_ids for clip in base['clips']): raise ValueError('The editing plan references assets outside the selected sources')
            if production.music_asset_id: base['music_id']=production.music_asset_id
            if production.subtitles and not base.get('subtitles',{}).get('enabled'):
                if production.transcript_asset_ids: base['subtitles']={'enabled':True,'source':'file','asset_id':production.transcript_asset_ids[0],'cue_timing':'source','cue_asset_id':production.source_asset_ids[0]}
                elif production.transcription.enabled:
                    # The ASR adapter checks verified transcript cache before
                    # requiring weights/runtime; exports never download models.
                    model_path=self.data_dir/'models'/'asr'/production.transcription.model
                    base['subtitles']={'enabled':True,'source':'asr','language':production.transcription.language,'cue_timing':'source','model_path':str(model_path)}
                else: raise ValueError('Captions need an imported SRT/ASS or local ASR. Configure transcription or disable subtitles.')
            if production.kind=='reaction':
                if len(production.source_asset_ids)!=1 or not production.reaction_asset_id: raise ValueError('Reaction requires one main video and an authentic reaction recording')
                base['banners']={'template':'reaction','webcam_id':production.reaction_asset_id,'webcam_offset':production.reaction_offset_seconds,'audio_source':production.reaction_audio_source}
            if semantic:
                base=workflow.source_plan(base)
                self._reserve_source_clips(episode,base['clips'])
            elif config.editorial_review.enabled: raise ValueError('Editorial source review requires a configured LLM and imported source transcripts')
            model=ProjectConfig.model_validate(base)
            if not film_pipeline:
                from studio.timeline import build_timeline
                timeline=build_timeline(model,self._source_assets().get)
                if timeline.final_duration+1e-6<production.target_duration_seconds:
                    raise ValueError('Selected complete source material is shorter than the minimum after speed and transitions. Add source material or lower the minimum; no padding was added.')
            # Nonfilm clips were already selected and validated above. Running
            # the automatic planner again would truncate them to its old target.
            return {'mode':production.format,'kind':'autocut' if production.format=='autocut' else 'automatic' if film_pipeline else 'export','config':model.model_dump()}
        if production.format=='faceless' and production.project_config:
            base=production.project_config|{'mode':'faceless'}
            if effective_llm_config(config,'writer').model and not base.get('faceless',{}).get('script'):
                script,narration=workflow.generated_script()
                base['faceless']=base.get('faceless',{})|{'script':narration,'script_mode':'manual'}
            model=ProjectConfig.model_validate(base)
            return {'mode':'faceless','kind':'automatic','config':model.model_dump()}
        raise ValueError('This workflow needs a configured editing project or source materials. Story supports a script or a paid generated idea.')

    def _freeze_assets(self,episode,production):
        from studio.store import Store
        from .publisher import file_hash
        from studio.runtime import atomic_json
        path=self.directory/'episodes'/episode['id']/'production.json'
        if path.exists():
            self._verify_sources(episode)
            return
        store=Store(self.data_dir)
        ids=list(dict.fromkeys(production.source_asset_ids+production.transcript_asset_ids+[value for value in (production.music_asset_id,production.reaction_asset_id) if value]))
        assets=[]
        for ident in ids:
            asset=store.asset(ident)
            if file_hash(Path(asset['path']))!=asset['hash']: raise ValueError('Source bytes changed since import; re-import the material before production')
            assets.append({'asset_id':ident,'name':asset['name'],'sha256':asset['hash'],'category':asset['category'],'metadata':asset['metadata']})
        atomic_json(path,{'settings':json.loads(episode['config']),'assets':assets})

    def _source_assets(self):
        return {asset['id']:asset for asset in (self.list_assets() if self.list_assets else [])}

    def _select_sources(self,episode,production,*,all_available=False,reserve=True):
        assets=self._source_assets(); clips=[]; remaining=sum(float(assets.get(ident,{}).get('metadata',{}).get('duration',0)) for ident in production.source_asset_ids) if all_available else production.target_duration_seconds
        seen_hashes=set()
        for ident in production.source_asset_ids:
            asset=assets.get(ident)
            if not asset: raise ValueError('Source asset is no longer available: '+ident)
            if asset['hash'] in seen_hashes: continue
            seen_hashes.add(asset['hash'])
            duration=float(asset.get('metadata',{}).get('duration',0))
            if duration<=0: raise ValueError('Source has no measured video duration')
            lower=0.; upper=duration
            if production.kind=='reaction':
                reaction=assets.get(production.reaction_asset_id)
                if not reaction: raise ValueError('Authentic reaction recording is unavailable')
                lower=max(0.,-production.reaction_offset_seconds)
                upper=min(duration,float(reaction.get('metadata',{}).get('duration',0))-production.reaction_offset_seconds)
            with self.db() as db:
                reuse=(json.loads(episode['config']).get('channel_profile') or {}).get('media_reuse_policy')=='allow_reviewed_reuse'
                occupied=[] if reuse else [(row[0],row[1]) for row in db.execute('SELECT start,end FROM source_intervals WHERE channel=? AND asset_hash=? AND episode<>? ORDER BY start',(episode['channel'],asset['hash'],episode['id']))]
            ranges=[(lower,upper)] if upper>lower else []
            for used_start,used_end in occupied:
                replacement=[]
                for begin,end in ranges:
                    if used_end<=begin or used_start>=end: replacement.append((begin,end)); continue
                    if begin<used_start: replacement.append((begin,used_start))
                    if used_end<end: replacement.append((used_end,end))
                ranges=replacement
            for begin,end in ranges:
                # A minimum is not a cut point. Keep the complete available
                # interval, including its ending, even when it exceeds it.
                length=end-begin
                if length<=.05: continue
                clips.append({'asset_id':ident,'start':begin,'end':begin+length,'speed':1})
                remaining-=length
                if remaining<=1e-6: break
            if remaining<=1e-6: break
        if not all_available and remaining>1e-6:
            raise ValueError('Not enough unused source material for the minimum duration. Add new videos or lower the minimum; no repeated material or filler was added.')
        if not clips: raise ValueError('No unused source material remains; add new videos')
        if reserve: self._reserve_source_clips(episode,clips)
        return clips

    def _reserve_source_clips(self,episode,clips):
        assets=self._source_assets(); provenance=[]; selected=[]
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            for clip in clips:
                asset=assets.get(clip['asset_id'])
                if not asset: raise ValueError('Source asset was removed')
                start=float(clip.get('start',0)); end=float(clip.get('end') or asset.get('metadata',{}).get('duration',0))
                if not 0<=start<end<=float(asset.get('metadata',{}).get('duration',0))+.01: raise ValueError('Source clip lies outside the measured recording')
                if any(digest==asset['hash'] and min(stop,end)>max(begin,start) for digest,begin,stop in selected): raise ValueError('A source interval is repeated inside this episode')
                selected.append((asset['hash'],start,end))
                other=db.execute('SELECT 1 FROM source_intervals WHERE channel=? AND asset_hash=? AND episode<>? AND start<? AND end>? LIMIT 1',(episode['channel'],asset['hash'],episode['id'],end,start)).fetchone()
                reuse=(json.loads(episode['config']).get('channel_profile') or {}).get('media_reuse_policy')=='allow_reviewed_reuse'
                if other and not reuse: raise ValueError('Selected source interval is reserved by another channel episode; choose unused material')
                db.execute('INSERT OR IGNORE INTO source_intervals VALUES(?,?,?,?,?)',(episode['id'],episode['channel'],asset['hash'],start,end))
                provenance.append({'asset_id':asset['id'],'sha256':asset['hash'],'metadata':asset.get('metadata',{}),'start':start,'end':end})
        from studio.runtime import atomic_json
        plan_path=self.directory/'episodes'/episode['id']/'source_plan.json'
        existing=json.loads(plan_path.read_text(encoding='utf-8')) if plan_path.exists() else {'selection':'chronological unused source intervals; no claim of semantic AI selection'}
        atomic_json(plan_path,existing|{'clips':clips,'provenance':provenance})

    def _dispatch(self,episode):
        if episode['channel'] in self.setting('retired_channel_ids',[]):
            raise ValueError('Профиль канала удалён; новые задания для него отключены.')
        try:
            self._update(episode['id'],state='running',attempts=episode['attempts']+1,error=None,
                         started_at=episode.get('started_at') or now_iso(),next_attempt_at=0)
            payload=self._payload(episode)
            frozen=json.loads(episode['config']); channel=frozen.get('channel_profile')
            if channel:
                payload['execution_context']={**payload.get('execution_context',{}),'channel_id':channel['id'],'autotube_episode_id':episode['id'],'media_reuse_policy':channel.get('media_reuse_policy','unused_intervals'),'channel_daily_limit_usd':channel['budget']['daily_limit_usd'],'channel_monthly_limit_usd':channel['budget']['monthly_limit_usd'],'channel_timezone':channel['timezone'],'workspace_monthly_limit_usd':frozen['config']['budget']['monthly_limit_usd'],'course_snapshot':frozen.get('course'),'network_snapshot':frozen.get('network_profile'),'publish_policy':frozen.get('publish_policy','never')}
            self._verify_sources(episode)
            self._update(episode['id'],state='submitting',payload=json.dumps(payload),attempts=episode['attempts']+1,error=None)
            job=self.enqueue(payload|{'external_id':'autotube:'+episode['id']})
            self._update(episode['id'],state='running',job_id=job['id'])
            self.log('Episode '+episode['id'][:8]+' sent to shared render worker')
            return dict(job,episode_id=episode['id'])
        except ProviderDeferred as exc:
            self._update(episode['id'],state='waiting_quota',attempts=episode['attempts'],
                         next_attempt_at=exc.retry_at,error=str(exc))
            self.log('Episode '+episode['id'][:8]+' waits for its selected provider/account quota')
            return {'id':episode['id'],'episode_id':episode['id'],'job_id':None,
                    'status':'waiting_quota','next_attempt_at':exc.retry_at,'error':str(exc)}
        except Exception as exc:
            self._update(episode['id'],state='blocked',error=str(exc)); self.log(str(exc),'error'); raise

    def demo(self,kind='short',story_config=None):
        from .models import StoryConfig
        config=self.config().model_copy(deep=True)
        config.publishing.enabled=False; config.mode='demo'
        story=StoryConfig.model_validate(story_config) if story_config else self._story(config.production,demo=True,kind=kind)
        if story.animation_provider!='demo' or story.image_provider!='demo' or story.tts_provider!='local' or story.input_mode!='script' or story.adapt_script:
            raise ValueError('Free demo only uses a provided script, procedural local animation and offline speech')
        config.production.story=story.model_dump()
        payload={'mode':'story','kind':'automatic','config':story.model_dump()}
        episode=self._insert_episode('demo','demo:'+uuid.uuid4().hex,kind,config,config.production,payload=payload)
        return self._dispatch(episode)

    def start_story(self,channel_id=None,story_config=None):
        if isinstance(story_config,dict) and story_config.get('generation_policy')=='cache_only':
            raise ValueError('Пересборка только из готовых материалов пока доступна во вкладке Story. AutoTube не запускал редакционные запросы или новое задание.')
        config=self.config(); selected_id=channel_id or (config.channels[0].id if config.channels else None)
        channel=next((c for c in config.channels if c.id==selected_id),None)
        if not channel: raise ValueError('Создайте локальный профиль канала перед запуском выпуска.')
        config,channel=self.channel_config(channel.id,config)
        production=config.production.model_copy(deep=True)
        if story_config is not None:
            from .models import StoryConfig
            from studio.creative_policies import inherit_profile
            story=inherit_profile(self._story(production),StoryConfig.model_validate(story_config),source='episode_override')
            production.story=story.model_dump(); production.resolution=story.output_resolution; production.aspect_ratio={'landscape':'horizontal','portrait':'vertical','square':'square'}[story.orientation]
            if story.duration_mode=='minimum':production.target_duration_seconds=story.duration_min_seconds
        production.format='story'
        # One-off Story is local output, irrespective of the channel publishing setting.
        config=config.model_copy(deep=True); config.publishing.enabled=False
        if story_config: config.mode='live'
        episode=self._insert_episode(channel.id,'manual:'+uuid.uuid4().hex,'custom',config,production)
        return self._dispatch(episode)

    def reconcile(self):
        with self.db() as db: episodes=[dict(row) for row in db.execute("SELECT * FROM episodes WHERE job_id IS NOT NULL AND state IN ('running','queued')")]
        for episode in episodes:
            try: job=self.get_job(episode['job_id'])
            except (ValueError,KeyError,LookupError): job=None
            if not job:
                self._update(episode['id'],state='blocked',error='Shared worker job is missing; restore its checkpoint'); continue
            state=job.get('status')
            if state in {'completed','succeeded','success','done'}:
                try:
                    path=canonical_video_path(self.data_dir/'jobs'/job['id'],job.get('result') or {})
                    from studio.media import probe
                    measured=probe(path)
                    if not measured.get('duration') or not measured.get('has_audio'): raise ValueError('Rendered episode has no measured duration or audio')
                    job_dir=path.parent
                    timeline_path=self.data_dir/'jobs'/job['id']/'timeline.json'
                    timeline=json.loads(timeline_path.read_text(encoding='utf-8')) if timeline_path.exists() else {}
                    scenes=timeline.get('scene_timings',timeline.get('scenes',timeline.get('spans',[]))) if isinstance(timeline,dict) else timeline
                    scenes=[dict(scene,start=scene.get('render_start',scene.get('out_in',scene.get('output_start',scene.get('start',0))))) for scene in scenes]
                    saved_path=self.data_dir/'jobs'/job['id']/'metadata.json'
                    saved=json.loads(saved_path.read_text(encoding='utf-8')) if saved_path.is_file() and job.get('mode')=='story' else {}
                    legacy_language=job.get('config',{}).get('language',json.loads(episode['config'])['config'].get('language','ru'))
                    # Localized labels already belong to the reviewed Story words.
                    if saved.get('chapters'):
                        headings={round(float(item['start']),3):item['title'] for item in saved['chapters'] if isinstance(item,dict) and 'start' in item and 'title' in item}
                        scenes=[dict(scene,heading=headings.get(round(float(scene.get('start',0)),3),scene.get('heading',''))) for scene in scenes]
                    strict=not json.loads(episode['config'])['production'].get('fiction',True)
                    metadata=prepare_metadata(scene_timings=scenes,duration=measured['duration'],kind=episode['kind'],title=saved.get('title') or job.get('config',{}).get('title',''),language=saved.get('language') or legacy_language,
                                              tags=saved.get('tags'),description=saved.get('description',''),attributions=saved.get('attributions'),strict=strict)
                    if saved.get('audio_language'):metadata['audio_language']=saved['audio_language']
                    if saved.get('hashtags'):metadata['hashtags']=saved['hashtags']
                    from studio.runtime import atomic_json
                    atomic_json(self.directory/'episodes'/episode['id']/'metadata.json',metadata)
                    from .publisher import file_hash
                    digest=file_hash(path)
                    self._update(episode['id'],state='ready',metadata=json.dumps(metadata,ensure_ascii=False),topic=metadata['title'],content_hash=None if episode['channel']=='demo' else digest,error=None)
                except sqlite3.IntegrityError:
                    self._update(episode['id'],state='blocked',error='An identical video already exists in this channel; create a new episode')
                except Exception as exc: self._update(episode['id'],state='failed',error=str(exc))
            elif state in {'failed','cancelled','interrupted','partial','blocked'}:
                self._update(episode['id'],state='failed' if state=='failed' else 'blocked',error=job.get('error') or f'Render worker: {state}')

    def doctor(self):
        config=self.config(); checks=[]; warnings=[]
        from studio.runtime import ffmpeg,ffprobe
        for name,fn in [('ffmpeg',ffmpeg),('ffprobe',ffprobe)]:
            try: fn(); checks.append({'name':name,'ok':True,'detail':'Executable found'})
            except Exception as exc: checks.append({'name':name,'ok':False,'detail':str(exc)})
        preflights={}
        for channel in config.channels:
            if not channel.enabled: continue
            effective,channel=self.channel_config(channel.id,config)
            production=effective.production
            from .factual import factual_readiness
            factual=factual_readiness(production,effective.editorial_review,data_dir=self.data_dir)
            checks.append({'name':channel.id+':factual_readiness','ok':factual['ready'],'detail':factual})
            if effective.editorial_review.enabled:
                from .agents import secret_present
                from .config import effective_llm_config
                checks.append({'name':channel.id+':editorial_review','ok':(production.factual.source_mode=='provided' or secret_present('tavily')) and all(bool(effective_llm_config(effective,role).model) and (effective_llm_config(effective,role).provider=='local_model' or effective.budget.paid_operations_approved) for role in ('researcher','quality')),'detail':'Enabled review requires supplied snapshots or Tavily, researcher/quality models and paid approval for remote roles; no request sent'})
            if production.format in {'story','faceless'}:
                try:
                    from .story import preflight_story
                    story=self._story(production,global_config=effective).model_copy(update={'mode':production.format,'language':channel.language})
                    from .config import ROLES,effective_llm_config
                    writer=effective_llm_config(effective,'writer')
                    use_autotube_writer=bool(writer.model) and (not story.script_text or story.input_mode=='idea')
                    local_profile_selected=any(effective_llm_config(effective,role).provider=='local_model' for role in ROLES)
                    if local_profile_selected:
                        from studio.pipelines import assess_pipeline
                        quote=self.test_estimate(channel.id,production=production,config_override=effective,_pipeline_resolved=True)
                        facts=assess_pipeline(story,self.data_dir,quote=quote,prepared_text_profile=writer if use_autotube_writer else None,probe_runtime=True,prepared_text_paid_approved=effective.budget.paid_operations_approved)
                        estimate=quote['story']
                        flight={'ok':facts['admissible'],'errors':facts['reasons']+facts['unknowns'],'warnings':[],'estimate':estimate}
                    else:
                        key=story.model_dump_json()
                        if key not in preflights:preflights[key]=preflight_story(story,data_dir=self.data_dir)
                        flight=preflights[key];estimate=flight['estimate']
                    checks.append({'name':channel.id+':'+production.format,'ok':flight['ok'],'detail':json.dumps(flight['errors'],ensure_ascii=False) if flight['errors'] else 'Configured Story stages are ready; no generation performed','text_provider':writer.provider if local_profile_selected and use_autotube_writer else story.resolved_text_provider(),'requires_keys':estimate.get('requires_keys',[])})
                    checks.append({'name':channel.id+':story_budget','ok':bool(estimate.get('within_budget',False)) and float(estimate.get('total',0))<=channel.budget.hard_per_video_usd,'detail':json.dumps(estimate.get('warnings',[]),ensure_ascii=False)})
                    warnings.extend(channel.id+': '+value for value in flight['warnings'])
                    if estimate.get('requires_keys'):
                        checks.append({'name':channel.id+':paid_approval','ok':effective.budget.paid_operations_approved and story.paid_generation_approved,'detail':'Explicit project and workspace approval are required for selected paid stages'})
                except Exception as exc: checks.append({'name':channel.id+':'+production.format,'ok':False,'detail':str(exc)})
            if effective.publishing.enabled:
                try:connected=bool(channel.youtube_channel_id) and self.publisher_for(channel).connected(channel.id,channel.youtube_channel_id)
                except (ValueError,RuntimeError) as exc:
                    checks.append({'name':channel.id+':publishing_network','ok':False,'detail':str(exc)});connected=False
                checks.append({'name':channel.id+':youtube','ok':connected,'detail':'OAuth must match the selected channel; no upload performed'})
                if production.mode=='sources': checks.append({'name':channel.id+':rights','ok':production.rights_confirmed,'detail':'Source publishing rights confirmation'})
        warnings.append('Readiness checks do not verify a paid provider request, Windows launch or a live YouTube upload.')
        return {'ok':all(item['ok'] for item in checks),'checks':checks,'warnings':warnings}

    def _prepare_automatic_courses(self,config):
        """Bootstrap only explicitly trusted automatic direction; never replace an active course."""
        for channel in config.channels:
            if not (channel.enabled and channel.operating_mode=='autotube' and channel.scheduler_enabled
                    and channel.id in config.scheduler.active_channel_ids and not channel.pause_reason):
                continue
            if channel.active_course_id or channel.niche.mode!='auto':continue
            if channel.niche.require_initial_approval or not channel.niche.trust_auto_selection:continue
            try:
                state=self.courses.state(channel.id)
                if state['active']:continue
                if state['candidate']:
                    candidate=state['candidate']
                    self.courses.approve(channel.id,candidate['id'],candidate['version'],approval='explicit_trust_auto_selection')
                else:
                    method=getattr(channel.niche,'proposal_method','local')
                    if method=='api':
                        from .niche_research import NicheResearch
                        NicheResearch(self).ensure_automatic(channel.id)
                    self.courses.propose(channel.id,method=method)
            except (ValueError,RuntimeError) as exc:
                self.log('Automatic course preparation for '+channel.id+': '+str(exc),'error')
        return self.config()

    def start(self):
        config=self._prepare_automatic_courses(self.config())
        eligible=[c for c in config.channels if self.channel_eligible(c,config)['eligible']]
        if not eligible:raise ValueError('Select an active group, approve its channel courses and enable AutoTube scheduling for at least one channel')
        from studio.runtime import ffmpeg,ffprobe
        ffmpeg();ffprobe()
        self.set_setting('running',True); self.set_setting('run_id',uuid.uuid4().hex); self._wake.set(); self.log('AutoTube started for '+str(len(eligible))+' eligible channels. Keep the computer and application running.')
        return self.status()

    def stop(self):
        self.set_setting('running',False); self.log('Scheduling stopped. The current render is allowed to finish; its files and checkpoints are preserved.'); self._wake.set()
        return self.status()

    def start_scheduler_thread(self):
        if self._thread and self._thread.is_alive(): return
        self._shutdown.clear()
        if self.config().scheduler.auto_start or self.setting('running'): self.set_setting('running',True)
        else: self.set_setting('running',False)
        self._thread=threading.Thread(target=self._loop,name='felinema-autotube-scheduler',daemon=True); self._thread.start()

    def close(self):
        self._shutdown.set(); self._wake.set()
        if self._thread:
            self._thread.join(timeout=2)
            if self._thread.is_alive():return
        with self._mutex:publishers=[*self._publishers.values(),self.publisher]
        for publisher in publishers:publisher.client.close()

    def _loop(self):
        while not self._shutdown.is_set():
            try: self.tick()
            except Exception as exc: self.log(str(exc),'error')
            self._wake.wait(min(self.config().scheduler.poll_seconds,5)); self._wake.clear()

    def tick(self,now=None):
        with self._mutex,process_lock(self.directory/'scheduler.lock') as acquired:
            if not acquired:return
            self.reconcile();self._finish_metadata();self.set_setting('heartbeat',now_iso())
            now=now or datetime.now(UTC)
            running=bool(self.setting('running'))
            config=self._prepare_automatic_courses(self.config()) if running else self.config()
            eligible={c.id:c for c in config.channels if self.channel_eligible(c,config)['eligible']}
            resumed=self._resume_deferred(now,config,eligible if running else {})
            if not running:return
            with self.db() as db:
                from zoneinfo import ZoneInfo
                for row in db.execute("SELECT id,channel,error,updated FROM episodes WHERE state='blocked' AND (error LIKE 'Daily%budget exhausted%' OR error LIKE 'Monthly%budget exhausted%')").fetchall():
                    channel=eligible.get(row['channel'])
                    if not channel:continue
                    zone=ZoneInfo(channel.timezone);past=datetime.fromisoformat(row['updated']).astimezone(zone);current=now.astimezone(zone)
                    renewed=(past.date()!=current.date()) if row['error'].startswith('Daily') else (past.strftime('%Y-%m')!=current.strftime('%Y-%m'))
                    if renewed:db.execute("UPDATE episodes SET state='queued',error=NULL,attempts=MAX(0,attempts-1),updated=? WHERE id=?",(now_iso(),row['id']))
            for channel in eligible.values():
                effective,_=self.channel_config(channel.id,config);effective.mode='live'
                production=effective.production.model_copy(deep=True)
                slots=future_slots(channel,channel.timezone,now,config.scheduler.lookahead_days,config.scheduler.min_lead_minutes)
                window=channel.schedule_execution
                if window:
                    from zoneinfo import ZoneInfo
                    local=now.astimezone(ZoneInfo(channel.timezone));day=local.date().isoformat()
                    if local.strftime('%Y-%m')==window.scenario_month and (not window.start_date or day>=window.start_date) and (not window.stop_date or day<=window.stop_date):
                        slots += [{'slot':'test:scenario:'+window.scenario_id+':'+str(index),'kind':'custom'} for index in range(window.test_videos)]
                valid={item['slot'] for item in slots}
                with self.db() as db:
                    pending=db.execute("SELECT id,slot FROM episodes WHERE channel=? AND state='queued' AND attempts=0 AND job_id IS NULL AND started_at IS NULL",(channel.id,)).fetchall()
                    for row in pending:
                        if row['slot'] not in valid and not row['slot'].startswith(('manual:','demo:')):
                            db.execute("UPDATE episodes SET state='superseded',error='Calendar changed before production started',updated=? WHERE id=?",(now_iso(),row['id']))
                for slot in slots:
                    try:self._insert_episode(channel.id,slot['slot'],slot['kind'],effective,production)
                    except (ValueError,RuntimeError) as exc:
                        self.log('Channel '+channel.id+' cannot prepare its episode: '+str(exc),'error')
                        break
            self._recover_thumbnails(config,now)
            with self.db() as db:
                ready=[dict(row) for row in db.execute("SELECT * FROM episodes WHERE state IN ('ready','waiting_connection') AND next_attempt_at<=? ORDER BY slot",(now.timestamp(),))]
                active=[dict(row) for row in db.execute("SELECT * FROM episodes WHERE state IN ('running','submitting')")]
                queued=[dict(row) for row in db.execute("SELECT * FROM episodes WHERE state='queued' AND attempts<? ORDER BY CASE WHEN slot LIKE 'test:scenario:%' THEN 0 ELSE 1 END,slot",(config.scheduler.max_job_attempts,))]
            for episode in [e for e in ready if e['channel'] in eligible and json.loads(e['config']).get('publish_policy')=='scheduled'][:config.scheduler.max_uploads]:
                try:self._publish(episode,config,now)
                except UploadUncertain as exc:self._update(episode['id'],state='upload_uncertain',error=str(exc))
                except (NetworkProfileError,PublicationConnectionDeferred,httpx.HTTPError) as exc:self._wait_connection(episode,exc,config,now)
                except (PublicationBlocked,ValueError,RuntimeError) as exc:self._update(episode['id'],error=str(exc));self.log(str(exc),'error')
            capacity=max(0,min(4,config.scheduler.max_concurrent_renders)-len(active))
            if capacity==0:return
            occupied={e['channel'] for e in active}
            local_active=sum(json.loads(e['config'])['production'].get('story',{}).get('animation_provider')=='local' for e in active)
            candidates={}
            cooldown=self.setting('channel_cooldown',{})
            for episode in queued:
                channel=episode['channel']
                if channel not in eligible or channel in occupied or cooldown.get(channel,0)>now.timestamp():continue
                candidates.setdefault(channel,episode)
            # Persisted round robin: a prolific channel cannot starve the rest.
            last_served=self.setting('last_served',{})
            ordered=sorted(candidates,key=lambda channel:(last_served.get(channel,''),candidates[channel]['slot'],channel))
            dispatched=0
            for channel in ordered:
                if dispatched>=min(capacity,max(0,config.scheduler.max_jobs_per_tick-resumed)):break
                episode=candidates[channel]
                local=json.loads(episode['config'])['production'].get('story',{}).get('animation_provider')=='local'
                if local and local_active>=config.scheduler.max_local_model_jobs:continue
                last_served[channel]=now_iso();self.set_setting('last_served',last_served)
                try:
                    self._dispatch(episode);dispatched+=1
                    if local:local_active+=1
                except Exception:
                    cooldown[channel]=now.timestamp()+config.scheduler.retry_backoff_seconds
                    self.set_setting('channel_cooldown',cooldown)
                    continue

    def _resume_deferred(self,now,config,eligible):
        """Resume due work from the immutable episode snapshot without quota busy loops."""
        with self.db() as db:
            active=[dict(row) for row in db.execute("SELECT * FROM episodes WHERE state IN ('running','submitting')")]
            waiting=[dict(row) for row in db.execute("SELECT * FROM episodes WHERE state='waiting_quota' AND next_attempt_at<=? ORDER BY next_attempt_at,created",(now.timestamp(),))]
        capacity=max(0,min(4,config.scheduler.max_concurrent_renders)-len(active))
        occupied={item['channel'] for item in active}
        local_active=sum(json.loads(item['config'])['production'].get('story',{}).get('animation_provider')=='local' for item in active)
        channels={channel.id for channel in config.channels}
        attempted=0
        for episode in waiting:
            if capacity<=0 or attempted>=config.scheduler.max_jobs_per_tick:break
            manual=episode['slot'].startswith(('manual:','demo:','test:'))
            if episode['channel'] in occupied:continue
            if not (manual and (episode['channel'] in channels or episode['channel']=='demo')) and episode['channel'] not in eligible:continue
            local=json.loads(episode['config'])['production'].get('story',{}).get('animation_provider')=='local'
            if local and local_active>=config.scheduler.max_local_model_jobs:continue
            attempted+=1;occupied.add(episode['channel'])
            try:
                result=self._dispatch(episode)
                if result.get('status')!='waiting_quota':
                    capacity-=1
                    if local:local_active+=1
            except Exception:
                # A real failure keeps the ordinary blocked state and consumes
                # an attempt; quota waits were handled by _dispatch above.
                continue
        return attempted

    def _wait_connection(self,episode,exc,config,now,*,preserve_state=False):
        from studio.network_profiles import diagnostic_failure
        category,_=diagnostic_failure(exc.__cause__ if isinstance(exc,PublicationConnectionDeferred) and exc.__cause__ else exc)
        # Exception URLs can contain credentials; only the classified category
        # is exposed. Frozen route/account, upload journal and render stay intact.
        message='Ожидание соединения ('+category+'). Сохранённый сетевой маршрут и журнал загрузки будут использованы повторно; прямого обхода нет.'
        update={'next_attempt_at':now.timestamp()+max(5,config.scheduler.retry_backoff_seconds),'error':message}
        if not preserve_state:update['state']='waiting_connection'
        self._update(episode['id'],**update)
        self.log('Episode '+episode['id'][:8]+': '+message)

    def _recover_thumbnails(self,config,now=None):
        now=now or datetime.now(UTC)
        with self.db() as db: episodes=[dict(row) for row in db.execute("SELECT * FROM episodes WHERE state IN ('scheduled','published') AND video_id IS NOT NULL AND next_attempt_at<=?",(now.timestamp(),))]
        attempted=0
        for episode in episodes:
            if attempted>=config.scheduler.max_jobs_per_tick:break
            journal=self.directory/'episodes'/episode['id']/'upload_state.json'
            if not journal.exists(): continue
            state=json.loads(journal.read_text(encoding='utf-8'))
            status=state.get('thumbnail_status')
            needs_readback=status in {'readback_pending','upload_uncertain'} or (status=='uploaded' and state.get('thumbnail_readback',{}).get('verified') is not True)
            if needs_readback:
                if state.get('thumbnail_readback_attempts',0)>=5:continue
            elif status!='failed' or state.get('thumbnail_attempts',0)>=3:continue
            channel=next((c for c in config.channels if c.id==episode['channel']),None)
            if not channel or not self.channel_eligible(channel,config)['eligible'] or not (channel.publishing or config.publishing).enabled:continue
            frozen=json.loads(episode['config'])
            if frozen.get('channel_profile',{}).get('youtube_channel_id',channel.youtube_channel_id)!=channel.youtube_channel_id:
                self.log('Thumbnail: YouTube account changed after this episode was created','error');continue
            attempted+=1
            try:
                self.publisher_for(channel,frozen.get('network_profile') or {'id':None,'version':0,'mode':'direct','scope':'publishing'}).upload_thumbnail(channel=channel.id,youtube_channel_id=channel.youtube_channel_id,video_id=episode['video_id'],thumbnail=self.thumbnail_file(episode['id']),journal=journal,kind=episode['kind'])
                self._update(episode['id'],next_attempt_at=0,error=None)
            except (NetworkProfileError,PublicationConnectionDeferred,httpx.HTTPError) as exc:self._wait_connection(episode,exc,config,now,preserve_state=True)
            except (ValueError,FileNotFoundError) as exc: self.log('Thumbnail: '+str(exc),'error')

    def _publish(self,episode,config,now):
        # A scheduler snapshot may predate deletion in the API process.
        config=self.config()
        frozen=json.loads(episode['config'])
        if frozen.get('publish_policy','never' if episode['slot'].startswith(('manual:','demo:','test:')) else 'scheduled')!='scheduled': raise PublicationBlocked('This episode has a permanent no-publication policy')
        channel=next((c for c in config.channels if c.id==episode['channel'] and c.enabled),None)
        if not channel or not self.channel_eligible(channel,config)['eligible']: return
        effective,_=self.channel_config(channel.id,config)
        if not effective.publishing.enabled:return
        config=effective
        frozen_channel=frozen.get('channel_profile')
        if frozen_channel and frozen_channel.get('youtube_channel_id')!=channel.youtube_channel_id: raise PublicationBlocked('YouTube account binding changed after this episode was created')
        publisher=self.publisher_for(channel,frozen.get('network_profile') or {'id':None,'version':0,'mode':'direct','scope':'publishing'})
        if episode['slot']<=now.isoformat():
            with self.db() as db: occupied={row[0] for row in db.execute('SELECT slot FROM episodes WHERE channel=?',(channel.id,))}
            slot=next_available_slot(channel,channel.timezone,now,occupied,episode['kind'],config.scheduler.min_lead_minutes)
            self._update(episode['id'],slot=slot); episode['slot']=slot
        video=self.video_file(episode['id']); journal=self.directory/'episodes'/episode['id']/'upload_state.json'
        publication_metadata=json.loads(episode['metadata'])
        if not frozen['production'].get('fiction',True):
            from .workflows import Workflow
            workflow=Workflow(self,episode,AutoTubeConfig.model_validate(frozen['config']),Production.model_validate(frozen['production']))
            checked=workflow.evidence_metadata(publication_metadata)
            if checked!=publication_metadata:raise PublicationBlocked('Factual publication metadata has no current exact review; finalize the episode again')
        result=publisher.upload(channel=channel.id,youtube_channel_id=channel.youtube_channel_id,video=video,metadata=publication_metadata,journal=journal,publishing_enabled=config.publishing.enabled,publish_at=episode['slot'],made_for_kids=config.publishing.made_for_kids,contains_synthetic_media=config.publishing.contains_synthetic_media or bool(json.loads(episode['metadata']).get('factual_disclosure',{}).get('kind') in {'synthetic_illustration','reconstruction'}),category_id=config.publishing.category_id)
        self._update(episode['id'],state=result['state'],video_id=result['video_id'],next_attempt_at=0,error=None)
        try:
            thumbnail=self.thumbnail_file(episode['id'])
            publisher.upload_thumbnail(channel=channel.id,youtube_channel_id=channel.youtube_channel_id,video_id=result['video_id'],thumbnail=thumbnail,journal=journal,kind=episode['kind'])
        except (NetworkProfileError,PublicationConnectionDeferred,httpx.HTTPError) as exc:self._wait_connection(episode,exc,config,now,preserve_state=True)
        except (ValueError,FileNotFoundError): pass

    def retry(self,ident):
        episode=self.episode(ident)
        if episode['channel'] in self.setting('retired_channel_ids',[]):raise ValueError('Профиль канала удалён. История и готовые файлы сохранены; новые задания для него отключены.')
        if episode['state'] in {'upload_uncertain','upload_blocked'}: raise ValueError('Check YouTube Studio before resuming an uncertain upload; creating a duplicate is blocked')
        if episode['state'] not in {'failed','blocked'}: raise ValueError('Only failed or blocked episodes can be retried')
        journal=self.directory/'episodes'/ident/'upload_state.json'
        if journal.exists(): raise ValueError('An upload journal exists; recover the existing YouTube upload instead of regenerating video')
        if episode['attempts']>=self.config().scheduler.max_job_attempts: raise ValueError('Episode retry limit reached; inspect its error and checkpoints')
        if not episode.get('job_id'):
            if episode.get('payload'): raise ValueError('An enqueue intent exists without a job ID. Reconcile the shared queue first.')
            return self._dispatch(episode)
        if not self.retry_job: raise ValueError('Use the shared queue retry to preserve the original job checkpoints')
        self._verify_sources(episode)
        job=self.retry_job(episode['job_id']); self._update(ident,state='running',attempts=episode['attempts']+1,error=None)
        return dict(job,episode_id=ident)

    def _verify_sources(self,episode):
        plan_path=self.directory/'episodes'/episode['id']/'source_plan.json'
        frozen_path=self.directory/'episodes'/episode['id']/'production.json'
        provenance=json.loads(plan_path.read_text(encoding='utf-8')).get('provenance',[]) if plan_path.exists() else []
        if frozen_path.exists(): provenance+=json.loads(frozen_path.read_text(encoding='utf-8')).get('assets',[])
        if not provenance: return
        from studio.store import Store
        from .publisher import file_hash
        store=Store(self.data_dir)
        for source in provenance:
            asset=store.asset(source['asset_id'])
            if asset['hash']!=source['sha256'] or file_hash(Path(asset['path']))!=source['sha256']:
                raise ValueError('A source file changed after its production snapshot; restore original bytes before retrying')

    def discover(self,channel_id):
        return self.courses.propose(channel_id)

    def _finish_metadata(self):
        # Called only by the scheduler worker, never by a GET endpoint.
        retired=set(self.setting('retired_channel_ids',[]))
        with self.db() as db: episodes=[dict(row) for row in db.execute("SELECT * FROM episodes WHERE state IN ('ready','waiting_metadata') AND channel<>'demo' AND next_attempt_at<=?",(time.time(),))]
        for episode in episodes:
            if episode['channel'] in retired:continue
            directory=self.directory/'episodes'/episode['id']; checkpoint=directory/'metadata-finalized.json'
            frozen=json.loads(episode['config']); config=AutoTubeConfig.model_validate(frozen['config']); production=Production.model_validate(frozen['production'])
            if checkpoint.exists():
                # Upgrade only the deterministic export format of untouched,
                # accepted factual metadata. An active upload stays immutable.
                previous=json.loads(episode['metadata'])
                if production.fiction or previous.get('publication_metadata') or not (directory/'factual-render-binding.json').exists() or (directory/'upload_state.json').exists():continue
                try:
                    from .workflows import Workflow
                    workflow=Workflow(self,episode,config,production)
                    updated=workflow.evidence_metadata(previous)
                    self._update(episode['id'],metadata=json.dumps(updated,ensure_ascii=False),topic=updated['title'])
                    workflow._write('metadata.json',updated)
                    workflow._write('metadata-finalized.json',json.loads(checkpoint.read_text(encoding='utf-8'))|{'publication_format_version':1})
                except Exception as exc:self._update(episode['id'],state='blocked',error='Metadata export refresh: '+str(exc))
                continue
            if config.mode=='demo': continue
            try:
                from .workflows import Workflow
                workflow=Workflow(self,episode,config,production)
                self._ensure_thumbnail(episode)
                path=self.data_dir/'jobs'/episode['job_id']/'timeline.json'
                timeline=json.loads(path.read_text(encoding='utf-8')) if path.exists() else {}
                scenes=timeline.get('scenes',timeline.get('spans',[]))
                scenes=[dict(scene,start=scene.get('render_start',scene.get('out_in',scene.get('start',0))),end=scene.get('render_end',scene.get('out_out',scene.get('end',0)))) for scene in scenes]
                metadata=workflow.metadata(scenes,json.loads(episode['metadata']))
                self._update(episode['id'],metadata=json.dumps(metadata,ensure_ascii=False),topic=metadata['title'])
                workflow._write('metadata.json',metadata)
                suggestions=workflow.analyst({'status':'ready','issues':[],'errors':[]})
                workflow._write('metadata-finalized.json',{'ready':True,'recommendations':suggestions})
                self._update(episode['id'],state='ready',next_attempt_at=0,error=None)
            except ProviderDeferred as exc:
                self._update(episode['id'],state='waiting_metadata',next_attempt_at=exc.retry_at,error=str(exc))
            except Exception as exc:
                self._update(episode['id'],state='blocked',error='Metadata: '+str(exc)); self.log(str(exc),'error')

    def video_file(self,ident):
        episode=self.episode(ident)
        if not episode.get('job_id'): raise ValueError('Video is not ready')
        job=self.get_job(episode['job_id'])
        return canonical_video_path(self.data_dir/'jobs'/job['id'],job.get('result') or {})

    def _ensure_thumbnail(self,episode):
        try: self.thumbnail_file(episode['id']); return
        except (ValueError,FileNotFoundError): pass
        import subprocess
        from studio.runtime import ffmpeg
        destination=self.directory/'episodes'/episode['id']/'thumbnail.jpg'
        destination.parent.mkdir(parents=True,exist_ok=True)
        run_process([ffmpeg(),'-hide_banner','-loglevel','error','-nostdin','-y','-i',str(self.video_file(episode['id'])),'-frames:v','1','-vf','scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2','-q:v','3',str(destination)],check=True,capture_output=True,timeout=30)

    def thumbnail_file(self,ident):
        episode=self.episode(ident); job=self.get_job(episode['job_id']) if episode.get('job_id') else None
        if not job: raise ValueError('Thumbnail is not ready')
        from studio.paths import contained_file
        result=job.get('result') or {}
        for name in [result.get('thumbnail'), 'thumbnail.jpg','thumbnail.png']:
            if not name: continue
            try: return contained_file(self.data_dir/'jobs'/job['id'],name)
            except FileNotFoundError: pass
        try: return contained_file(self.directory/'episodes'/ident,'thumbnail.jpg')
        except FileNotFoundError: raise ValueError('No local thumbnail was produced for this episode') from None

    def status(self):
        self.reconcile()
        with self.db() as db:
            episodes=[dict(row) for row in db.execute('SELECT * FROM episodes ORDER BY created DESC LIMIT 200')]
            logs=[dict(row) for row in db.execute('SELECT at,level,message FROM logs ORDER BY id DESC LIMIT 100')]
            niches={row['channel']:json.loads(row['value']) for row in db.execute('SELECT * FROM niches')}
        jobs=[]
        for episode in episodes:
            public={key:episode[key] for key in ('id','channel','slot','kind','format','state','job_id','attempts','topic','video_id','error','created','updated','next_attempt_at')}
            frozen=json.loads(episode['config']); public['publish_policy']=frozen.get('publish_policy','never' if episode['slot'].startswith(('test:','demo:','manual:')) else 'scheduled'); public['course_id']=(frozen.get('course') or {}).get('id'); public['profile_version']=(frozen.get('channel_profile') or {}).get('profile_version')
            try:evidence=json.loads(episode['metadata']) if episode.get('metadata') else {}
            except (TypeError,json.JSONDecodeError):evidence={}
            public['factual_evidence_available']=bool(isinstance(evidence,dict) and isinstance(evidence.get('editorial_review'),dict) and evidence['editorial_review'].get('claim_ledger'))
            public['video_url']=None; public['thumbnail_url']=None
            has_video=False
            if episode.get('job_id'):
                try: self.video_file(episode['id']); has_video=True
                except (ValueError,FileNotFoundError,LookupError): pass
            if has_video:
                public['video_url']=f"/api/autotube/jobs/{episode['id']}/video"
                try: self.thumbnail_file(episode['id']); public['thumbnail_url']=f"/api/autotube/jobs/{episode['id']}/thumbnail"
                except (ValueError,FileNotFoundError): pass
            jobs.append(public)
        running=bool(self.setting('running')); active=self.active_episodes();config=self.config()
        channel_status=[c.model_dump()|{'eligibility':self.channel_eligible(c,config)} for c in config.channels]
        return {'running':running,'state':'running' if running else 'stopping' if active else 'stopped','action':'finish_current' if active and not running else None,'detail':'Scheduler is local; keep this computer and Felinema open.','heartbeat':self.setting('heartbeat'),'budget':self.budget_summary(),'jobs':jobs,'logs':logs,'niches':niches,'channels':channel_status,'active_channel_ids':[c['id'] for c in channel_status if c['eligibility']['eligible']],'resource_limits':config.scheduler.model_dump(),'stored_channel_limit':1000,'connected_channel_limit':100,'last_result':next((j for j in jobs if j['video_url']),None),'demo_videos':[j for j in jobs if j['channel']=='demo' and j['video_url']]}
