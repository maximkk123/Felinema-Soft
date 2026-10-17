"""Exact candidate quotes and immutable local test snapshots; no provider mocks prove live quality."""
import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from PIL import Image

from autotube.course_preview import CandidateTestRequest, CoursePreview
from autotube.courses import CourseProfile
from autotube.creative_presets import CreativePresets
from autotube.service import AutoTubeService
from autotube.story import demo_config
from studio.store import Store


def configured(path):
    queued=[]
    def enqueue(payload):
        queued.append(payload)
        return {'id':'job-'+str(len(queued)), 'status':'queued'}
    service=AutoTubeService(path,enqueue,lambda:[],lambda _:None)
    config=service.config();config.editorial_review.enabled=False
    config.production.story=demo_config().model_dump() | {'generation_count':2,'output_resolution':'480p','thumbnail':False}
    config.production.resolution='480p'
    config.channels[0].production=config.production.model_copy(deep=True)
    service.save_config(config.model_dump())
    return service,queued


def proposal(service, **kwargs):
    return service.courses.propose('main',approve_if_trusted=False,**kwargs)['candidate']


def quote_for(service,candidate):
    return CoursePreview(service).quote('main',candidate['id'],candidate['version'])


def test_first_topics_edit_restart_and_portable_preset_preserve_all(tmp_path):
    service,_=configured(tmp_path);first=proposal(service)
    assert len(set(first['profile']['first_topics']))>=3
    profile=first['profile'] | {'first_topics':['Маяк помогает лодке вернуться','Потерянные семена сохраняют сад','Библиотечное письмо возвращает дружбу']}
    changed=service.courses.edit('main',first['id'],first['version'],profile)['candidate']
    library=CreativePresets(service);saved=library.create('Три истории',changed['profile'])
    portable=library.export(saved['id'])
    restored=CourseProfile.model_validate(portable['profile']).model_dump()
    assert restored['first_topics']==profile['first_topics']
    restarted=AutoTubeService(tmp_path,lambda _:pytest.fail('Opening is read-only'),lambda:[],lambda _:None)
    assert restarted.courses.state('main')['candidate']==changed
    assert restarted.courses.state('main')['active'] is None
    assert restarted.budget_summary('main')['reserved_usd']==0
    with pytest.raises(ValueError,match='distinct'):
        CourseProfile.model_validate(profile | {'first_topics':['Одна тема',' одна тема ']})
    legacy=dict(profile);legacy.pop('first_topics')
    assert CourseProfile.model_validate(legacy).first_topics==[]


def test_quote_reads_exact_candidate_references_and_no_generation(tmp_path):
    service,queued=configured(tmp_path)
    source=tmp_path/'reference.png';Image.new('RGB',(64,64),'#345678').save(source)
    digest=hashlib.sha256(source.read_bytes()).hexdigest()
    Store(tmp_path).add_asset({'id':'own-ref','path':str(source),'name':'My reference','category':'image','hash':digest,'metadata':{'type':'image'}})
    first=proposal(service,reference_asset_ids=['own-ref'])
    service.courses.approve('main',first['id'],first['version'])
    second=proposal(service,text='Новый проверяемый курс',reference_asset_ids=['own-ref'])
    current=quote_for(service,second)
    assert current==quote_for(service,second)
    assert current['candidate_id']==second['id'] and current['candidate_version']==second['version']
    assert current['estimated_usd']==0 and current['readiness']['admissible']
    assert current['references'][0]['sha256']==digest
    assert current['effective_story']['visual_style']==second['profile']['visual_style']['description']
    assert queued==[] and service.courses.state('main')['active']['id']==first['id']
    source.write_bytes(b'changed')
    with pytest.raises(ValueError,match='reference bytes changed'):
        quote_for(service,second)


def test_candidate_test_keeps_active_and_freezes_candidate_with_never_publish(tmp_path):
    service,queued=configured(tmp_path);active=proposal(service)
    service.courses.approve('main',active['id'],active['version'])
    candidate=proposal(service,text='Другие истории на морском берегу')
    quote=quote_for(service,candidate)
    result=CoursePreview(service).run('main',candidate['id'],candidate['version'],quote['quote_sha256'])
    assert len(queued)==1 and result['publishing']=='never' and not result['course_approved']
    frozen=json.loads(service.episode(result['episode_id'])['config'])
    assert frozen['course']==candidate
    assert frozen['publish_policy']=='never'
    assert frozen['production']['story']['script_text']==service.config().channels[0].production.story['script_text']
    assert service.courses.state('main')['active']['id']==active['id']
    assert service.courses.state('main')['candidate']['id']==candidate['id']
    assert not service.config().channels[0].scheduler_enabled
    assert queued[0]['execution_context']['course_snapshot']['id']==candidate['id']


