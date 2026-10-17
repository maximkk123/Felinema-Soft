"""Local, versioned declarations about exact imported bytes; no legal verdict."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
import sqlite3
from typing import Literal

from filelock import FileLock
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from .store import Conflict


class RightsDeclaration(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    expected_revision: int = Field(ge=0, strict=True)
    state: Literal['active', 'revoked'] = 'active'
    basis: Literal['unknown', 'own_work', 'license', 'permission', 'public_domain'] = 'unknown'
    author: str = Field(default='', max_length=1000)
    source: str = Field(default='', max_length=4000)
    terms: str = Field(default='', max_length=8000)
    attribution: str = Field(default='', max_length=4000)
    modification: bool | None = Field(default=None, strict=True)
    youtube_publication: bool | None = Field(default=None, strict=True)
    commercial_use: bool | None = Field(default=None, strict=True)
    valid_from: date | None = None
    valid_through: date | None = None
    no_expiry: bool = Field(default=False, strict=True)

    @field_validator('author', 'source', 'terms', 'attribution')
    @classmethod
    def plain_text(cls, value):
        if any(ord(c) < 32 and c not in '\n\t' for c in value):
            raise ValueError('Основание не должно содержать управляющие символы.')
        return value.strip()

    @model_validator(mode='after')
    def dates(self):
        if self.no_expiry and self.valid_through:
            raise ValueError('Выберите конечный срок либо явное отсутствие срока.')
        if self.valid_from and self.valid_through and self.valid_from > self.valid_through:
            raise ValueError('Срок основания заканчивается раньше начала.')
        return self


def file_hash(path):
    digest = hashlib.sha256()
    with Path(path).open('rb') as source:
        for chunk in iter(lambda: source.read(1024*1024), b''):
            digest.update(chunk)
    return digest.hexdigest()


def assess(record, *, on=None, commercial=False):
    """Unknown is never converted to an allowed publication."""
    on = on or datetime.now(timezone.utc).date()
    reasons = []
    value = record['declaration'] if record else None
    if not value:
        reasons.append('missing_declaration')
    else:
        if value['state'] != 'active': reasons.append('revoked')
        if value['basis'] == 'unknown': reasons.append('unknown_basis')
        if not value['author'] or not value['source'] or not value['terms']:
            reasons.append('incomplete_basis')
        if value['valid_from'] is None or (value['valid_through'] is None and not value['no_expiry']):
            reasons.append('unknown_period')
        if value['valid_from'] and on < date.fromisoformat(value['valid_from']): reasons.append('not_yet_valid')
        if value['valid_through'] and on > date.fromisoformat(value['valid_through']): reasons.append('expired')
        for action in ['modification', 'youtube_publication'] + (['commercial_use'] if commercial else []):
            if value[action] is not True: reasons.append(action + ('_denied' if value[action] is False else '_unknown'))
    return {'status': 'declared_permitted' if not reasons else 'unresolved', 'reasons': reasons,
            'on': on.isoformat(), 'commercial_use_required': commercial,
            'legal_verification': False, 'basis': 'local_user_declaration'}


class AssetRights:
    def __init__(self, directory):
        self.path = Path(directory)/'asset-rights.sqlite3'
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with FileLock(str(self.path)+'.init.lock', timeout=30):
            with self.db() as db:
                db.execute('PRAGMA journal_mode=WAL')
                db.execute('''CREATE TABLE IF NOT EXISTS declarations(
                    asset_id TEXT NOT NULL, revision INTEGER NOT NULL, sha256 TEXT NOT NULL,
                    declaration TEXT NOT NULL, created TEXT NOT NULL,
                    PRIMARY KEY(asset_id,revision))''')

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    @staticmethod
    def record(row):
        return dict(row) | {'declaration': json.loads(row['declaration'])} if row else None

    def latest(self, asset_id):
        with self.db() as db:
            return self.record(db.execute('SELECT * FROM declarations WHERE asset_id=? ORDER BY revision DESC LIMIT 1', (asset_id,)).fetchone())

    @staticmethod
    def current_hash(asset):
        digest = file_hash(asset['path'])
        if digest != asset['hash']:
            raise Conflict('Байты материала изменились после импорта. Импортируйте новую версию; старое основание сохранено.')
        return digest

    def view(self, asset, *, offset=0, limit=25):
        if type(offset) is not int or offset < 0 or type(limit) is not int or not 1 <= limit <= 100:
            raise ValueError('Некорректная страница истории оснований.')
        digest = self.current_hash(asset)
        with self.db() as db:
            count = db.execute('SELECT count(*) FROM declarations WHERE asset_id=?', (asset['id'],)).fetchone()[0]
            latest = self.record(db.execute('SELECT * FROM declarations WHERE asset_id=? ORDER BY revision DESC LIMIT 1', (asset['id'],)).fetchone())
            rows = db.execute('SELECT * FROM declarations WHERE asset_id=? ORDER BY revision DESC LIMIT ? OFFSET ?', (asset['id'], limit, offset)).fetchall()
        matched = latest if latest and latest['sha256'] == digest else None
        return {'asset_id': asset['id'], 'sha256': digest, 'revision': latest['revision'] if latest else 0,
                'current': matched, 'assessment': assess(matched),
                'history': [self.record(row) for row in rows], 'history_total': count,
                'next_offset': offset+len(rows) if offset+len(rows) < count else None}

    def save(self, asset, declaration: RightsDeclaration):
        digest = self.current_hash(asset)
        if digest != declaration.sha256:
            raise Conflict('Основание относится к другим байтам материала.')
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            row = db.execute('SELECT max(revision) FROM declarations WHERE asset_id=?', (asset['id'],)).fetchone()
            revision = row[0] or 0
            if revision != declaration.expected_revision:
                raise Conflict('Основание уже изменено в другом окне. Загрузите текущую версию.')
            # Repeat at commit boundary; file replacement never inherits an old assertion.
            if self.current_hash(asset) != digest:
                raise Conflict('Материал изменился во время сохранения основания.')
            value = declaration.model_dump(mode='json', exclude={'expected_revision'})
            db.execute('INSERT INTO declarations VALUES(?,?,?,?,?)',
                       (asset['id'], revision+1, digest, json.dumps(value, ensure_ascii=False, sort_keys=True), datetime.now(timezone.utc).isoformat()))
        return self.view(asset)
