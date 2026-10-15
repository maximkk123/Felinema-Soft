"""Portable course library, real SQLite CAS and real HTTP JSON; no paid providers."""
from concurrent.futures import ThreadPoolExecutor
import json

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from fastapi.testclient import TestClient
import pytest

from autotube.creative_presets import CreativePresets, create_router
from autotube.service import AutoTubeService


def setup(path):
    service = AutoTubeService(path, lambda payload: payload, lambda: [], lambda _: None)
    profile = service.courses.propose('main')['candidate']['profile']
    return service, profile


def test_library_roundtrip_copy_rename_and_favorite_survive_restart(tmp_path):
    service, profile = setup(tmp_path)
    library = CreativePresets(service)
    original = library.create('Морские истории', profile)
    renamed = library.update(original['id'], original['revision'], 'Истории океана', True)
    with pytest.raises(ValueError, match='уже изменён'):
        library.update(original['id'], original['revision'], 'Старая правка', False)
    document = library.export(renamed['id'])
    assert set(document) == {'format', 'version', 'name', 'profile'}
    copy = library.create(document['name'] + ' · копия', document['profile'])
    assert copy['id'] != original['id'] and copy['profile'] == original['profile']
    restarted = CreativePresets(AutoTubeService(tmp_path, lambda p: p, lambda: [], lambda _: None))
    assert restarted.catalog()[0]['favorite'] is True
    assert restarted.get(renamed['id'])['name'] == 'Истории океана'


@pytest.mark.parametrize('field', ['access_token', 'password', 'publishing', 'budget'])
def test_nested_secrets_and_authority_are_rejected(tmp_path, field):
    service, profile = setup(tmp_path)
    profile['recurring_characters'] = [{'name': 'Анна', field: 'must-not-export'}]
    library = CreativePresets(service)
    with pytest.raises(ValueError, match='не содержит'):
        library.create('Небезопасный импорт', profile)
    assert library.catalog() == []


def test_literal_configured_secret_cannot_hide_in_prose(tmp_path, monkeypatch):
    service, profile = setup(tmp_path)
    monkeypatch.setenv('OPENAI_API_KEY', 'test-actual-env-secret-123')
    profile['brief'] = 'Описание с test-actual-env-secret-123 внутри текста'
    with pytest.raises(ValueError, match='секреты'):
        CreativePresets(service).create('Секрет', profile)


def test_secret_in_library_name_is_rejected_on_create_and_rename(tmp_path):
    service, profile = setup(tmp_path)
    library = CreativePresets(service)
    secret = 'sk-proj-' + 'x' * 24
    with pytest.raises(ValueError, match='без секретов'):
        library.create(secret, profile)
    saved = library.create('Истории', profile)
    with pytest.raises(ValueError, match='без секретов'):
        library.update(saved['id'], saved['revision'], secret, False)
    assert library.export(saved['id'])['name'] == 'Истории'


def test_apply_is_new_candidate_and_preserves_pinned_course_and_permissions(tmp_path):
    service, profile = setup(tmp_path)
    candidate = service.courses.state('main')['candidate']
    service.courses.approve('main', candidate['id'], candidate['version'])
    _, channel = service.channel_config('main')
    service.save_channel({'niche': channel.niche.model_dump() | {'trust_auto_selection': True, 'require_initial_approval': False}}, 'main')
    before = service.config().model_dump()
    profile['niche'] = 'Самостоятельная новая ниша'
    library = CreativePresets(service)
    item = library.create('Новый курс', profile)
    state = service.courses.import_profile('main', item['profile'], expected_latest_id=candidate['id'], expected_latest_state='active', preset_id=item['id'])
    assert state['active']['id'] == candidate['id']
    assert state['candidate']['profile']['niche'] == profile['niche']
    assert state['candidate']['approval'] is None
    assert state['candidate']['version'] == candidate['version'] + 1
    assert service.config().model_dump() == before
    assert service.budget_summary('main')['reserved_usd'] == 0
    assert 'preset_import' == state['candidate']['method']


def test_concurrent_apply_does_not_overwrite_newer_candidate(tmp_path):
    service, profile = setup(tmp_path)
    previous = service.courses.state('main')['candidate']
    def apply():
        try:
            return service.courses.import_profile('main', profile, expected_latest_id=previous['id'], expected_latest_state='candidate', preset_id='local-test')
        except ValueError:
            return None
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda _: apply(), range(2)))
    assert sum(value is not None for value in results) == 1
    assert len(service.courses.state('main')['history']) == 2


def test_approval_after_preview_conflicts_with_apply(tmp_path):
    service, profile = setup(tmp_path)
    previous = service.courses.state('main')['candidate']
    service.courses.approve('main', previous['id'], previous['version'])
    with pytest.raises(ValueError, match='Курс изменился'):
        service.courses.import_profile('main', profile, expected_latest_id=previous['id'], expected_latest_state='candidate', preset_id='local-test')
    assert service.courses.state('main')['active']['id'] == previous['id']


def test_http_export_import_is_validated_and_has_no_authority(tmp_path):
    service, profile = setup(tmp_path)
    app = FastAPI()
    app.add_exception_handler(ValueError, lambda request, exc: JSONResponse({'detail': str(exc)}, status_code=422))
    app.include_router(create_router(service))
    client = TestClient(app)
    created = client.post('/creative-presets', json={'name': 'Мой курс', 'profile': profile}).json()
    exported = client.get(f"/creative-presets/{created['id']}/export")
    assert 'attachment' in exported.headers['content-disposition']
    document = exported.json()
    assert document['profile'] == profile
    assert client.post('/creative-presets/validate-import', json=document).status_code == 200
    assert len(client.get('/creative-presets').json()) == 1  # Preview does not write.
    imported = client.post('/creative-presets/import', json=document)
    assert imported.status_code == 200
    assert imported.json()['id'] != created['id']
    assert client.post('/creative-presets/import', json=document | {'approved': True}).status_code == 422
    assert client.post('/creative-presets/import', json=document | {'version': 99}).status_code == 422
    assert client.post('/creative-presets/import', json=document | {'profile': profile | {'publishing': {'enabled': True}}}).status_code == 422
    assert all('approval' not in row and 'channel_id' not in row for row in client.get('/creative-presets').json())
