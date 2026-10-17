"""Real estimators and frozen payloads; provider traffic is prohibited in this suite."""
from datetime import datetime, timezone
import copy
import json

import httpx
import pytest

from autotube.config import Production, ScheduleRule, ScheduleExecution
from autotube.models import StoryConfig
from autotube.service import AutoTubeService
from autotube.story import demo_config
from studio.cloud import set_model_tariff
from studio.creative_policies import assert_effective_snapshot


@pytest.fixture
def service(tmp_path, monkeypatch):
    def network_forbidden(*args, **kwargs):
        pytest.fail('Forecast/payload test attempted external traffic')
    monkeypatch.setattr(httpx.Client, 'send', network_forbidden)
    monkeypatch.setattr(httpx.AsyncClient, 'send', network_forbidden)
    service = AutoTubeService(tmp_path, lambda _: pytest.fail('No renderer enqueue'), lambda: [], lambda _: None)
    value = demo_config().model_dump(mode='json')
    value.update(generation_count=2, script_text='Кот открыл дверь.\n\nВ гавани зажёгся маяк.',
                 story_blocks=[], animation_provider='camera', thumbnail=False,
                 output_resolution='480p', target_duration_seconds=30, max_video_budget_usd=100,
                 budget_override_approved=True, text_provider='openai', paid_generation_approved=True)
    value['openai_text']['model']='gpt-contract-test'
    value['creative_selection']={'policies': {'visual_style': {'mode':'pinned','value':value['visual_style']}}}
    config=service.config();config.mode='live';config.editorial_review.enabled=False
    config.budget.paid_operations_approved=True;config.budget.monthly_limit_usd=10000
    config.channels[0].timezone='UTC'
    config.channels[0].budget.hard_per_video_usd=100
    config.channels[0].budget.monthly_limit_usd=10000
    config.channels[0].budget.allowed_variance_pct=0
    config.channels[0].language_profile.script_language='ru'
    config.channels[0].language_profile.voice_locale='ru-RU'
    config.channels[0].language_profile.subtitle_language='ru'
    config.channels[0].language_profile.packaging_language='de'
    config.channels[0].production=Production(story=value,story_output_profiles={
        'short': {'values': {'orientation':'portrait','target_duration_seconds':30,'voice':'ru'}},
        'long': {'values': {'orientation':'landscape','target_duration_seconds':300,
                            'tts_provider':'fal','voice':'Craig (en)','language_profile.voice_locale':'en-US'}},
    })
    config.channels[0].schedule=[ScheduleRule(weekday=0,time='10:00',kind='short'),
                                 ScheduleRule(weekday=0,time='20:00',kind='long')]
    service.save_config(config.model_dump())
    set_model_tariff(tmp_path,'fal-ai/inworld-tts',usd=.01,unit='1000_characters',
                    source='https://fal.ai/models/fal-ai/inworld-tts',
                    checked_at=datetime.now(timezone.utc).date().isoformat(),reviewed=True)
    yield service
    service.close()


def test_monthly_uses_actual_short_long_payload_language_voice_prices_and_hashes(service):
    month=datetime.now(timezone.utc).strftime('%Y-%m')
    report=service.channel_forecast('main',month)
    rates=report['baseline']['per_kind_usd']
    assert rates['long'] > rates['short']
    assert report['baseline']['new_productions_by_kind']['short']==report['baseline']['new_productions_by_kind']['long']
    service.accept_forecast('main',report['forecast_hash'],month)
    config,channel=service.channel_config('main')
    frozen_plans={row['id'].split('-')[1]:row for row in report['scenario']['channels'][0]['formats']}
    quoted={row['id'].split('-')[1]:row for row in report['forecast']['channels'][0]['formats']}
    for kind in ('short','long'):
        episode=service._insert_episode('main','manual:forecast-'+kind,kind,config,config.production)
        payload=service._payload(episode)
        actual=StoryConfig.model_validate(payload['config'])
        forecast=StoryConfig.model_validate(frozen_plans[kind]['config'])
        assert_effective_snapshot(actual);assert_effective_snapshot(forecast)
        assert actual.creative_selection.snapshot.effective_sha256==forecast.creative_selection.snapshot.effective_sha256
        assert actual.language_profile.packaging_language=='de'
        assert actual.language_profile.voice_locale==('en-US' if kind=='long' else 'ru-RU')
        exact=service.test_estimate('main',production=Production(story=actual.model_dump()),course=None)
        assert quoted[kind]['per_video']['total']==pytest.approx(exact['estimated_usd'],abs=1e-6)
        assert rates[kind]==pytest.approx(exact['estimated_usd'],abs=1e-6)
    expected=sum(rates[kind]*count for kind,count in report['baseline']['new_productions_by_kind'].items())
    assert report['baseline']['monthly_usd']==pytest.approx(expected,abs=2e-6)
    # The original saved channel remains nullable; inherited values live only in snapshots.
    assert service.config().channels[0].production.story['language_profile']['packaging_language'] is None


