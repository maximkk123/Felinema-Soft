"""Actual provider estimates, shared pools and channel caps; no paid HTTP calls."""
from datetime import datetime,timezone
from decimal import Decimal
import json

import pytest
from pydantic import ValidationError

from autotube.config import LLMConfig,Production
from autotube.gemini import GeminiTextConfig
from autotube.service import AutoTubeService
from autotube.story import demo_config
from studio.budget import BudgetScenario,calculate_budget,economical_alternatives,video_estimate
from studio.cloud import BudgetLedger,set_model_tariff
from studio.providers import ProviderError


def gemini_profile(paid=False):
    now=datetime.now(timezone.utc).isoformat()
    return {'project_id':'shared-google-project','model':'gemini-2.5-flash' if paid else 'gemini-price-test','billing_tier':'paid' if paid else 'free',
            'tier_confirmed_at':now,'price_confirmed_at':now,'model_free_tier_confirmed':not paid,'data_use_accepted':True,
            'spend_policy':'paid_allowed' if paid else 'free_only','input_usd_per_million':1 if paid else None,
            'output_usd_per_million':2 if paid else None,'max_output_tokens':128,
            'input_token_limit':64000,'thinking_budget':0,'count_tokens_reservation_usd':.001,'count_tokens_price_confirmed_at':now}


def story(**updates):
    return demo_config().model_dump()|{'generation_count':2,'max_video_budget_usd':100,'budget_override_approved':True}|updates


def plan(config=None,**updates):
    return {'config':config or story(),'schedule':{'start_date':'2026-10-16','stop_date':'2026-10-16'},
            'production_minutes_per_video':1,'power_watts':0,'electricity_usd_per_kwh':0}|updates


def scenario(config=None,**updates):
    return {'month':'2026-10','channels':[{'channel_id':'a','formats':[plan(config)]}]}|updates


def role(model='role-test',amount=1,provider='fal'):
    return {'stage':'autotube_writer','provider':provider,'model':model,'units':1,'unit':'reserved_call','estimated_usd':amount,'price_verified':True,'price_status':'conservative_workflow_reservation'}


@pytest.mark.parametrize('paid',[False,True])
def test_actual_gemini_quote_keeps_provider_price_and_shared_account(tmp_path,paid):
    config=story(text_provider='gemini',gemini=gemini_profile(paid))
    estimate=video_estimate(config,data_dir=tmp_path)
    assert estimate['prices_verified']
    for stage in estimate['stages'][:4]:
        assert stage['provider']=='gemini' and stage['price_verified']
    result=calculate_budget(scenario(config),data_dir=tmp_path)
    assert result['prices_known']
    assert result['accounts'][0]['provider']=='gemini'
    assert result['accounts'][0]['usage_equivalent_usd']==pytest.approx(estimate['subtotal'],abs=.000001)
    assert (result['total']['api_usage_usd']>0) is paid
    assert BudgetLedger(tmp_path).summary()['operation_count']==0


def test_unknown_gemini_is_not_zero_even_with_other_free_stages(tmp_path):
    config=story(text_provider='gemini',gemini={'project_id':'shared','model':'gemini-unreviewed'})
    result=calculate_budget(scenario(config),data_dir=tmp_path)
    assert not result['prices_known'] and not result['workspace_within_limit']
    assert result['total']['api_usage_usd'] is None and result['total']['cash_payment_usd'] is None


def openai_config(**updates):
    from studio.openai_images import image_allowance_scope
    config=story(text_provider='openai',openai_text={'model':'gpt-test','reservation_usd_per_call':.2},image_provider='openai',
                 image_size_mode='custom',image_width=1536,image_height=1024,
                 openai_image={'request_cost_usd':.3,'full_cost_allowance_confirmed':True,'price_verified_at':datetime.now(timezone.utc).isoformat(),
                               'quality':'high'},visual_references=[{'asset_id':'reference-a','role':'style','sha256':'a'*64}],**updates)
    config['openai_image']['allowance_scope']=image_allowance_scope(config['openai_image'],width=1536,height=1024,reference_sha256=['a'*64],max_reference_count=1).model_dump()
    return config


