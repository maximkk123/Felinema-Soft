"""Server-owned whole-workspace plot snapshots and finite semantic batches.

No query reads another data directory or imported external-history authority.
"""
from __future__ import annotations
import hashlib
import json
import re
import sqlite3
from pathlib import Path
from uuid import uuid4

BATCH_RECORDS=40
BATCH_CHARACTERS=1200000
MAX_RECORDS=100000
MAX_SNAPSHOT_CHARACTERS=50000000
MAX_BATCHES=4096
MAX_SOURCE_CHARACTERS=1000000
CANONICAL_ALLOWANCE_CHARACTERS=250000


class NoveltyIncomplete(ValueError):pass


def canonical_json(value):return json.dumps(value,sort_keys=True,ensure_ascii=False,separators=(',',':'))
def sha(value):return hashlib.sha256(canonical_json(value).encode()).hexdigest()
def normalized_words(value):return re.sub(r'[^\w\s]',' ',str(value).casefold(),flags=re.UNICODE).split()
def fingerprint(value):return hashlib.sha256(' '.join(normalized_words(value)).encode()).hexdigest()
def script_hash(value):return hashlib.sha256(str(value).encode()).hexdigest()


def initialize(db):
    from .originality import initialize_catalog
    initialize_catalog(db)
    db.executescript('''
    CREATE TABLE IF NOT EXISTS originality_scope(key TEXT PRIMARY KEY,value TEXT NOT NULL);
    CREATE TABLE IF NOT EXISTS semantic_plot_sources(episode TEXT PRIMARY KEY,group_id TEXT NOT NULL,source_sha256 TEXT NOT NULL,source_text TEXT NOT NULL,canonical_sha256 TEXT NOT NULL);
    CREATE TRIGGER IF NOT EXISTS semantic_source_insert AFTER INSERT ON semantic_plot_sources BEGIN UPDATE originality_state SET value=value+1 WHERE key='version';END;
    CREATE TRIGGER IF NOT EXISTS semantic_source_update AFTER UPDATE ON semantic_plot_sources BEGIN UPDATE originality_state SET value=value+1 WHERE key='version';END;
    CREATE TRIGGER IF NOT EXISTS semantic_source_delete AFTER DELETE ON semantic_plot_sources BEGIN UPDATE originality_state SET value=value+1 WHERE key='version';END;
    CREATE TRIGGER IF NOT EXISTS semantic_plot_delete AFTER DELETE ON semantic_plots BEGIN UPDATE originality_state SET value=value+1 WHERE key='version';END;
    CREATE TRIGGER IF NOT EXISTS story_plot_delete AFTER DELETE ON story_reservations BEGIN UPDATE originality_state SET value=value+1 WHERE key='version';END;
    CREATE TRIGGER IF NOT EXISTS story_plot_insert AFTER INSERT ON story_reservations BEGIN UPDATE originality_state SET value=value+1 WHERE key='version';END;
    CREATE TRIGGER IF NOT EXISTS story_plot_update AFTER UPDATE ON story_reservations BEGIN UPDATE originality_state SET value=value+1 WHERE key='version';END;
    ''')
    db.execute("INSERT OR IGNORE INTO originality_scope VALUES('group_id',?)",(uuid4().hex,))


def connect(data_dir):
    directory=Path(data_dir)/'autotube';directory.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(directory/'state.sqlite3',timeout=30);db.row_factory=sqlite3.Row
    initialize(db);db.commit();return db


