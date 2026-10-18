"""HTTP contract and durable journals; these are NOT live YouTube/OAuth tests."""
from datetime import datetime,timedelta,timezone
from io import BytesIO
import json

import httpx
from PIL import Image,ImageDraw,ImageOps
import pytest

from autotube.publisher import YouTubePublisher,PublicationBlocked


CHANNEL_ID='UC'+'x'*22
VIDEO_ID='existing-video'


class Secrets:
    def __init__(self):self.values={'token:main':{'access_token':'synthetic-secret-token','expires_at':9999999999,'youtube_channel_id':CHANNEL_ID}}
    def get(self,key):return self.values.get(key)
    def set(self,key,value):self.values[key]=value
    def delete(self,key):self.values.pop(key,None)


class Server:
    def __init__(self):
        self.requests=[]
        self.item={'id':VIDEO_ID,'snippet':{'channelId':CHANNEL_ID,'title':'Story','description':'Full description','tags':['two words','story'],'categoryId':'22','defaultLanguage':'en'},'status':{'privacyStatus':'private'}}
        self.read_status=200
        self.read_hook=None
        self.schedule_applied=True
        self.thumb_status=200
        self.thumb_timeout=False
        self.image=b''
        self.image_status=200

    def __call__(self,request):
        self.requests.append(request)
        if request.url.host=='i.ytimg.com':
            assert 'authorization' not in request.headers
            return httpx.Response(self.image_status,content=self.image,headers={'Content-Type':'image/jpeg'})
        assert request.headers['authorization']=='Bearer synthetic-secret-token'
        if request.method=='POST' and request.url.path.endswith('/videos'):
            self.submitted=json.loads(request.content)
            return httpx.Response(200,headers={'location':'https://www.googleapis.com/upload/session/existing'})
        if request.method=='PUT' and '/session/' in request.url.path:
            return httpx.Response(308) if request.headers.get('content-range')=='bytes */6' else httpx.Response(200,json={'id':VIDEO_ID})
        if request.method=='GET' and request.url.path.endswith('/videos'):
            if self.read_hook:self.read_hook()
            return httpx.Response(self.read_status,json={'items':[self.item]})
        if request.method=='PUT' and request.url.path.endswith('/videos'):
            if self.schedule_applied:self.item['status']=json.loads(request.content)['status']
            return httpx.Response(200,json=self.item)
        if request.method=='POST' and request.url.path.endswith('/thumbnails/set'):
            assert request.content.startswith((b'\xff\xd8',b'\x89PNG'))
            if self.thumb_timeout:raise httpx.ReadTimeout('Synthetic response lost')
            return httpx.Response(self.thumb_status,json={'items':[self.item['snippet'].get('thumbnails',{})]})
        raise AssertionError(str(request.url))

    def count(self,method,suffix):return sum(r.method==method and r.url.path.endswith(suffix) for r in self.requests)


def upload_fixture(tmp_path):
    server=Server();secrets=Secrets();publisher=YouTubePublisher(secrets_store=secrets,transport=httpx.MockTransport(server))
    video=tmp_path/'output.mp4';video.write_bytes(b'abcdef')
    args={'channel':'main','youtube_channel_id':CHANNEL_ID,'video':video,'metadata':{'title':'Story','description':'Full description','tags':['story','two words'],'language':'en'},'journal':tmp_path/'journal.json','publishing_enabled':True}
    return publisher,server,secrets,args


def thumbnail_fixture(tmp_path):
    publisher,server,secrets,args=upload_fixture(tmp_path)
    publisher.upload(**args)
    thumbnail=tmp_path/'thumbnail.jpg'
    picture=Image.new('RGB',(1280,720),'#134b66');draw=ImageDraw.Draw(picture)
    draw.rectangle((180,120,950,540),fill='#e7b7a5');draw.ellipse((300,160,700,500),fill='#30284e');draw.text((560,400),'FELINEMA requested image',fill='white')
    picture.save(thumbnail,quality=94)
    args={'channel':'main','youtube_channel_id':CHANNEL_ID,'video_id':VIDEO_ID,'thumbnail':thumbnail,'journal':args['journal']}
    # Simulate the platform resizing/re-encoding without claiming a real upload.
    image=BytesIO()
    with Image.open(thumbnail) as source:source.resize((640,360),Image.Resampling.LANCZOS).save(image,format='JPEG',quality=90)
    server.image=image.getvalue()
    server.item['snippet']['thumbnails']={'standard':{'url':'https://i.ytimg.com/vi/existing-video/sddefault.jpg','width':640,'height':360}}
    return publisher,server,secrets,args