def test_actual_openai_text_images_and_reference_allowance_share_right_account(tmp_path):
    config=openai_config()
    result=calculate_budget(scenario(config),data_dir=tmp_path)
    assert result['prices_known']
    stages=result['channels'][0]['formats'][0]['monthly_stages']
    images=next(stage for stage in stages if stage['stage']=='images')
    assert images['provider']=='openai' and images['unit']=='complete_image_request'
    assert images['quality']=='high' and images['monthly_expected_usd']==.6
    assert len(result['accounts'])==1 and result['accounts'][0]['provider']=='openai'
    assert result['accounts'][0]['usage_equivalent_usd']==pytest.approx(result['total']['api_usage_usd'])
    assert BudgetLedger(tmp_path).summary()['operation_count']==0


@pytest.mark.parametrize('patch',[
    {'openai_image':{'request_cost_usd':None}},
    {'image_width':1538},
    {'visual_references':[{'asset_id':'ref-'+str(i),'role':'style'} for i in range(17)]},
])
def test_openai_unknown_allowance_or_unsupported_size_and_references_remain_unknown(tmp_path,patch):
    config=openai_config()|patch
    result=calculate_budget(scenario(config),data_dir=tmp_path)
    assert not result['prices_known'] and result['total']['api_usage_usd'] is None


def tariff(path,model,amount):
    set_model_tariff(path,model,usd=amount,unit='second',source='https://fal.ai/models/'+model.split('@')[0],checked_at=datetime.now(timezone.utc).date().isoformat(),reviewed=True)


def test_veo_native_profile_price_differs_but_export_only_change_is_free(tmp_path):
    model='fal-ai/veo3.1/image-to-video'
    config=story(animation_provider='fal',animation_resolution='720p',animation_model=model,clip_seconds=8,text_provider='local_rules')
    assert not calculate_budget(scenario(config),data_dir=tmp_path)['prices_known']
    tariff(tmp_path,model,.1)
    low=video_estimate(config,data_dir=tmp_path)
    export=video_estimate(config|{'output_resolution':'2160p'},data_dir=tmp_path)
    assert low['prices_verified'] and low['subtotal']==export['subtotal']
    assert low['image_width']==export['image_width'] and low['generated_animation_seconds']==16
    tariff(tmp_path,model+'@2160p',.3)
    native=video_estimate(config|{'animation_resolution':'2160p','animation_model':model+'@2160p','output_resolution':'2160p'},data_dir=tmp_path)
    assert next(stage['estimated_usd'] for stage in native['stages'] if stage['stage']=='animation')==4.8
    assert native['subtotal']>export['subtotal']


@pytest.mark.parametrize('patch',[{'animation_resolution':'2160p'},{'clip_seconds':5},{'orientation':'square'}])
def test_invalid_veo_profile_never_claims_known_usable_price(tmp_path,patch):
    model='fal-ai/veo3.1/image-to-video';tariff(tmp_path,model,.1)
    config=story(animation_provider='fal',animation_resolution='720p',animation_model=model,clip_seconds=8,text_provider='local_rules')|patch
    result=calculate_budget(scenario(config),data_dir=tmp_path)
    assert not result['prices_known'] and not result['channels'][0]['within_budget']


def test_llm_minimum_reserve_is_not_lost_from_provider_cash_account(tmp_path):
    model='openai/gpt-4.1-mini'
    set_model_tariff(tmp_path,model,usd=.06,unit='reserved_call',source='https://fal.ai/models/openrouter/router',checked_at=datetime.now(timezone.utc).date().isoformat(),reviewed=True)
    config=story(text_provider='fal',text_model=model,llm_reserve_usd=.2)
    result=calculate_budget(scenario(config),data_dir=tmp_path)
    assert result['prices_known'] and result['total']['api_usage_usd']==.2
    assert result['accounts'][0]['usage_equivalent_usd']==.2
    reserve=next(stage for stage in result['channels'][0]['formats'][0]['monthly_stages'] if stage['stage']=='llm_minimum_reserve')
    assert reserve['provider']=='fal' and reserve['units']==0
    value=scenario(config);value['channels'][0]['billing_accounts']={'fal':'shared'}
    value['accounts']=[{'account_id':'shared','provider':'fal','included_units':{model:1}}]
    quota=calculate_budget(value,data_dir=tmp_path)['accounts'][0]
    assert quota['included_used_usd']==.06 and quota['metered_consumption_usd']==.14


