from concurrent.futures import ThreadPoolExecutor
from datetime import date
import io

from fastapi.testclient import TestClient
from PIL import Image
import pytest

from studio.api import create_app
from studio.asset_rights import AssetRights, RightsDeclaration, assess, file_hash
from studio.store import Conflict, Store


def imported(tmp_path, ident='author-image'):
    store = Store(tmp_path)
    path = store.directory/'assets'/(ident+'.png')
    Image.new('RGB', (64, 64), 'red').save(path)
    return store.add_asset({'id': ident, 'name': path.name, 'path': str(path), 'category': 'image',
                            'hash': file_hash(path), 'metadata': {'type': 'image'}})


def declaration(asset, revision=0, **changes):
    return RightsDeclaration(sha256=asset['hash'], expected_revision=revision,
        **({'basis': 'own_work', 'author': 'Fixture author', 'source': 'Test-created PNG',
            'terms': 'Fixture declaration for editing and publication', 'modification': True,
            'youtube_publication': True, 'commercial_use': None, 'valid_from': '2026-01-01',
            'no_expiry': True, 'attribution': 'Fixture author'} | changes))


def test_real_bytes_versioned_revoke_and_fresh_store_no_inherited_authority(tmp_path):
    asset = imported(tmp_path/'source')
    rights = AssetRights(tmp_path/'source')
    empty = rights.view(asset)
    assert empty['revision'] == 0 and empty['assessment']['status'] == 'unresolved'
    first = rights.save(asset, declaration(asset))
    assert first['assessment']['status'] == 'declared_permitted'
    assert first['assessment']['legal_verification'] is False
    assert assess(first['current'], commercial=True)['reasons'] == ['commercial_use_unknown']
    revoked = AssetRights(tmp_path/'source').save(asset, declaration(asset, 1, state='revoked'))
    assert revoked['revision'] == 2 and revoked['assessment']['reasons'] == ['revoked']
    page = rights.view(asset, limit=1)
    assert page['history_total'] == 2 and page['next_offset'] == 1
    old = rights.view(asset, offset=1, limit=1)
    assert old['history'][0]['declaration']['state'] == 'active' and old['next_offset'] is None
    copied = imported(tmp_path/'fresh')
    assert copied['hash'] == asset['hash']
    assert AssetRights(tmp_path/'fresh').view(copied)['assessment']['reasons'] == ['missing_declaration']


def test_concurrent_cas_preserves_both_decisions_without_lost_update(tmp_path):
    asset = imported(tmp_path)
    def save(number):
        try:
            return AssetRights(tmp_path).save(asset, declaration(asset, author=str(number)))['revision']
        except Conflict:
            return 'conflict'
    with ThreadPoolExecutor(2) as pool:
        results = list(pool.map(save, [1, 2]))
    assert sorted(map(str, results)) == ['1', 'conflict']
    assert AssetRights(tmp_path).view(asset)['history_total'] == 1


def test_changed_bytes_and_wrong_hash_never_reuse_original_declaration(tmp_path):
    asset = imported(tmp_path)
    rights = AssetRights(tmp_path)
    rights.save(asset, declaration(asset))
    with pytest.raises(Conflict, match='другим байтам'):
        rights.save(asset, declaration(asset, 1).model_copy(update={'sha256':'0'*64}))
    Image.new('RGB', (64, 64), 'blue').save(asset['path'])
    with pytest.raises(Conflict, match='Байты материала изменились'):
        rights.view(asset)
    with pytest.raises(Conflict, match='Байты материала изменились'):
        rights.save(asset, declaration(asset, 1))
    assert rights.latest(asset['id'])['revision'] == 1


def test_period_and_denied_actions_remain_explicit(tmp_path):
    asset = imported(tmp_path)
    record = {'declaration': declaration(asset, no_expiry=False, valid_through='2026-01-31',
                                        youtube_publication=False).model_dump(mode='json')}
    assert assess(record, on=date(2025,12,31))['reasons'] == ['not_yet_valid','youtube_publication_denied']
    assert assess(record, on=date(2026,2,1))['reasons'] == ['expired','youtube_publication_denied']
    record['declaration']['valid_through'] = None
    assert 'unknown_period' in assess(record)['reasons']


def test_actual_import_api_save_restart_conflict_and_unknown_permissions(tmp_path):
    raw = io.BytesIO(); Image.new('RGB', (64,64), 'green').save(raw, format='PNG')
    headers = {'X-Felinema':'1'}
    app = create_app(tmp_path)
    with TestClient(app) as client:
        asset = client.post('/api/assets',headers=headers,files={'file':('authored.png',raw.getvalue(),'image/png')}).json()['assets'][0]
        url = '/api/assets/'+asset['id']+'/rights'
        original = client.get(url).json()
        assert original['assessment']['status'] == 'unresolved'
        body = declaration(asset).model_dump(mode='json')
        assert client.put(url,json=body).status_code == 403
        saved = client.put(url,headers=headers,json=body)
        assert saved.status_code == 200 and saved.json()['revision'] == 1
        assert client.put(url,headers=headers,json=body).status_code == 409
        assert client.put(url,headers=headers,json=body|{'expected_revision':1,'youtube_publication':'true'}).status_code == 422
        assert client.get(url+'?limit=0').status_code == 400
    with TestClient(create_app(tmp_path)) as client:
        restored = client.get(url).json()
        assert restored['current']['declaration']['attribution'] == 'Fixture author'
        assert restored['revision'] == 1
        unknown = client.put(url,headers=headers,json=body|{'expected_revision':1,'youtube_publication':None}).json()
        assert 'youtube_publication_unknown' in unknown['assessment']['reasons']
