"""Pure user-entered graduated tariffs and dated opening-credit arithmetic.

No provider account is queried, no balance is persisted and no monetary
reservation is discounted. Projection output is never settlement evidence.
"""
from __future__ import annotations

import calendar
from datetime import date,datetime,time,timedelta,timezone
from decimal import Decimal,localcontext,Inexact
from typing import Literal
from zoneinfo import ZoneInfo

from pydantic import BaseModel,ConfigDict,Field,model_validator


class PricingInput(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)


class GraduatedBand(PricingInput):
    up_to:Decimal|None=Field(default=None,gt=0,le=Decimal('1e15'))
    price_usd:Decimal=Field(ge=0,le=Decimal('1e9'))


class MonthlyUnitRollover(PricingInput):
    effective_from:date|None=None
    effective_through:date|None=None
    ongoing:bool=False
    expires_after_months:int|None=Field(default=None,ge=1,le=24,strict=True)
    max_per_grant_units:Decimal|None=Field(default=None,ge=0,le=Decimal('1e15'))
    no_carry_cap:bool=False
    source:str=Field(default='',max_length=2000)

    @model_validator(mode='after')
    def terms(self):
        if self.effective_through and self.ongoing:raise ValueError('Период переноса единиц задаётся последней датой либо явно без окончания.')
        if self.effective_from and self.effective_through and self.effective_through<self.effective_from:raise ValueError('Окончание entitlement раньше начала.')
        if self.no_carry_cap and self.max_per_grant_units is not None:raise ValueError('Для нового гранта единиц задайте cap либо явно отсутствие cap.')
        return self


class UnitQuota(PricingInput):
    model_id:str=Field(min_length=1,max_length=200)
    unit:str=Field(min_length=1,max_length=100)
    units:Decimal=Field(ge=0,le=Decimal('1e15'))
    rollover:MonthlyUnitRollover|None=None


class OpeningUnitCredit(PricingInput):
    id:str=Field(min_length=1,max_length=200)
    model_id:str=Field(min_length=1,max_length=200)
    unit:str=Field(min_length=1,max_length=100)
    units:Decimal=Field(ge=0,le=Decimal('1e15'))
    opening_month:str=Field(pattern=r'^\d{4}-\d{2}$')
    available_on:date
    expires_on:date|None=None
    never_expires:bool=False
    source:str=Field(min_length=1,max_length=2000)
    basis:Literal['user_opening_balance','forecast_projection']='user_opening_balance'

    @model_validator(mode='after')
    def dates(self):
        date.fromisoformat(self.opening_month+'-01')
        if self.expires_on and self.expires_on<self.available_on:raise ValueError('Срок единиц закончился раньше их доступности.')
        if self.expires_on and self.never_expires:raise ValueError('Остаток единиц не может одновременно иметь срок и быть бессрочным.')
        return self


class AggregateCarryCap(PricingInput):
    kind:Literal['included_usd','unit']='included_usd'
    model_id:str|None=Field(default=None,min_length=1,max_length=200)
    unit:str|None=Field(default=None,min_length=1,max_length=100)
    maximum:Decimal|None=Field(default=None,ge=0,le=Decimal('1e15'))
    effective_from:date|None=None
    effective_through:date|None=None
    ongoing:bool=False
    overflow_order:Literal['newest_grant_first','earliest_expiry_first']|None=None
    source:str=Field(default='',max_length=2000)

    @model_validator(mode='after')
    def terms(self):
        if self.kind=='unit' and (self.model_id is None or self.unit is None):raise ValueError('Совокупный cap единиц требует точные model_id/unit.')
        if self.kind=='included_usd' and (self.model_id is not None or self.unit is not None):raise ValueError('USD cap нельзя смешивать с model/unit cap.')
        if self.kind=='included_usd' and self.maximum is not None and self.maximum>Decimal('1e9'):raise ValueError('USD cap превышает поддержанный предел.')
        if self.effective_through and self.ongoing:raise ValueError('Период совокупного cap задаётся датой окончания либо явно без окончания.')
        if self.effective_from and self.effective_through and self.effective_through<self.effective_from:raise ValueError('Окончание совокупного cap раньше начала.')
        return self