def test_subscription_cannot_cover_another_provider(tmp_path):
    value=scenario(openai_config())
    value['channels'][0]['billing_accounts']={'openai':'fal-subscription'}
    value['accounts']=[{'account_id':'fal-subscription','provider':'fal','included_credit_usd':100}]
    with pytest.raises(ValidationError,match='относится'):calculate_budget(value,data_dir=tmp_path)


def test_unlisted_account_cannot_merge_two_providers(tmp_path):
    value=scenario()
    value['channels'][0]['formats'][0]['supplementary_stages']=[role(),role(model='other',provider='openai')|{'stage':'autotube_director'}]
    value['channels'][0]['billing_accounts']={'openai':'same','fal':'same'}
    with pytest.raises(ProviderError,match='разных провайдеров'):calculate_budget(value,data_dir=tmp_path)


def test_prepaid_expiry_does_not_subtract_later_included_credit(tmp_path):
    value=scenario()
    channel=value['channels'][0];channel['billing_accounts']={'fal':'shared'}
    channel['formats']=[plan(id='early',supplementary_stages=[role('early',10)],schedule={'start_date':'2026-10-01','stop_date':'2026-10-01'}),
                        plan(id='late',supplementary_stages=[role('late',10)],schedule={'start_date':'2026-10-20','stop_date':'2026-10-20'})]
    value['accounts']=[{'account_id':'shared','provider':'fal','included_credit_usd':10,'eligible_models':['late'],
                        'prepaid_balance_usd':5,'prepaid_expires':'2026-10-05'}]
    account=calculate_budget(value,data_dir=tmp_path)['accounts'][0]
    assert account['included_used_usd']==10 and account['prepaid_used_usd']==5
    assert account['cash_payment_usd']==5 and account['remaining_prepaid_usd']==0


@pytest.mark.parametrize('scope',['cash_payment','operational'])
def test_channel_cap_includes_selected_tax_once(tmp_path,scope):
    value=scenario(include_tax=True,tax_percent=20)
    channel=value['channels'][0];channel.update(budget_scope=scope,monthly_budget_usd=11)
    channel['formats'][0]['supplementary_stages']=[role(amount=10)]
    result=calculate_budget(value,data_dir=tmp_path)
    assert result['channels'][0][scope+'_usd']==12
    assert result['total'][scope+'_usd']==12 and not result['channels'][0]['within_budget']


def test_supplementary_calls_respect_video_hard_cap_and_reject_duplicate_stage(tmp_path):
    value=scenario();plan_=value['channels'][0]['formats'][0]
    plan_.update(per_video_budget_usd=1,supplementary_stages=[role(amount=2)])
    result=calculate_budget(value,data_dir=tmp_path)
    assert result['total']['api_usage_usd']==2 and not result['channels'][0]['within_budget']
    plan_['supplementary_stages'][0]['stage']='images'
    with pytest.raises(ProviderError,match='повторного'):calculate_budget(value,data_dir=tmp_path)


def test_alternative_is_not_within_budget_when_workspace_cap_exceeded(tmp_path):
    value=scenario(workspace_monthly_limit_usd=.5)
    value['channels'][0]['formats'][0]['supplementary_stages']=[role(amount=1)]
    result=economical_alternatives(value,data_dir=tmp_path)
    assert not result['any_within_budget'] and all(not variant['within_budget'] for variant in result['variants'])


