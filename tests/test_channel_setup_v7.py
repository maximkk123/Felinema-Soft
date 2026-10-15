"""Persistent setup invariants; synthetic publisher results are not live OAuth evidence."""
import json

import pytest

from autotube.channel_setup import ChannelSetup
from autotube.service import AutoTubeService


CHANNEL_ID='UC'+'x'*22


class Publisher:
    def __init__(self):
        self.calls=[]
        self.result=None
        self.on_apply=None

    def connected(self,*_):
        return True

    def apply_channel_branding(self,channel,youtube_channel_id,**kwargs):
        self.calls.append((channel,youtube_channel_id,kwargs))
        if self.on_apply:self.on_apply()
        if self.result is not None:return self.result
        return {'verified':True,'youtube_channel_id':youtube_channel_id,'fields':{'description':kwargs['description'],'keywords':' '.join('"'+str(k).replace('"','')+'"' for k in kwargs['keywords']),'defaultLanguage':kwargs['language']},'banner':'verified_by_readback' if kwargs['banner'] else 'not_changed'}


def setup_at(path,monkeypatch):
    service=AutoTubeService(path,lambda payload:None,lambda:[],lambda ident:None)
    service.save_channel({'youtube_channel_id':CHANNEL_ID},'main')
    publisher=Publisher()
    monkeypatch.setattr(service,'publisher_for',lambda *_:publisher)
    return ChannelSetup(service),publisher


def test_default_apply_is_persisted_without_prior_save_and_survives_restart(tmp_path,monkeypatch):
    setup,publisher=setup_at(tmp_path,monkeypatch)
    state=setup.apply('main',confirm=True)
    assert state['state']=='branding_verified' and state['branding_api_verified']
    assert state['draft_revision']==1
    restarted,_=setup_at(tmp_path,monkeypatch)
    assert restarted.status('main')['branding_readback']==state['branding_readback']
    assert len(publisher.calls)==1


def test_draft_edits_invalidate_readback_but_identical_save_preserves_it(tmp_path,monkeypatch):
    setup,_=setup_at(tmp_path,monkeypatch)
    state=setup.save('main',{'description':'Original','keywords':['two words','quote "here"'],'language':'en'})
    state=setup.apply('main',confirm=True)
    same=setup.save('main',state['draft'])
    assert same['branding_api_verified'] and same['draft_revision']==state['draft_revision']
    changed=setup.save('main',state['draft']|{'description':'Changed'})
    assert changed['draft_revision']==state['draft_revision']+1
    assert changed['branding_readback'] is None and not changed['branding_api_verified']
    assert changed['state']=='oauth_verified'


@pytest.mark.parametrize('result',[
    {'verified':False},
    {'verified':True,'youtube_channel_id':CHANNEL_ID,'fields':{'description':'','keywords':''}},
    {'verified':True,'youtube_channel_id':'UC'+'y'*22,'fields':{'description':'','keywords':'','defaultLanguage':'ru'}},
    {'verified':True,'youtube_channel_id':CHANNEL_ID,'fields':{'description':'unexpected','keywords':'','defaultLanguage':'ru'}},
])
def test_partial_or_wrong_readback_never_marks_branding_verified(tmp_path,monkeypatch,result):
    setup,publisher=setup_at(tmp_path,monkeypatch);publisher.result=result
    with pytest.raises(ValueError,match='every requested API field'):setup.apply('main',confirm=True)
    state=setup.status('main')
    assert state['state']=='branding_unverified' and not state['branding_api_verified']
    assert not state['branding_readback']['verified']
    assert state['branding_readback']['provider_reported_verified']==result['verified']


def test_pending_banner_never_marks_all_branding_verified(tmp_path,monkeypatch):
    from PIL import Image
    from studio.store import Store
    from autotube.publisher import file_hash
    setup,publisher=setup_at(tmp_path,monkeypatch)
    banner=tmp_path/'banner.png';Image.new('RGB',(2560,1440),'blue').save(banner)
    asset=Store(tmp_path).add_asset({'id':'banner','name':banner.name,'path':str(banner),'category':'image','hash':file_hash(banner),'metadata':{'width':2560,'height':1440,'type':'image'}})
    setup.save('main',{'banner_asset_id':asset['id']})
    publisher.result={'verified':True,'youtube_channel_id':CHANNEL_ID,'fields':{'description':'','keywords':'','defaultLanguage':'ru'},'banner':'uploaded_awaiting_platform_readback'}
    with pytest.raises(ValueError,match='every requested API field'):setup.apply('main',confirm=True)
    assert setup.status('main')['state']=='branding_unverified'
    publisher.result['banner']='verified_by_readback'
    assert setup.apply('main',confirm=True)['branding_api_verified']


