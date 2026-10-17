"""Workspace quota counts distinct verified OAuth identities, never draft labels.

Both OAuth entry points serialize acceptance through one OS file lock. Existing
bindings are reconciled against their secure token store; no secrets are copied
to this module's output or a separate quota database.
"""
from __future__ import annotations

from contextlib import contextmanager
import json
from pathlib import Path
import re
import sqlite3
from functools import lru_cache

from filelock import FileLock

LIMIT=100


@lru_cache(maxsize=32)
def _lock(path):
    return FileLock(path,timeout=30)


def connection_lock(directory):
    directory=Path(directory).resolve();directory.mkdir(parents=True,exist_ok=True)
    # One reentrant object per workspace permits the callback to hold the lock
    # before finish_connect changes a token, then run acceptance inside it.
    return _lock(str(directory/'.connected-channels.lock'))


def _rows(path,query):
    if not path.is_file():return []
    with sqlite3.connect(path.as_uri()+'?mode=ro',uri=True) as db:
        db.row_factory=sqlite3.Row
        return [dict(row) for row in db.execute(query)]


def verified_bindings(directory,*,stores=None,exclude=None):
    from autotube.publisher import SecureStore,SERVICE
    directory=Path(directory).resolve();stores=stores or {}
    namespaces={'autotube':SERVICE,'manual':'felinema.youtube'};candidates=[]
    config=_rows(directory/'autotube/state.sqlite3',"SELECT value FROM settings WHERE key='config'")
    if config:
        candidates.extend(('autotube',c['id'],c.get('youtube_channel_id')) for c in json.loads(config[0]['value']).get('channels',[]))
    for row in _rows(directory/'youtube/accounts.sqlite3','SELECT id,youtube_channel_id FROM accounts'):
        candidates.append(('manual',row['id'],row['youtube_channel_id']))
    result=[]
    for kind,ident,real_id in candidates:
        if not real_id or (kind,ident)==exclude:continue
        token=(stores.get(kind) or SecureStore(namespaces[kind])).get('token:'+ident)
        if token and token.get('youtube_channel_id')==real_id:
            result.append({'kind':kind,'profile_id':ident,'youtube_channel_id':real_id})
    return result


def quota_status(directory,*,stores=None):
    values=verified_bindings(directory,stores=stores)
    count=len({row['youtube_channel_id'] for row in values})
    return {'connected_limit':LIMIT,'verified_distinct_connected':count,'remaining':max(0,LIMIT-count),'local_profiles_count_toward_limit':False,
        'verification':'saved_official_oauth_identity','live_permission_refresh_performed':False}


@contextmanager
def accept_connection(directory,kind,ident,youtube_channel_id,*,stores=None):
    if kind not in {'manual','autotube'} or not re.fullmatch(r'UC[A-Za-z0-9_-]{22}',youtube_channel_id):raise ValueError('Нужен проверенный идентификатор YouTube.')
    directory=Path(directory);directory.mkdir(parents=True,exist_ok=True)
    with connection_lock(directory):
        values=verified_bindings(directory,stores=stores,exclude=(kind,ident))
        ids={row['youtube_channel_id'] for row in values}
        if youtube_channel_id not in ids and len(ids)>=LIMIT:
            raise ValueError('Уже подключено 100 разных каналов YouTube. Отключите один перед новым подключением; черновики не занимают этот лимит.')
        yield
