"""Owned-corpus coverage and no fabricated source authority; no model calls."""
import json
import sqlite3
import pytest
from autotube.novelty_catalog import connect,plan,fingerprint,sha,script_hash,unchanged,NoveltyIncomplete


def reservation(db,ident,text='A clockmaker found a letter and returned it to its owner.',channel='paused-channel'):
    db.execute('INSERT INTO story_reservations VALUES(?,?,?,?,?,?,?)',(ident,channel,'event-'+ident,fingerprint(text),text,'[]','2020-01-01'))


def test_every_owned_history_page_last_old_paused_and_no_foreign_workspace(tmp_path):
    first=tmp_path/'first';foreign=tmp_path/'other'
    with connect(first) as db:
        for i in range(101):reservation(db,f'owned-{i:04d}',channel='retired' if i==0 else 'paused')
        # Inert imported external history is deliberately not part of the union.
        db.execute('CREATE TABLE external_history(id TEXT,plot TEXT)');db.execute("INSERT INTO external_history VALUES('external','Foreign story')")
    with connect(foreign) as db:reservation(db,'foreign-private')
    result=plan(first,'candidate',source='A new complete narrative.')
    assert result['total_records']==101 and result['required_calls']==4
    assert [len(p['records']) for p in result['pages']]==[40,40,21]
    assert [i for p in result['pages'] for i in p['covered_episode_ids']]==[f'owned-{i:04d}' for i in range(101)]
    other=plan(foreign,'candidate');assert result['group_id']!=other['group_id']
    assert {i['episode_id'] for i in result['entries']}=={f'owned-{i:04d}' for i in range(101)}


def test_unified_episode_no_duplicate_and_exact_source_authority_is_explicit(tmp_path):
    text='Complete own source with ending.';canonical={'summary_en':'A complete plot','events_en':['First','Last'],'ending_en':'End'}
    with connect(tmp_path) as db:
        reservation(db,'same',text,'main');group=db.execute("SELECT value FROM originality_scope WHERE key='group_id'").fetchone()[0]
        db.execute('INSERT INTO semantic_plots VALUES(?,?,?,?,?)',('same','main',__import__('hashlib').sha256(' '.join(text.split()).encode()).hexdigest(),json.dumps(canonical),'{}'))
    legacy=plan(tmp_path,'candidate');assert legacy['total_records']==1 and legacy['entries'][0]['kind']=='legacy_available_canonical'
    with connect(tmp_path) as db:db.execute('INSERT INTO semantic_plot_sources VALUES(?,?,?,?,?)',('same',group,script_hash(text),text,sha(canonical)))
    current=plan(tmp_path,'candidate');assert current['entries'][0]['kind']=='source_bound_canonical' and current['entries'][0]['source_sha256']==script_hash(text)
    with connect(tmp_path) as db:db.execute("UPDATE semantic_plot_sources SET group_id='foreign' WHERE episode='same'")
    with pytest.raises(NoveltyIncomplete,match='provenance'):plan(tmp_path,'candidate')


def test_incomplete_legacy_source_never_approved_and_limits_are_explicit(tmp_path,monkeypatch):
    with connect(tmp_path) as db:
        reservation(db,'truncated','The complete story has an important ending.')
        db.execute("UPDATE story_reservations SET description='The complete story' WHERE episode='truncated'")
    with pytest.raises(NoveltyIncomplete,match='incomplete'):plan(tmp_path,'candidate')
    monkeypatch.setattr('autotube.novelty_catalog.MAX_RECORDS',0)
    with pytest.raises(NoveltyIncomplete,match='unseen'):plan(tmp_path,'candidate')


def test_catalog_delete_and_concurrent_reserved_idea_invalidates_decision_snapshot(tmp_path):
    with connect(tmp_path) as db:reservation(db,'old')
    frozen=plan(tmp_path,'candidate')
    with connect(tmp_path) as db:
        db.execute('BEGIN IMMEDIATE');assert unchanged(db,frozen)
    with connect(tmp_path) as db:reservation(db,'queued-new',channel='second')
    with connect(tmp_path) as db:
        db.execute('BEGIN IMMEDIATE');assert not unchanged(db,frozen)
    second=plan(tmp_path,'candidate')
    with connect(tmp_path) as db:db.execute("DELETE FROM story_reservations WHERE episode='old'")
    with connect(tmp_path) as db:assert not unchanged(db,second)


def test_new_reserved_revision_cannot_reuse_old_semantic_canonical(tmp_path):
    import hashlib
    original='Original ending.';changed='A wholly changed event sequence and ending.'
    with connect(tmp_path) as db:
        reservation(db,'edited',changed,'main')
        db.execute('INSERT INTO semantic_plots VALUES(?,?,?,?,?)',('edited','main',hashlib.sha256(original.encode()).hexdigest(),json.dumps({'summary_en':'Old summary','events_en':['Old event','Old ending'],'ending_en':'Old ending'}),'{}'))
    item=plan(tmp_path,'candidate')['entries'][0]
    assert item['kind']=='complete_reserved_source' and item['source_text']==changed


def test_exact_guard_covers_records_beyond_old_10000_window_and_full_source_storage(tmp_path):
    from autotube.service import AutoTubeService
    service=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    complete='An astronomer restored a telescope and discovered the comet.'
    with service.db() as db:
        reservation(db,'oldest',complete)
        db.execute("UPDATE story_reservations SET created='1900-01-01' WHERE episode='oldest'")
        for i in range(10001):reservation(db,f'recent-{i:05d}',text=f'Other local history record {i}.')
    with pytest.raises(ValueError,match='too similar'):
        service.courses.reserve_plot({'id':'candidate','channel':'main'},{'topic_key':'new title'},complete)
    with pytest.raises(ValueError,match='another channel'):
        service.courses.reserve_plot({'id':'oldest','channel':'main'},{'topic_key':'new title'},complete)
    long=' '.join('word'+str(i) for i in range(10000))+' The complete final ending.'
    service.courses.reserve_plot({'id':'long-new','channel':'main'},{'topic_key':'long complete source'},long)
    with service.db() as db:assert db.execute("SELECT description FROM story_reservations WHERE episode='long-new'").fetchone()[0]==long
