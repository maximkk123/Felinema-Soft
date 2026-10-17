"""Bounded semantic plot comparison outside SQL locks, then atomic catalog CAS.

LLM judgments are fallible. This prevents known translated/renamed retellings
within a complete available owned snapshot; it is not universal originality proof.
"""
from __future__ import annotations
import hashlib
import json
import sqlite3
from pathlib import Path
from pydantic import BaseModel,ConfigDict,Field


class CanonicalPlot(BaseModel):
    model_config=ConfigDict(extra='forbid')
    summary_en:str=Field(min_length=10,max_length=2000)
    events_en:list[str]=Field(min_length=2,max_length=20)
    ending_en:str=Field(min_length=3,max_length=500)


class NoveltyDecision(BaseModel):
    model_config=ConfigDict(extra='forbid')
    canonical:CanonicalPlot
    distinct:bool=Field(strict=True)
    duplicate_episode_id:str|None=None
    reason:str=Field(min_length=3,max_length=1500)


def initialize_catalog(db):
    db.executescript('''
    CREATE TABLE IF NOT EXISTS story_reservations(episode TEXT PRIMARY KEY,channel TEXT NOT NULL,topic_key TEXT NOT NULL,fingerprint TEXT NOT NULL,description TEXT NOT NULL,tokens TEXT NOT NULL,created TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS originality_state(key TEXT PRIMARY KEY,value INTEGER NOT NULL);
    INSERT OR IGNORE INTO originality_state VALUES('version',0);
    CREATE TABLE IF NOT EXISTS semantic_plots(episode TEXT PRIMARY KEY,channel TEXT NOT NULL,script_hash TEXT NOT NULL,canonical TEXT NOT NULL,report TEXT NOT NULL);
    CREATE TRIGGER IF NOT EXISTS semantic_plot_insert AFTER INSERT ON semantic_plots BEGIN UPDATE originality_state SET value=value+1 WHERE key='version';END;
    CREATE TRIGGER IF NOT EXISTS semantic_plot_update AFTER UPDATE ON semantic_plots BEGIN UPDATE originality_state SET value=value+1 WHERE key='version';END;
    ''')


def reserve_semantic_plot(data_dir,episode_id,channel_id,topic,script,*,ctx,config,transport=None):
    from studio.cloud import semantic_json
    from .novelty_review import review_and_reserve,accepted_review
    from .novelty_quotes import story_quote,story_profile
    existing=accepted_review(data_dir,episode_id,channel_id,script)
    if existing:return existing
    provider=config.resolved_text_provider()
    if provider not in {'local_model','fal','gemini','openai'}:
        from .novelty_catalog import connect,NoveltyIncomplete
        with connect(data_dir) as db:
            if db.execute('SELECT 1 FROM semantic_plot_sources WHERE episode=?',(episode_id,)).fetchone():
                raise NoveltyIncomplete('Final narration differs from the owned semantic approval; select a semantic model for the changed full source before media generation.')
        return {'enabled':False,'coverage_status':'semantic_unavailable','reason':'No semantic text model configured; local text comparison is a heuristic, not whole-history semantic approval.'}
    def invoke(prompt,stage):
        if provider in {'gemini','openai'}:
            client=getattr(ctx,'_story_text_client',None)
            if client is None:raise ValueError('The selected Story text client is required for semantic originality; another provider is never substituted.')
            return json.loads(client.generate_text(prompt,stage=stage,json_mode=True))
        return semantic_json(prompt,executor='local_model' if provider=='local_model' else 'api',provider='fal',model=config.local_text_model if provider=='local_model' else config.text_model,local_endpoint=config.local_text_endpoint,ctx=ctx,budget_usd=config.max_video_budget_usd,approved=config.paid_generation_approved,request_estimate=config.llm_reserve_usd,stage=stage,timeout_seconds=900,transport=transport)
    result=review_and_reserve(data_dir,episode_id,channel_id,topic,script,ctx=ctx,profile=story_profile(config),unit_quote=story_quote(config,data_dir),invoke=invoke,budget_usd=config.max_video_budget_usd)
    return result|{'enabled':True,'method':'local_model_semantic' if provider=='local_model' else 'api_semantic'}