def test_mixed_hundred_channels_share_subscription_once_and_free_quota_is_not_paid(tmp_path):
    channels=[]
    for i in range(100):
        config=story(text_provider='gemini',gemini=gemini_profile()) if i%2 else openai_config()
        channels.append({'channel_id':str(i),'formats':[plan(config)],'billing_accounts':{'openai':'one-openai-account','gemini':'one-google-project'}})
    value=scenario(channels=channels,accounts=[{'account_id':'one-openai-account','provider':'openai','monthly_fee_usd':5,'included_credit_usd':10},
                                              {'account_id':'one-google-project','provider':'gemini'}],workspace_monthly_limit_usd=1)
    result=calculate_budget(value,data_dir=tmp_path)
    assert result['prices_known'] and result['total']['new_productions']==100
    openai=next(account for account in result['accounts'] if account['provider']=='openai')
    google=next(account for account in result['accounts'] if account['provider']=='gemini')
    assert google['usage_equivalent_usd']==0 and openai['included_used_usd']==10
    assert sum(row['allocation']['subscription_usd'] for row in result['channels'])==pytest.approx(5)
    assert openai['usage_equivalent_usd']==pytest.approx(50*video_estimate(openai_config(),data_dir=tmp_path)['subtotal'])
    assert not result['workspace_within_limit'] and BudgetLedger(tmp_path).summary()['operation_count']==0


def test_channel_forecast_gemini_roles_in_all_totals_once_and_no_network(tmp_path):
    service=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    config=service.config();config.mode='live';config.llm=LLMConfig(provider='gemini',gemini=GeminiTextConfig(**gemini_profile(True)))
    config.budget.paid_operations_approved=True;config.budget.monthly_limit_usd=1
    config.channels[0].budget.hard_per_video_usd=100
    config.channels[0].production=Production(story=story(script_text='',input_mode='idea',idea='New story',text_provider='local_rules'))
    service.save_config(config.model_dump())
    per_video=service.test_estimate('main')
    result=service.channel_forecast('main','2026-10')
    forecast=result['forecast'];count=forecast['total']['new_productions']
    expected=float(Decimal(str(per_video['editorial_reservation_usd']))*count)
    assert expected>0 and forecast['total']['api_usage_usd']==pytest.approx(expected,abs=.000001)
    assert result['baseline']['monthly_usd']==forecast['total']['conservative_api_usd']
    assert forecast['accounts'][0]['usage_equivalent_usd']==pytest.approx(expected,abs=.000001)
    assert all(stage['provider']=='gemini' for stage in per_video['editorial_stages'])
    assert not forecast['workspace_within_limit']
    assert BudgetLedger(tmp_path).summary()['operation_count']==0


def test_channel_originality_calls_are_explicit_forecast_context_without_fake_episode(tmp_path):
    service=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    config=service.config()
    config.channels[0].budget.hard_per_video_usd=100
    config.channels[0].production=Production(story=story(text_provider='gemini',gemini=gemini_profile(True)))
    service.save_config(config.model_dump())
    expected=service.test_estimate('main')
    result=service.channel_forecast('main','2026-10')
    for production in result['scenario']['channels'][0]['formats']:
        assert production['planning_context']=='autotube'
        assert not production['config']['episode_id']
    estimate=result['forecast']['channels'][0]['formats'][0]['per_video']
    novelty=next(stage for stage in estimate['stages'] if stage['stage']=='novelty')
    assert novelty['units']==64000 and novelty['unit']=='input_token' and novelty['estimated_usd']>0
    assert next(stage for stage in estimate['stages'] if stage['stage']=='novelty_count_tokens')['units']==1
    assert expected['story']['novelty_plan']['required_calls']==1  # Complete source; empty owned history has no comparison pages.
    assert estimate['total']==expected['estimated_usd']


def nano_tariff(path,model,amount,large):
    set_model_tariff(path,model,usd=amount,usd_4k=large,unit='image_1k_2k',source='https://fal.ai/models/'+model,checked_at=datetime.now(timezone.utc).date().isoformat(),reviewed=True)


