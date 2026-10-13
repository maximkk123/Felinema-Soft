"""Persistent channel automation using Felinema's shared independent render worker."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import hashlib
import json
import math
from pathlib import Path
import shutil
import sqlite3
import threading
import time
import uuid

from .config import AutoTubeConfig, Channel, Production
from .metadata import canonical_video_path, prepare_metadata
from .publisher import YouTubePublisher, PublicationBlocked, UploadUncertain
from .scheduling import future_slots, next_available_slot

UTC=timezone.utc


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
            if not db.execute("SELECT 1 FROM settings WHERE key='config'").fetchone():
                db.execute('INSERT INTO settings VALUES(?,?)',('config',AutoTubeConfig().model_dump_json()))
            db.execute("INSERT OR IGNORE INTO settings VALUES('running','false')")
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
        for production in [config.production]+[c.production for c in config.channels if c.production]:
            raw=production.story.copy()
            if 'output_resolution' not in raw and production.resolution!='360p': raw['output_resolution']='2160p' if production.resolution=='4K' else production.resolution
            if 'orientation' not in raw: raw['orientation']={'horizontal':'landscape','vertical':'portrait','square':'square'}[production.aspect_ratio]
            production.story=StoryConfig.model_validate(raw).model_dump()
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
        previous=[old.production]+[c.production for c in old.channels if c.production]
        for index,production in enumerate(current):
            if production.story:
                story=StoryConfig.model_validate(production.story)
                old_story=previous[index].story if index<len(previous) else {}
                if story.output_resolution!=old_story.get('output_resolution',story.output_resolution): production.resolution=story.output_resolution
                elif production.resolution!='360p': story=story.model_copy(update={'output_resolution':'2160p' if production.resolution=='4K' else production.resolution})
                if story.orientation!=old_story.get('orientation',story.orientation): production.aspect_ratio={'landscape':'horizontal','portrait':'vertical','square':'square'}[story.orientation]
                else: story=story.model_copy(update={'orientation':{'horizontal':'landscape','vertical':'portrait','square':'square'}[production.aspect_ratio]})
                production.story=story.model_dump()
            if production.project_config: ProjectConfig.model_validate(production.project_config)
        self.reconcile()
        if self.setting('running') or self.active_episodes(): raise ValueError('Stop AutoTube and wait for the active episode before editing production settings')
        with self._mutex:
            if self.setting('running') or self.active_episodes(): raise ValueError('Stop AutoTube and wait for the active episode before editing production settings')
            self.set_setting('config',validated.model_dump())
        return validated.model_dump()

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
            if selected and selected.monthly_limit_usd is not None: cap=min(cap,selected.monthly_limit_usd)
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
            if selected and selected.monthly_limit_usd is not None and own+amount>selected.monthly_limit_usd+1e-9: raise ValueError('Monthly channel budget exhausted')
            db.execute('INSERT INTO budget(month,channel,amount,label,created) VALUES(?,?,?,?,?)',(month,channel,amount,label,now_iso()))

    def _insert_episode(self,channel,slot,kind,config,production,*,payload=None):
        ident=uuid.uuid4().hex
        with self.db() as db:
            db.execute('INSERT OR IGNORE INTO episodes(id,channel,slot,kind,format,state,config,payload,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?)',(ident,channel,slot,kind,production.format,'queued',json.dumps({'config':config.model_dump(),'production':production.model_dump()},ensure_ascii=False),json.dumps(payload) if payload else None,now_iso(),now_iso()))
            row=db.execute('SELECT * FROM episodes WHERE channel=? AND slot=?',(channel,slot)).fetchone()
        return dict(row)

    def episode(self,ident):
        with self.db() as db: row=db.execute('SELECT * FROM episodes WHERE id=?',(ident,)).fetchone()
        if not row: raise ValueError('AutoTube episode was not found')
        return dict(row)

    def _update(self,ident,**fields):
        allowed={'state','job_id','attempts','topic','content_hash','payload','metadata','video_id','error','slot'}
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
        story=StoryConfig.model_validate(production.story)
        updates={'output_resolution':story.output_resolution,'orientation':story.orientation}
        if updates['output_resolution']=='360p': raise ValueError('Story export starts at 480p')
        if production.master_prompt and not story.script_text and not story.idea:
            updates.update(input_mode='idea',idea=production.master_prompt)
        return StoryConfig.model_validate(story.model_dump()|updates)

    def _payload(self,episode):
        if episode.get('payload'): return json.loads(episode['payload'])
        frozen=json.loads(episode['config']); config=AutoTubeConfig.model_validate(frozen['config']); production=Production.model_validate(frozen['production'])
        from .workflows import Workflow
        from .config import effective_llm_config
        if production.mode=='niche':
            with self.db() as db: niche=db.execute('SELECT value FROM niches WHERE channel=?',(episode['channel'],)).fetchone()
            if not niche: raise ValueError('Pin a researched niche first with Discover, or use prompt mode')
            production=production.model_copy(update={'master_prompt':json.loads(niche[0])['brief']+'\n'+production.master_prompt})
        workflow=Workflow(self,episode,config,production)
        if production.format=='story' or config.mode=='demo':
            story=self._story(production,demo=config.mode=='demo',kind=episode['kind'],global_config=config)
            if config.mode=='live':
                if (not story.script_text or story.input_mode=='idea') and effective_llm_config(config,'writer').model:
                    if not production.master_prompt: production.master_prompt=story.idea
                    script,narration=workflow.generated_script()
                    story=story.model_copy(update={'input_mode':'script','script_text':narration,'adapt_script':False,'title':script.title,'generation_count':len(script.scenes)})
                elif story.script_text: workflow.review(story.script_text)
                from studio.cloud import budget_summary
                editorial_cost=budget_summary(self.data_dir,'autotube:'+episode['id'])['total_accounted_usd']
                if editorial_cost:
                    publisher=effective_llm_config(config,'publisher')
                    from .agents import role_reservation
                    future_reserve=role_reservation(config,'publisher',self.data_dir) if publisher.model else 0
                    remaining=story.max_video_budget_usd-editorial_cost-future_reserve
                    if remaining<=0: raise ValueError('Editorial calls exhausted the Story per-video budget before generation')
                    story=story.model_copy(update={'max_video_budget_usd':remaining})
            if config.mode=='live' and not editorial_cost:
                publisher=effective_llm_config(config,'publisher')
                if publisher.model:
                    from .agents import role_reservation
                    remainder=story.max_video_budget_usd-role_reservation(config,'publisher',self.data_dir)
                    if remainder<0: raise ValueError('Story budget cannot cover the configured metadata role')
                    story=story.model_copy(update={'max_video_budget_usd':remainder})
            from .story import estimate_story
            estimate=estimate_story(story,data_dir=self.data_dir)
            total=float(estimate.get('total',estimate.get('total_usd',0)))
            if total and not config.budget.paid_operations_approved: raise ValueError('Paid AutoTube operations require explicit approval in Production')
            if estimate.get('within_budget') is False: raise ValueError('Story estimate exceeds the budget or has unverified required prices')
            if total: self.reserve(total,'episode:'+episode['id'],episode['channel'])
            return {'mode':'story','kind':'automatic','config':story.model_dump()}
        from studio.models import ProjectConfig
        if production.mode=='sources':
            self._freeze_assets(episode,production)
            if not production.source_asset_ids: raise ValueError('Select source videos in the media library')
            if config.publishing.enabled and not production.rights_confirmed: raise ValueError('Confirm rights to the selected source materials before enabling publication')
            base=production.project_config.copy()
            base.update(mode=production.format,resolution=2160 if production.resolution=='4K' else int(production.resolution.rstrip('p')),format={'horizontal':'16:9','vertical':'9:16','square':'1:1'}[production.aspect_ratio])
            semantic=bool(effective_llm_config(config,'director').model)
            if not base.get('clips'): base['clips']=self._select_sources(episode,production,all_available=semantic,reserve=not semantic)
            elif not semantic: self._reserve_source_clips(episode,base['clips'])
            if any(clip['asset_id'] not in production.source_asset_ids for clip in base['clips']): raise ValueError('The editing plan references assets outside the selected sources')
            if production.music_asset_id: base['music_id']=production.music_asset_id
            if production.subtitles and not base.get('subtitles',{}).get('enabled'):
                if production.transcript_asset_ids: base['subtitles']={'enabled':True,'source':'file','asset_id':production.transcript_asset_ids[0],'cue_timing':'source','cue_asset_id':production.source_asset_ids[0]}
                elif production.transcription.enabled:
                    from studio.local_models import model_status
                    installed=model_status(self.data_dir,production.transcription.model)
                    if not installed['installed'] or not installed['runtime_ready']: raise ValueError('Install the selected offline ASR model in Settings before production; export never downloads weights')
                    base['subtitles']={'enabled':True,'source':'asr','language':production.transcription.language,'cue_timing':'source','model_path':installed['path']}
                else: raise ValueError('Captions need an imported SRT/ASS or local ASR. Configure transcription or disable subtitles.')
            if production.kind=='reaction':
                if len(production.source_asset_ids)!=1 or not production.reaction_asset_id: raise ValueError('Reaction requires one main video and an authentic reaction recording')
                base['banners']={'template':'reaction','webcam_id':production.reaction_asset_id,'webcam_offset':production.reaction_offset_seconds,'audio_source':production.reaction_audio_source}
            if semantic:
                base=workflow.source_plan(base)
                self._reserve_source_clips(episode,base['clips'])
            elif config.editorial_review.enabled: raise ValueError('Editorial source review requires a configured LLM and imported source transcripts')
            model=ProjectConfig.model_validate(base)
            return {'mode':production.format,'kind':'automatic','config':model.model_dump()}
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
                occupied=[(row[0],row[1]) for row in db.execute('SELECT start,end FROM source_intervals WHERE channel=? AND asset_hash=? AND episode<>? ORDER BY start',(episode['channel'],asset['hash'],episode['id']))]
            ranges=[(lower,upper)] if upper>lower else []
            for used_start,used_end in occupied:
                replacement=[]
                for begin,end in ranges:
                    if used_end<=begin or used_start>=end: replacement.append((begin,end)); continue
                    if begin<used_start: replacement.append((begin,used_start))
                    if used_end<end: replacement.append((used_end,end))
                ranges=replacement
            for begin,end in ranges:
                length=min(end-begin,remaining)
                if length<=.05: continue
                clips.append({'asset_id':ident,'start':begin,'end':begin+length,'speed':1})
                remaining-=length
                if remaining<.05: break
            if remaining<.05: break
        if not all_available and remaining>production.target_duration_seconds*.2:
            raise ValueError('Not enough unused source material for the target duration. Add new videos or shorten the episode.')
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
                if other: raise ValueError('Selected source interval is reserved by another channel episode; choose unused material')
                db.execute('INSERT OR IGNORE INTO source_intervals VALUES(?,?,?,?,?)',(episode['id'],episode['channel'],asset['hash'],start,end))
                provenance.append({'asset_id':asset['id'],'sha256':asset['hash'],'metadata':asset.get('metadata',{}),'start':start,'end':end})
        from studio.runtime import atomic_json
        plan_path=self.directory/'episodes'/episode['id']/'source_plan.json'
        existing=json.loads(plan_path.read_text()) if plan_path.exists() else {'selection':'chronological unused source intervals; no claim of semantic AI selection'}
        atomic_json(plan_path,existing|{'clips':clips,'provenance':provenance})

    def _dispatch(self,episode):
        try:
            self._update(episode['id'],state='running',attempts=episode['attempts']+1,error=None)
            payload=self._payload(episode)
            self._verify_sources(episode)
            self._update(episode['id'],state='submitting',payload=json.dumps(payload),attempts=episode['attempts']+1,error=None)
            job=self.enqueue(payload|{'external_id':'autotube:'+episode['id']})
            self._update(episode['id'],state='running',job_id=job['id'])
            self.log('Episode '+episode['id'][:8]+' sent to shared render worker')
            return dict(job,episode_id=episode['id'])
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
        config=self.config(); channel=next((c for c in config.channels if c.id==(channel_id or config.channels[0].id)),None)
        if not channel: raise ValueError('Channel was not found')
        production=(channel.production or config.production).model_copy(deep=True)
        if story_config is not None:
            from .models import StoryConfig
            story=StoryConfig.model_validate(story_config); production.story=story.model_dump(); production.resolution=story.output_resolution; production.aspect_ratio={'landscape':'horizontal','portrait':'vertical','square':'square'}[story.orientation]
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
                    metadata=prepare_metadata(scene_timings=scenes,duration=measured['duration'],kind=episode['kind'],title=job.get('config',{}).get('title',''))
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
        needs_speech=config.mode=='demo' or any((channel.production or config.production).format=='story' and (channel.production or config.production).story.get('tts_provider','local')=='local' for channel in config.channels if channel.enabled)
        if needs_speech:
            speech=bool(shutil.which('espeak') or shutil.which('espeak-ng'))
            checks.append({'name':'offline_speech','ok':speech,'detail':'Offline espeak speech' if speech else 'Install espeak-ng for the offline Story demo'})
        if config.editorial_review.enabled:
            from .agents import secret_present
            from .config import effective_llm_config
            checks.append({'name':'editorial_review','ok':secret_present('tavily') and bool(effective_llm_config(config,'researcher').model) and bool(effective_llm_config(config,'quality').model) and config.budget.paid_operations_approved,'detail':'Enabled review requires Tavily, researcher/quality models and paid approval; no request sent'})
        for channel in config.channels:
            if not channel.enabled: continue
            production=channel.production or config.production
            if config.mode=='live' and production.format=='story':
                try:
                    from .story import estimate_story
                    story=self._story(production,global_config=config); estimate=estimate_story(story,data_dir=self.data_dir)
                    checks.append({'name':channel.id+':story_budget','ok':bool(estimate.get('within_budget',False)),'detail':json.dumps(estimate.get('warnings',[]),ensure_ascii=False)})
                    if story.animation_provider=='fal' or story.image_provider=='fal' or story.tts_provider=='fal' or story.input_mode=='idea':
                        from studio.providers import get_key
                        checks.append({'name':channel.id+':fal_key','ok':bool(get_key('fal')),'detail':'Presence check only; no paid provider request sent'})
                        checks.append({'name':channel.id+':paid_approval','ok':config.budget.paid_operations_approved and story.paid_generation_approved,'detail':'Explicit approval is required for paid generation'})
                except Exception as exc: checks.append({'name':channel.id+':story','ok':False,'detail':str(exc)})
            if config.publishing.enabled:
                checks.append({'name':channel.id+':youtube','ok':bool(channel.youtube_channel_id) and self.publisher.connected(channel.id),'detail':'OAuth must match the selected channel; no upload performed'})
                if production.mode=='sources': checks.append({'name':channel.id+':rights','ok':production.rights_confirmed,'detail':'Source publishing rights confirmation'})
        warnings.append('Readiness checks do not verify a paid provider request, Windows launch or a live YouTube upload.')
        return {'ok':all(item['ok'] for item in checks),'checks':checks,'warnings':warnings}

    def start(self):
        report=self.doctor()
        if not report['ok']: raise ValueError('; '.join(item['name']+': '+item['detail'] for item in report['checks'] if not item['ok']))
        self.set_setting('running',True); self.set_setting('run_id',uuid.uuid4().hex); self._wake.set(); self.log('AutoTube started. The computer and application must remain running.')
        return self.status()

    def stop(self):
        self.set_setting('running',False); self.log('Scheduling stopped. The current render is allowed to finish; its files and checkpoints are preserved.'); self._wake.set()
        return self.status()

    def start_scheduler_thread(self):
        if self._thread and self._thread.is_alive(): return
        self._shutdown.clear()
        if self.config().scheduler.auto_start: self.set_setting('running',True)
        else: self.set_setting('running',False)
        self._thread=threading.Thread(target=self._loop,name='felinema-autotube-scheduler',daemon=True); self._thread.start()

    def close(self):
        self._shutdown.set(); self._wake.set()
        if self._thread: self._thread.join(timeout=2)

    def _loop(self):
        while not self._shutdown.is_set():
            try: self.tick()
            except Exception as exc: self.log(str(exc),'error')
            self._wake.wait(min(self.config().scheduler.poll_seconds,5)); self._wake.clear()

    def tick(self,now=None):
        with self._mutex,process_lock(self.directory/'scheduler.lock') as acquired:
            if not acquired: return
            self.reconcile(); self._finish_metadata(); self.set_setting('heartbeat',now_iso())
            if not self.setting('running'): return
            config=self.config(); now=now or datetime.now(UTC)
            with self.db() as db:
                db.execute("UPDATE episodes SET state='queued',error=NULL,updated=? WHERE state='blocked' AND error LIKE 'Monthly%budget exhausted%' AND substr(updated,1,7)<>?",(now_iso(),now.strftime('%Y-%m')))
            self._recover_thumbnails(config)
            for channel in config.channels:
                if not channel.enabled: continue
                production=channel.production or config.production
                for slot in future_slots(channel,config.timezone,now,config.scheduler.lookahead_days,config.scheduler.min_lead_minutes):
                    self._insert_episode(channel.id,slot['slot'],slot['kind'],config,production)
            if self.active_episodes(): return
            with self.db() as db: ready=[dict(row) for row in db.execute("SELECT * FROM episodes WHERE state='ready' AND slot NOT LIKE 'manual:%' AND slot NOT LIKE 'demo:%' ORDER BY slot")]
            if config.publishing.enabled:
                for episode in ready[:config.scheduler.max_jobs_per_tick]:
                    try: self._publish(episode,config,now)
                    except UploadUncertain as exc: self._update(episode['id'],state='upload_uncertain',error=str(exc))
                    except PublicationBlocked as exc: self._update(episode['id'],error=str(exc)); self.log(str(exc),'error')
            enabled_channels=[channel.id for channel in config.channels if channel.enabled]
            marks=','.join('?' for _ in enabled_channels) or 'NULL'
            with self.db() as db: queued=[dict(row) for row in db.execute("SELECT * FROM episodes WHERE state='queued' AND attempts<? AND (channel IN ("+marks+") OR slot LIKE 'manual:%' OR slot LIKE 'demo:%') ORDER BY slot LIMIT ?",(config.scheduler.max_job_attempts,*enabled_channels,config.scheduler.max_jobs_per_tick))]
            for episode in queued:
                try: self._dispatch(episode)
                except Exception: continue

    def _recover_thumbnails(self,config):
        if not config.publishing.enabled: return
        with self.db() as db: episodes=[dict(row) for row in db.execute("SELECT * FROM episodes WHERE state IN ('scheduled','published') AND video_id IS NOT NULL")]
        for episode in episodes[:config.scheduler.max_jobs_per_tick]:
            journal=self.directory/'episodes'/episode['id']/'upload_state.json'
            if not journal.exists(): continue
            state=json.loads(journal.read_text())
            if state.get('thumbnail_status')!='failed' or state.get('thumbnail_attempts',0)>=3: continue
            channel=next((c for c in config.channels if c.id==episode['channel']),None)
            if not channel: continue
            try: self.publisher.upload_thumbnail(channel=channel.id,youtube_channel_id=channel.youtube_channel_id,video_id=episode['video_id'],thumbnail=self.thumbnail_file(episode['id']),journal=journal,kind=episode['kind'])
            except (ValueError,FileNotFoundError) as exc: self.log('Thumbnail: '+str(exc),'error')

    def _publish(self,episode,config,now):
        channel=next((c for c in config.channels if c.id==episode['channel'] and c.enabled),None)
        if not channel: return
        if episode['slot']<=now.isoformat():
            with self.db() as db: occupied={row[0] for row in db.execute('SELECT slot FROM episodes WHERE channel=?',(channel.id,))}
            slot=next_available_slot(channel,config.timezone,now,occupied,episode['kind'],config.scheduler.min_lead_minutes)
            self._update(episode['id'],slot=slot); episode['slot']=slot
        video=self.video_file(episode['id']); journal=self.directory/'episodes'/episode['id']/'upload_state.json'
        result=self.publisher.upload(channel=channel.id,youtube_channel_id=channel.youtube_channel_id,video=video,metadata=json.loads(episode['metadata']),journal=journal,publishing_enabled=config.publishing.enabled,publish_at=episode['slot'],made_for_kids=config.publishing.made_for_kids,contains_synthetic_media=config.publishing.contains_synthetic_media,category_id=config.publishing.category_id)
        self._update(episode['id'],state=result['state'],video_id=result['video_id'],error=None)
        try:
            thumbnail=self.thumbnail_file(episode['id'])
            self.publisher.upload_thumbnail(channel=channel.id,youtube_channel_id=channel.youtube_channel_id,video_id=result['video_id'],thumbnail=thumbnail,journal=journal,kind=episode['kind'])
        except (ValueError,FileNotFoundError): pass

    def retry(self,ident):
        episode=self.episode(ident)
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
        provenance=json.loads(plan_path.read_text()).get('provenance',[]) if plan_path.exists() else []
        if frozen_path.exists(): provenance+=json.loads(frozen_path.read_text()).get('assets',[])
        if not provenance: return
        from studio.store import Store
        from .publisher import file_hash
        store=Store(self.data_dir)
        for source in provenance:
            asset=store.asset(source['asset_id'])
            if asset['hash']!=source['sha256'] or file_hash(Path(asset['path']))!=source['sha256']:
                raise ValueError('A source file changed after its production snapshot; restore original bytes before retrying')

    def discover(self,channel_id):
        config=self.config(); channel=next((c for c in config.channels if c.id==channel_id),None)
        if not channel: raise ValueError('Channel not found')
        production=channel.production or config.production
        if production.mode!='niche': raise ValueError('Discover is available only for niche workflow')
        with self.db() as db: existing=db.execute('SELECT value FROM niches WHERE channel=?',(channel_id,)).fetchone()
        if existing: return json.loads(existing[0])
        if not production.master_prompt.strip(): raise ValueError('Provide interests or a channel brief before discovering its niche')
        # A stable operation ID caches paid research across repeated Discover clicks.
        digest=hashlib.sha256((channel_id+production.master_prompt).encode()).hexdigest()[:24]
        episode={'id':'discover-'+digest,'channel':channel_id,'kind':'custom'}
        from .workflows import Workflow
        workflow=Workflow(self,episode,config,production)
        researched=workflow.search(production.master_prompt,'niche-sources.json')
        choice=workflow.call('editor','Return JSON {name,brief}. Choose one original channel niche based only on these editorial sources and the interests. Do not claim measured profitability or copy another channel. '+json.dumps({'interests':production.master_prompt,'sources':researched['sources']},ensure_ascii=False),'niche-choice.json')
        if not isinstance(choice.get('name'),str) or not isinstance(choice.get('brief'),str) or not choice['brief'].strip(): raise ValueError('Editor did not choose a valid niche')
        niche={'name':choice['name'][:200],'brief':choice['brief'][:10000],'sources':researched['sources'],'method':researched['method'],'pinned_at':now_iso()}
        with self.db() as db: db.execute('INSERT OR IGNORE INTO niches VALUES(?,?)',(channel_id,json.dumps(niche,ensure_ascii=False)))
        self.log('Pinned editorial niche for '+channel_id)
        return niche

    def _finish_metadata(self):
        # Called only by the scheduler worker, never by a GET endpoint.
        with self.db() as db: episodes=[dict(row) for row in db.execute("SELECT * FROM episodes WHERE state='ready' AND channel<>'demo'")]
        for episode in episodes:
            directory=self.directory/'episodes'/episode['id']; checkpoint=directory/'metadata-finalized.json'
            if checkpoint.exists(): continue
            frozen=json.loads(episode['config']); config=AutoTubeConfig.model_validate(frozen['config']); production=Production.model_validate(frozen['production'])
            if config.mode=='demo': continue
            try:
                from .workflows import Workflow
                workflow=Workflow(self,episode,config,production)
                self._ensure_thumbnail(episode)
                path=self.data_dir/'jobs'/episode['job_id']/'timeline.json'
                timeline=json.loads(path.read_text()) if path.exists() else {}
                scenes=timeline.get('scenes',timeline.get('spans',[]))
                scenes=[dict(scene,start=scene.get('render_start',scene.get('out_in',scene.get('start',0))),end=scene.get('render_end',scene.get('out_out',scene.get('end',0)))) for scene in scenes]
                metadata=workflow.metadata(scenes,json.loads(episode['metadata']))
                self._update(episode['id'],metadata=json.dumps(metadata,ensure_ascii=False),topic=metadata['title'])
                workflow._write('metadata.json',metadata)
                suggestions=workflow.analyst({'status':'ready','issues':[],'errors':[]})
                workflow._write('metadata-finalized.json',{'ready':True,'recommendations':suggestions})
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
        subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-nostdin','-y','-i',str(self.video_file(episode['id'])),'-frames:v','1','-vf','scale=1280:720:force_original_aspect_ratio=decrease,pad=1280:720:(ow-iw)/2:(oh-ih)/2','-q:v','3',str(destination)],check=True,capture_output=True,timeout=30)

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
            public={key:episode[key] for key in ('id','channel','slot','kind','format','state','job_id','attempts','topic','video_id','error','created','updated')}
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
        running=bool(self.setting('running')); active=self.active_episodes()
        return {'running':running,'state':'running' if running else 'stopping' if active else 'stopped','action':'finish_current' if active and not running else None,'detail':'Scheduler is local; keep this computer and Felinema open.','heartbeat':self.setting('heartbeat'),'budget':self.budget_summary(),'jobs':jobs,'logs':logs,'niches':niches,'channels':[c.model_dump() for c in self.config().channels],'last_result':next((j for j in jobs if j['video_url']),None),'demo_videos':[j for j in jobs if j['channel']=='demo' and j['video_url']]}