class GraduatedRate(PricingInput):
    model_id:str=Field(min_length=1,max_length=200)
    unit:str=Field(min_length=1,max_length=100)
    quantity:Decimal=Field(default=Decimal(1),gt=0,le=Decimal('1e12'))
    bands:list[GraduatedBand]=Field(min_length=1,max_length=100)

    @model_validator(mode='after')
    def thresholds(self):
        previous=Decimal(0)
        for index,band in enumerate(self.bands):
            if band.up_to is None:
                if index!=len(self.bands)-1:raise ValueError('Только последняя ступень может быть неограниченной.')
            elif band.up_to<=previous:raise ValueError('Границы ступеней должны строго возрастать.')
            else:previous=band.up_to
        return self


class MonthlyCreditRollover(PricingInput):
    effective_from:date|None=None
    effective_through:date|None=None
    ongoing:bool=False
    expires_after_months:int|None=Field(default=None,ge=1,le=24,strict=True)
    max_per_grant_usd:Decimal|None=Field(default=None,ge=0,le=Decimal('1e9'))
    no_carry_cap:bool=False
    source:str=Field(default='',max_length=2000)

    @model_validator(mode='after')
    def exclusive_cap(self):
        if self.effective_through and self.ongoing:raise ValueError('Период entitlement задаётся последней датой либо явно без окончания.')
        if self.effective_from and self.effective_through and self.effective_through<self.effective_from:raise ValueError('Окончание entitlement раньше начала.')
        if self.no_carry_cap and self.max_per_grant_usd is not None:
            raise ValueError('Перенос задаётся cap на новое начисление либо явно без cap, не одновременно.')
        return self


class OpeningCredit(PricingInput):
    id:str=Field(min_length=1,max_length=200)
    amount_usd:Decimal=Field(ge=0,le=Decimal('1e9'))
    opening_month:str=Field(pattern=r'^\d{4}-\d{2}$')
    available_on:date
    expires_on:date|None=None
    never_expires:bool=False
    origin:Literal['included','prepaid']='included'
    eligible_models:list[str]=Field(default_factory=list,max_length=100)
    source:str=Field(min_length=1,max_length=2000)
    basis:Literal['user_opening_balance','forecast_projection']='user_opening_balance'

    @model_validator(mode='after')
    def dates(self):
        date.fromisoformat(self.opening_month+'-01')
        if self.expires_on and self.expires_on<self.available_on:
            raise ValueError('Срок кредита не может закончиться раньше его доступности.')
        if self.expires_on and self.never_expires:raise ValueError('Кредит не может одновременно иметь срок и быть бессрочным.')
        return self


def graduated_charge(rate, start, units):
    """Price one marginal slice; missing final coverage is explicitly unknown."""
    start,units=Decimal(str(start)),Decimal(str(units))
    if start<0 or units<0:raise ValueError('Negative tariff quantity')
    end=start+units;previous=Decimal(0);charged=Decimal(0);covered=Decimal(0);detail=[]
    for index,band in enumerate(rate.bands):
        upper=band.up_to if band.up_to is not None else end
        count=max(Decimal(0),min(end,upper)-max(start,previous))
        if count:
            cost=count*band.price_usd/rate.quantity
            detail.append({'band':index,'units':count,'amount_usd':cost})
            charged+=cost;covered+=count
        previous=upper
    return (charged if covered==units else None),detail


def _billing_days(event,billing_timezone):
    """The calendar gives a local date, not a made-up exact submission time."""
    local=ZoneInfo(event['timezone']);billing=ZoneInfo(billing_timezone)
    earliest=datetime.combine(event['date'],time.min,local).astimezone(billing)
    latest=(datetime.combine(event['date']+timedelta(days=1),time.min,local)-timedelta(microseconds=1)).astimezone(billing)
    return earliest.date(),latest.date()


