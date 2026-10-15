"""Explicit local-image transfer using the official fal-js storage protocol.

Only an authorized fal job may upload. API credentials are sent solely to the
fixed REST initiate endpoint; signed CDN PUT uses the separate credential-free
client. Media content hashes, never temporary upload URLs, identify the cache.
"""
from datetime import datetime, timezone
from contextlib import contextmanager
import json
from pathlib import Path

from filelock import FileLock, Timeout
from PIL import Image

from .providers import ProviderError, get_key
from .runtime import atomic_json

INITIATE='https://rest.fal.ai/storage/upload/initiate?storage_type=fal-cdn-v3'


@contextmanager
def _upload_lock(path, client):
    lock = FileLock(str(path))
    while True:
        client._check()
        try:
            lock.acquire(timeout=.1)
            break
        except Timeout:
            continue
    try:
        client._check()
        yield
    finally:
        lock.release()


def validate_upload_image(image):
    """Validate local bytes without credentials, network, cache or upload."""
    image=Path(image)
    if not image.is_file() or image.is_symlink() or not 0<image.stat().st_size<=20*1024*1024:
        raise ProviderError('Загрузите обычное изображение PNG/JPEG/WebP размером не более 20 MiB.')
    try:
        with Image.open(image) as source:
            kind=source.format
            if kind not in {'PNG','JPEG','WEBP'} or source.width>8192 or source.height>8192:
                raise ValueError('Unsupported image')
            source.verify()
    except (OSError,ValueError,SyntaxError):
        raise ProviderError('Изображение для fal повреждено или имеет неподдерживаемый формат/размер.') from None
    return image,kind


def upload_image(client,image):
    from .cloud import _filehash, _media_url
    import httpx
    if not client.approved:
        raise ProviderError('Передача локального изображения fal требует явного разрешения выбранного API-конвейера.')
    if not get_key('fal'):
        raise ProviderError('Для передачи изображения fal нужен ключ выбранного провайдера.')
    image,kind=validate_upload_image(image)
    digest=_filehash(image)
    cache=client.cache_dir/'uploads';cache.mkdir(exist_ok=True)
    record=cache/(digest+'.json')
    with _upload_lock(cache/(digest+'.lock'), client):
        client._check()
        if record.is_file():
            saved=json.loads(record.read_text(encoding='utf-8'))
            if saved.get('sha256')==digest:
                return _media_url(saved['file_url'])
        mime={'PNG':'image/png','JPEG':'image/jpeg','WEBP':'image/webp'}[kind]
        suffix={'PNG':'.png','JPEG':'.jpg','WEBP':'.webp'}[kind]
        try:
            response=client._post(INITIATE,json={'content_type':mime,'file_name':digest+suffix},headers=client._headers(post=True))
            if response.status_code not in (200,201):
                raise ProviderError('fal storage initiate: HTTP '+str(response.status_code))
            data=response.json()
            upload_url=_media_url(data.get('upload_url'))
            file_url=_media_url(data.get('file_url'))
            client._check()
            # Never pass Authorization to a presigned storage destination.
            with image.open('rb') as content:
                def chunks():
                    while chunk := content.read(64*1024):
                        client._check()
                        yield chunk
                uploaded=client.download_client.put(upload_url,content=chunks(),
                    headers={'Content-Type':mime,'Content-Length':str(image.stat().st_size)},timeout=120)
            if uploaded.status_code not in (200,201,204):
                raise ProviderError('fal storage upload: HTTP '+str(uploaded.status_code))
        except httpx.HTTPError:
            raise ProviderError('Передача изображения fal прервана; платная генерация ещё не отправлена.') from None
        except (KeyError,ValueError):
            raise ProviderError('Неизвестный ответ fal storage; генерация не отправлена.') from None
        if _filehash(image)!=digest:
            raise ProviderError('Изображение изменилось во время передачи; генерация не отправлена.')
        atomic_json(record,{'sha256':digest,'file_url':file_url,'uploaded_at':datetime.now(timezone.utc).isoformat(),
                            'provider':'fal','content_type':mime,'bytes':image.stat().st_size})
        client._sources[digest]=file_url
        return file_url