def test_hash_changes_when_only_inherited_voice_locale_changes(service):
    first=service.channel_forecast('main','2026-10')
    config=service.config();config.channels[0].language_profile.voice_locale='ru-KZ'
    service.save_config(config.model_dump())
    second=service.channel_forecast('main','2026-10')
    assert first['forecast_hash']!=second['forecast_hash']
    before={plan['id']:plan for plan in first['scenario']['channels'][0]['formats']}
    after={plan['id']:plan for plan in second['scenario']['channels'][0]['formats']}
    assert after['schedule-short-1']['config']['language_profile']['voice_locale']=='ru-KZ'
    assert after['schedule-long-1']['config']['language_profile']['voice_locale']=='en-US'
    assert before['schedule-long-1']['config']['creative_selection']['snapshot']['effective_sha256']==after['schedule-long-1']['config']['creative_selection']['snapshot']['effective_sha256']
    assert_effective_snapshot(StoryConfig.model_validate(after['schedule-short-1']['config']))


def test_ready_stock_deducts_only_matching_kind_slot_and_execution_window(service):
    config,channel=service.channel_config('main')
    short=service._insert_episode('main','2026-10-05T10:00:00+00:00','short',config,config.production)
    obsolete=service._insert_episode('main','2026-10-12T11:00:00+00:00','short',config,config.production)
    outside=service._insert_episode('main','2026-10-26T10:00:00+00:00','short',config,config.production)
    channel.schedule_execution=ScheduleExecution(scenario_id='saved',scenario_month='2026-10',start_date='2026-10-01',
        stop_date='2026-10-20',ready_episode_ids=[short['id'],obsolete['id'],outside['id']],test_videos=2)
    service.save_channel({'schedule_execution':channel.schedule_execution.model_dump()},'main')
    result=service.channel_forecast('main','2026-10')
    rows={row['id']:row for row in result['forecast']['channels'][0]['formats']}
    assert rows['schedule-short-1']['schedule']['ready_stock_used']==1
    assert rows['schedule-long-1']['schedule']['ready_stock_used']==0
    assert rows['schedule-short-1']['schedule']['new_productions']==4 # 3 slots - 1 stock + 2 tests
    assert rows['schedule-long-1']['schedule']['new_productions']==3


def test_28_slots_with_11_output_groups_are_supported(service):
    config=service.config();channel=config.channels[0]
    # 1+2+3+4 short, 1+2+3+4 long, 1+2+5 custom = 28 weekly slots.
    rules=[]
    for offset,(kind,counts) in enumerate([('short',[1,2,3,4]),('long',[1,2,3,4]),('custom',[1,2,5])]):
        for day,count in enumerate(counts):
            rules += [ScheduleRule(weekday=day,time=f'{offset*6+index:02d}:00',kind=kind) for index in range(count)]
    assert len(rules)==28
    channel.schedule=rules;service.save_config(config.model_dump())
    result=service.channel_forecast('main','2026-02')
    assert len(result['scenario']['channels'][0]['formats'])==11
    assert result['forecast']['total']['new_productions']==28*4


def test_mixed_baseline_allows_long_at_its_accepted_rate_and_blocks_increased_short(service):
    month=datetime.now(timezone.utc).strftime('%Y-%m');result=service.channel_forecast('main',month)
    service.accept_forecast('main',result['forecast_hash'],month)
    config,channel=service.channel_config('main')
    long=service._output_production(config.production,'long')
    _,quote,_=service._economy_preflight(channel,long,scheduled=True,config_override=config,kind='long',course=None)
    assert quote['estimated_usd']==result['baseline']['per_kind_usd']['long']
    short=service._output_production(config.production,'short').model_copy(deep=True)
    short.story.update(tts_provider='fal',voice='Dmitry (ru)')
    with pytest.raises(ValueError,match='baseline'):
        service._economy_preflight(channel,short,scheduled=True,config_override=config,kind='short',course=None)
    channel.schedule.append(ScheduleRule(weekday=2,time='12:00',kind='custom'))
    with pytest.raises(ValueError,match='kinds changed'):
        service._economy_preflight(channel,long,scheduled=True,config_override=config,kind='long',course=None)