def snapshot(data_dir,episode_id):
    """Full deterministic owned union, including reservations not yet rendered."""
    db=connect(data_dir)
    try:
        db.execute('BEGIN')
        group=db.execute("SELECT value FROM originality_scope WHERE key='group_id'").fetchone()[0]
        version=db.execute("SELECT value FROM originality_state WHERE key='version'").fetchone()[0]
        total=db.execute('SELECT COUNT(*) FROM (SELECT episode FROM semantic_plots UNION SELECT episode FROM story_reservations) WHERE episode<>?',(episode_id,)).fetchone()[0]
        if total>MAX_RECORDS:raise NoveltyIncomplete(f'Whole-catalog originality incomplete: {total} owned episodes exceed explicit {MAX_RECORDS} retrieval limit; no unseen history was approved.')
        rows=db.execute('''SELECT ids.episode,s.channel AS semantic_channel,s.script_hash,s.canonical,r.channel AS reservation_channel,r.fingerprint,r.description,r.topic_key,p.group_id AS source_group,p.source_sha256,p.source_text,p.canonical_sha256
          FROM (SELECT episode FROM semantic_plots UNION SELECT episode FROM story_reservations) ids
          LEFT JOIN semantic_plots s ON s.episode=ids.episode LEFT JOIN story_reservations r ON r.episode=ids.episode
          LEFT JOIN semantic_plot_sources p ON p.episode=ids.episode WHERE ids.episode<>? ORDER BY ids.episode''',(episode_id,))
        entries=[];characters=0
        for row in rows:
            item={'episode_id':row['episode'],'channel_id':row['reservation_channel'] or row['semantic_channel']}
            canonical=None
            if row['canonical'] is not None:
                from .novelty_review import CanonicalPlot
                try:canonical=CanonicalPlot.model_validate(json.loads(row['canonical'])).model_dump()
                except ValueError as exc:raise NoveltyIncomplete('Owned canonical plot is incomplete or invalid: '+row['episode']) from exc
            if row['semantic_channel'] and row['reservation_channel'] and row['semantic_channel']!=row['reservation_channel']:
                raise NoveltyIncomplete('Owned episode has conflicting channel provenance: '+row['episode'])
            reservation_changed=(row['description'] is not None and row['canonical'] is not None and (fingerprint(row['source_text'])!=row['fingerprint'] if row['source_text'] is not None else hashlib.sha256(' '.join(row['description'].split()).encode()).hexdigest()!=row['script_hash']))
            if reservation_changed:
                if fingerprint(row['description'])!=row['fingerprint']:raise NoveltyIncomplete('Changed owned source is incomplete: '+row['episode'])
                item.update(kind='complete_reserved_source',source_text=row['description'],source_sha256=script_hash(row['description']),event_key=row['topic_key'])
            elif row['source_text'] is not None:
                if canonical is None or row['source_group']!=group or script_hash(row['source_text'])!=row['source_sha256'] or sha(canonical)!=row['canonical_sha256']:
                    raise NoveltyIncomplete('Saved canonical source provenance is invalid: '+row['episode'])
                item.update(kind='source_bound_canonical',canonical=canonical,source_sha256=row['source_sha256'])
            elif row['canonical'] is not None:
                # Legacy summaries remain labeled available summaries. They do
                # not acquire fabricated exact-source provenance on migration.
                item.update(kind='legacy_available_canonical',canonical=canonical,legacy_script_hash=row['script_hash'])
            elif row['description'] is not None:
                if fingerprint(row['description'])!=row['fingerprint']:
                    raise NoveltyIncomplete('Stored plot text is incomplete or changed; restore its owned source before whole-history review: '+row['episode'])
                item.update(kind='complete_reserved_source',source_text=row['description'],source_sha256=script_hash(row['description']),event_key=row['topic_key'])
            else:raise NoveltyIncomplete('Owned episode has no available plot: '+row['episode'])
            size=len(canonical_json(item));characters+=size
            if characters>MAX_SNAPSHOT_CHARACTERS:raise NoveltyIncomplete('Whole owned catalog exceeds explicit snapshot size limit; uncovered history is not unique.')
            entries.append({**item,'record_sha256':sha(item)})
        manifest=[{key:item[key] for key in ('episode_id','channel_id','kind','record_sha256')} for item in entries]
        result={'group_id':group,'catalog_version':version,'episode_id':episode_id,'total_records':total,'entries':entries,'manifest':manifest,'characters':characters}
        result['catalog_sha256']=sha({'group_id':group,'manifest':manifest})
        return result
    finally:db.close()


def batches(catalog):
    result=[];page=[];characters=CANONICAL_ALLOWANCE_CHARACTERS
    for item in catalog['entries']:
        size=len(canonical_json(item))
        if size+CANONICAL_ALLOWANCE_CHARACTERS>BATCH_CHARACTERS:
            raise NoveltyIncomplete('A complete owned plot exceeds the declared semantic request bound; canonicalize/restore this source explicitly: '+item['episode_id'])
        if page and (len(page)>=BATCH_RECORDS or characters+size>BATCH_CHARACTERS):
            result.append(page);page=[];characters=CANONICAL_ALLOWANCE_CHARACTERS
        page.append(item);characters+=size
    if page:result.append(page)
    if len(result)>MAX_BATCHES:raise NoveltyIncomplete('Full semantic review exceeds the explicit batch limit; no uncovered history was approved.')
    return [{'index':index,'covered_episode_ids':[item['episode_id'] for item in page],'records':page,'batch_sha256':sha(page)} for index,page in enumerate(result)]


def plan(data_dir,episode_id,*,source=None):
    if source is not None and (not source.strip() or len(source)>MAX_SOURCE_CHARACTERS):raise NoveltyIncomplete('A complete nonempty script within the declared 1M character source bound is required; no truncation is allowed.')
    catalog=snapshot(data_dir,episode_id);pages=batches(catalog)
    return {**catalog,'source_sha256':script_hash(source) if source is not None else None,'pages':pages,'canonicalization_calls':1,'comparison_calls':len(pages),'required_calls':1+len(pages),'coverage_status':'planned_complete_owned_catalog','limits':{'records':MAX_RECORDS,'batches':MAX_BATCHES,'records_per_batch':BATCH_RECORDS,'request_characters':BATCH_CHARACTERS,'source_characters':MAX_SOURCE_CHARACTERS}}


def unchanged(db,catalog):
    """Call inside the caller's BEGIN IMMEDIATE decision/reservation transaction."""
    group=db.execute("SELECT value FROM originality_scope WHERE key='group_id'").fetchone()
    version=db.execute("SELECT value FROM originality_state WHERE key='version'").fetchone()
    return bool(group and version and group[0]==catalog['group_id'] and version[0]==catalog['catalog_version'])
