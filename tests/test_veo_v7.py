"""Official Veo request contracts with synthetic responses, decoded real MP4s.

No live model call or provider-quality claim. Test tariffs are synthetic only.
"""
from datetime import datetime,timezone
import json
from pathlib import Path
import subprocess

import httpx
import pytest
from PIL import Image

from autotube.models import StoryConfig
from studio.cloud import ProviderClient,UnknownOutcome,UnverifiedPricing,_filehash,set_model_tariff
from studio.providers import ProviderError,get_model
from studio.runtime import ffmpeg
from studio.veo import VEO_PROFILES,validate_veo_selection,veo_preflight

BASE='fal-ai/veo3.1/image-to-video'


@pytest.fixture
def image(tmp_path):
    path=tmp_path/'input.png';Image.new('RGB',(1280,720),'#576a78').save(path);return path


@pytest.fixture(scope='module')
def video(tmp_path_factory):
    path=tmp_path_factory.mktemp('veo-contract')/'motion.mp4'
    subprocess.run([ffmpeg(),'-v','error','-f','lavfi','-i','testsrc2=s=1280x720:r=24:d=4','-c:v','libx264','-preset','ultrafast','-threads','2','-pix_fmt','yuv420p','-an',str(path)],check=True)
    return path.read_bytes()


def client(tmp_path,image,handler,monkeypatch,model=BASE,reviewed=True):
    monkeypatch.setenv('FAL_KEY','synthetic-test-credential')
    if reviewed:
        set_model_tariff(tmp_path,model,usd=.1,unit='second',source='https://fal.ai/models/'+VEO_PROFILES[model]['endpoint'],checked_at=datetime.now(timezone.utc).date().isoformat(),reviewed=True,note='SYNTHETIC TEST RATE; not a provider price')
    result=ProviderClient(tmp_path,'veo-contract-job',20,approved=True,transport=httpx.MockTransport(handler),poll_interval=0,timeout_seconds=.1)
    result._sources[_filehash(image)]='https://fal.media/input.png'
    return result


def queue(video,calls,fail_download=False):
    failed=False
    def handle(request):
        nonlocal failed
        calls.append(request)
        if request.method=='POST':
            ident='request-'+str(sum(r.method=='POST' for r in calls))
            return httpx.Response(200,json={'request_id':ident})
        if request.url.host=='fal.media':
            assert 'authorization' not in request.headers
            if fail_download and not failed:
                failed=True;return httpx.Response(503)
            return httpx.Response(200,content=video)
        if request.url.path.endswith('/status'):return httpx.Response(200,json={'status':'COMPLETED'})
        return httpx.Response(200,json={'video':{'url':'https://fal.media/output.mp4'}})
    return handle


def test_registry_profiles_are_explicit_and_prices_not_fabricated():
    assert len(VEO_PROFILES)==8
    for ident in VEO_PROFILES:
        info=get_model(ident)
        assert info['model_id']==info['endpoint'] and '@' not in info['endpoint']
        assert info['pricing_verified'] is False and info['price']['usd'] is None
        assert info['availability_verified'] is False and info['schema_verified'] is True
        assert info['tariff_scope']['resolution']==info['native_resolution']
    assert BASE+'@2160p' in VEO_PROFILES
    assert 'fal-ai/veo3.1/lite/image-to-video@2160p' not in VEO_PROFILES


@pytest.mark.parametrize('seconds',[3,5,7,10,True,float('nan')])
def test_unsupported_durations_are_never_rounded(seconds):
    with pytest.raises(ProviderError,match='4, 6 или 8'):validate_veo_selection(BASE,'720p',seconds)


def test_resolution_profile_must_match_and_preflight_keeps_square_explicit():
    with pytest.raises(ProviderError,match='не совпадает'):validate_veo_selection(BASE,'2160p',4)
    config=StoryConfig(animation_provider='fal',animation_model=BASE,animation_resolution='720p',clip_seconds=4,orientation='square')
    assert any('Квадрат' in error for error in veo_preflight(config))
    config.orientation='landscape';assert veo_preflight(config)==[]


