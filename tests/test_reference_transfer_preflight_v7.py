"""Invalid batches must never partially upload private source images."""
import httpx
import pytest
from PIL import Image

from studio.cloud import ProviderClient
from studio.providers import ProviderError


def test_later_invalid_reference_prevents_all_earlier_transfers(tmp_path,monkeypatch):
    monkeypatch.setenv('FAL_KEY','offline-test-key')
    valid=tmp_path/'valid.png';Image.new('RGB',(64,64),'blue').save(valid)
    invalid=tmp_path/'invalid.gif';Image.new('RGB',(64,64),'red').save(invalid)
    client=ProviderClient(tmp_path,'batch-preflight',2,approved=True,allow_unverified_pricing=True,transport=httpx.MockTransport(lambda _:pytest.fail('No HTTP request permitted')))
    sources=[]
    monkeypatch.setattr(client,'_image_source',lambda path:sources.append(path))
    try:
        with pytest.raises(ProviderError,match='неподдерживаемый формат'):
            client.generate_image('A referenced scene','fal-ai/nano-banana-pro',512,512,tmp_path/'output.png',references=[valid,invalid])
        assert sources==[] and client.ledger.summary('batch-preflight')['operation_count']==0
    finally:client.close()


@pytest.mark.parametrize('model,references,match',[
    ('fal-ai/flux/schnell',['missing.png'],'Референсные изображения'),
    ('fal-ai/nano-banana-pro/edit',[],'нужны референсные'),
    ('fal-ai/nano-banana-pro',['missing.png']*21,'Локальный предел Felinema'),
    ('fal-ai/nano-banana-pro','missing.png','списком изображений'),
])
def test_unsupported_image_request_cannot_transfer_any_source(tmp_path,model,references,match):
    client=ProviderClient(tmp_path,'invalid',2,approved=True,transport=httpx.MockTransport(lambda _:pytest.fail('No HTTP request permitted')))
    try:
        with pytest.raises(ProviderError,match=match):
            client.generate_image('A scene',model,512,512,tmp_path/'output.png',references=references)
        assert client.ledger.summary('invalid')['operation_count']==0
    finally:client.close()
