"""Portable creative profiles; authority and credentials never travel with a preset."""
from __future__ import annotations

import json
import re
import uuid

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field

from studio.runtime import redact
from .courses import CourseProfile, stamp


class PresetDocument(BaseModel):
    model_config = ConfigDict(extra='forbid')
    format: str = Field(pattern=r'^felinema-creative-preset$')
    version: int = Field(ge=1, le=1)
    name: str = Field(min_length=1, max_length=120)
    profile: CourseProfile


def preset_name(value):
    value = value.strip()
    if not value or len(value) > 120 or redact(value) != value or re.search(r'\bsk-(?:proj-)?[A-Za-z0-9_-]{16,}', value):
        raise ValueError('Название пресета: от 1 до 120 символов, без секретов')
    return value


def portable_profile(value):
    """Validate arbitrary character/branding fields too, before storage or export."""
    def inspect(item, depth=0):
        if depth > 12:
            raise ValueError('Слишком глубокий документ пресета')
        if isinstance(item, dict):
            for key, child in item.items():
                if re.search(r'(?i)(password|secret|token|api.?key|authorization|cookie|credential|publish|approval|budget)', key):
                    raise ValueError('Творческий пресет не содержит ключи, токены, права публикации или бюджеты')
                inspect(child, depth + 1)
        elif isinstance(item, list):
            for child in item:
                inspect(child, depth + 1)
        elif isinstance(item, str):
            if redact(item) != item or re.search(r'\bsk-(?:proj-)?[A-Za-z0-9_-]{16,}', item):
                raise ValueError('Удалите секреты из текста творческого пресета')
    if len(json.dumps(value, ensure_ascii=False).encode()) > 131072:
        raise ValueError('Творческий пресет не может превышать 128 КиБ')
    inspect(value)
    return CourseProfile.model_validate(value).model_dump()


class CreativePresets:
    def __init__(self, service):
        self.service = service
        with service.db() as db:
            db.execute('CREATE TABLE IF NOT EXISTS creative_presets(id TEXT PRIMARY KEY,name TEXT NOT NULL,profile TEXT NOT NULL,revision INTEGER NOT NULL,favorite INTEGER NOT NULL,created TEXT NOT NULL,updated TEXT NOT NULL)')

    @staticmethod
    def public(row):
        value = dict(row)
        value['profile'] = json.loads(value['profile'])
        value['favorite'] = bool(value['favorite'])
        return value

    def catalog(self):
        with self.service.db() as db:
            return [self.public(row) for row in db.execute('SELECT * FROM creative_presets ORDER BY favorite DESC,updated DESC,id')]

    def get(self, ident):
        with self.service.db() as db:
            row = db.execute('SELECT * FROM creative_presets WHERE id=?', (ident,)).fetchone()
        if not row:
            raise ValueError('Творческий пресет не найден')
        return self.public(row)

    def create(self, name, profile):
        profile = portable_profile(profile)
        name = preset_name(name)
        ident = uuid.uuid4().hex
        with self.service.db() as db:
            db.execute('INSERT INTO creative_presets VALUES(?,?,?,?,?,?,?)', (ident, name, json.dumps(profile, ensure_ascii=False), 1, 0, stamp(), stamp()))
        return self.get(ident)

    def update(self, ident, revision, name, favorite):
        name = preset_name(name)
        with self.service.db() as db:
            changed = db.execute('UPDATE creative_presets SET name=?,favorite=?,revision=revision+1,updated=? WHERE id=? AND revision=?', (name, int(favorite), stamp(), ident, revision))
            if changed.rowcount != 1:
                raise ValueError('Пресет уже изменён; обновите библиотеку')
        return self.get(ident)

    def export(self, ident):
        value = self.get(ident)
        return PresetDocument(format='felinema-creative-preset', version=1, name=preset_name(value['name']), profile=portable_profile(value['profile'])).model_dump()


class CreatePreset(BaseModel):
    model_config = ConfigDict(extra='forbid')
    name: str = Field(min_length=1, max_length=120)
    profile: dict


class UpdatePreset(BaseModel):
    model_config = ConfigDict(extra='forbid')
    revision: int = Field(ge=1)
    name: str = Field(min_length=1, max_length=120)
    favorite: bool


class ApplyPreset(BaseModel):
    model_config = ConfigDict(extra='forbid')
    channel_id: str = Field(min_length=1, max_length=200)
    expected_latest_id: str | None = None
    expected_latest_state: str | None = None


def create_router(service):
    router = APIRouter(prefix='/creative-presets')
    presets = CreativePresets(service)

    @router.get('')
    def catalog():
        return presets.catalog()

    @router.post('')
    def create(payload: CreatePreset):
        return presets.create(payload.name, payload.profile)

    @router.post('/validate-import')
    def validate_import(payload: PresetDocument):
        profile = portable_profile(payload.profile.model_dump())
        return {**payload.model_dump(), 'name': preset_name(payload.name), 'profile': profile}

    @router.post('/import')
    def import_preset(payload: PresetDocument):
        return presets.create(payload.name, payload.profile.model_dump())

    @router.put('/{ident}')
    def update(ident: str, payload: UpdatePreset):
        return presets.update(ident, payload.revision, payload.name, payload.favorite)

    @router.post('/{ident}/copy')
    def copy(ident: str):
        value = presets.get(ident)
        return presets.create(value['name'][:110] + ' · копия', value['profile'])

    @router.get('/{ident}/export')
    def export(ident: str):
        return JSONResponse(presets.export(ident), headers={'Content-Disposition': 'attachment; filename="felinema-creative-preset.json"'})

    @router.post('/{ident}/apply')
    def apply(ident: str, payload: ApplyPreset):
        value = presets.get(ident)
        return service.courses.import_profile(payload.channel_id, portable_profile(value['profile']), expected_latest_id=payload.expected_latest_id, expected_latest_state=payload.expected_latest_state, preset_id=ident)

    return router
