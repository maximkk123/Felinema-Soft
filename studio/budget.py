"""Shared calendar production forecast, account-level pools and cash-flow estimates.

Calculations never run a model, buy a subscription or approve publication.
Existing Story estimates and model tariffs are the same ones used at job preflight.
"""
from __future__ import annotations
import calendar,copy,json,math,uuid,sqlite3,hashlib
from datetime import date,datetime,timedelta,timezone
from decimal import Decimal,ROUND_CEILING,localcontext
from pathlib import Path
from typing import Literal
from zoneinfo import ZoneInfo
from pydantic import BaseModel,ConfigDict,Field,model_validator
from .providers import ProviderError,get_model
from .cloud import pricing_model,_money,BudgetLedger
from .money_allocation import allocate_usd
from .account_admission import AccountRequestLimits
from .account_pricing import GraduatedRate,OpeningCredit,OpeningUnitCredit,UnitQuota,MonthlyCreditRollover,AggregateCarryCap,price_account,decimal_report


class Strict(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)


class Schedule(Strict):
    videos_per_day:int=Field(default=1,ge=0,le=100,strict=True)
    weekdays:list[int]=Field(default_factory=lambda:list(range(7)),max_length=7)
    start_date:date|None=None
    stop_date:date|None=None
    ready_stock:int=Field(default=0,ge=0,le=100000,strict=True)
    test_videos:int=Field(default=0,ge=0,le=1000,strict=True)
    @model_validator(mode='after')
    def valid(self):
        if len(set(self.weekdays))!=len(self.weekdays) or any(type(day)!=int or day not in range(7) for day in self.weekdays):raise ValueError('Дни недели: уникальные числа 0 (понедельник)..6.')
        if self.start_date and self.stop_date and self.stop_date<self.start_date:raise ValueError('Дата остановки раньше начала.')
        return self


class SupplementaryStage(Strict):
    """Explicit per-video workflow calls, outside the Story renderer estimate."""
    stage:str=Field(min_length=1,max_length=100)
    provider:str=Field(min_length=1,max_length=100)
    model:str=Field(min_length=1,max_length=200)
    units:float=Field(default=1,ge=0,le=1000000000)
    unit:str=Field(default='reserved_call',min_length=1,max_length=100)
    estimated_usd:float|None=Field(default=None,ge=0,le=1000000)
    price_verified:bool=False
    price_status:str=Field(default='unknown',max_length=100)
    source:str|None=Field(default=None,max_length=2000)

    @model_validator(mode='after')
    def verified_amount(self):
        if self.price_verified and self.estimated_usd is None:raise ValueError('Проверенный дополнительный этап требует известной суммы.')
        return self


class ProductionPlan(Strict):
    id:str=Field(default='main',min_length=1,max_length=100)
    format:Literal['story','faceless','edits','autocut','general']='story'
    config:dict=Field(default_factory=dict)
    planning_context:Literal['standalone','autotube']='standalone'
    supplementary_stages:list[SupplementaryStage]=Field(default_factory=list,max_length=100)
    per_video_budget_usd:float|None=Field(default=None,ge=0,le=10000000)
    schedule:Schedule=Field(default_factory=Schedule)
    expected_paid_retries:float=Field(default=0,ge=0,le=3)
    production_minutes_per_video:float|None=Field(default=None,ge=0,le=100000)
    gpu_hours_per_video:float|None=Field(default=None,ge=0,le=1000)
    power_watts:float|None=Field(default=None,ge=0,le=10000)
    electricity_usd_per_kwh:float|None=Field(default=None,ge=0,le=10)
    proxy_gb_per_video:float|None=Field(default=0,ge=0,le=1000)
    proxy_usd_per_gb:float|None=Field(default=None,ge=0,le=1000)


class ChannelForecast(Strict):
    channel_id:str=Field(min_length=1,max_length=200)
    name:str=Field(default='',max_length=200)
    enabled:bool=True
    timezone:str='UTC'
    scenario_id:str|None=Field(default=None,max_length=200)
    ready_episode_ids:list[str]=Field(default_factory=list,max_length=100000)
    formats:list[ProductionPlan]=Field(default_factory=lambda:[ProductionPlan()],min_length=1,max_length=32)
    billing_accounts:dict[str,str]=Field(default_factory=dict)
    monthly_budget_usd:float=Field(default=60,ge=0,le=10000000)
    budget_scope:Literal['api','operational','cash_payment']='api'
    fixed_monthly_usd:float=Field(default=0,ge=0,le=1000000)
    setup_cost_usd:float=Field(default=0,ge=0,le=1000000)
    include_setup:bool=False
    network_profile_id:str|None=Field(default=None,max_length=200)
    network_profile_version:int|None=Field(default=None,ge=1)
    @model_validator(mode='after')
    def timezone_valid(self):
        ZoneInfo(self.timezone)
        if len({item.id for item in self.formats})!=len(self.formats):raise ValueError('Форматы канала должны иметь уникальные ID.')
        return self


class AccountPlan(Strict):
    account_id:str=Field(min_length=1,max_length=200)
    provider:str=Field(min_length=1,max_length=100)
    name:str=Field(default='Пользовательский тариф',max_length=200)
    api_access:bool|None=True
    request_limits:AccountRequestLimits=Field(default_factory=AccountRequestLimits)
    billing_timezone:str=Field(default='UTC',min_length=1,max_length=100)
    graduated_rates:list[GraduatedRate]=Field(default_factory=list,max_length=100)
    carryover_credits:list[OpeningCredit]=Field(default_factory=list,max_length=200)
    carryover_unit_credits:list[OpeningUnitCredit]=Field(default_factory=list,max_length=200)
    carry_balance_caps:list[AggregateCarryCap]=Field(default_factory=list,max_length=101)
    monthly_credit_rollover:MonthlyCreditRollover|None=None
    monthly_fee_usd:float=Field(default=0,ge=0,le=1000000)
    annual_upfront_usd:float|None=Field(default=None,ge=0,le=12000000)
    annual_payment_due:bool=False
    included_credit_usd:float=Field(default=0,ge=0,le=10000000)
    included_units:dict[str,float]=Field(default_factory=dict)
    included_model_units:list[UnitQuota]=Field(default_factory=list,max_length=100)
    eligible_models:list[str]=Field(default_factory=list,max_length=100)
    included_expires:date|None=None
    prepaid_balance_usd:float=Field(default=0,ge=0,le=10000000)
    prepaid_expires:date|None=None
    prepaid_never_expires:bool=False
    minimum_topup_usd:float=Field(default=0,ge=0,le=1000000)
    topup_increment_usd:float=Field(default=0,ge=0,le=1000000)
    overage_allowed:bool=True
    source:str=Field(default='',max_length=2000)
    checked_at:date|None=None
    user_estimate:bool=True
    @model_validator(mode='after')
    def units_valid(self):
        try:ZoneInfo(self.billing_timezone)
        except (KeyError,ValueError) as exc:raise ValueError('Неизвестный часовой пояс платёжного аккаунта.') from exc
        if self.prepaid_expires and self.prepaid_never_expires:raise ValueError('Оплаченный баланс не может одновременно иметь срок и быть бессрочным.')
        if len({(rate.model_id,rate.unit) for rate in self.graduated_rates})!=len(self.graduated_rates):raise ValueError('Ступенчатый тариф модели/единицы задаётся один раз.')
        if len({(quota.model_id,quota.unit) for quota in self.included_model_units})!=len(self.included_model_units):raise ValueError('Включённая квота модели/единицы задаётся один раз.')
        if any(quota.model_id in self.included_units for quota in self.included_model_units):raise ValueError('Квота модели не задаётся одновременно без единицы и с явной единицей.')
        if len({credit.id for credit in self.carryover_credits})!=len(self.carryover_credits) or any(credit.id.startswith('@') for credit in self.carryover_credits):raise ValueError('Кредитные остатки должны иметь уникальные ID без служебного префикса @.')
        if len({credit.id for credit in self.carryover_unit_credits})!=len(self.carryover_unit_credits) or any(credit.id.startswith('@') for credit in self.carryover_unit_credits):raise ValueError('Остатки единиц должны иметь уникальные ID без служебного префикса @.')
        if len({(cap.kind,cap.model_id,cap.unit) for cap in self.carry_balance_caps})!=len(self.carry_balance_caps):raise ValueError('Совокупный cap каждой размерности задаётся один раз.')
        if any(not isinstance(q,(int,float)) or isinstance(q,bool) or not math.isfinite(q) or q<0 for q in self.included_units.values()):raise ValueError('Квоты должны быть конечными неотрицательными количествами.')
        if self.annual_upfront_usd is not None and self.monthly_fee_usd:raise ValueError('Укажите месячный либо годовой тариф, чтобы не учитывать подписку дважды.')
        if self.monthly_credit_rollover is not None and (self.included_units or self.included_model_units):raise ValueError('Перенос monthly credit описан только для USD; квоты модели/единицы нельзя автоматически переводить в деньги.')
        if self.included_credit_usd and (self.included_units or self.included_model_units):raise ValueError('Опишите включённую квоту кредитами USD либо единицами моделей; одно включение нельзя считать дважды.')
        return self


