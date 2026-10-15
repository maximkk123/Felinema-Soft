from pathlib import Path

from fastapi.testclient import TestClient
from PIL import Image, ImageDraw
import pytest

from studio.api import create_app
from studio.camera_analysis import digest
from studio.runtime import atomic_json


@pytest.fixture
def app_image(tmp_path):
    app=create_app(tmp_path)
    path=tmp_path/'assets'/'local.png';canvas=Image.new('RGB',(320,180),'white');ImageDraw.Draw(canvas).rectangle((100,50,210,130),fill='red');canvas.save(path)
    asset=app.state.store.add_asset({'id':'local','name':'local','path':str(path),'category':'image','hash':digest(path),'metadata':{'type':'image','width':320,'height':180}})
    return app,path,{'asset_id':asset['id'],'expected_sha256':asset['hash']}


def test_local_api_registered_asset_and_stale_hash_no_paid_ledger(app_image):
    app,path,payload=app_image
    with TestClient(app,headers={'X-Felinema':'1'}) as client:
        source=client.get('/api/camera/assets/local')
        assert source.status_code==200 and source.json()['hash']==payload['expected_sha256']
        assert str(app.state.data_dir) not in source.text
        response=client.post('/api/camera/analyze',json=payload)
        assert response.status_code==200,response.text
        assert response.json()['status']=='motion'
        assert str(app.state.data_dir) not in response.text
        assert client.post('/api/camera/analyze',json={**payload,'expected_sha256':'0'*64}).status_code==409
        assert client.post('/api/camera/analyze',json={**payload,'source':'/etc/passwd'}).status_code==422
        assert not (app.state.data_dir/'provider-ledger.sqlite3').exists()


def test_api_saved_block_uses_actual_scene_image_and_hash(app_image):
    app,path,payload=app_image
    job=app.state.store.enqueue({'mode':'story','kind':'automatic','config':{}})
    root=app.state.data_dir/'jobs'/job['id'];root.mkdir()
    atomic_json(root/'blocks.json',{'scenes':[{'block_id':'chosen','image':{'path':str(path),'sha256':payload['expected_sha256']}}]})
    body={'job_id':job['id'],'block_id':'chosen','expected_sha256':payload['expected_sha256']}
    with TestClient(app,headers={'X-Felinema':'1'}) as client:
        assert client.post('/api/camera/analyze',json=body).status_code==200
        assert client.post('/api/camera/analyze',json={**body,'block_id':'other'}).status_code==404
        path.write_bytes(b'changed')
        assert client.post('/api/camera/analyze',json=body).status_code==400


def test_api_rejects_registered_path_escape_and_symlink(app_image,tmp_path):
    app,path,payload=app_image
    outside=tmp_path/'outside.png';path.rename(outside);path.symlink_to(outside)
    with TestClient(app,headers={'X-Felinema':'1'}) as client:
        assert client.post('/api/camera/analyze',json=payload).status_code==400


def test_ocr_timeout_does_not_turn_unknown_text_into_safe_motion(app_image,monkeypatch):
    import studio.camera_analysis as analysis
    import subprocess
    app,path,_=app_image
    monkeypatch.setattr(analysis,'capabilities',lambda:{'face':{'available':False},'ocr':{'available':True},'version':'timeout-test'})
    def timeout(*args,**kwargs):raise subprocess.TimeoutExpired('tesseract',4)
    monkeypatch.setattr(analysis.subprocess,'run',timeout)
    from studio.camera import CameraTransform,resolve_auto_camera
    camera,report=resolve_auto_camera(CameraTransform(enabled=True),source=path,data_dir=app.state.data_dir,width=320,height=180,fit='pad',duration=12,scene_index=0)
    assert camera.preset=='static' and report['analysis']['coverage']['text']=='failed_or_timed_out'
