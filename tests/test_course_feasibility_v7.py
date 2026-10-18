import hashlib
import json
import uuid

import httpx
from PIL import Image
import pytest

from autotube.course_feasibility import assess_course
from autotube.niche_discovery import NicheDiscovery
from autotube.service import AutoTubeService
from autotube.story import demo_config
from autotube.workflows import Workflow
from studio.store import Store
from test_niche_discovery_v7 import upstream


@pytest.fixture
def configured(tmp_path, monkeypatch):
    service=AutoTubeService(tmp_path,lambda _:pytest.fail('No render requested'),lambda:[],lambda _:None)
    store=Store(tmp_path);ident=uuid.uuid4().hex;image=tmp_path/'assets'/(ident+'.png');image.parent.mkdir(exist_ok=True)
    Image.new('RGB',(320,320),'#407080').save(image)
    asset=store.add_asset({'id':ident,'name':'own-image.png','path':str(image),'category':'image',
        'hash':hashlib.sha256(image.read_bytes()).hexdigest(),'metadata':{'type':'image','width':320,'height':320}})
    config=service.config();channel=config.channels[0]
    channel.language='en'
    story=demo_config().model_dump()|{'input_mode':'script','script_text':'A complete original story about a lighthouse.',
        'generation_count':1,'image_provider':'assets','image_asset_ids':[asset['id']],'animation_provider':'camera',
        'animated_scene_count':0,'camera':{'enabled':True},'thumbnail':False,'language':'en','voice':'en','target_duration_seconds':10}
    config.production.story=story;config.editorial_review.enabled=False
    channel.production=config.production.model_copy(deep=True)
    channel.niche.proposal_method='api';channel.niche.research_mode='youtube';channel.niche.research_scope='discovery'
    channel.niche.trust_auto_selection=True;channel.niche.require_initial_approval=False
    channel.youtube_channel_id='UC'+'a'*22
    service.save_config(config.model_dump())
    calls=[]
    from types import SimpleNamespace
    publisher=SimpleNamespace(client=httpx.Client(transport=httpx.MockTransport(upstream(calls))),_token=lambda *_:'test-only')
    monkeypatch.setattr(service,'publisher_for',lambda _:publisher)
    run=NicheDiscovery(service).run('main',request_id=str(uuid.uuid4()))
    assert run['report']['selection_ready']
    profile=service.courses.propose('main',method='local',approve_if_trusted=False)['candidate']['profile']
    old=service.courses.state('main')['candidate'];service.courses.reject('main',old['id'],old['version'])
    profile.update(niche='Original coastal journals',research_card_id=run['report']['evidence_cards'][0]['id'],
                   production_requirements={'media_origin':'provided','object_motion_required':False,'narration_required':True,'recurring_subject_required':False,'rationale':'Use owned original illustration and full new narration.'})
    yield service,profile,calls
    service.close();publisher.client.close()


def test_course_checks_real_local_resources_then_autoapproves_exact_card(configured,monkeypatch):
    service,profile,calls=configured
    facts=assess_course(service,'main',profile['production_requirements'])
    assert facts['admissible'],facts
    prompts=[]
    monkeypatch.setattr(Workflow,'call',lambda self,role,prompt,checkpoint:prompts.append(prompt) or profile)
    state=service.courses.propose('main',method='api')
    assert state['active'] and state['active']['profile']['research_card_id']==profile['research_card_id']
    assert state['active']['evidence']['production_feasibility']['admissible']
    assert state['active']['approval']['method']=='explicit_trust_auto_selection'
    assert len(prompts)==1 and len(calls)==4
    assert not state['active']['evidence']['production_feasibility']['artistic_quality_verified']


