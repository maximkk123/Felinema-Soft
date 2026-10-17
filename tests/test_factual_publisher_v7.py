"""Publisher authority and output contracts before the shared factual review."""
import json

import pytest

from autotube.models import StoryConfig
from autotube.story import run_story
from studio.cloud import BudgetLedger
from test_factual_spoken_v7 import prepare,context


@pytest.mark.parametrize('defect',['locked_title','chapter_count','new_settings','tags_dropped'])
def test_invalid_publisher_stops_before_final_review_or_media(tmp_path,monkeypatch,defect):
    def alter(request,response):
        assert request['speech'] and request['captions'] and request['original_review']['sources']
        if defect=='locked_title':response['title']='A different user-locked translation'
        elif defect=='chapter_count':response['chapter_labels']=[]
        elif defect=='new_settings':response['paid_permission']=True
        else:response['tags']=['same','same']
        return response
    _,_,_,payload,calls=prepare(tmp_path,monkeypatch,publisher_transform=alter)
    monkeypatch.setattr('autotube.story._voice',lambda *a,**k:pytest.fail('No media for invalid publisher output'))
    with pytest.raises(ValueError,match='locked supplied|chapter count|unexpected fields|tags would be dropped'):
        run_story(StoryConfig.model_validate(payload['config']),tmp_path/'bad',context(tmp_path,payload))
    assert len(calls)==3 and BudgetLedger(tmp_path).summary()['operation_count']==3


def test_unsupported_publisher_assertion_reaches_full_final_review_and_blocks_voice(tmp_path,monkeypatch):
    assertion='This invented claim has no support in the provided classroom source.'
    def alter(request,response):
        response['description']+=' '+assertion
        return response
    _,_,_,payload,calls=prepare(tmp_path,monkeypatch,reject='The publisher assertion has no support in the supplied excerpt.',publisher_transform=alter)
    monkeypatch.setattr('autotube.story._voice',lambda *a,**k:pytest.fail('Rejected publisher claim cannot reach voice'))
    with pytest.raises(ValueError,match='Editorial review rejected'):
        run_story(StoryConfig.model_validate(payload['config']),tmp_path/'rejected',context(tmp_path,payload))
    assert len(calls)==5
    final=json.loads(calls[-1]['prompt'].split('\n',1)[1])
    assert assertion in final['script']
    rows=final['final_spoken_provenance']['provenance']['segments']
    assert any(row['kind']=='packaging' and assertion in row['synthesis_text'] and not row['voiced'] for row in rows)


def test_current_cap_rechecked_between_publisher_and_final_pair(tmp_path,monkeypatch):
    service=None
    def alter(request,response):
        config=service.config();config.channels[0].budget.target_per_video_usd=.035;config.channels[0].budget.hard_per_video_usd=.035
        service.save_config(config.model_dump())
        return response
    service,_,_,payload,calls=prepare(tmp_path,monkeypatch,publisher_transform=alter)
    monkeypatch.setattr('autotube.story._voice',lambda *a,**k:pytest.fail('Cap reduction cannot reach voice'))
    with pytest.raises(ValueError,match='remaining episode budget'):
        run_story(StoryConfig.model_validate(payload['config']),tmp_path/'budget',context(tmp_path,payload))
    assert len(calls)==3


def test_cache_only_does_not_request_missing_publisher(tmp_path,monkeypatch):
    service,config,_,payload,calls=prepare(tmp_path,monkeypatch)
    config.channels[0].budget.target_per_video_usd=.025;config.channels[0].budget.hard_per_video_usd=.025
    service.save_config(config.model_dump())
    settings=StoryConfig.model_validate(payload['config'])
    with pytest.raises(ValueError,match='remaining episode budget'):
        run_story(settings,tmp_path/'prepare',context(tmp_path,payload))
    config.channels[0].budget.hard_per_video_usd=2;config.channels[0].budget.target_per_video_usd=1.5
    service.save_config(config.model_dump())
    with pytest.raises(ValueError,match='Cache-only factual assembly'):
        run_story(settings.model_copy(update={'generation_policy':'cache_only'}),tmp_path/'cache-only',context(tmp_path,payload))
    assert len(calls)==2


def test_existing_v1_binding_keeps_original_quote_and_publisher_omission(tmp_path,monkeypatch):
    service,_,episode,payload,calls=prepare(tmp_path,monkeypatch)
    path=service.directory/'episodes'/episode['id']/'factual-render-binding.json'
    legacy=json.loads(path.read_text(encoding='utf-8'));legacy['version']=1;path.write_text(json.dumps(legacy), encoding='utf-8')
    payload=service._payload(episode)
    assert payload['execution_context']['factual_review']['version']==1
    assert payload['config']['max_video_budget_usd']==pytest.approx(2-.02-.02)
    def reached_voice(*args,**kwargs):raise RuntimeError('Legacy final review completed before voice')
    monkeypatch.setattr('autotube.story._voice',reached_voice)
    with pytest.raises(RuntimeError,match='Legacy final review completed'):
        run_story(StoryConfig.model_validate(payload['config']),tmp_path/'legacy',context(tmp_path,payload))
    assert len(calls)==4 and not (path.parent/'final-preparation'/'publisher.json').exists()
    accepted=json.loads((path.parent/'final-spoken'/'input.json').read_text(encoding='utf-8'))
    assert 'packaging' not in accepted['input']