class UnitCreditPool:
    """One pure dimensional pool; dated grants never inherit new plan terms."""
    def __init__(self,plan,quota,month_start,month_end):
        self.known=True;self.warnings=[];self.monthly=[];self.opening=[]
        self.month_start,self.month_end=month_start,month_end
        def bucket(ident,model,unit,units,available,expires,source,basis):
            return {'id':ident,'model_id':model,'unit':unit,'opening_units':units,'remaining_units':units,
                'used_units':Decimal(0),'expired_units':Decimal(0),'cap_forfeited_units':Decimal(0),
                'available':available,'expires':expires,'source':source,'basis':basis,'eligible':True,
                'rollover_declared':False,'rollover_eligible':False,'rollover':None,'expiry_known':True}
        for source in plan.carryover_unit_credits:
            row=bucket(source.id,source.model_id,source.unit,source.units,source.available_on,source.expires_on,source.source,source.basis)
            if source.opening_month!=month_start.strftime('%Y-%m'):
                self.unknown('Остаток единиц '+source.id+' требует последовательной проекции от '+source.opening_month+'.')
            if source.units and (not source.source.strip() or source.expires_on is None and not source.never_expires):
                self.unknown('Срок или источник остатка единиц '+source.id+' неизвестен; отсутствие даты не означает бессрочность.')
                row['expiry_known']=False
            self.opening.append(row)
        policies={(item.model_id,item.unit):item.rollover for item in plan.included_model_units}
        for (model,unit),units in sorted(quota.items()):
            policy=policies.get((model,unit));expiry=min(plan.included_expires,month_end) if plan.included_expires else month_end
            row=bucket('@monthly:'+str(len(self.monthly)),model,unit,units,month_start,expiry,policy.source if policy else plan.source,'monthly_plan')
            row['eligible']=not plan.eligible_models or model in plan.eligible_models
            row['rollover_declared']=policy is not None;row['rollover']=policy
            if policy:
                if (policy.expires_after_months is None or not policy.source.strip()
                        or policy.max_per_grant_units is None and not policy.no_carry_cap
                        or policy.effective_from is None or policy.effective_through is None and not policy.ongoing):
                    self.unknown('Условия переноса единиц '+model+' / '+str(unit)+' неполны: нужны период, срок, cap либо отсутствие cap и источник.')
                    row['expiry_known']=False
                elif not row['eligible']:
                    self.unknown('Модель квоты '+model+' не входит в совместимые модели плана; entitlement переноса неоднозначен.')
                else:
                    eligible=policy.effective_from<=month_start and (policy.effective_through is None or month_start<=policy.effective_through)
                    row['rollover_eligible']=eligible
                    index=month_start.year*12+month_start.month-1+(policy.expires_after_months if eligible else 0)
                    try:
                        year,month=index//12,index%12+1
                        expiry=date(year,month,calendar.monthrange(year,month)[1])
                        row['expires']=min(expiry,plan.included_expires) if plan.included_expires else expiry
                    except ValueError:
                        self.unknown('Дата истечения квоты единиц выходит за поддержанный календарь.');row['expiry_known']=False
            self.monthly.append(row)
        self.buckets=sorted(self.opening+self.monthly,key=lambda b:(b['expires'] or date.max,b['available'],b['id']))

    def unknown(self,warning):
        self.known=False;self.warnings.append(warning)

    def expire(self,before):
        for row in self.buckets:
            if row['expires'] and row['expires']<before:
                row['expired_units']+=row['remaining_units'];row['remaining_units']=Decimal(0)

    def consume(self,event,first,last):
        self.expire(first)
        relevant=[row for row in self.buckets if row['model_id']==event['model'] and row['remaining_units'] and row['eligible']]
        units=event['units']
        if relevant and units!=0 and not event.get('unit'):
            self.unknown('Единица расхода '+event['model']+' неизвестна; остаток единиц не считается бесплатным покрытием.')
        relevant=[row for row in relevant if row['unit']==event.get('unit')]
        if units is None:
            if relevant:self.unknown('Количество единиц '+event['model']+' неизвестно; включённая квота не оценена как бесплатная.')
            return Decimal(0)
        left=Decimal(str(units))
        for row in relevant:
            if not left:break
            if last<row['available'] or row['expires'] and first>row['expires']:continue
            if not row['expiry_known']:continue
            if first<row['available'] or row['expires'] and last>row['expires']:
                self.unknown('Дата расхода единиц '+row['model_id']+' неоднозначна между часовыми поясами.');continue
            taken=min(left,row['remaining_units']);row['remaining_units']-=taken;row['used_units']+=taken;left-=taken
        return Decimal(str(units))-left

    def settle(self):
        self.expire(self.month_end+timedelta(days=1))
        for row in self.monthly:
            policy=row['rollover']
            if policy and row['rollover_eligible'] and policy.max_per_grant_units is not None:
                loss=max(Decimal(0),row['remaining_units']-policy.max_per_grant_units)
                row['remaining_units']-=loss;row['expired_units']+=loss;row['cap_forfeited_units']=loss

    def report(self,known):
        def report(row):
            policy=row['rollover']
            return {key:row[key] for key in ('id','model_id','unit','source','basis','opening_units','rollover_declared')}|{
                key:row[key] if known else None for key in ('used_units','expired_units','remaining_units','cap_forfeited_units')}|{
                'unused_units':row['opening_units']-row['used_units'] if known else None,
                'aggregate_forfeited_units':row.get('aggregate_forfeited_units',Decimal(0)) if known else None,
                'available_on':row['available'].isoformat(),'expires_on':row['expires'].isoformat() if row['expires'] and row['expiry_known'] else None,
                'rollover_eligible':row['rollover_eligible'] if known else None,
                'entitlement_effective_from':policy.effective_from.isoformat() if policy and policy.effective_from else None,
                'entitlement_effective_through':policy.effective_through.isoformat() if policy and policy.effective_through else None,
                'entitlement_ongoing':policy.ongoing if policy else False,
                'conservation':'opening = used + expired + remaining; cap_forfeited is included in expired'}
        return [report(row) for row in self.monthly],[report(row) for row in self.opening]


