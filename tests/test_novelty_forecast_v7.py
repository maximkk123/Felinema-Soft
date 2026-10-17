"""Whole owned catalog counts shared by Story, AutoTube and calendar quotes."""
import pytest

from autotube.story_budget import estimate_story
from autotube.models import StoryConfig
from autotube.novelty_catalog import connect
from autotube.config import Production
from studio.cloud import BudgetLedger
from test_novelty_catalog_v7 import reservation
from test_writer_repair_v7 import configured


@pytest.mark.parametrize('records,calls',[(0,1),(40,2),(41,3),(81,4)])
def test_story_quotes_every_owned_page_without_fake_episode(tmp_path,records,calls):
    with connect(tmp_path) as db:
        for index in range(records):reservation(db,f'old-{index:03d}')
    cfg=StoryConfig(text_provider='openai',openai_text={'model':'synthetic-semantic','reservation_usd_per_call':.1})
    original=cfg.model_dump()
    value=estimate_story(cfg,data_dir=tmp_path,for_channel=True)
    stage=next(row for row in value['stages'] if row['stage']=='novelty')
    assert stage['units']==calls and stage['estimated_usd']==pytest.approx(calls*.1)
    assert value['novelty_plan']['total_records']==records
    assert cfg.model_dump()==original and not cfg.episode_id
    assert BudgetLedger(tmp_path).summary()['operation_count']==0


def test_local_semantic_call_count_is_visible_but_not_an_external_charge(tmp_path):
    with connect(tmp_path) as db:
        for index in range(41):reservation(db,f'old-{index:03d}')
    cfg=StoryConfig(text_provider='local_model',local_text_model='explicit-local-model')
    value=estimate_story(cfg,data_dir=tmp_path,for_channel=True)
    stage=next(row for row in value['stages'] if row['stage']=='novelty')
    assert stage['units']==3 and stage['model']=='explicit-local-model'
    assert stage['provider']=='local' and stage['estimated_usd']==0


def test_auto_editor_and_monthly_quote_do_not_double_charge_unchanged_story(tmp_path):
    service,config,_,_=configured(tmp_path,review=False,retries=1)
    config.production.story.update(text_provider='openai',openai_text={'model':'fixture-semantic','reservation_usd_per_call':.1})
    config.channels[0].production=config.production
    service.save_config(config.model_dump())
    with connect(tmp_path) as db:
        for index in range(81):reservation(db,f'old-{index:03d}')
    expected=service.test_estimate('main')
    editor=next(row for row in expected['editorial_stages'] if row['stage']=='autotube_editor')
    novelty=next(row for row in expected['editorial_stages'] if row['stage']=='autotube_novelty')
    assert editor['units']==2 and novelty['units']==8
    assert expected['story']['novelty_plan']['coverage_status']=='externally_quoted_editor_review'
    assert next(row for row in expected['story']['stages'] if row['stage']=='novelty')['units']==0
    monthly=service.channel_forecast('main','2026-10')
    actual=monthly['forecast']['channels'][0]['formats'][0]['per_video']
    assert actual['total']==pytest.approx(expected['estimated_usd'])
    assert next(row for row in actual['stages'] if row['stage']=='autotube_novelty')['units']==8
    assert next(row for row in actual['stages'] if row['stage']=='novelty')['units']==0
    assert BudgetLedger(tmp_path).summary()['operation_count']==0


def test_changed_final_narration_is_not_treated_as_editor_source(tmp_path):
    service,config,_,_=configured(tmp_path,review=False,retries=0)
    config.production.story['text_provider']='local_rules'
    config.production.story['audio']={'commentary':[{'id':'comment','after_block_id':'scene-001','text':'An authored aside changes the story.'}]}
    config.channels[0].production=config.production
    service.save_config(config.model_dump())
    estimate=service.test_estimate('main')
    assert not estimate['within_budget']
    assert any('changed words' in error for error in estimate['readiness_errors'])
    config.production.story.update(text_provider='openai',openai_text={'model':'fixture-semantic','reservation_usd_per_call':.1})
    config.channels[0].production=config.production
    service.save_config(config.model_dump())
    estimate=service.test_estimate('main')
    assert estimate['story']['novelty_plan']['required_calls']==1
    assert next(row for row in estimate['editorial_stages'] if row['stage']=='autotube_novelty')['units']==1


def test_unavailable_full_catalog_is_incomplete_not_zero_cost_ready(tmp_path,monkeypatch):
    service,_,_,_=configured(tmp_path,review=False)
    with connect(tmp_path) as db:reservation(db,'old')
    monkeypatch.setattr('autotube.novelty_catalog.MAX_RECORDS',0)
    estimate=service.test_estimate('main')
    assert not estimate['within_budget'] and estimate['novelty_plan']['coverage_status']=='incomplete'
    assert any('unseen' in error for error in estimate['readiness_errors'])


def test_gemini_quote_preserves_components_and_explicit_permission(tmp_path):
    from test_budget_providers_v7 import gemini_profile
    from autotube.novelty_quotes import story_quote,role_quote
    service,config,_,_=configured(tmp_path,review=False,retries=1)
    profile=gemini_profile(True)
    cfg=StoryConfig(text_provider='gemini',gemini=profile,paid_generation_approved=True)
    unit=story_quote(cfg,tmp_path)
    assert unit['errors']==[]
    assert [part['unit'] for part in unit['components']]==['input_token','output_token','reserved_call']
    assert unit['reservation_usd']==pytest.approx(.065256) and unit['count_reservation_usd']==.001
    cfg.paid_generation_approved=False
    assert story_quote(cfg,tmp_path)==unit and cfg.paid_generation_approved is False
    assert BudgetLedger(tmp_path).summary()['operation_count']==0
    config.llm.provider='gemini';config.llm.gemini=profile;config.llm.model=profile['model']
    config.channels[0].production=config.production;service.save_config(config.model_dump())
    assert role_quote(config,'editor',tmp_path)['errors']==[]
    with connect(tmp_path) as db:
        for index in range(81):reservation(db,f'old-{index:03d}')
    estimate=service.test_estimate('main')
    stages={row['stage']:row for row in estimate['editorial_stages']}
    assert stages['autotube_novelty']['units']==8*64000
    assert stages['autotube_novelty_output_tokens']['units']==8*128
    assert stages['autotube_novelty_count_tokens']['units']==8
    assert sum(stages[key]['estimated_usd'] for key in ('autotube_novelty','autotube_novelty_output_tokens','autotube_novelty_count_tokens'))==pytest.approx(8*.065256)