class BudgetScenario(Strict):
    month:str=Field(pattern=r'^\d{4}-\d{2}$')
    channels:list[ChannelForecast]=Field(min_length=1,max_length=100)
    accounts:list[AccountPlan]=Field(default_factory=list,max_length=300)
    available_production_hours:float|None=Field(default=None,ge=0,le=100000)
    available_gpu_hours:float|None=Field(default=None,ge=0,le=100000)
    workspace_monthly_limit_usd:float=Field(default=20,ge=0,le=100000000)
    currency:Literal['USD']='USD'
    include_tax:bool=False
    tax_percent:float=Field(default=0,ge=0,le=100)
    @model_validator(mode='after')
    def valid(self):
        date.fromisoformat(self.month+'-01')
        if len({c.channel_id for c in self.channels})!=len(self.channels):raise ValueError('ID каналов должны быть уникальными.')
        if len({a.account_id for a in self.accounts})!=len(self.accounts):raise ValueError('Общий аккаунт подписки задаётся один раз.')
        account_providers={a.account_id:a.provider for a in self.accounts}
        for channel in self.channels:
            for provider,account in channel.billing_accounts.items():
                if account in account_providers and account_providers[account]!=provider:
                    raise ValueError('Подписка '+account+' относится к '+account_providers[account]+', а не к '+provider+'.')
        return self


def _round(value):return _money(value)/1e6


def load_scenario(data_dir:Path,ident:str):
    """Return an immutable saved scenario version; loading never applies it."""
    from .store import Store
    for item in Store(Path(data_dir)).setting('budget_scenarios',[]):
        if item.get('id')==ident:
            BudgetScenario.model_validate(item['scenario'])
            return copy.deepcopy(item)
    raise ProviderError('Сохранённый бюджетный сценарий не найден.')


def scheduled_dates(month:str,schedule:Schedule):
    first=date.fromisoformat(month+'-01');last=first.replace(day=calendar.monthrange(first.year,first.month)[1])
    begin=max(first,schedule.start_date or first);end=min(last,schedule.stop_date or last)
    dates=[]
    for offset in range(max(0,(end-begin).days+1)):
        current=begin+timedelta(days=offset)
        if current.weekday() in schedule.weekdays:dates.extend([current]*schedule.videos_per_day)
    stock=min(schedule.ready_stock,len(dates))
    production=dates[stock:]
    if schedule.test_videos:
        if begin>end:raise ProviderError('Тестовые выпуски вне выбранного периода.')
        production += [begin]*schedule.test_videos
    return {'publications':len(dates),'ready_stock_used':stock,'new_productions':len(production),'dates':production,
            'calendar_days':last.day,'active_days':len(set(dates)),'first_date':begin.isoformat(),'last_date':end.isoformat()}


def video_estimate(config,format='story',*,data_dir,for_channel=False,novelty_calls_override=None):
    if format in ('story','faceless'):
        from autotube.models import StoryConfig
        from autotube.story_budget import estimate_story
        normalized=StoryConfig.model_validate(config)
        comparison=None
        if normalized.pipeline.mode=='cheapest' and normalized.generation_policy!='cache_only' and not normalized.pipeline.snapshot:
            from .pipelines import compare_pipelines
            comparison=compare_pipelines(normalized,data_dir,probe_runtime=False,
                estimate_fn=lambda candidate:estimate_story(candidate,data_dir=data_dir,for_channel=for_channel,novelty_calls_override=novelty_calls_override))
            chosen=next((row for row in comparison['candidates'] if row['id']==comparison['selected_id']),None)
            if chosen:normalized=StoryConfig.model_validate(chosen['config'])
        value=estimate_story(normalized,data_dir=data_dir,for_channel=for_channel,novelty_calls_override=novelty_calls_override)
        if comparison:
            value['pipeline_comparison']=comparison
            if comparison['selected_id'] is None:
                value['prices_verified']=False;value['within_budget']=False
                value['unknown_components']=list(value['unknown_components'])+['pipeline_capability_selection']
        stages=[]
        for item in value['stages']:
            item=copy.deepcopy(item)
            model_id=item.get('model')
            explicit=item.get('provider') in ('gemini','openai')
            provider=item.get('provider','local')
            if model_id and not item.get('provider'):
                try:provider=get_model(model_id)['provider']
                except ProviderError:provider='unknown'
            item['provider']=provider
            item['price_verified']=item.get('price_status') in ('user_reviewed','verified','local_no_api_charge','application_reserve','user_confirmed_free_tier','user_confirmed_paid_tariff','conservative_user_reservation','user_confirmed_full_request_allowance')
            if model_id and not explicit and item.get('price_status')!='application_reserve':
                try:item['price_verified']=pricing_model(data_dir,model_id)['pricing_verified']
                except ProviderError:item['price_verified']=False
            if item.get('units')==0 and item.get('estimated_usd')==0:item['price_verified']=True
            stages.append(item)
        return {**value,'stages':stages,'config':normalized.model_dump(),'format':format}
    from .models import ProjectConfig
    normalized=ProjectConfig.model_validate({**config,'mode':format})
    stages=[];unknown=[]
    auto=normalized.automation
    if auto.planner in ('cloud','api'):
        amount=max(auto.request_estimate,auto.approved_estimate_usd)
        known=amount>0
        stages.append({'stage':'semantic_planning','provider':auto.provider,'model':auto.model,'units':1,'unit':'reserved_call',
                       'estimated_usd':amount if known else None,'price_verified':known,'price_status':'user_estimate' if known else 'unknown'})
        if not known:unknown.append('semantic_planning')
    if normalized.subtitles.source=='asr' and normalized.subtitles.provider!='local':
        unknown.append('asr_source_duration')
        stages.append({'stage':'asr','provider':normalized.subtitles.provider,'model':normalized.subtitles.cloud_model,'estimated_usd':None,'price_verified':False,'price_status':'source_audio_required','units':None,'unit':'minute'})
    total=sum(x['estimated_usd'] or 0 for x in stages)
    stages.append({'stage':'render','provider':'local','model':None,'estimated_usd':0,'price_verified':True,'price_status':'local_no_api_charge','units':1,'unit':'local_operation'})
    return {'format':format,'stages':stages,'total':_round(total*1.15),'subtotal':total,'reserve':_round(total*.15),
            'prices_verified':not unknown,'unknown_components':unknown,'warnings':['Локальные Edits/AutoCut требуют собственные исходники; месячный расчёт не создаёт фильм.'],
            'target_duration_seconds':auto.target_duration,'image_count':0,'generated_animation_seconds':0,'config':normalized.model_dump()}


