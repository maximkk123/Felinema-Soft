"""Local brand generation/binding tests; no external account is changed."""
from pathlib import Path
import hashlib

from fastapi.testclient import TestClient
from PIL import Image

from studio.api import create_app
from studio.store import Store


def test_brand_kit_registers_originals_and_reuses_them_across_retry(tmp_path):
    client=TestClient(create_app(tmp_path));headers={'X-Felinema':'1'}
    payload={'config':{'channel_name':'Океан и звёзды','tagline':'Истории и открытия'}}
    result=client.post('/api/thumbnail-templates/brand-kit',json=payload,headers=headers)
    assert result.status_code==200,result.text
    first=result.json();store=Store(tmp_path)
    assert first['api_cost_usd']==0 and first['youtube_changes_applied'] is False
    assert set(first['assets'])=={'avatar_asset_id','banner_asset_id'}
    for role,size in [('avatar',(800,800)),('banner',(2560,1440))]:
        asset=store.asset(first['assets'][role+'_asset_id'])
        with Image.open(asset['path']) as image:assert image.size==size
        assert asset['hash']==hashlib.sha256(Path(asset['path']).read_bytes()).hexdigest()
        assert asset['category']=='image'
        original=client.get(first['urls'][role+'.png'])
        assert hashlib.sha256(original.content).hexdigest()==asset['hash']
    guide=client.get(first['urls']['banner-safe-area.png'])
    assert hashlib.sha256(guide.content).hexdigest()!=store.asset(first['assets']['banner_asset_id'])['hash']
    repeated=client.post('/api/thumbnail-templates/brand-kit',json=payload,headers=headers).json()
    assert repeated['assets']==first['assets'] and repeated['urls']==first['urls']
    assert len(store.assets())==2
    current=client.get('/api/autotube/config').json()
    ident=current['channels'][0]['id'];publishing=current['channels'][0]['publishing']
    saved=client.put(f'/api/autotube/channels/{ident}/setup',headers=headers,json={'name':'Океан и звёзды',**first['assets']})
    assert saved.status_code==200,saved.text
    state=client.get(f'/api/autotube/channels/{ident}/setup').json()
    assert state['draft']['banner_asset_id']==first['assets']['banner_asset_id']
    assert state['draft']['avatar_asset_id']==first['assets']['avatar_asset_id']
    assert state['state']=='local_draft' and not state['branding_api_verified']
    assert client.get('/api/autotube/config').json()['channels'][0]['publishing']==publishing
    denied=client.post(f'/api/autotube/channels/{ident}/setup/apply-branding',headers=headers,json={'confirm':False})
    assert denied.status_code==422