def test_metadata_readback_proves_fields_and_survives_restart_without_duplicate(tmp_path):
    publisher,server,secrets,args=upload_fixture(tmp_path)
    result=publisher.upload(**args)
    assert result['metadata_readback']['verified'] and result['metadata_readback']['fields']['description']=='Full description'
    assert result['state']=='uploaded_private'
    restarted=YouTubePublisher(secrets_store=secrets,transport=httpx.MockTransport(server))
    assert restarted.upload(**args)['metadata_readback']['verified']
    assert server.count('POST','/videos')==1
    assert server.count('GET','/videos')==2
    assert 'synthetic-secret-token' not in args['journal'].read_text()


@pytest.mark.parametrize('field,value',[('title','Wrong'),('description','Truncated'),('tags',['different']),('categoryId','99'),('defaultLanguage','fr'),('channelId','UC'+'y'*22)])
def test_wrong_metadata_or_channel_blocks_schedule_and_retry_reuses_video(tmp_path,field,value):
    publisher,server,secrets,args=upload_fixture(tmp_path)
    original=server.item['snippet'][field];server.item['snippet'][field]=value
    args['publish_at']=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
    with pytest.raises(PublicationBlocked):publisher.upload(**args)
    state=json.loads(args['journal'].read_text())
    assert state['state']=='metadata_pending' and state['video_id']==VIDEO_ID and not state['metadata_readback']['verified']
    assert server.count('PUT','/videos')==0
    server.item['snippet'][field]=original
    restarted=YouTubePublisher(secrets_store=secrets,transport=httpx.MockTransport(server))
    assert restarted.upload(**args)['state']=='scheduled'
    assert server.count('POST','/videos')==1 and server.count('PUT','/videos')==1


def test_readback_get_failure_never_reuploads_or_schedules(tmp_path):
    publisher,server,_,args=upload_fixture(tmp_path);server.read_status=503
    with pytest.raises(PublicationBlocked,match='read-back'):publisher.upload(**args)
    server.read_status=200
    assert publisher.upload(**args)['metadata_readback']['verified']
    assert server.count('POST','/videos')==1


def test_different_video_id_is_rejected(tmp_path):
    publisher,server,_,args=upload_fixture(tmp_path);server.item['id']='another-video'
    with pytest.raises(PublicationBlocked,match='expected video'):publisher.upload(**args)
    assert not json.loads(args['journal'].read_text())['metadata_readback']['verified']


def test_schedule_200_without_matching_readback_is_not_scheduled(tmp_path):
    publisher,server,_,args=upload_fixture(tmp_path);server.schedule_applied=False
    args['publish_at']=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
    with pytest.raises(PublicationBlocked,match='did not confirm'):publisher.upload(**args)
    assert json.loads(args['journal'].read_text())['state']=='schedule_pending'
    server.item['status']['publishAt']=args['publish_at']
    assert publisher.upload(**args)['schedule_readback']['verified']
    assert server.count('POST','/videos')==1 and server.count('PUT','/videos')==1


def test_another_scheduled_time_is_not_claimed_as_requested_slot(tmp_path):
    publisher,server,_,args=upload_fixture(tmp_path)
    args['publish_at']=(datetime.now(timezone.utc)+timedelta(days=1)).isoformat()
    server.item['status']['publishAt']=(datetime.now(timezone.utc)+timedelta(days=2)).isoformat()
    with pytest.raises(PublicationBlocked,match='differs'):publisher.upload(**args)
    assert server.count('PUT','/videos')==0