def apply_carry_caps(policies,unit_buckets,money_buckets,month_end,*,balances_known):
    """Forfeit explicit aggregate overflow after expiry/per-grant caps.

    This pure projection changes only working buckets, never original inputs
    or a provider balance. Future grants and prepaid money are excluded.
    """
    reports=[];warnings=[];known=balances_known
    for policy in policies:
        if policy.kind=='unit':
            pool=[b for b in unit_buckets if (b['model_id'],b['unit'])==(policy.model_id,policy.unit)]
            remaining,expired,forfeited='remaining_units','expired_units','aggregate_forfeited_units'
        else:
            pool=[b for b in money_buckets if b['origin']=='included']
            remaining,expired,forfeited='remaining','expired','aggregate_forfeited'
        pool=[b for b in pool if b['available']<=month_end]
        complete=(policy.maximum is not None and policy.overflow_order is not None and bool(policy.source.strip())
            and policy.effective_from is not None and (policy.effective_through is not None or policy.ongoing))
        active=complete and balances_known and policy.effective_from<=month_end and (policy.effective_through is None or month_end<=policy.effective_through)
        before=sum((b[remaining] for b in pool),Decimal(0));losses=[];loss=Decimal(0)
        if not complete:
            known=False;warnings.append('Условия совокупного cap '+(policy.model_id+' / '+policy.unit if policy.kind=='unit' else 'included USD')+' неполны: нужны предел, период, порядок потерь и источник.')
        elif active:
            excess=max(Decimal(0),before-policy.maximum)
            if policy.overflow_order=='newest_grant_first':
                ordered=sorted(pool,key=lambda b:(b['available'],b['id']),reverse=True)
            else:ordered=sorted(pool,key=lambda b:(b['expires'] or date.max,b['available'],b['id']))
            for bucket in ordered:
                if not excess:break
                amount=min(excess,bucket[remaining])
                if not amount:continue
                bucket[remaining]-=amount;bucket[expired]+=amount;bucket[forfeited]=bucket.get(forfeited,Decimal(0))+amount
                loss+=amount;excess-=amount
                losses.append({'grant_id':bucket['id'],'forfeited':amount,'available_on':bucket['available'].isoformat(),
                    'expires_on':bucket['expires'].isoformat() if bucket['expires'] else None})
        reports.append({'kind':policy.kind,'model_id':policy.model_id,'unit':policy.unit or 'USD','maximum':policy.maximum,
            'source':policy.source,'overflow_order':policy.overflow_order,'terms_known':complete,'known':complete and balances_known,'applied':active if complete and balances_known else None,
            'assessment_date':month_end.isoformat(),'effective_from':policy.effective_from.isoformat() if policy.effective_from else None,
            'effective_through':policy.effective_through.isoformat() if policy.effective_through else None,'ongoing':policy.ongoing,
            'balance_before':before if complete and balances_known else None,'forfeited':loss if complete and balances_known else None,
            'balance_after':before-loss if complete and balances_known else None,'grant_losses':losses if complete and balances_known else None,
            'conservation':'balance_before = forfeited + balance_after; losses are included in grant expired amounts',
            'basis':'user_entered_terms_forecast_not_provider_settlement'})
    return known,warnings,reports


