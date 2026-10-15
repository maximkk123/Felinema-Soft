import hashlib
import io

import httpx
import pytest
from PIL import Image

from studio.cloud import ProviderClient
from studio.providers import ProviderError


def test_local_reference_upload_is_actual_bytes_cached_and_no_cdn_api_key(tmp_path,monkeypatch):
    monkeypatch.setenv('FAL_KEY','synthetic-test-secret')
    source=tmp_path/'личный файл.png';Image.new('RGB',(128,128),'blue').save(source)
    calls=[]
    def handler(request):
        calls.append(request)
        if request.url.host=='rest.fal.ai':
            assert request.headers['Authorization']=='Key synthetic-test-secret'
            assert b'private' not in request.content
            return httpx.Response(200,json={'upload_url':'https://storage.googleapis.com/fal-test/signed','file_url':'https://v3.fal.media/files/source.png'})
        assert request.method=='PUT' and request.url.host=='storage.googleapis.com'
        assert 'Authorization' not in request.headers
        assert request.content==source.read_bytes()
        return httpx.Response(200)
    transport=httpx.MockTransport(handler)
    for _ in range(2):
        client=ProviderClient(tmp_path,'job',2,approved=True,transport=transport)
        assert client._image_source(source)=='https://v3.fal.media/files/source.png'
        client.close()
    assert len(calls)==2
    saved=next((tmp_path/'provider-cache/uploads').glob('*.json')).read_text()
    assert 'synthetic-test-secret' not in saved and 'signed' not in saved


def test_unapproved_transfer_and_untrusted_storage_stop_before_upload(tmp_path,monkeypatch):
    monkeypatch.setenv('FAL_KEY','synthetic-test-secret')
    source=tmp_path/'image.png';Image.new('RGB',(64,64)).save(source)
    calls=[]
    def handler(request):
        calls.append(request)
        return httpx.Response(200,json={'upload_url':'https://evil.example/upload','file_url':'https://v3.fal.media/image.png'})
    client=ProviderClient(tmp_path,'job',2,transport=httpx.MockTransport(handler))
    with pytest.raises(ProviderError,match='разрешения'):client._image_source(source)
    assert not calls
    client.approved=True
    with pytest.raises(ProviderError,match='CDN'):client._image_source(source)
    assert len(calls)==1
    client.close()


def test_waiting_for_same_upload_can_be_cancelled_without_network(tmp_path, monkeypatch):
    import threading
    from filelock import FileLock
    from studio.runtime import Cancelled

    monkeypatch.setenv('FAL_KEY','synthetic-test-secret')
    source=tmp_path/'image.png';Image.new('RGB',(64,64)).save(source)
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    client=ProviderClient(tmp_path,'job',2,approved=True,
        transport=httpx.MockTransport(lambda request:pytest.fail('Cancelled waiter must not upload')))
    cache=client.cache_dir/'uploads';cache.mkdir()
    checked=threading.Event();cancelled=threading.Event();errors=[]
    def check():
        checked.set()
        if cancelled.is_set():raise Cancelled('cancelled')
    monkeypatch.setattr(client,'_check',check)
    def upload():
        try:client._image_source(source)
        except BaseException as exc:errors.append(exc)
    with FileLock(str(cache/(digest+'.lock'))):
        worker=threading.Thread(target=upload,daemon=True);worker.start()
        assert checked.wait(2)
        cancelled.set();worker.join(2)
        assert not worker.is_alive()
    assert len(errors)==1 and isinstance(errors[0],Cancelled)
    client.close()