def test_real_decoded_video_queue_payload_and_cache_for_every_scene(tmp_path,image,video,monkeypatch):
    calls=[];provider=client(tmp_path,image,queue(video,calls),monkeypatch)
    config=StoryConfig(script_text='Разные сцены сохраняют весь рассказ.',generation_count=3,animated_scene_count=None,animation_provider='fal',animation_model=BASE,animation_resolution='720p',clip_seconds=4)
    assert config.animation_indices()=={0,1,2}
    for scene in sorted(config.animation_indices()):
        result=provider.generate_animation(image,f'An object moves in scene {scene}.',BASE,'720p',4,tmp_path/f'scene-{scene}.mp4',seed=scene,scene_id=str(scene))
        assert result['ai_generated'] and result['duration']==pytest.approx(4,.05)
        assert result['width']==1280 and result['height']==720 and result['provider_model_id']==BASE
    config.output_resolution='2160p'
    for scene in sorted(config.animation_indices()):
        assert provider.generate_animation(image,f'An object moves in scene {scene}.',BASE,'720p',4,tmp_path/f'export-4k-{scene}.mp4',seed=scene,scene_id=str(scene))['cached']
    submits=[r for r in calls if r.method=='POST'];assert len(submits)==3
    for request in submits:
        body=json.loads(request.content)
        assert request.url.path=='/'+BASE
        assert body['duration']=='4s' and body['resolution']=='720p'
        assert body['generate_audio'] is False and body['auto_fix'] is False
        assert body['aspect_ratio']=='16:9' and 'num_frames' not in body
    assert provider.ledger.summary()['total_accounted_usd']==pytest.approx(3*4*.1*1.15)
    provider.close()


def test_unknown_submit_survives_restart_without_duplicate_post(tmp_path,image,monkeypatch):
    calls=[]
    def unavailable(request):calls.append(request);raise httpx.ReadTimeout('lost response',request=request)
    for _ in range(2):
        provider=client(tmp_path,image,unavailable,monkeypatch)
        with pytest.raises(UnknownOutcome):provider.generate_animation(image,'A leaf moves.',BASE,'720p',4,tmp_path/'never.mp4')
        assert provider.ledger.summary()['unknown_operations']
        provider.close()
    assert len(calls)==1


def test_download_resume_reuses_saved_request(tmp_path,image,video,monkeypatch):
    calls=[];handler=queue(video,calls,fail_download=True)
    provider=client(tmp_path,image,handler,monkeypatch)
    with pytest.raises(ProviderError,match='503'):provider.generate_animation(image,'A leaf moves.',BASE,'720p',4,tmp_path/'scene.mp4')
    provider.close();provider=client(tmp_path,image,handler,monkeypatch)
    result=provider.generate_animation(image,'A leaf moves.',BASE,'720p',4,tmp_path/'scene.mp4')
    assert result['cached'] and sum(r.method=='POST' for r in calls)==1
    provider.close()


def test_unknown_price_never_submits_even_with_generic_unverified_override(tmp_path,image,monkeypatch):
    provider=client(tmp_path,image,lambda r:pytest.fail('No network allowed'),monkeypatch,reviewed=False)
    provider.allow_unverified_pricing=True
    with pytest.raises(UnverifiedPricing):provider.generate_animation(image,'A leaf moves.',BASE,'720p',4,tmp_path/'none.mp4')
    provider.close()


def test_1080_tariff_is_independent_and_720_output_is_rejected_without_regeneration(tmp_path,image,video,monkeypatch):
    calls=[];model=BASE+'@1080p';provider=client(tmp_path,image,queue(video,calls),monkeypatch,model=model)
    for _ in range(2):
        with pytest.raises(ProviderError,match='ниже выбранного'):provider.generate_animation(image,'A leaf moves.',model,'1080p',4,tmp_path/'scene.mp4')
    submits=[r for r in calls if r.method=='POST'];assert len(submits)==1
    assert submits[0].url.path=='/'+BASE and json.loads(submits[0].content)['resolution']=='1080p'
    provider.close()


def test_interrupted_poll_resumes_the_persisted_request_without_new_submit(tmp_path,image,video,monkeypatch):
    calls=[];base=queue(video,calls);fail=[True]
    def handle(request):
        if request.url.path.endswith('/status') and fail[0]:
            fail[0]=False;calls.append(request);return httpx.Response(401)
        return base(request)
    provider=client(tmp_path,image,handle,monkeypatch)
    with pytest.raises(ProviderError,match='401'):provider.generate_animation(image,'A falling leaf.',BASE,'720p',4,tmp_path/'scene.mp4')
    provider.close();provider=client(tmp_path,image,handle,monkeypatch)
    assert provider.generate_animation(image,'A falling leaf.',BASE,'720p',4,tmp_path/'scene.mp4')['duration']==pytest.approx(4,.05)
    assert sum(r.method=='POST' for r in calls)==1
    provider.close()