def price_account(plan,usage,month_start,month_end):
    # Unit credits are not micro-dollars: their fractional quantities cannot be
    # rounded to the process-global Decimal precision (normally 28). Size a
    # local context from the complete unit inputs, including their scale, with
    # room for bounded calendar/account sums. Preserve legacy schemas; inputs
    # beyond the declared precision budget fail closed instead of rounding a
    # credit into or out of existence.
    quantities=[item.units for item in plan.included_model_units]+[item.units for item in plan.carryover_unit_credits]
    quantities+=list(plan.included_units.values())+[event['units'] for event in usage if event['units'] is not None]
    quantities+=[item.rollover.max_per_grant_units for item in plan.included_model_units
             if item.rollover and item.rollover.max_per_grant_units is not None]
    quantities+=[item.maximum for item in plan.carry_balance_caps if item.kind=='unit' and item.maximum is not None]
    money=[item.maximum for item in plan.carry_balance_caps if item.kind=='included_usd' and item.maximum is not None]
    money+=[item.amount_usd for item in plan.carryover_credits]
    money+=[event['amount'] for event in usage if event['amount'] is not None]
    for rate in plan.graduated_rates:
        quantities.append(rate.quantity)
        money.extend(band.price_usd for band in rate.bands)
        quantities.extend(band.up_to for band in rate.bands if band.up_to is not None)
    def digits(values):
        decimals=[Decimal(str(value)) for value in values]
        return max([1]+[max(1,value.adjusted()+1) for value in decimals])+max([0]+[max(0,-value.as_tuple().exponent) for value in decimals])
    # A product may have a scale greater than either input (1e-300*1e-300).
    # Include both dimensional and monetary budgets before any tariff math.
    precision=max(80,digits(quantities)+digits(money)+16)
    with localcontext() as context:
        context.prec=max(context.prec,min(512,precision))
        return _price_account(plan,usage,month_start,month_end,unit_precision_known=precision<=512)