def test_nano_scoped_references_use_actual_edit_price_and_thumbnail_endpoint(tmp_path):
    base='fal-ai/nano-banana-pro';edit=base+'/edit'
    nano_tariff(tmp_path,base,.1,.2)
    nano_tariff(tmp_path,edit,.7,1.4)
    # Simulate an expired account-specific edit quote while the base quote is current.
    with BudgetLedger(tmp_path).connect() as db:
        expired=json.loads(db.execute('SELECT quote_json FROM model_tariffs WHERE model=?',(edit,)).fetchone()[0])
        expired['checked_at']='2020-01-01'
        db.execute('UPDATE model_tariffs SET quote_json=? WHERE model=?',(json.dumps(expired),edit))
    blocks=[{'block_id':'first','text':'First scene narration.','visual_prompt':'First image.'},
            {'block_id':'second','text':'Second scene narration.','visual_prompt':'Second image.'}]
    config=story(text_provider='local_rules',image_provider='fal',image_model=base,story_blocks=blocks,
                 script_text='\n\n'.join(block['text'] for block in blocks),visual_references=[{'asset_id':'ref','role':'style','block_ids':['first']}],
                 thumbnail_style={'source':'generate'})
    unknown=video_estimate(config,data_dir=tmp_path)
    assert not unknown['prices_verified'] and 'images_references' in unknown['unknown_components']
    nano_tariff(tmp_path,edit,.7,1.4)
    result=video_estimate(config,data_dir=tmp_path)
    stages={stage['stage']:stage for stage in result['stages']}
    assert stages['images']['model']==base and stages['images']['estimated_usd']==.1
    assert stages['images_references']['model']==edit and stages['images_references']['estimated_usd']==.7
    assert stages['thumbnail_image']['model']==edit and stages['thumbnail_image']['estimated_usd']==.7
    assert result['subtotal']==1.5
    monthly=calculate_budget(scenario(config),data_dir=tmp_path)
    assert monthly['accounts'][0]['usage_equivalent_usd']==1.5


@pytest.mark.parametrize('width,height,price',[(2304,1296,.7),(2560,1440,.7),(3840,2160,1.4)])
def test_nano_native_price_threshold_matches_adapter_for_scene_and_thumbnail(tmp_path,width,height,price):
    base='fal-ai/nano-banana-pro';nano_tariff(tmp_path,base,.1,.2);nano_tariff(tmp_path,base+'/edit',.7,1.4)
    config=story(text_provider='local_rules',image_provider='fal',image_model=base,image_size_mode='custom',image_width=width,image_height=height,
                 visual_references=[{'asset_id':'ref','role':'style'}],thumbnail_style={'source':'generate'})
    result=video_estimate(config,data_dir=tmp_path)
    assert result['prices_verified']
    assert next(stage['estimated_usd'] for stage in result['stages'] if stage['stage']=='images')==2*price
    assert next(stage['estimated_usd'] for stage in result['stages'] if stage['stage']=='thumbnail_image')==price


def test_imported_clip_removes_image_and_motion_api_costs_and_keys(tmp_path):
    blocks=[{'block_id':'a','text':'A complete first narration.','clip_asset_id':'clip-a'},
            {'block_id':'b','text':'A complete second narration.','image_asset_id':'image-b','clip_asset_id':'clip-b'}]
    config=story(text_provider='local_rules',image_provider='openai',animation_provider='fal',animation_model='fal-ai/veo3.1/image-to-video',animation_resolution='720p',
                 clip_seconds=8,story_blocks=blocks,script_text='\n\n'.join(block['text'] for block in blocks))
    estimate=video_estimate(config,data_dir=tmp_path)
    assert estimate['prices_verified'] and estimate['total']==0
    assert estimate['image_count']==0 and estimate['generated_animation_seconds']==0
    assert estimate['requires_keys']==[] and estimate['image_requires_key'] is None
    assert estimate['imported_clip_scene_count']==2 and estimate['imported_image_scene_count']==2