def reconcile_forecast(scenario,channel_rows,*,data_dir,as_of=None):
    """Actual operations + remaining commitments + unoccupied calendar slots.

    Episode slots are consumed once by local date/format, preserving completed
    jobs even if the proposed future settings differ. Provider operations and
    AutoTube's full-episode reservation are never added in full to one another.
    The original whole-month scenario remains available as a baseline.
    """
    from collections import Counter,defaultdict
    as_of=as_of or datetime.now(timezone.utc)
    if as_of.tzinfo is None:raise ValueError('Reconciliation timestamp must include a timezone.')
    path=Path(data_dir)/'autotube'/'state.sqlite3'
    episodes=[];reservations=[];connected=False
    if path.is_file():
        connection=sqlite3.connect(path);connection.row_factory=sqlite3.Row
        try:
            episodes=[dict(row) for row in connection.execute('SELECT id,channel,slot,format,state,job_id,config FROM episodes ORDER BY slot,id')]
            reservations=[dict(row) for row in connection.execute('SELECT channel,month,amount,label FROM budget')]
            connected=True
        except sqlite3.Error:
            return {'available':False,'reason':'История AutoTube недоступна; суммы факта и остатка не объединены предположением.'}
        finally:connection.close()
    ledger=BudgetLedger(data_dir)
    with ledger.connect() as db:
        operation_totals={row['job_id']:row['amount']/1e6 for row in db.execute('SELECT job_id,SUM(COALESCE(confirmed_micros,reservation_micros)) AS amount FROM operations GROUP BY job_id')}
        unassigned=[dict(row) for row in db.execute('SELECT operation_id,job_id,status,reservation_micros,confirmed_micros,batch_total_micros FROM operations WHERE month=? AND channel_id IS NULL',(scenario.month,))]
    done={'ready','scheduled','published','upload_uncertain','completed'}
    results=[];global_consumed=set()
    for channel in scenario.channels:
        if not channel.enabled:continue
        row=next(item for item in channel_rows if item['channel_id']==channel.channel_id)
        own=[episode for episode in episodes if episode['channel']==channel.channel_id]
        lookup={episode['id']:episode for episode in own}
        amounts=defaultdict(float);monthly_amounts=defaultdict(float)
        for reserve in reservations:
            if reserve['channel']!=channel.channel_id:continue
            label=reserve['label'];parts=label.split(':')
            ident=parts[1] if len(parts)>1 and parts[0] in ('episode','role','search') else None
            if ident in lookup:
                amounts[ident]+=float(reserve['amount'])
                if reserve['month']==scenario.month:monthly_amounts[ident]+=float(reserve['amount'])
        matched={};remaining=0;future_cost=0.;future_known=True;plans=[];elapsed=0;stock_consumed=set();unlinked_stock=0
        today=as_of.astimezone(ZoneInfo(channel.timezone)).date()
        def slot_date(episode):
            try:
                stamp=datetime.fromisoformat(episode['slot']);frozen=json.loads(episode['config'])
                if stamp.tzinfo is None or not isinstance(frozen,dict) or frozen.get('publish_policy')!='scheduled':return None
                return stamp.astimezone(ZoneInfo(channel.timezone)).date()
            except (ValueError,TypeError):return None
        def started(episode):
            return episode['state']!='queued' or bool(episode.get('job_id')) or bool(amounts[episode['id']])
        for plan,estimated in zip(channel.formats,row['formats']):
            # Ad-hoc test episodes do not consume ordinary scheduled slots.
            regular=plan.schedule.model_copy(update={'test_videos':0,'ready_stock':0})
            regular_dates=scheduled_dates(scenario.month,regular)
            slots=Counter(regular_dates['dates'])
            per_video=max(float(estimated['per_video'].get('total') or 0),float(estimated['per_video'].get('uncredited_plan_conservative_usd') or 0))*(1+plan.expected_paid_retries)
            verified=bool(estimated['per_video'].get('prices_verified')) and row['costs_known']
            removed=[];linked_stock=[]
            for ident in channel.ready_episode_ids:
                episode=lookup.get(ident)
                if not episode or ident in stock_consumed or episode['format']!=plan.format or episode['state'] not in done:continue
                local=slot_date(episode)
                if not slots.get(local) or len(linked_stock)>=plan.schedule.ready_stock:continue
                slots[local]-=1;stock_consumed.add(ident);global_consumed.add(ident);linked_stock.append(ident)
            # What-if stock without episode IDs cannot prove which historical
            # slots it covers; expose the uncertainty if completed history exists.
            generic=max(0,plan.schedule.ready_stock-len(linked_stock))
            for local in sorted(slots):
                consume=min(generic,slots[local]);slots[local]-=consume;generic-=consume
                unlinked_stock+=consume
            tests_left=plan.schedule.test_videos
            for episode in own:
                if episode['id'] in global_consumed or episode['format']!=plan.format:continue
                local=slot_date(episode)
                planned_test=bool(channel.scenario_id and episode['slot'].startswith('test:scenario:'+channel.scenario_id+':'))
                if not started(episode):continue
                if planned_test and tests_left:
                    tests_left-=1
                elif slots.get(local):slots[local]-=1
                else:continue
                global_consumed.add(episode['id']);removed.append(episode['id'])
                matched[episode['id']]={'plan_id':plan.id,'estimated_usd':per_video,'prices_verified':verified}
            missed=sum(number for day,number in slots.items() if day<today)
            if date.fromisoformat(regular_dates['last_date'])<today:
                missed+=tests_left;tests_left=0
            elapsed+=missed
            # Today's slots remain conservative because forecast schedules do
            # not carry publication times. The scheduler does not catch up past days.
            count=sum(number for day,number in slots.items() if day>=today)+tests_left
            remaining+=count
            future_cost+=count*per_video
            future_known &= verified or count==0
            plans.append({'plan_id':plan.id,'matched_episode_ids':removed,'ready_episode_ids':linked_stock,'elapsed_unoccupied_productions':missed,'remaining_productions':count,
                          'remaining_estimated_usd':_round(count*per_video) if verified or count==0 else None})
        pending_extra=0.;legacy=0.;pending_known=True;episode_rows=[]
        for episode in own:
            ident=episode['id']
            # Account for an occupied target-month slot, or an independently
            # reserved job (including manual/test) already committed this month.
            if ident not in matched and not monthly_amounts[ident]:continue
            jobs={job for job in (episode.get('job_id'),'autotube:'+ident,'autotube-'+ident) if job}
            associated=sum(operation_totals.get(job,0) for job in jobs)
            full_reserve=amounts[ident]
            if episode['state'] in done:
                outstanding=0.
                if not jobs.intersection(operation_totals) and monthly_amounts[ident]:
                    legacy+=monthly_amounts[ident]
            else:
                estimate=matched.get(ident)
                if estimate and not estimate['prices_verified'] and not full_reserve:
                    pending_known=False
                expected=max(full_reserve,estimate['estimated_usd'] if estimate else 0)
                outstanding=max(0.,expected-associated)
                pending_extra+=outstanding
            episode_rows.append({'episode_id':ident,'job_id':episode.get('job_id'),'state':episode['state'],
                                 'slot':episode['slot'],'plan_id':matched.get(ident,{}).get('plan_id'),
                                 'accounted_provider_usd':_round(associated),'full_episode_reservation_usd':_round(full_reserve),
                                 'remaining_commitment_usd':_round(outstanding)})
        actual=ledger.summary(month=scenario.month,channel_id=channel.channel_id)
        owned_jobs={job for episode in own for job in (episode.get('job_id'),'autotube:'+episode['id'],'autotube-'+episode['id']) if job}
        legacy_linked=[item for item in unassigned if item['job_id'] in owned_jobs]
        legacy_linked_total=sum(item['confirmed_micros'] if item['confirmed_micros'] is not None else item['reservation_micros'] for item in legacy_linked)/1e6
        actual['legacy_linked_unassigned_usd']=_round(legacy_linked_total)
        actual['total_accounted_usd']=_round(actual['total_accounted_usd']+legacy_linked_total)
        actual['operation_count']+=sum(item['batch_total_micros'] is None for item in legacy_linked)
        actual['batch_hold_count']+=sum(item['batch_total_micros'] is not None for item in legacy_linked)
        actual['batch_reserved_usd']=_round(actual['batch_reserved_usd']+sum(item['reservation_micros'] for item in legacy_linked if item['batch_total_micros'] is not None)/1e6)
        for item in legacy_linked:
            key='confirmed_spend_usd' if item['confirmed_micros'] is not None else 'committed_estimates_usd' if item['status'] in ('succeeded','downloaded') else 'reserved_estimate_usd'
            actual[key]=_round(actual[key]+(item['confirmed_micros'] if item['confirmed_micros'] is not None else item['reservation_micros'])/1e6)
            if item['status'] in ('submitting','outcome_unknown'):actual['unknown_operations'].append(item['operation_id'])
        known=future_known and pending_known
        if unlinked_stock and any(episode['state'] in done for episode in own):known=False
        total=actual['total_accounted_usd']+pending_extra+legacy+future_cost if known else None
        value={'channel_id':channel.channel_id,'original_planned_productions':row['new_productions'],
               'matched_completed_productions':sum(lookup[ident]['state'] in done for ident in matched),
               'matched_inflight_productions':sum(lookup[ident]['state'] not in done for ident in matched),
               'linked_ready_stock_productions':len(stock_consumed),'unlinked_stock_productions':unlinked_stock,'elapsed_unoccupied_productions':elapsed,
               'remaining_productions':remaining,'actual':actual,'remaining_episode_commitments_usd':_round(pending_extra) if pending_known else None,
               'legacy_unreconciled_commitments_usd':_round(legacy),'remaining_schedule_estimate_usd':_round(future_cost) if future_known else None,
               'end_of_month_accounted_api_usd':_round(total) if total is not None else None,
               'within_channel_api_limit':total is not None and total<=channel.monthly_budget_usd,'plans':plans,'episodes':episode_rows}
        row['reconciliation']=value;results.append(value)
    # Workspace actuals include charges outside the selected scenario channels.
    workspace=ledger.summary(month=scenario.month)
    additions=sum((item['remaining_episode_commitments_usd'] or 0)+item['legacy_unreconciled_commitments_usd']+(item['remaining_schedule_estimate_usd'] or 0) for item in results)
    known=all(item['end_of_month_accounted_api_usd'] is not None for item in results)
    total=workspace['total_accounted_usd']+additions if known else None
    return {'available':True,'autotube_history_connected':connected,'month':scenario.month,'as_of':as_of.isoformat(),'channels':results,
            'actual':workspace,'remaining_productions':sum(item['remaining_productions'] for item in results),
            'remaining_episode_commitments_usd':_round(sum(item['remaining_episode_commitments_usd'] or 0 for item in results)) if all(item['remaining_episode_commitments_usd'] is not None for item in results) else None,
            'end_of_month_accounted_api_usd':_round(total) if total is not None else None,
            'within_workspace_api_limit':total is not None and total<=scenario.workspace_monthly_limit_usd,
            'billing_reconciled':False,'cash_payment_reconciled':False,
            'method':'provider actual/committed operations once + max(episode reservation or remaining-slot estimate minus associated operations,0) + unoccupied schedule slots',
            'limitations':['Платежи и подписочные квоты остаются отдельным сценарием; фактические provider invoices не загружаются.',
                           'Незапущенные queued slots остаются будущим планом. Несвязанные ручные тесты учитываются как затраты, но не подменяют запланированные тестовые выпуски.',
                           'Прошедшие незанятые дни исключены из остатка; весь сегодняшний день учитывается консервативно. Остаток заданных тестов учитывается до выполнения либо конца периода сценария.',
                           'Готовый запас при наличии истории требует связи ready_episode_ids, иначе итог факта плюс остатка неизвестен. Месяц факта API берётся из UTC ledger.']}


