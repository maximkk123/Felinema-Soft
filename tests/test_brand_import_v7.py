"""Existing channel metadata is read through real HTTP contracts, never mutated."""
import httpx
import pytest
from autotube.publisher import YouTubePublisher,PublicationBlocked
from autotube.service import AutoTubeService
from autotube.channel_setup import ChannelSetup
from test_publishing import MemorySecrets

UC='UC'+'x'*22


def fixture(tmp_path,monkeypatch,handler):
    s=AutoTubeService(tmp_path,lambda _:pytest.fail('No job'),lambda:[],lambda _:None)
    s.save_channel({'youtube_channel_id':UC},'main')
    secrets=MemorySecrets();secrets.set('token:main',{'youtube_channel_id':UC,'access_token':'fixture','expires_at':9999999999})
    p=YouTubePublisher(secrets_store=secrets,transport=httpx.MockTransport(handler))
    monkeypatch.setattr(s,'publisher_for',lambda _:p)
    return s,ChannelSetup(s)


def remote():return {'items':[{'id':UC,'snippet':{'title':'Remote name','customUrl':'@remote'},'brandingSettings':{'channel':{'description':'Remote description','keywords':'"two words" science','defaultLanguage':'en'},'image':{'bannerExternalUrl':'https://example.com/banner.jpg'}},'status':{'longUploadsStatus':'allowed'}}]}


def test_read_only_does_not_overwrite_then_explicit_cas_import(tmp_path,monkeypatch):
    calls=[]
    def handler(req):calls.append(req);return httpx.Response(200,json=remote())
    service,setup=fixture(tmp_path,monkeypatch,handler)
    before=setup.save('main',{'name':'Local name','description':'Keep draft'})
    fetched=setup.read_current('main')
    assert fetched['capabilities']['long_uploads']['status']=='allowed'
    assert fetched['capabilities']['custom_thumbnail']['status']=='unknown'
    assert setup.status('main')['draft']==before['draft']
    result=setup.import_current('main',expected_youtube_channel_id=UC,expected_draft_revision=before['draft_revision'])
    assert result['draft']['name']=='Remote name' and result['draft']['keywords']==['two words','science']
    assert not result['branding_api_verified']
    assert len(calls)==2 and all(r.method=='GET' and r.url.path.endswith('/channels') for r in calls)


def test_inflight_edit_prevents_import_and_wrong_channel_read_fails(tmp_path,monkeypatch):
    box={}
    def handler(req):
        if box.get('edit'):box['setup'].save('main',{'description':'Concurrent local edit'})
        return httpx.Response(200,json=remote() if not box.get('wrong') else {'items':[{'id':'UC'+'y'*22}]})
    service,setup=fixture(tmp_path,monkeypatch,handler);box['setup']=setup
    state=setup.save('main',{'name':'Keep'})
    box['edit']=True
    with pytest.raises(ValueError,match='изменился во время'):setup.import_current('main',expected_youtube_channel_id=UC,expected_draft_revision=state['draft_revision'])
    assert setup.status('main')['draft']['description']=='Concurrent local edit'
    box.update(edit=False,wrong=True)
    with pytest.raises(PublicationBlocked,match='does not match'):setup.read_current('main')
