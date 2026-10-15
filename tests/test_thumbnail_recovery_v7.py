"""Scheduler recovery state-machine contracts; no YouTube traffic."""
import json
from types import SimpleNamespace

import pytest

from autotube.service import AutoTubeService


def prepared(tmp_path,monkeypatch,states):
    service=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    service.save_channel({'youtube_channel_id':'UC'+'x'*22,'publishing':{'enabled':True}},'main')
    config=service.config();config.scheduler.max_jobs_per_tick=2
    calls=[];routes=[]
    monkeypatch.setattr(service,'channel_eligible',lambda *_:{'eligible':True})
    monkeypatch.setattr(service,'thumbnail_file',lambda _:tmp_path/'thumbnail.jpg')
    def publisher(channel,profile):
        routes.append(profile)
        return SimpleNamespace(upload_thumbnail=lambda **kwargs:calls.append(kwargs))
    monkeypatch.setattr(service,'publisher_for',publisher)
    for index,state in enumerate(states):
        episode=service._insert_episode('main',f'test:recovery-{index}','long',config,config.production)
        service._update(episode['id'],state='scheduled',video_id=f'video-{index}')
        frozen=json.loads(episode['config']);frozen['network_profile']={'id':'frozen-route','version':4,'mode':'direct','scope':'publishing'}
        # Seed an old persisted episode; ordinary service updates deliberately
        # cannot rewrite frozen snapshots after dispatch.
        with service.db() as db:db.execute('UPDATE episodes SET config=? WHERE id=?',(json.dumps(frozen),episode['id']))
        folder=service.directory/'episodes'/episode['id'];folder.mkdir(parents=True,exist_ok=True)
        (folder/'upload_state.json').write_text(json.dumps(state))
    return service,config,calls,routes


@pytest.mark.parametrize('state',[
    {'thumbnail_status':'readback_pending','thumbnail_attempts':3,'thumbnail_readback_attempts':4},
    {'thumbnail_status':'upload_uncertain','thumbnail_attempts':1},
    {'thumbnail_status':'uploaded'},
    {'thumbnail_status':'failed','thumbnail_attempts':2},
])
def test_pending_or_legacy_artwork_gets_bounded_recovery_on_frozen_route(tmp_path,monkeypatch,state):
    service,config,calls,routes=prepared(tmp_path,monkeypatch,[state])
    service._recover_thumbnails(config)
    assert len(calls)==1
    assert calls[0]['youtube_channel_id']=='UC'+'x'*22
    assert routes==[{'id':'frozen-route','version':4,'mode':'direct','scope':'publishing'}]


def test_finished_records_do_not_starve_later_pending_and_limits_remain(tmp_path,monkeypatch):
    service,config,calls,_=prepared(tmp_path,monkeypatch,[
        {'thumbnail_status':'uploaded','thumbnail_readback':{'verified':True}},
        {'thumbnail_status':'readback_pending','thumbnail_readback_attempts':5},
        {'thumbnail_status':'failed','thumbnail_attempts':3},
        {'thumbnail_status':'skipped_short'},
        {'thumbnail_status':'readback_pending','thumbnail_readback_attempts':1},
    ])
    service._recover_thumbnails(config)
    assert len(calls)==1 and calls[0]['video_id']=='video-4'


def test_recovery_does_not_cross_changed_account_binding(tmp_path,monkeypatch):
    service,config,calls,_=prepared(tmp_path,monkeypatch,[{'thumbnail_status':'readback_pending'}])
    config.channels[0].youtube_channel_id='UC'+'y'*22
    service._recover_thumbnails(config)
    assert calls==[]