def calculate_budget(scenario:BudgetScenario|dict,*,data_dir:Path,_exact_account_projection=False):
    # Exact unit coverage can leave a very small positive metered amount. Keep
    # the bounded account precision through subscription addition and the one
    # shared micro-USD ceiling/allocation; returning to global precision 28 here
    # would silently erase that charge before rounding.
    with localcontext() as context:
        context.prec=max(context.prec,512)
        return _calculate_budget(scenario,data_dir=data_dir,_exact_account_projection=_exact_account_projection)


def _calculate_budget(scenario:BudgetScenario|dict,*,data_dir:Path,_exact_account_projection=False):
    scenario=scenario if isinstance(scenario,BudgetScenario) else BudgetScenario.model_validate(scenario)
    from .network_budget import resolve_network_costs
    scenario,network=resolve_network_costs(scenario,data_dir=data_dir)
    month_start=date.fromisoformat(scenario.month+'-01')
    month_end=month_start.replace(day=calendar.monthrange(month_start.year,month_start.month)[1])
    accounts={x.account_id:x for x in scenario.accounts}
    contributions=[];channel_rows=[];warnings=list(network['warnings'])
    all_known=True;total_production_hours=0.;total_gpu_hours=0.;performance_known=True;gpu_known=True
    for channel in scenario.channels:
        if not channel.enabled:continue
        row={'channel_id':channel.channel_id,'name':channel.name,'timezone':channel.timezone,'formats':[],
             'new_productions':0,'publications':0,'output_minutes':0.,'new_images':0,'new_animation_seconds':0.,
             'api_usage_usd':0.,'conservative_api_usd':0.,'electricity_usd':0.,'proxy_variable_usd':0.,
             'fixed_monthly_usd':channel.fixed_monthly_usd,'setup_usd':channel.setup_cost_usd if channel.include_setup else 0,
             'costs_known':True,'per_video_limits_satisfied':True,'local_resources_known':True,'billing_accounts':channel.billing_accounts}
        for plan in channel.formats:
            schedule=scheduled_dates(scenario.month,plan.schedule);n=schedule['new_productions']
            estimate_args={}
            if plan.planning_context=='autotube':
                estimate_args['for_channel']=True
                if plan.format in {'story','faceless'} and any(stage.stage=='autotube_novelty' for stage in plan.supplementary_stages):
                    from autotube.models import StoryConfig
                    from autotube.novelty_quotes import editor_covers_final_story
                    if editor_covers_final_story(StoryConfig.model_validate(plan.config)):estimate_args['novelty_calls_override']=0
            estimate=video_estimate(plan.config,plan.format,data_dir=data_dir,**estimate_args)
            if plan.supplementary_stages:
                estimate=copy.deepcopy(estimate)
                extra=[stage.model_dump() for stage in plan.supplementary_stages]
                if len({stage['stage'] for stage in estimate['stages']+extra})!=len(estimate['stages'])+len(extra):
                    raise ProviderError('Дополнительные этапы должны иметь уникальные ID без повторного учёта Story-этапов.')
                estimate['stages']+=extra
                additional=sum(Decimal(str(stage['estimated_usd'] or 0)) for stage in extra)
                estimate['subtotal']=_round(Decimal(str(estimate['subtotal']))+additional)
                estimate['total']=_round(Decimal(str(estimate['total']))+additional)
                estimate['prices_verified']=bool(estimate.get('prices_verified')) and all(stage['price_verified'] and stage['estimated_usd'] is not None for stage in extra)
                estimate['unknown_components']=estimate.get('unknown_components',[])+[stage['stage'] for stage in extra if not stage['price_verified'] or stage['estimated_usd'] is None]
            limits=[value for value in (estimate.get('budget'),plan.per_video_budget_usd) if value is not None]
            if limits:
                estimate['effective_per_video_budget_usd']=min(limits)
                estimate['within_budget']=bool(estimate.get('prices_verified')) and estimate['total']<=min(limits)
                row['per_video_limits_satisfied'] &= estimate['within_budget'] or not n
            verified=bool(estimate.get('prices_verified',False))
            row['costs_known'] &= verified or not n
            all_known &= verified or not n
            stage_rows=[]
            for stage in estimate['stages']:
                amount=stage.get('estimated_usd')
                expected=None if amount is None or not stage.get('price_verified',False) else _round(Decimal(str(amount))*n*(Decimal(1)+Decimal(str(plan.expected_paid_retries))))
                stage_rows.append({**stage,'monthly_units':None if stage.get('units') is None else float(stage.get('units',0))*n*(1+plan.expected_paid_retries),
                                   'monthly_expected_usd':expected,'provisional_usd':None if amount is None else _round(Decimal(str(amount))*n)})
                if stage.get('provider')!='local' and stage.get('model'):
                    account=channel.billing_accounts.get(stage['provider'],stage['provider']+':workspace')
                    for production_index,date_ in enumerate(schedule['dates']):
                        contributions.append({'channel':channel.channel_id,'account':account,'provider':stage['provider'],'model':stage['model'],
                                              'amount':None if expected is None else Decimal(str(amount))*(1+Decimal(str(plan.expected_paid_retries))),
                                              'units':None if stage.get('units') is None else Decimal(str(stage['units']))*(1+Decimal(str(plan.expected_paid_retries))),'date':date_,
                                              'production_index':production_index,
                                              'unit':stage.get('unit'),'timezone':channel.timezone,'format':plan.id,'stage':stage['stage']})
            provisional=_round(Decimal(str(estimate.get('total') or 0))*n*(1+Decimal(str(plan.expected_paid_retries))))
            expected_subtotal=_round(Decimal(str(estimate.get('subtotal') or 0))*n*(1+Decimal(str(plan.expected_paid_retries)))) if verified else None
            row['api_usage_usd']+=expected_subtotal or 0
            row['conservative_api_usd']+=provisional if verified else 0
            row['new_productions']+=n;row['publications']+=schedule['publications']
            row['output_minutes']+=n*estimate.get('target_duration_seconds',0)/60
            row['new_images']+=n*estimate.get('image_count',0)
            row['new_animation_seconds']+=n*estimate.get('generated_animation_seconds',0)
            if plan.production_minutes_per_video is None:
                row['local_resources_known']=False;performance_known=False
            else:total_production_hours+=n*plan.production_minutes_per_video/60
            if plan.gpu_hours_per_video is not None:total_gpu_hours+=n*plan.gpu_hours_per_video
            elif n and plan.config.get('animation_provider')=='local':gpu_known=False
            if plan.power_watts is not None and plan.electricity_usd_per_kwh is not None and plan.production_minutes_per_video is not None and row['electricity_usd'] is not None:
                row['electricity_usd']+=n*plan.production_minutes_per_video/60*plan.power_watts/1000*plan.electricity_usd_per_kwh
            elif n:row['electricity_usd']=None
            if n and plan.proxy_usd_per_gb!=0 and plan.proxy_gb_per_video is None:
                row['proxy_variable_usd']=None
            elif n and plan.proxy_gb_per_video:
                if plan.proxy_usd_per_gb is None:row['proxy_variable_usd']=None
                elif row['proxy_variable_usd'] is not None:row['proxy_variable_usd']+=n*plan.proxy_gb_per_video*plan.proxy_usd_per_gb
            row['formats'].append({'id':plan.id,'format':plan.format,'schedule':{k:v for k,v in schedule.items() if k!='dates'},'per_video':estimate,
                                   'monthly_stages':stage_rows,'monthly_expected_api_usd':expected_subtotal,
                                   'monthly_conservative_api_usd':provisional if verified else None,'provisional_unverified_usd':provisional if not verified else None,
                                   'production_hours':None if plan.production_minutes_per_video is None else n*plan.production_minutes_per_video/60})
        if not row['costs_known']:row['api_usage_usd']=row['conservative_api_usd']=None
        channel_rows.append(row)
    if sum(row['new_productions'] for row in channel_rows)>100000:
        raise ProviderError('Сценарий превышает 100000 производств за месяц.')
    billing=[];premium_events={};allocated={row['channel_id']:{'subscription_usd':Decimal(0),'metered_usd':Decimal(0),'cash_payment_usd':Decimal(0),'operational_usd':Decimal(0)} for row in channel_rows}
    unallocated=Decimal(0);unallocated_cash=Decimal(0)
    for account_id in sorted(set(accounts)|{x['account'] for x in contributions}):
        plan=accounts.get(account_id)
        usage=[x for x in contributions if x['account']==account_id]
        providers={x['provider'] for x in usage}
        if len(providers)>1 or plan and providers and providers!={plan.provider}:
            raise ProviderError('Общий платёжный аккаунт '+account_id+' не может смешивать квоты разных провайдеров.')
        known=all(x['amount'] is not None for x in usage)
        if plan and plan.api_access is not True and usage:
            known=False;warnings.append('Подписка '+account_id+(' не предоставляет API; она не является исполнителем AutoTube.' if plan.api_access is False else ': доступ к API неизвестен; пригодность тарифа для AutoTube не подтверждена.'))
        subtotal=sum((x['amount'] or Decimal(0) for x in usage),Decimal(0))
        subscription=Decimal(str(plan.annual_upfront_usd))/12 if plan and plan.annual_upfront_usd is not None else Decimal(str(plan.monthly_fee_usd)) if plan else Decimal(0)
        coverage=Decimal(0);prepaid=Decimal(0);extra_credit=Decimal(0)
        if plan:
            eligible=[x for x in usage if (not plan.eligible_models or x['model'] in plan.eligible_models) and (not plan.included_expires or x['date']<=plan.included_expires)]
            eligible_value=sum((x['amount'] or Decimal(0) for x in eligible),Decimal(0))
            covered={}
            # Explicit per-model quotas are shared once, across this billing account.
            for model_id,units in plan.included_units.items():
                items=[x for x in eligible if x['model']==model_id and x['units'] is not None and x['units']>0]
                totalunits=sum(Decimal(str(x['units'] or 0)) for x in items)
                cost=sum((x['amount'] or Decimal(0) for x in items),Decimal(0))
                if totalunits:
                    fraction=min(Decimal(str(units)),totalunits)/totalunits
                    extra_credit+=cost*fraction
                    for item in items:covered[id(item)]=(item['amount'] or Decimal(0))*fraction
            coverage=min(eligible_value,Decimal(str(plan.included_credit_usd))+extra_credit)
            if plan.included_credit_usd and eligible_value:
                for item in eligible:covered[id(item)]=(item['amount'] or Decimal(0))*coverage/eligible_value
            # Only overlapping dated usage can consume both sources. A later
            # included quota must not erase earlier eligible prepaid usage.
            prepaid_eligible=sum((max(Decimal(0),(x['amount'] or Decimal(0))-covered.get(id(x),Decimal(0))) for x in usage if not plan.prepaid_expires or x['date']<=plan.prepaid_expires),Decimal(0))
            prepaid=min(prepaid_eligible,Decimal(str(plan.prepaid_balance_usd)))
        metered=max(Decimal(0),subtotal-coverage)
        missing=max(Decimal(0),metered-prepaid)
        advanced=None
        if plan and (plan.graduated_rates or plan.carryover_credits or plan.carryover_unit_credits or plan.carry_balance_caps or plan.prepaid_balance_usd or plan.included_units or plan.included_model_units or plan.monthly_credit_rollover or _exact_account_projection):
            advanced=price_account(plan,usage,month_start,month_end)
            known &= advanced['known'];warnings.extend(advanced['warnings'])
            coverage,prepaid,metered,missing=(advanced[key] for key in ('coverage','prepaid_used','metered','missing'))
            if known:
                for event in advanced['allocation_order']:
                    key=(event['channel_id'],event['format'],event['production_index'])
                    premium_events[key]=premium_events.get(key,Decimal(0))+max(Decimal(0),event['reservation_floor_usd']-event['catalog_usd'])
        if plan and missing and not plan.overage_allowed:
            known=False;warnings.append('Квота '+account_id+' исчерпана, доплата не разрешена тарифом.')
        topup=missing
        if plan and missing:
            topup=max(missing,Decimal(str(plan.minimum_topup_usd)))
            increment=Decimal(str(plan.topup_increment_usd))
            if increment:topup=(topup/increment).to_integral_value(rounding=ROUND_CEILING)*increment
        due=(Decimal(str(plan.annual_upfront_usd)) if plan and plan.annual_upfront_usd is not None and plan.annual_payment_due else Decimal(0)) if plan and plan.annual_upfront_usd is not None else subscription
        payment=due+topup
        breakdown={}
        bound=[c.channel_id for c in scenario.channels if c.enabled and account_id in c.billing_accounts.values()]
        weights={channel_id:sum((x['amount'] or Decimal(0) for x in usage if x['channel']==channel_id),Decimal(0)) if subtotal else Decimal(int(channel_id in bound)) for channel_id in allocated}
        shares={key:allocate_usd(amount,weights) for key,amount in (
            ('subscription_usd',subscription),('metered_usd',metered),('cash_payment_usd',payment),('operational_usd',subscription+metered))}
        if advanced:
            shares['metered_usd']=allocate_usd(metered,{key:advanced['channel_metered'].get(key,Decimal(0)) for key in allocated})
            resource_weight=sum(weights.values(),Decimal(0));cash_weight=sum(advanced['channel_missing'].values(),Decimal(0))
            # Do not round the subscription and topup separately: two fractions
            # of one micro-dollar must not become two charged micro-dollars.
            cash_weights={key:(due*weights[key]/resource_weight if resource_weight else Decimal(0))+
                (topup*advanced['channel_missing'].get(key,Decimal(0))/cash_weight if cash_weight else Decimal(0)) for key in allocated}
            shares['cash_payment_usd']=allocate_usd(payment,cash_weights)
            operation_weights={key:(subscription*weights[key]/resource_weight if resource_weight else Decimal(0))+
                advanced['channel_metered'].get(key,Decimal(0)) for key in allocated}
            shares['operational_usd']=allocate_usd(subscription+metered,operation_weights)
        for channel_id in allocated:
            share={key:values[channel_id] for key,values in shares.items()}
            breakdown[channel_id]={key:float(value) for key,value in share.items()}
            for key,value in share.items():allocated[channel_id][key]+=value
        if not subtotal and not bound:
            unallocated+=Decimal(_money(subscription))/1_000_000
            unallocated_cash+=Decimal(_money(payment))/1_000_000
        billing.append({'account_id':account_id,'provider':plan.provider if plan else usage[0]['provider'],'name':plan.name if plan else 'Pay-as-you-go',
                        'known':known,'usage_equivalent_usd':_round(subtotal) if known else None,'subscription_monthly_equivalent_usd':_round(subscription),
                        'included_used_usd':_round(coverage) if known else None,'metered_consumption_usd':_round(metered) if known else None,
                        'prepaid_used_usd':_round(prepaid) if known else None,'cash_payment_usd':_round(payment) if known else None,
                        'remaining_prepaid_usd':_round((max(Decimal(0),Decimal(str(plan.prepaid_balance_usd if plan else 0))-prepaid) if not plan or not plan.prepaid_expires or plan.prepaid_expires>=month_end else Decimal(0))+max(Decimal(0),topup-missing)) if known else None,
                        'allocated_to_channels':breakdown,'source':plan.source if plan else None,'checked_at':plan.checked_at.isoformat() if plan and plan.checked_at else None,
                        'request_limits':plan.request_limits.model_dump() if plan else AccountRequestLimits().model_dump(),
                        'request_limit_basis':'user_entered_applied_account_ceiling' if plan else 'unknown',
                        'tariff_status':'user_estimate' if plan and plan.user_estimate else 'reviewed' if plan else 'model_catalog'})
        if advanced:
            billing[-1]['remaining_prepaid_usd']=_round(advanced['remaining_prepaid']+max(Decimal(0),topup-missing)) if known else None
            billing[-1]['plan_pricing']=decimal_report({
                'basis':advanced['basis'],'known':known,'billing_timezone':plan.billing_timezone,
                'provider_settlement_verified':False,
                'rounding':'shared invoice rounded up once to micro-USD; exact Decimal balances retained in this report',
                'allocation_order_rule':'billing earliest date, channel local date, stable channel ID, format ID, stage ID, model, unit',
                'credit_flow':advanced['credit_flow'],'tier_usage':advanced['tier_usage'],
                'unit_quota_flow':advanced['unit_quota_flow'],'unit_credit_flow':advanced['unit_credit_flow'],'monthly_credit_flow':advanced['monthly_credit_flow'],
                'carry_cap_flow':advanced['carry_cap_flow'],
                'allocation_order':advanced['allocation_order'] if known else None,'opening_month':scenario.month,
                'legacy_prepaid_remaining_usd':advanced['legacy_prepaid_remaining'] if known else None,
                'forecast_topup_unused_usd':max(Decimal(0),topup-missing) if known else None,
                'priced_after_unit_quota_usd':advanced['priced_after_unit_quota'] if known else None,
                'tariff_adjustment_usd':subtotal-advanced['unit_coverage']-advanced['priced_after_unit_quota'] if known else None})
        if not known:
            for row in channel_rows:
                if any(x['channel']==row['channel_id'] for x in usage):
                    row['costs_known']=False;row['api_usage_usd']=None;row['conservative_api_usd']=None
        all_known &= known
    channel_lookup={c.channel_id:c for c in scenario.channels}
    # Credits and tier discounts never create spending room in hard money
    # limits. Preserve the catalog margin/retry allowance; raise each forecast
    # to the uncredited plan cost when a user-entered tariff is more expensive.
    for row in channel_rows:
        if not row['costs_known']:continue
        for result_format in row['formats']:
            production=next(p for p in channel_lookup[row['channel_id']].formats if p.id==result_format['id'])
            estimate=result_format['per_video'];count=result_format['schedule']['new_productions']
            premiums=[premium_events.get((row['channel_id'],production.id,index),Decimal(0)) for index in range(count)]
            if not any(premiums):continue
            subtotal=Decimal(str(estimate.get('subtotal') or 0));total=Decimal(str(estimate.get('total') or 0))
            margin=max(Decimal(1),total/subtotal) if subtotal else Decimal(1)
            original=Decimal(str(result_format['monthly_expected_api_usd']))
            expected=original+sum(premiums,Decimal(0))
            conservative=max(Decimal(str(result_format['monthly_conservative_api_usd'])),expected*margin)
            row['api_usage_usd']=_round(Decimal(str(row['api_usage_usd']))+expected-original)
            row['conservative_api_usd']=_round(Decimal(str(row['conservative_api_usd']))+conservative-Decimal(str(result_format['monthly_conservative_api_usd'])))
            result_format['monthly_expected_api_usd']=_round(expected)
            result_format['monthly_conservative_api_usd']=_round(conservative)
            peak=max(total,(subtotal+max(premiums)/(1+Decimal(str(production.expected_paid_retries))))*margin)
            estimate['uncredited_plan_conservative_usd']=_round(peak)
            if 'effective_per_video_budget_usd' in estimate:
                estimate['within_budget'] &= peak<=Decimal(str(estimate['effective_per_video_budget_usd']))
                row['per_video_limits_satisfied'] &= estimate['within_budget']
    ledger=BudgetLedger(data_dir)
    # Round the shared invoice/tax once, then allocate its exact micro-USD.
    # Independently rounding every channel up overcharges the same account and
    # can even produce a negative marginal cost when another channel is added.
    operational_weights={'unallocated':unallocated};cash_weights={'unallocated':unallocated_cash}
    for row in channel_rows:
        allocation=allocated[row['channel_id']]
        extra=sum((Decimal(str(row[key] or 0)) for key in ('fixed_monthly_usd','setup_usd','electricity_usd','proxy_variable_usd')),Decimal(0))
        key='channel:'+row['channel_id']
        operational_weights[key]=allocation['operational_usd']+extra
        cash_weights[key]=allocation['cash_payment_usd']+extra
    factor=Decimal(1)+Decimal(str(scenario.tax_percent))/100 if scenario.include_tax else Decimal(1)
    operational_shares=allocate_usd(sum(operational_weights.values(),Decimal(0))*factor,operational_weights)
    cash_shares=allocate_usd(sum(cash_weights.values(),Decimal(0))*factor,cash_weights)
    for row in channel_rows:
        row['actual']=ledger.summary(month=scenario.month,channel_id=row['channel_id'])
        allocation=allocated[row['channel_id']]
        row['allocation']={key:_round(value) for key,value in allocation.items()}
        row['network']=network['channels'].get(row['channel_id'])
        complete=row['costs_known'] and row['electricity_usd'] is not None and row['proxy_variable_usd'] is not None and (not row['network'] or row['network']['costs_known'])
        row['operational_usd']=float(operational_shares['channel:'+row['channel_id']]) if complete else None
        row['cash_payment_usd']=float(cash_shares['channel:'+row['channel_id']]) if complete else None
        own=channel_lookup[row['channel_id']]
        selected={'api':row['conservative_api_usd'],'operational':row['operational_usd'],'cash_payment':row['cash_payment_usd']}[own.budget_scope]
        row['budget_scope']=own.budget_scope;row['monthly_budget_usd']=own.monthly_budget_usd
        row['within_budget']=selected is not None and selected<=own.monthly_budget_usd and row['per_video_limits_satisfied']
    api_total=sum((Decimal(str(row['api_usage_usd'] or 0)) for row in channel_rows),Decimal(0)) if all_known else None
    conservative=sum((Decimal(str(row['conservative_api_usd'] or 0)) for row in channel_rows),Decimal(0)) if all_known else None
    operational=sum(operational_shares.values(),Decimal(0)) if all_known and all(row['operational_usd'] is not None for row in channel_rows) else None
    cash=sum(cash_shares.values(),Decimal(0)) if all_known and all(row['cash_payment_usd'] is not None for row in channel_rows) else None
    reconciliation=reconcile_forecast(scenario,channel_rows,data_dir=data_dir)
    return {'version':1,'month':scenario.month,'currency':'USD','channels':channel_rows,'accounts':billing,'prices_known':all_known,'reconciliation':reconciliation,'network':network,
            'total':{'new_productions':sum(row['new_productions'] for row in channel_rows),'output_minutes':sum(row['output_minutes'] for row in channel_rows),
                     'new_images':sum(row['new_images'] for row in channel_rows),'new_animation_seconds':sum(row['new_animation_seconds'] for row in channel_rows),
                     'api_usage_usd':None if api_total is None else _round(api_total),'conservative_api_usd':None if conservative is None else _round(conservative),
                     'operational_usd':None if operational is None else _round(operational),'cash_payment_usd':None if cash is None else _round(cash),'unallocated_subscription_usd':_round(unallocated)},
            'workspace_within_limit':conservative is not None and conservative<=scenario.workspace_monthly_limit_usd,
            'resources':{'production_hours':total_production_hours if performance_known else None,'gpu_hours':total_gpu_hours if gpu_known else None,
                         'throughput_verified':False,'production_capacity_fits':None if not performance_known or scenario.available_production_hours is None else total_production_hours<=scenario.available_production_hours,
                         'gpu_capacity_fits':None if not gpu_known or scenario.available_gpu_hours is None else total_gpu_hours<=scenario.available_gpu_hours},
            'actual':ledger.summary(month=scenario.month),'warnings':warnings,
            'assumptions':{'tax_included':scenario.include_tax,'tax_percent':scenario.tax_percent if scenario.include_tax else None,
                           'exchange_rate':'USD only','fees':'not_included','quota_policy':'one shared billing-account pool; proportional allocation by usage, equal explicit bindings when usage is zero',
                           'local_energy':'only measured/user-entered power, time and electricity tariff','no_paid_requests':True}}