def test_imported_image_can_still_incur_selected_motion_and_generated_thumbnail(tmp_path):
    model='fal-ai/veo3.1/image-to-video';tariff(tmp_path,model,.1)
    blocks=[{'block_id':'a','text':'The first scene moves.','image_asset_id':'image-a'},
            {'block_id':'b','text':'The second scene is supplied.','clip_asset_id':'clip-b'}]
    config=story(text_provider='local_rules',image_provider='fal',image_model='fal-ai/flux/schnell',animation_provider='fal',animation_model=model,animation_resolution='720p',
                 clip_seconds=8,story_blocks=blocks,script_text='\n\n'.join(block['text'] for block in blocks),thumbnail_style={'source':'generate'})
    estimate=video_estimate(config,data_dir=tmp_path)
    assert estimate['prices_verified'] and estimate['image_count']==0 and estimate['generated_animation_seconds']==8
    assert next(stage['estimated_usd'] for stage in estimate['stages'] if stage['stage']=='animation')==.8
    assert next(stage['estimated_usd'] for stage in estimate['stages'] if stage['stage']=='thumbnail_image')>0
    assert estimate['requires_keys']==['fal']


def test_scheduled_course_forecast_includes_new_writer_even_with_saved_script(tmp_path):
    service=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    config=service.config();config.mode='live';config.llm=LLMConfig(provider='gemini',gemini=GeminiTextConfig(**gemini_profile(True)))
    config.channels[0].budget.hard_per_video_usd=100
    config.channels[0].production=Production(story=story(text_provider='local_rules'))
    service.save_config(config.model_dump())
    candidate=service.courses.propose('main')['candidate'];service.courses.approve('main',candidate['id'],candidate['version'])
    manual=service.test_estimate('main');scheduled=service.test_estimate('main',scheduled=True)
    assert 'autotube_writer' not in {stage['stage'] for stage in manual['editorial_stages']}
    assert 'autotube_writer' in {stage['stage'] for stage in scheduled['editorial_stages']}
    assert scheduled['estimated_usd']>manual['estimated_usd']
    forecast=service.channel_forecast('main','2026-10')
    assert forecast['baseline']['per_video_usd']==scheduled['estimated_usd']
    assert service.config().channels[0].production.story['script_text']==config.channels[0].production.story['script_text']


def test_enabled_review_counts_search_even_with_free_gemini_roles(tmp_path):
    service=AutoTubeService(tmp_path,lambda _:None,lambda:[],lambda _:None)
    config=service.config();config.llm=LLMConfig(provider='gemini',gemini=GeminiTextConfig(**gemini_profile()))
    config.editorial_review.enabled=True;config.channels[0].production=Production(story=story(text_provider='local_rules'))
    service.save_config(config.model_dump())
    estimate=service.test_estimate('main')
    search=next(stage for stage in estimate['editorial_stages'] if stage['provider']=='tavily')
    assert search['estimated_usd']==.05 and estimate['requires_paid_approval']


def test_tavily_search_cannot_bypass_remaining_per_video_hard_cap_before_http(tmp_path,monkeypatch):
    from types import SimpleNamespace
    from autotube.config import AutoTubeConfig
    from autotube.workflows import Workflow
    from studio.cloud import BudgetExceeded
    config=AutoTubeConfig();config.budget.paid_operations_approved=True;config.budget.monthly_limit_usd=100
    config.channels[0].budget.target_per_video_usd=.05;config.channels[0].budget.hard_per_video_usd=.1
    service=SimpleNamespace(data_dir=tmp_path,directory=tmp_path,reserve=lambda *args:None)
    workflow=Workflow(service,{'id':'limited','channel':'main'},config,Production())
    ledger=BudgetLedger(tmp_path)
    ledger.reserve(request_hash='prior',job_id='autotube:limited',scene_id=None,stage='writer',provider='gemini',model='gemini-test',endpoint='none',amount_usd=.09,budget_usd=.1)
    monkeypatch.setattr('studio.providers.get_key',lambda *args,**kwargs:'test-key')
    monkeypatch.setattr('autotube.workflows.httpx.Client',lambda *args,**kwargs:pytest.fail('Hard cap must block before an HTTP client is created'))
    with pytest.raises(BudgetExceeded,match='Бюджет выпуска'):workflow.search('A legitimate research query')
    assert ledger.summary('autotube:limited')['total_accounted_usd']==.09