@pytest.mark.parametrize('model',list(VEO_PROFILES))
def test_every_profile_uses_only_official_endpoint_and_documented_fields(tmp_path,image,monkeypatch,model):
    calls=[];profile=VEO_PROFILES[model];resolution=profile['native_resolution']
    provider=client(tmp_path,image,queue(b'unused-contract-bytes',calls),monkeypatch,model=model)
    # Payload-only coverage of all variants; real decoded media is tested above.
    short=int(resolution.removesuffix('p'))
    monkeypatch.setattr(provider,'_download',lambda *a,**k:{'provider':'fal','duration':6,'width':round(short*16/9),'height':short})
    provider.generate_animation(image,'A flowing stream.',model,resolution,6,tmp_path/'not-a-real-render.mp4')
    submit=next(r for r in calls if r.method=='POST');payload=json.loads(submit.content)
    assert submit.url.path=='/'+profile['endpoint'] and '@' not in str(submit.url)
    assert payload['resolution']==('4k' if resolution=='2160p' else resolution)
    assert payload['duration']=='6s' and payload['generate_audio'] is False and payload['auto_fix'] is False
    provider.close()


@pytest.mark.parametrize('model',[BASE,'fal-ai/longcat-video/distilled/image-to-video/720p'])
def test_cached_animation_needs_no_key_approval_upload_or_post(tmp_path,image,video,monkeypatch,model):
    calls=[]
    if model==BASE:provider=client(tmp_path,image,queue(video,calls),monkeypatch)
    else:
        monkeypatch.setenv('FAL_KEY','synthetic-test-credential')
        provider=ProviderClient(tmp_path,'longcat-cache',20,approved=True,transport=httpx.MockTransport(queue(video,calls)),poll_interval=0)
        provider._sources[_filehash(image)]='https://fal.media/input.png'
    first=provider.generate_animation(image,'A stream flows.',model,'720p',4,tmp_path/'first.mp4',seed=8)
    provider.approved=False;provider._sources.clear()
    monkeypatch.setattr('studio.cloud.get_key',lambda *a,**k:None)
    monkeypatch.setattr(provider,'_image_source',lambda *a:pytest.fail('Cached operation must not resolve or upload an image'))
    provider.client.close();provider.download_client.close()
    second=provider.generate_animation(image,'A stream flows.',model,'720p',4,tmp_path/'second.mp4',seed=8)
    assert second['cached'] and Path(first['path']).read_bytes()==Path(second['path']).read_bytes()
    assert sum(r.method=='POST' for r in calls)==1


def test_cached_nano_references_need_no_key_approval_or_upload(tmp_path,image,monkeypatch):
    import io
    buffer=io.BytesIO();Image.new('RGB',(64,64),'green').save(buffer,format='PNG')
    calls=[]
    base=queue(buffer.getvalue(),calls)
    def handle(request):
        if request.method!='POST' and request.url.host!='fal.media' and not request.url.path.endswith('/status'):
            calls.append(request);return httpx.Response(200,json={'images':[{'url':'https://fal.media/output.png'}]})
        return base(request)
    monkeypatch.setenv('FAL_KEY','synthetic-test-credential')
    provider=ProviderClient(tmp_path,'nano-cache',20,approved=True,transport=httpx.MockTransport(handle),poll_interval=0)
    provider._sources[_filehash(image)]='https://fal.media/input.png'
    first=provider.generate_image('Keep this palette.','fal-ai/nano-banana-pro',64,64,tmp_path/'first.png',references=[image])
    provider.approved=False;provider._sources.clear()
    monkeypatch.setattr('studio.cloud.get_key',lambda *a,**k:None)
    monkeypatch.setattr(provider,'_image_source',lambda *a:pytest.fail('Cached references must not be uploaded'))
    provider.client.close();provider.download_client.close()
    second=provider.generate_image('Keep this palette.','fal-ai/nano-banana-pro',64,64,tmp_path/'second.png',references=[image])
    assert second['cached'] and Path(first['path']).read_bytes()==Path(second['path']).read_bytes()
    assert sum(r.method=='POST' for r in calls)==1