def project_budget(scenario:BudgetScenario|dict,*,data_dir:Path,months:int=2):
    """Sequential calendar forecast; projected balances never replace inputs."""
    if type(months) is not int or not 1<=months<=24:raise ValueError('Горизонт проекции: целое число от 1 до 24 месяцев.')
    current=(scenario if isinstance(scenario,BudgetScenario) else BudgetScenario.model_validate(scenario)).model_copy(deep=True)
    reports=[];blocked=[];blockers=[]
    annual_origin={plan.account_id:plan.annual_payment_due for plan in current.accounts if plan.annual_upfront_usd is not None}
    for index in range(months):
        if index:
            blocked=[ident for ident,due in annual_origin.items() if not due]
            if blocked:
                blockers.append('Дата следующей годовой предоплаты неизвестна: '+', '.join(blocked)+'. Нельзя считать будущий платёж нулевым.')
                break
        for plan in current.accounts:
            if plan.account_id in annual_origin and annual_origin[plan.account_id]:plan.annual_payment_due=index%12==0
        result=calculate_budget(current,data_dir=data_dir,_exact_account_projection=True)
        reports.append(result)
        blocked=[row['account_id'] for row in result['accounts'] if not row['known']]
        if blocked:
            blockers.append('Неизвестные условия аккаунтов: '+', '.join(blocked))
            break
        month=date.fromisoformat(current.month+'-01')
        next_month=(month.replace(day=28)+timedelta(days=4)).replace(day=1).strftime('%Y-%m')
        by_account={row['account_id']:row for row in result['accounts']}
        for plan in current.accounts:
            account=by_account[plan.account_id];detail=account['plan_pricing']
            flows={row['id']:row for row in detail['credit_flow']}
            for bucket in plan.carryover_credits:
                bucket.amount_usd=Decimal(flows[bucket.id]['remaining_usd'])
                bucket.opening_month=next_month;bucket.basis='forecast_projection'
            unit_flows={row['id']:row for row in detail['unit_credit_flow']}
            for bucket in plan.carryover_unit_credits:
                bucket.units=Decimal(unit_flows[bucket.id]['remaining_units'])
                bucket.opening_month=next_month;bucket.basis='forecast_projection'
            for flow in detail['unit_quota_flow']:
                remaining=Decimal(flow['remaining_units'])
                if not remaining or not flow['rollover_eligible']:continue
                pair=json.dumps([flow['model_id'],flow['unit']],ensure_ascii=False,separators=(',',':'))
                ident='forecast:'+current.month+':units:'+hashlib.sha256(pair.encode()).hexdigest()
                if any(bucket.id==ident for bucket in plan.carryover_unit_credits):
                    raise ProviderError('Служебный ID остатка единиц совпал с существующим кредитом: '+ident)
                plan.carryover_unit_credits.append(OpeningUnitCredit(id=ident,model_id=flow['model_id'],unit=flow['unit'],
                    units=remaining,opening_month=next_month,available_on=month,expires_on=date.fromisoformat(flow['expires_on']),
                    source=flow['source'],basis='forecast_projection'))
            # Preserve sub-micro balances as Decimal buckets. Converting the
            # rounded display amount back into credit would mint free money.
            for suffix,amount,expires in (
                ('prepaid',Decimal(detail['legacy_prepaid_remaining_usd']),plan.prepaid_expires),
                ('topup',Decimal(detail['forecast_topup_unused_usd']),plan.prepaid_expires)):
                if not amount:continue
                ident='forecast:'+current.month+':'+suffix
                if any(bucket.id==ident for bucket in plan.carryover_credits):
                    raise ProviderError('Служебный ID прогнозного остатка совпал с пользовательским кредитом: '+ident)
                plan.carryover_credits.append(OpeningCredit(id=ident,amount_usd=amount,opening_month=next_month,
                    available_on=month,expires_on=expires,never_expires=plan.prepaid_never_expires,origin='prepaid',
                    source='Forecast remainder from '+current.month+'; not a purchased or provider-confirmed balance',basis='forecast_projection'))
            monthly_flow=detail['monthly_credit_flow']
            remaining=Decimal(monthly_flow['remaining_usd'])
            if plan.monthly_credit_rollover is not None and remaining:
                ident='forecast:'+current.month+':monthly-included'
                if any(bucket.id==ident for bucket in plan.carryover_credits):
                    raise ProviderError('Служебный ID месячного переноса совпал с существующим кредитом: '+ident)
                plan.carryover_credits.append(OpeningCredit(id=ident,amount_usd=remaining,opening_month=next_month,
                    available_on=month,expires_on=date.fromisoformat(monthly_flow['expires_on']),never_expires=False,
                    origin='included',eligible_models=monthly_flow['eligible_models'],
                    source=monthly_flow['source'],basis='forecast_projection'))
            plan.prepaid_balance_usd=0
            plan.annual_payment_due=False
            if len(plan.carryover_credits)>200:
                blocked.append(plan.account_id)
                blockers.append('Проекция '+plan.account_id+' превысила 200 отдельных кредитных остатков; цепочка остановлена без усечения или объединения разных условий.')
            if len(plan.carryover_unit_credits)>200:
                blocked.append(plan.account_id)
                blockers.append('Проекция '+plan.account_id+' превысила 200 отдельных остатков единиц; цепочка остановлена без усечения или смешивания единиц/сроков.')
        if blocked:break
        lookup={row['channel_id']:row for row in result['channels']}
        for channel in current.channels:
            channel.include_setup=False
            if channel.channel_id not in lookup:continue
            formats={row['id']:row for row in lookup[channel.channel_id]['formats']}
            used_stock=0
            for production in channel.formats:
                used=formats[production.id]['schedule']['ready_stock_used']
                production.schedule.ready_stock-=used;used_stock+=used
                production.schedule.test_videos=0
            channel.ready_episode_ids=channel.ready_episode_ids[used_stock:]
        current.month=next_month
    return {'basis':'sequential_forecast_not_provider_settlement','requested_months':months,
        'complete':not blocked and len(reports)==months,'blocked_accounts':blocked,'blockers':blockers,'months':reports,
        'projected_next_scenario':current.model_dump(mode='json') if not blocked else None,
        'no_paid_requests':True,'source_balance_mutated':False,
        'limitations':['Открывающий остаток введён пользователем; последующие остатки рассчитаны по календарю, а не подтверждены провайдером.',
            'Прогнозные пополнения не покупаются. Неизвестный тариф или срок останавливает цепочку; денежный reserve исполнения не уменьшается.',
            'Месячная квота обновляется по плану. Её остаток переносится только по явно заданному USD либо точному model+unit entitlement; старые сроки/модели/единицы не продлеваются и не меняются. Датированные остатки и прогнозная предоплата учитываются отдельно.',
            'Годовая предоплата, разовая настройка и тестовые выпуски не повторяются; готовый запас последовательно расходуется.']}


