"""Atomic per-channel source reservations shared with the editor render worker."""
from __future__ import annotations
import sqlite3
from pathlib import Path


def reserve_channel_source_clips(data_dir,episode_id,channel_id,clips,*,allow_reuse=False):
    from studio.store import Store
    store=Store(data_dir);selected=[]
    assets={ident:store.asset(ident) for ident in {clip['asset_id'] for clip in clips}}
    for clip in clips:
        asset=assets[clip['asset_id']];start=float(clip.get('start',0));end=float(clip.get('end') or asset['metadata'].get('duration',0))
        if not 0<=start<end<=float(asset['metadata'].get('duration',0))+.01:raise ValueError('A selected source interval lies outside the measured recording')
        if any(digest==asset['hash'] and min(end,stop)>max(start,begin) for digest,begin,stop in selected):raise ValueError('The same source interval occurs twice in this output')
        selected.append((asset['hash'],start,end))
    path=Path(data_dir)/'autotube'/'state.sqlite3';path.parent.mkdir(parents=True,exist_ok=True)
    db=sqlite3.connect(path,timeout=30)
    try:
        db.execute('CREATE TABLE IF NOT EXISTS source_intervals(episode TEXT NOT NULL,channel TEXT NOT NULL,asset_hash TEXT NOT NULL,start REAL NOT NULL,end REAL NOT NULL,UNIQUE(episode,asset_hash,start,end))')
        db.execute('BEGIN IMMEDIATE')
        for digest,start,end in selected:
            if not allow_reuse and db.execute('SELECT 1 FROM source_intervals WHERE channel=? AND asset_hash=? AND episode<>? AND start<? AND end>?',(channel_id,digest,episode_id,end,start)).fetchone():raise ValueError('This source interval is already reserved by another episode of this channel; choose unused material')
            db.execute('INSERT OR IGNORE INTO source_intervals VALUES(?,?,?,?,?)',(episode_id,channel_id,digest,start,end))
        db.commit()
    except Exception:db.rollback();raise
    finally:db.close()
    return {'reserved':len(selected),'episode_id':episode_id,'channel_id':channel_id,'policy':'explicit_reviewed_reuse' if allow_reuse else 'unused_intervals','retry':'same episode accumulates reservations without duplicates'}