def test_manual_completion_is_user_report_and_not_api_verification(tmp_path,monkeypatch):
    setup,_=setup_at(tmp_path,monkeypatch)
    setup.save('main',{'name':'Requested name','desired_handle':'@desired','manual_branding_completed':True})
    state=setup.apply('main',confirm=True)
    assert state['branding_api_verified']
    assert state['manual_branding_verification']=={'name':'not_verified','handle':'not_verified','avatar':'not_verified','user_reported_completed':True}
    assert state['branding_readback']['verification_scope']=='supported_api_fields'


def test_inflight_result_cannot_verify_concurrently_edited_draft_even_if_restored(tmp_path,monkeypatch):
    setup,publisher=setup_at(tmp_path,monkeypatch)
    original=setup.save('main',{'description':'Original'})['draft']
    def edit_and_restore():
        setup.save('main',original|{'description':'Temporary edit'})
        setup.save('main',original)
    publisher.on_apply=edit_and_restore
    with pytest.raises(ValueError,match='changed during'):setup.apply('main',confirm=True)
    state=setup.status('main')
    assert state['draft']['description']=='Original' and state['draft_revision']==3
    assert state['branding_readback'] is None and not state['branding_api_verified']


def test_account_switch_invalidates_saved_readback(tmp_path,monkeypatch):
    setup,_=setup_at(tmp_path,monkeypatch)
    setup.apply('main',confirm=True)
    setup.service.save_channel({'youtube_channel_id':'UC'+'y'*22},'main')
    state=setup.status('main')
    assert state['branding_readback_stale'] and state['branding_readback'] is None
    assert not state['branding_api_verified']


def test_account_switch_during_apply_does_not_verify_other_account(tmp_path,monkeypatch):
    setup,publisher=setup_at(tmp_path,monkeypatch)
    publisher.on_apply=lambda:setup.service.save_channel({'youtube_channel_id':'UC'+'y'*22},'main')
    with pytest.raises(ValueError,match='account changed'):setup.apply('main',confirm=True)
    assert not setup.status('main')['branding_api_verified']


def test_legacy_schema_preserves_draft_without_inventing_verification(tmp_path,monkeypatch):
    setup,_=setup_at(tmp_path,monkeypatch)
    draft=setup.save('main',{'description':'Preserve legacy content'})['draft']
    with setup.service.db() as db:
        db.execute('DROP TABLE channel_setup')
        db.execute('CREATE TABLE channel_setup(channel TEXT PRIMARY KEY,draft TEXT NOT NULL,verified TEXT,updated TEXT NOT NULL)')
        db.execute('INSERT INTO channel_setup VALUES(?,?,?,?)',('main',json.dumps(draft),json.dumps({'verified':True}),'2025-01-01'))
    migrated=ChannelSetup(setup.service).status('main')
    assert migrated['draft']==draft and migrated['draft_revision']==1
    assert migrated['branding_readback_stale'] and not migrated['branding_api_verified']


def test_explicit_confirmation_required_before_any_change(tmp_path,monkeypatch):
    setup,publisher=setup_at(tmp_path,monkeypatch)
    for value in (False,None,1,'yes'):
        with pytest.raises(ValueError,match='Explicit confirmation'):setup.apply('main',confirm=value)
    assert publisher.calls==[] and setup.status('main')['draft_revision']==0


def test_failed_new_readback_clears_previous_verification(tmp_path,monkeypatch):
    setup,publisher=setup_at(tmp_path,monkeypatch)
    assert setup.apply('main',confirm=True)['branding_api_verified']
    def fail():raise ValueError('Platform read-back failed')
    publisher.on_apply=fail
    with pytest.raises(ValueError,match='read-back failed'):setup.apply('main',confirm=True)
    assert not setup.status('main')['branding_api_verified']


def test_stale_ui_confirmation_cannot_modify_new_draft_or_account(tmp_path,monkeypatch):
    setup,publisher=setup_at(tmp_path,monkeypatch)
    old=setup.save('main',{'description':'Before review'})
    setup.save('main',old['draft']|{'description':'After review'})
    with pytest.raises(ValueError,match='draft changed since confirmation'):
        setup.apply('main',confirm=True,expected_draft_revision=old['draft_revision'],expected_youtube_channel_id=CHANNEL_ID)
    with pytest.raises(ValueError,match='account changed since confirmation'):
        setup.apply('main',confirm=True,expected_youtube_channel_id='UC'+'y'*22)
    assert publisher.calls==[]