def marginal_budget(scenario:BudgetScenario|dict,channel_id:str,*,data_dir):
    """Cost of adding one channel, by recalculating the shared account pool."""
    value=scenario if isinstance(scenario,BudgetScenario) else BudgetScenario.model_validate(scenario)
    selected=next((c for c in value.channels if c.channel_id==channel_id),None)
    if selected is None or not selected.enabled:raise ProviderError('Выберите включённый канал из текущей сметы.')
    before=value.model_copy(deep=True)
    next(c for c in before.channels if c.channel_id==channel_id).enabled=False
    baseline=calculate_budget(before,data_dir=data_dir)
    expanded=calculate_budget(value,data_dir=data_dir)
    delta={}
    for key in ('api_usage_usd','conservative_api_usd','operational_usd','cash_payment_usd'):
        a,b=baseline['total'][key],expanded['total'][key]
        delta[key]=None if a is None or b is None else _round(Decimal(str(b))-Decimal(str(a)))
    return {'channel_id':channel_id,'month':value.month,'before':baseline,'with_channel':expanded,'additional':delta,
            'no_paid_requests':True,'assumptions':[
                'Сравниваются два полных расчёта общего пула; доля подписки канала не подменяет дополнительный платёж.',
                'Явно введённые API-подписки сохраняются до и после добавления. Сетевой тариф подключается по выбранным каналам.',
                'Неизвестная энергия, трафик или цена дают неизвестную разницу; фактические счета не запрашиваются.']}