def _price_account(plan,usage,month_start,month_end,*,unit_precision_known=True):
    """Calculate one account, with a deterministic date/channel/format order.

    Values remain Decimal until the caller rounds the shared invoice exactly
    once. Included credits reduce metered consumption; prepaid credits reduce
    cash due. Both are shared once across all eligible models and channels.
    """
    warnings=[];known=True
    rates={(r.model_id,r.unit):r for r in plan.graduated_rates} if unit_precision_known else {}
    rated_models={r.model_id for r in plan.graduated_rates} if unit_precision_known else set()
    def money_add(left,right):
        nonlocal known
        with localcontext() as context:
            context.clear_flags();value=left+right
            if context.flags[Inexact]:
                known=False;warnings.append('Денежное движение не сохраняет точную дробь в допустимой точности; остаток и платёж неизвестны, округление кредита запрещено.')
            return value
    counters={};gross_counters={};band_details=[]
    quota={(item.model_id,item.unit):item.units for item in plan.included_model_units}
    explicit_models={item.model_id for item in plan.included_model_units if item.units}
    if any(event['model'] in explicit_models and event['units']!=0 and not event.get('unit') for event in usage):
        known=False;warnings.append('Единица расхода модели с включённой квотой неизвестна; бесплатное покрытие не рассчитано.')
    for model,units in plan.included_units.items():
        # A zero-quantity money-only safety reserve is not a second provider
        # unit and must not consume the subscription's generation quota.
        events=[event for event in usage if event['model']==model and event['units']!=0]
        observed={event.get('unit') for event in events}
        tariff_units={rate.unit for rate in plan.graduated_rates if rate.model_id==model}
        if events and units and (len(observed|tariff_units)>1 or None in observed or '' in observed or any(event['units'] is None for event in events)):
            known=False;warnings.append('Единица включённой квоты '+model+' не определена однозначно; укажите отдельные квоты model+unit. Бесплатное покрытие не рассчитано.')
        elif events:
            quota[(model,next(iter(observed)))]=Decimal(str(units))
    unit_pool=UnitCreditPool(plan,quota,month_start,month_end)
    if not unit_precision_known:
        unit_pool.unknown('Точность количеств, ставок или остатков превышает 512 десятичных разрядов с запасом для календаря; расход и перенос неизвестны, округление кредита запрещено.')
    opening=[]
    for source in plan.carryover_credits:
        if source.opening_month!=month_start.strftime('%Y-%m'):
            known=False;warnings.append('Остаток '+source.id+' требует последовательной проекции от '+source.opening_month+'; его нельзя повторно начислить в другом месяце.')
        if source.amount_usd and source.expires_on is None and not source.never_expires:
            known=False;warnings.append('Срок действия кредита '+source.id+' неизвестен; отсутствие даты не означает бессрочный баланс.')
        opening.append({'id':source.id,'origin':source.origin,'opening':source.amount_usd,'remaining':source.amount_usd,
            'used':Decimal(0),'expired':Decimal(0),'available':source.available_on,'expires':source.expires_on,
            'models':set(source.eligible_models),'basis':source.basis,'source':source.source})
    rollover=plan.monthly_credit_rollover
    monthly_expiry=min(plan.included_expires,month_end) if plan.included_expires else month_end
    rollover_known=True;rollover_eligible=False
    if rollover:
        if (rollover.expires_after_months is None or not rollover.source.strip()
                or rollover.max_per_grant_usd is None and not rollover.no_carry_cap
                or rollover.effective_from is None or rollover.effective_through is None and not rollover.ongoing):
            known=False;rollover_known=False
            warnings.append('Условия переноса месячной квоты '+plan.account_id+' неполны: нужны период entitlement, срок, cap либо явное отсутствие cap и источник; неизвестное не переносится бесплатно.')
        else:
            rollover_eligible=rollover.effective_from<=month_start and (rollover.effective_through is None or month_start<=rollover.effective_through)
            index=month_start.year*12+month_start.month-1+(rollover.expires_after_months if rollover_eligible else 0)
            try:
                year,month=index//12,index%12+1
                monthly_expiry=date(year,month,calendar.monthrange(year,month)[1])
                if plan.included_expires:monthly_expiry=min(monthly_expiry,plan.included_expires)
            except ValueError:
                known=False;rollover_known=False
                warnings.append('Дата истечения переноса месячной квоты выходит за поддержанный календарь.')
    monthly={'id':'@monthly-included','origin':'included','opening':Decimal(str(plan.included_credit_usd)),
        'remaining':Decimal(str(plan.included_credit_usd)),'used':Decimal(0),'expired':Decimal(0),
        'available':month_start,'expires':monthly_expiry,
        'models':set(plan.eligible_models),'basis':'monthly_plan','source':plan.source}
    prepaid={'id':'@prepaid','origin':'prepaid','opening':Decimal(str(plan.prepaid_balance_usd)),
        'remaining':Decimal(str(plan.prepaid_balance_usd)),'used':Decimal(0),'expired':Decimal(0),
        'available':month_start,'expires':plan.prepaid_expires,'models':set(),'basis':'user_opening_balance','source':plan.source}
    buckets=opening+[monthly,prepaid]
    if plan.prepaid_balance_usd and not plan.prepaid_expires and not plan.prepaid_never_expires:
        known=False;warnings.append('Срок действия оплаченного баланса неизвестен; не считайте его бессрочным без условий тарифа.')
    buckets.sort(key=lambda b:(b['expires'] or date.max,b['available'],b['id']))
    def expire(before):
        for bucket in buckets:
            if bucket['expires'] and bucket['expires']<before:
                bucket['expired']=money_add(bucket['expired'],bucket['remaining']);bucket['remaining']=Decimal(0)
    def consume(amount,event,origin,first,last):
        nonlocal known
        left=amount
        for bucket in buckets:
            if bucket['origin']!=origin or not bucket['remaining'] or bucket['models'] and event['model'] not in bucket['models']:continue
            if last<bucket['available'] or bucket['expires'] and first>bucket['expires']:continue
            if first<bucket['available'] or bucket['expires'] and last>bucket['expires']:
                known=False;warnings.append('Дата использования кредита '+bucket['id']+' неоднозначна между часовыми поясами; цена с этим кредитом неизвестна.')
                continue
            taken=min(left,bucket['remaining']);bucket['remaining']=money_add(bucket['remaining'],-taken)
            bucket['used']=money_add(bucket['used'],taken);left=money_add(left,-taken)
            if not left:break
        return left
    unit_coverage=Decimal(0);priced=Decimal(0);metered=Decimal(0);missing=Decimal(0)
    channel_metered={};channel_missing={};events=[]
    ordered=sorted(usage,key=lambda x:(_billing_days(x,plan.billing_timezone)[0],x['date'],x['channel'],x.get('format',''),x.get('stage',''),x['model'],x.get('unit') or ''))
    for event in ordered:
        first,last=_billing_days(event,plan.billing_timezone)
        if first<month_start or last>month_end:
            known=False;warnings.append('Календарная дата '+event['date'].isoformat()+' пересекает границу месяца платёжного аккаунта; точный расход по его периоду неизвестен.')
        expire(first)
        amount=event['amount'];units=event['units']
        covered_units=unit_pool.consume(event,first,last) if unit_precision_known else Decimal(0)
        if amount is None:known=False;amount=Decimal(0)
        unit_value=amount*covered_units/Decimal(str(units)) if units else Decimal(0)
        unit_coverage=money_add(unit_coverage,unit_value)
        charge=money_add(amount,-unit_value);gross_charge=amount
        rate=rates.get((event['model'],event.get('unit')))
        if event['model'] in rated_models and units!=0:
            if rate is None or units is None:
                known=False;warnings.append('Неизвестна или не совпадает единица ступенчатого тарифа '+event['model']+'.')
            else:
                key=(event['model'],event['unit']);start=counters.get(key,Decimal(0))
                gross_start=gross_counters.get(key,Decimal(0))
                gross_charge,_=graduated_charge(rate,gross_start,units)
                gross_counters[key]=gross_start+Decimal(str(units))
                if gross_charge is None:
                    known=False;warnings.append('Полный расход без кредитов '+event['model']+' выходит за описанные ступени; безопасный бюджет неизвестен.')
                overage=Decimal(str(units))-covered_units
                actual,detail=graduated_charge(rate,start,overage);counters[key]=start+overage
                band_details.append({'model':event['model'],'unit':event['unit'],'channel_id':event['channel'],
                    'date':event['date'].isoformat(),'start_units':start,'charged_units':overage,'bands':detail})
                if actual is None:
                    known=False;warnings.append('Объём '+event['model']+' выходит за описанные ступени; ставка остатка неизвестна.')
                else:charge=actual
        priced=money_add(priced,charge)
        net=consume(charge,event,'included',first,last);metered=money_add(metered,net)
        cash=consume(net,event,'prepaid',first,last);missing=money_add(missing,cash)
        channel_metered[event['channel']]=money_add(channel_metered.get(event['channel'],Decimal(0)),net)
        channel_missing[event['channel']]=money_add(channel_missing.get(event['channel'],Decimal(0)),cash)
        events.append({'date':event['date'].isoformat(),'channel_id':event['channel'],'format':event.get('format',''),
            'stage':event.get('stage',''),'model':event['model'],'unit':event.get('unit'),
            'production_index':event.get('production_index',0),'catalog_usd':amount,'uncredited_plan_usd':gross_charge,
            'reservation_floor_usd':max(gross_charge,charge) if gross_charge is not None else None,
            'covered_units':covered_units,'priced_usd':charge,'metered_usd':net,'cash_before_topup_usd':cash})
    known &= unit_pool.known;warnings.extend(unit_pool.warnings)
    unit_pool.settle()
    expire(month_end+timedelta(days=1))
    cap_forfeited=Decimal(0)
    if rollover and rollover_known and rollover_eligible and rollover.max_per_grant_usd is not None:
        cap_forfeited=max(Decimal(0),monthly['remaining']-rollover.max_per_grant_usd)
        monthly['remaining']-=cap_forfeited;monthly['expired']+=cap_forfeited
    cap_known,cap_warnings,cap_flow=apply_carry_caps(plan.carry_balance_caps,unit_pool.buckets,buckets,month_end,balances_known=known)
    known &= cap_known;warnings.extend(cap_warnings)
    unit_quota_flow,unit_credit_flow=unit_pool.report(known)
    monthly_flow={'opening_usd':monthly['opening'],'used_usd':monthly['used'] if known else None,
        'expired_usd':monthly['expired'] if known else None,'remaining_usd':monthly['remaining'] if known else None,
        'cap_forfeited_usd':cap_forfeited if known else None,
        'aggregate_forfeited_usd':monthly.get('aggregate_forfeited',Decimal(0)) if known else None,
        'available_on':month_start.isoformat(),'expires_on':monthly_expiry.isoformat() if rollover_known else None,
        'eligible_models':sorted(monthly['models']),'source':rollover.source if rollover else plan.source,
        'rollover_declared':rollover is not None,'rollover_eligible':rollover_eligible if known else None,
        'entitlement_effective_from':rollover.effective_from.isoformat() if rollover and rollover.effective_from else None,
        'entitlement_effective_through':rollover.effective_through.isoformat() if rollover and rollover.effective_through else None,
        'entitlement_ongoing':rollover.ongoing if rollover else False,'basis':'monthly_plan_forecast_not_provider_settlement',
        'conservation':'opening = used + expired + remaining; cap_forfeited is included in expired'}
    flow=[{'id':b['id'],'origin':b['origin'],'basis':b['basis'],'opening_usd':b['opening'],
           'used_usd':b['used'] if known else None,'expired_usd':b['expired'] if known else None,
           'remaining_usd':b['remaining'] if known else None,'source':b['source'],
           'aggregate_forfeited_usd':b.get('aggregate_forfeited',Decimal(0)) if known else None,
           'available_on':b['available'].isoformat(),'expires_on':b['expires'].isoformat() if b['expires'] else None} for b in opening]
    return {'known':known,'warnings':sorted(set(warnings)),'metered':metered,'missing':missing,
        'coverage':unit_coverage+sum((b['used'] for b in buckets if b['origin']=='included'),Decimal(0)),
        'prepaid_used':sum((b['used'] for b in buckets if b['origin']=='prepaid'),Decimal(0)),
        'remaining_prepaid':sum((b['remaining'] for b in buckets if b['origin']=='prepaid'),Decimal(0)),
        'legacy_prepaid_remaining':prepaid['remaining'],'priced_after_unit_quota':priced,
        'unit_coverage':unit_coverage,'channel_metered':channel_metered,'channel_missing':channel_missing,
        'credit_flow':flow,'monthly_credit_flow':monthly_flow,'tier_usage':band_details,'allocation_order':events,
        'basis':'pure_forecast_not_provider_settlement','unit_quota_flow':unit_quota_flow,'unit_credit_flow':unit_credit_flow,
        'carry_cap_flow':cap_flow}


def decimal_report(value):
    """JSON-safe exact audit values, not float-rounded credit balances."""
    if isinstance(value,Decimal):return str(value)
    if isinstance(value,list):return [decimal_report(item) for item in value]
    if isinstance(value,dict):return {key:decimal_report(item) for key,item in value.items()}
    return value