def test_explicit_frozen_course_none_does_not_query_new_active_course(service,monkeypatch):
    config,channel=service.channel_config('main')
    monkeypatch.setattr(service.courses,'state',lambda *_:pytest.fail('Frozen retry queried active course'))
    report=service.test_estimate('main',production=config.production,scheduled=True,course=None)
    assert report['effective_story']['input_mode']=='script'
    assert report['effective_story']['script_text']==config.production.story['script_text']


def test_copied_annual_payment_and_setup_only_apply_to_saved_month(service):
    from studio.budget import BudgetScenario
    from studio.store import Store
    config,channel=service.channel_config('main')
    saved={'id':'annual','name':'Annual first payment','scenario':{
        'month':'2026-10','accounts':[{'account_id':'shared','provider':'openai','annual_upfront_usd':120,'annual_payment_due':True}],
        'channels':[{'channel_id':'main','billing_accounts':{'openai':'shared'},'include_setup':True,'setup_cost_usd':20,
            'formats':[{'config':config.production.story,'production_minutes_per_video':1,'power_watts':0,'electricity_usd_per_kwh':0}]}]}}
    saved['scenario']=BudgetScenario.model_validate(saved['scenario']).model_dump(mode='json')
    Store(service.data_dir).set_setting('budget_scenarios',[saved])
    service.save_channel({'budget':channel.budget.model_dump()|{'selected_scenario_id':saved['id']}},'main')
    october=service.channel_forecast('main','2026-10');november=service.channel_forecast('main','2026-11')
    assert october['scenario']['accounts'][0]['annual_payment_due']
    assert not november['scenario']['accounts'][0]['annual_payment_due']
    assert october['baseline']['setup_usd']==20 and november['baseline']['setup_usd']==0
    october_account=next(row for row in october['forecast']['accounts'] if row['account_id']=='shared')
    november_account=next(row for row in november['forecast']['accounts'] if row['account_id']=='shared')
    assert october_account['cash_payment_usd']-october_account['metered_consumption_usd']==pytest.approx(120)
    assert november_account['cash_payment_usd']==november_account['metered_consumption_usd']


def test_actual_scheduled_payload_never_requeries_course_after_episode_snapshot(service,monkeypatch):
    month=datetime.now(timezone.utc).strftime('%Y-%m')
    report=service.channel_forecast('main',month)
    service.accept_forecast('main',report['forecast_hash'],month)
    config,channel=service.channel_config('main')
    episode=service._insert_episode('main',month+'-05T20:00:00+00:00','long',config,config.production)
    assert json.loads(episode['config'])['course'] is None
    monkeypatch.setattr(service.courses,'state',lambda *_:pytest.fail('Frozen episode consulted a later course'))
    payload=service._payload(episode)
    story=StoryConfig.model_validate(payload['config'])
    assert_effective_snapshot(story)
    assert story.language_profile.voice_locale=='en-US' and story.voice=='Craig (en)'
    assert story.script_text==config.production.story['script_text']


def test_mixed_forecast_reads_one_immutable_course_for_all_output_kinds(service,monkeypatch):
    calls=[]
    def state(*_):
        calls.append(True)
        assert len(calls)==1, 'Course must be captured once for the entire forecast'
        return {'active':None}
    monkeypatch.setattr(service.courses,'state',state)
    report=service.channel_forecast('main','2026-10')
    assert set(report['baseline']['per_kind_usd'])=={'short','long'}
    assert len(calls)==1


def test_cheapest_forecast_can_be_accepted_after_reprobe_without_timestamp_churn(service):
    config=service.config();channel=config.channels[0]
    value=copy.deepcopy(channel.production.story)
    value['text_provider']='local_rules'
    value['pipeline']={'mode':'cheapest','profile_id':'P6','allowed_profiles':['P6']}
    channel.production=Production(story=value)
    channel.language_profile.packaging_language='ru'
    channel.schedule=channel.schedule[:1]
    service.save_config(config.model_dump())
    first=service.channel_forecast('main','2026-10')
    second=service.channel_forecast('main','2026-10')
    a=first['scenario']['channels'][0]['formats'][0]['config']
    b=second['scenario']['channels'][0]['formats'][0]['config']
    assert a['pipeline']['snapshot']['checked_at']!=b['pipeline']['snapshot']['checked_at']
    assert first['forecast_hash']==second['forecast_hash']
    assert_effective_snapshot(StoryConfig.model_validate(a))
    assert service.accept_forecast('main',first['forecast_hash'],'2026-10')['forecast_hash']==first['forecast_hash']