def economical_alternatives(scenario:BudgetScenario|dict,*,data_dir):
    scenario=scenario if isinstance(scenario,BudgetScenario) else BudgetScenario.model_validate(scenario)
    variants=[]
    for name,label in [('current','Текущие настройки'),('economical_api','Минимальный API-бюджет'),('hybrid','Гибрид с локальной I2V'),('local','Локальные этапы'),('subscription','Пакеты общего API-аккаунта'),('quality','Качество в лимите')]:
        value=scenario.model_copy(deep=True);changes=[];limitations=[];capabilities=[];preparation_errors=[]
        for channel in value.channels:
            for plan in channel.formats:
                if plan.format not in ('story','faceless'):continue
                config=plan.config
                # Historical calculator scenarios may omit the selected voice.
                # Resolve only an absent local default; an explicit incompatible
                # voice must remain visible as an invalid proposal.
                if config.get('tts_provider','local')=='local' and 'voice' not in config:
                    from .language_profiles import resolve_languages
                    try:config['voice']=resolve_languages(config.get('language_profile'),config.get('language','ru'))['voice_locale']
                    except (ValueError,ProviderError) as exc:
                        preparation_errors.append(str(exc));continue
                if name in ('economical_api','hybrid'):
                    config.update(image_provider='fal',image_model='fal-ai/flux/schnell',tts_provider='fal',tts_model='fal-ai/inworld-tts')
                    from .languages import voice_catalog
                    voices=voice_catalog('fal',config.get('language','ru'))
                    if voices:config['voice']=voices[0]['id']
                    else:limitations.append('Inworld не поддерживает выбранный язык; вариант неприменим без совместимого TTS.')
                    if name=='hybrid':config['animation_provider']='local';limitations.append('Нужны установленные совместимые I2V-веса и проверенная среда CPU/CUDA; производительность требуется измерить.')
                    else:config.update(animation_provider='fal',animation_resolution='480p',animation_model='fal-ai/longcat-video/distilled/image-to-video/480p',animation_mode='loop')
                    changes.append({'channel_id':channel.channel_id,'format':plan.id,'changes':'Явная замена генераторов на экономные; финальный размер, язык, длительность и число сцен сохранены.'})
                elif name=='local':
                    from .pipelines import recipe,assess_pipeline
                    try:
                        local=recipe(config,'P1')
                        report=assess_pipeline(local,data_dir,probe_runtime=False)
                    except (ValueError,ProviderError) as exc:
                        preparation_errors.append(str(exc));continue
                    plan.config=local.model_dump(mode='json')
                    capabilities.append({'channel_id':channel.channel_id,'format_id':plan.id,'assessment':report})
                    changes.append({'channel_id':channel.channel_id,'format':plan.id,'changes':'Локальные LLM, изображения, LTX и TTS; сохранены размеры, содержание, язык и разрешения.'})
                    limitations.append('Локальные модели необходимо явно подключить и проверить; $0 внешнего API не означает нулевое время/электричество. Прогноз не запускает установки или генерацию.')
                elif name=='quality':
                    config.update(image_provider='fal',image_model='fal-ai/nano-banana-pro')
                    changes.append({'channel_id':channel.channel_id,'format':plan.id,'changes':'Nano Banana Pro; остальные требования сохранены.'})
        limitations.extend(preparation_errors)
        if name=='subscription' and not value.accounts:limitations.append('Нет подключённого API-тарифа с подтверждёнными условиями; веб-подписка не заменяет API.')
        try:
            calculation=calculate_budget(value,data_dir=data_dir)
            applicable=not preparation_errors and (name!='local' or bool(capabilities) and all(item['assessment']['admissible'] for item in capabilities)) and not any('не поддерживает' in x for x in limitations) and not (name=='subscription' and not value.accounts)
            variants.append({'id':name,'name':label,'scenario':value.model_dump(mode='json'),'calculation':calculation,'changes':changes,'limitations':limitations,
                             'capabilities':capabilities,'requirements_preserved':True,'applicable':applicable,'within_budget':applicable and calculation['prices_known'] and calculation['workspace_within_limit'] and all(c['within_budget'] for c in calculation['channels'])})
        except (ValueError,ProviderError) as exc:
            variants.append({'id':name,'name':label,'scenario':value.model_dump(mode='json'),'calculation':None,'changes':changes,'limitations':limitations+[str(exc)],'requirements_preserved':True,'applicable':False,'within_budget':False})
    return {'variants':variants,'automatic_apply':False,'any_within_budget':any(v['within_budget'] for v in variants),
            'message':'Выберите вариант после просмотра изменений; расчёт не запускает генерацию и не меняет канал.'}