def test_frozen_upload_cannot_be_rebound_to_another_youtube_account(tmp_path):
    publisher,server,secrets,args=upload_fixture(tmp_path);publisher.upload(**args)
    other='UC'+'y'*22;secrets.values['token:main']['youtube_channel_id']=other
    before=len(server.requests)
    with pytest.raises(PublicationBlocked,match='changed'):publisher.upload(**(args|{'youtube_channel_id':other}))
    assert len(server.requests)==before


def test_thumbnail_is_read_back_as_image_without_oauth_on_cdn(tmp_path):
    publisher,server,secrets,args=thumbnail_fixture(tmp_path)
    state=publisher.upload_thumbnail(**args)
    assert state['thumbnail_status']=='uploaded'
    assert state['thumbnail_readback']['verified'] and state['thumbnail_readback']['method']=='image_readback_perceptual'
    assert state['thumbnail_readback']['source_sha256']!=state['thumbnail_readback']['observed_sha256']
    assert state['thumbnail_readback']['mean_pixel_error']<=3
    before=len(server.requests)
    restarted=YouTubePublisher(secrets_store=secrets,transport=httpx.MockTransport(server))
    assert restarted.upload_thumbnail(**args)['thumbnail_readback']['verified']
    assert len(server.requests)==before and server.count('POST','/thumbnails/set')==1


def test_stale_thumbnail_under_same_url_is_pending_then_get_only_recovers(tmp_path):
    publisher,server,secrets,args=thumbnail_fixture(tmp_path);correct=server.image
    wrong=BytesIO();Image.new('RGB',(640,360),'#d0ff10').save(wrong,format='JPEG');server.image=wrong.getvalue()
    state=publisher.upload_thumbnail(**args)
    assert state['thumbnail_status']=='readback_pending' and not state['thumbnail_readback']['verified']
    server.image=correct
    restarted=YouTubePublisher(secrets_store=secrets,transport=httpx.MockTransport(server))
    assert restarted.upload_thumbnail(**args)['thumbnail_readback']['verified']
    assert server.count('POST','/thumbnails/set')==1


def test_lost_thumbnail_response_resumes_readback_without_post(tmp_path):
    publisher,server,secrets,args=thumbnail_fixture(tmp_path);server.thumb_timeout=True;server.image_status=503
    assert publisher.upload_thumbnail(**args)['thumbnail_status']=='readback_pending'
    server.image_status=200
    restarted=YouTubePublisher(secrets_store=secrets,transport=httpx.MockTransport(server))
    assert restarted.upload_thumbnail(**args)['thumbnail_status']=='uploaded'
    assert server.count('POST','/thumbnails/set')==1


def test_legacy_uploaded_requires_image_readback_and_does_not_post(tmp_path):
    publisher,server,_,args=thumbnail_fixture(tmp_path)
    state=json.loads(args['journal'].read_text());state['thumbnail_status']='uploaded';args['journal'].write_text(json.dumps(state))
    assert publisher.upload_thumbnail(**args)['thumbnail_readback']['verified']
    assert server.count('POST','/thumbnails/set')==0


@pytest.mark.parametrize('url',['https://evil.invalid/image.jpg','https://i.ytimg.com@evil.invalid/image.jpg','http://i.ytimg.com/image.jpg','https://i.ytimg.com.evil.invalid/image.jpg'])
def test_thumbnail_untrusted_cdn_url_never_fetched(tmp_path,url):
    publisher,server,_,args=thumbnail_fixture(tmp_path)
    server.item['snippet']['thumbnails']['standard']['url']=url
    assert publisher.upload_thumbnail(**args)['thumbnail_status']=='readback_pending'
    assert all(request.url.host=='www.googleapis.com' for request in server.requests)


def test_changed_thumbnail_cannot_silently_replace_frozen_artwork(tmp_path):
    publisher,server,_,args=thumbnail_fixture(tmp_path);server.image_status=503
    publisher.upload_thumbnail(**args)
    Image.new('RGB',(1280,720),'red').save(args['thumbnail'])
    before=len(server.requests)
    with pytest.raises(PublicationBlocked,match='changed'):publisher.upload_thumbnail(**args)
    assert len(server.requests)==before