@pytest.mark.parametrize('mutation',['candidate','config'])
def test_changed_quote_rejected_before_enqueue(tmp_path,mutation):
    service,queued=configured(tmp_path);candidate=proposal(service);quote=quote_for(service,candidate)
    if mutation=='candidate':
        service.courses.edit('main',candidate['id'],candidate['version'],candidate['profile'] | {'first_topics':['Первая новая тема','Вторая новая тема','Третья новая тема']})
    else:
        config=service.config();config.channels[0].production.story['generation_count']=3;service.save_config(config.model_dump())
    with pytest.raises(ValueError,match='changed|outdated'):
        CoursePreview(service).run('main',candidate['id'],candidate['version'],quote['quote_sha256'])
    assert queued==[]
    with service.db() as db:assert db.execute('SELECT COUNT(*) FROM episodes').fetchone()[0]==0


@pytest.mark.parametrize('mutation',['candidate','config'])
def test_racing_edit_between_quote_and_insert_is_transactionally_rejected(tmp_path,monkeypatch,mutation):
    service,queued=configured(tmp_path);candidate=proposal(service);quote=quote_for(service,candidate)
    original=service._insert_episode
    def race(*args,**kwargs):
        other=AutoTubeService(tmp_path,lambda _:pytest.fail('No enqueue'),lambda:[],lambda _:None)
        if mutation=='candidate':
            other.courses.edit('main',candidate['id'],candidate['version'],candidate['profile'] | {'audience':'A changed audience'})
        else:
            config=other.config();config.channels[0].name='Changed production owner';other.save_config(config.model_dump())
        return original(*args,**kwargs)
    monkeypatch.setattr(service,'_insert_episode',race)
    with pytest.raises(ValueError,match='changed'):
        CoursePreview(service).run('main',candidate['id'],candidate['version'],quote['quote_sha256'])
    assert queued==[]
    with service.db() as db:assert db.execute('SELECT COUNT(*) FROM episodes').fetchone()[0]==0


def test_unavailable_cloud_does_not_silently_become_local(tmp_path,monkeypatch):
    service,queued=configured(tmp_path);candidate=proposal(service)
    monkeypatch.delenv('FAL_KEY',raising=False);monkeypatch.delenv('FAL_API_KEY',raising=False)
    config=service.config();config.channels[0].production.story.update(image_provider='fal',paid_generation_approved=False)
    service.save_config(config.model_dump())
    quote=quote_for(service,candidate)
    assert not quote['readiness']['admissible']
    assert quote['effective_story']['image_provider']=='fal'
    with pytest.raises(ValueError,match='not ready'):
        CoursePreview(service).run('main',candidate['id'],candidate['version'],quote['quote_sha256'],approved_cost_usd=2)
    assert queued==[]


def test_paid_candidate_uses_real_quote_and_requires_exact_finite_consent(tmp_path,monkeypatch):
    from studio.cloud import set_model_tariff
    service,queued=configured(tmp_path);candidate=proposal(service)
    monkeypatch.setenv('OPENAI_API_KEY','synthetic-course-consent-no-provider-call')
    config=service.config();config.budget.paid_operations_approved=True
    config.channels[0].production.story.update(tts_provider='openai',tts_model='tts-1',voice='alloy',paid_generation_approved=True)
    service.save_config(config.model_dump())
    set_model_tariff(tmp_path,'openai/tts-1',usd=.015,unit='1000_characters',source='https://openai.com/api/pricing/',
        checked_at=datetime.now(timezone.utc).date().isoformat(),reviewed=True,note='Synthetic unit-test tariff, no live pricing or account-access evidence')
    quote=quote_for(service,candidate)
    assert quote['requires_paid_approval'] and quote['estimated_usd']>0 and quote['readiness']['admissible']
    for amount in (None,0,quote['estimated_usd']/2,float('nan'),float('inf'),quote['hard_cap_usd']+1):
        with pytest.raises(ValueError,match='approve|cap'):
            CoursePreview(service).run('main',candidate['id'],candidate['version'],quote['quote_sha256'],approved_cost_usd=amount)
    assert queued==[]
    with service.db() as db:assert db.execute('SELECT COUNT(*) FROM episodes').fetchone()[0]==0


def test_identical_candidate_retry_returns_existing_job_without_resubmitting(tmp_path,monkeypatch):
    service,queued=configured(tmp_path);candidate=proposal(service);quote=quote_for(service,candidate)
    first=CoursePreview(service).run('main',candidate['id'],candidate['version'],quote['quote_sha256'])
    monkeypatch.setattr(service,'get_job',lambda ident:{'id':ident,'status':'queued'})
    second=CoursePreview(service).run('main',candidate['id'],candidate['version'],quote['quote_sha256'])
    assert second['id']==first['id'] and second['episode_id']==first['episode_id'] and len(queued)==1
    with service.db() as db:assert db.execute('SELECT COUNT(*) FROM episodes').fetchone()[0]==1


@pytest.mark.parametrize('amount',[float('nan'),float('inf'),-1,True])
def test_candidate_paid_consent_is_typed_and_finite(amount):
    with pytest.raises(ValueError):
        CandidateTestRequest(candidate_id='candidate',version=1,quote_sha256='a'*64,approved_cost_usd=amount)