def test_impossible_candidate_is_saved_without_autoapproval_and_can_be_edited(configured,monkeypatch):
    service,profile,_=configured
    profile['production_requirements']['object_motion_required']=True
    prompts=[];monkeypatch.setattr(Workflow,'call',lambda *args:prompts.append(True) or profile)
    state=service.courses.propose('main',method='api')
    candidate=state['candidate'];assert candidate and state['active'] is None
    assert any('I2V' in reason for reason in candidate['evidence']['production_feasibility']['reasons'])
    with pytest.raises(ValueError,match='невыполним'):service.courses.approve('main',candidate['id'],candidate['version'])
    fixed=candidate['profile'];fixed['production_requirements']['object_motion_required']=False
    candidate=service.courses.edit('main',candidate['id'],candidate['version'],fixed)['candidate']
    approved=service.courses.approve('main',candidate['id'],candidate['version'])
    assert approved['active']['id']==candidate['id'] and len(prompts)==1


def test_missing_provider_prevents_paid_course_call_and_expired_evidence_blocks_approval(configured,monkeypatch):
    service,profile,_=configured
    monkeypatch.setattr(Workflow,'call',lambda *args:profile)
    candidate=service.courses.propose('main',method='api',approve_if_trusted=False)['candidate']
    with service.db() as db:db.execute("UPDATE niche_research SET expires='2000-01-01T00:00:00+00:00'")
    with pytest.raises(ValueError,match='истекло'):service.courses.approve('main',candidate['id'],candidate['version'])
    # Fresh exact report, but a changed production profile has no fal key.
    NicheDiscovery(service).run('main',request_id=str(uuid.uuid4()))
    config=service.config();config.channels[0].production.story.update(image_provider='fal',image_asset_ids=[],paid_generation_approved=False)
    service.save_config(config.model_dump())
    monkeypatch.setattr(Workflow,'call',lambda *args:pytest.fail('Must stop before the paid editor'))
    with pytest.raises(ValueError,match='недоступно'):service.courses.propose('main',method='api')


def test_old_rejected_profile_normalizes_new_optional_fields_before_fingerprint(configured,monkeypatch):
    service,profile,_=configured
    # Rejection fingerprints remain semantic when schema defaults are added.
    local=service.courses.propose('main',method='local',approve_if_trusted=False)['candidate']
    old=dict(local['profile']);old.pop('language_profile',None);old.pop('research_card_id',None);old.pop('production_requirements',None)
    with service.db() as db:
        db.execute("UPDATE courses SET profile=?,state='rejected' WHERE id=?",(json.dumps(old),local['id']))
        db.execute('DELETE FROM niche_research')
    config=service.config();config.channels[0].niche.research_mode='off'
    service.save_config(config.model_dump())
    monkeypatch.setattr(Workflow,'call',lambda *args:old)
    with pytest.raises(ValueError,match='repeated a rejected course'):service.courses.propose('main',method='api')


def test_profile_changed_during_readiness_check_cannot_commit_approval(configured,monkeypatch):
    service,profile,_=configured
    monkeypatch.setattr(Workflow,'call',lambda *args:profile)
    candidate=service.courses.propose('main',method='api',approve_if_trusted=False)['candidate']
    import autotube.course_feasibility as module
    original=module.assess_research_candidate
    def changed(*args):
        facts=original(*args)
        assert facts['admissible']
        config=service.config();config.channels[0].name='Edited while checking'
        service.save_config(config.model_dump())
        return facts
    monkeypatch.setattr(module,'assess_research_candidate',changed)
    with pytest.raises(ValueError,match='изменился во время проверки'):
        service.courses.approve('main',candidate['id'],candidate['version'])
    assert service.courses.state('main')['active'] is None


def test_current_production_constraints_are_in_editor_prompt_and_cache_identity(configured,monkeypatch):
    service,profile,_=configured
    calls=[]
    def call(workflow,role,prompt,checkpoint):
        calls.append((workflow.episode['id'],prompt))
        return profile
    monkeypatch.setattr(Workflow,'call',call)
    first=assess_course(service,'main')
    service.courses.propose('main',method='api',approve_if_trusted=False)
    config=service.config()
    config.channels[0].production.target_duration_seconds=11
    service.save_config(config.model_dump())
    second=assess_course(service,'main')
    service.courses.propose('main',method='api',approve_if_trusted=False)
    assert len(calls)==2 and calls[0][0]!=calls[1][0]
    assert first['configuration_sha256'] in calls[0][1]
    assert second['configuration_sha256'] in calls[1][1]
    assert 'Current production capabilities and constraints' in calls[1][1]