def test_thumbnail_shorts_skipped_without_any_http(tmp_path):
    publisher,server,_,args=thumbnail_fixture(tmp_path);before=len(server.requests)
    assert publisher.upload_thumbnail(**args,kind='short')['thumbnail_status']=='skipped_short'
    assert len(server.requests)==before


def test_banner_is_preserved_on_metadata_only_update():
    saved={};requests=[];banner_url='https://yt3.ggpht.com/previous-banner'
    def handler(request):
        requests.append(request)
        if request.method=='PUT':saved.update(json.loads(request.content));return httpx.Response(200,json=saved)
        return httpx.Response(200,json={'items':[saved or {'id':CHANNEL_ID,'brandingSettings':{'channel':{},'image':{'bannerExternalUrl':banner_url,'bannerImageUrl':'read-only-variant'}}}]})
    publisher=YouTubePublisher(secrets_store=Secrets(),transport=httpx.MockTransport(handler))
    result=publisher.apply_channel_branding('main',CHANNEL_ID,description='Changed description',keywords=['two words'],language='en',confirmed=True)
    assert result['verified'] and result['banner']=='not_changed'
    assert saved['brandingSettings']['image']=={'bannerExternalUrl':banner_url}
    assert [request.method for request in requests]==['GET','PUT','GET']


def test_banner_http_200_with_old_readback_url_does_not_verify(tmp_path):
    banner=tmp_path/'banner.png';Image.new('RGB',(2560,1440),'#123456').save(banner)
    saved={}
    def handler(request):
        if request.method=='POST':return httpx.Response(200,json={'url':'https://yt3.ggpht.com/new-banner'})
        if request.method=='PUT':saved.update(json.loads(request.content));return httpx.Response(200,json=saved)
        item=saved or {'id':CHANNEL_ID,'brandingSettings':{'channel':{}}}
        item=json.loads(json.dumps(item));item['brandingSettings']['image']={'bannerExternalUrl':'https://yt3.ggpht.com/old-banner'}
        return httpx.Response(200,json={'items':[item]})
    publisher=YouTubePublisher(secrets_store=Secrets(),transport=httpx.MockTransport(handler))
    with pytest.raises(PublicationBlocked,match='did not confirm its URL'):
        publisher.apply_channel_branding('main',CHANNEL_ID,description='New description',keywords=[],language='en',banner=banner,confirmed=True)


def test_encoded_keyword_limit_checked_before_network():
    publisher=YouTubePublisher(secrets_store=Secrets(),transport=httpx.MockTransport(lambda request:pytest.fail('No request for oversized keywords')))
    with pytest.raises(PublicationBlocked,match='limits'):
        publisher.apply_channel_branding('main',CHANNEL_ID,description='',keywords=['a'*15]*30,language='en',confirmed=True)


def test_black_letterboxing_reencoding_is_measured_without_claiming_byte_identity(tmp_path):
    publisher,server,_,args=thumbnail_fixture(tmp_path)
    image=BytesIO()
    with Image.open(args['thumbnail']) as source:ImageOps.pad(source,(480,360),color='black',method=Image.Resampling.LANCZOS).save(image,format='JPEG',quality=90)
    server.image=image.getvalue()
    server.item['snippet']['thumbnails']['standard'].update(width=480,height=360)
    state=publisher.upload_thumbnail(**args)
    assert state['thumbnail_readback']['verified'] and state['thumbnail_readback']['observed_height']==360
    assert 'not proof of byte-identical' in state['thumbnail_readback']['limitation']


@pytest.mark.parametrize('value',[b'invalid image',b'x'*(5*1024*1024+1)],ids=['invalid-image','oversize-image'])
def test_bad_or_oversize_cdn_content_stays_pending_without_repeat_post(tmp_path,value):
    publisher,server,_,args=thumbnail_fixture(tmp_path);server.image=value
    assert publisher.upload_thumbnail(**args)['thumbnail_status']=='readback_pending'
    assert publisher.upload_thumbnail(**args)['thumbnail_status']=='readback_pending'
    assert server.count('POST','/thumbnails/set')==1
