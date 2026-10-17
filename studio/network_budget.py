"""Read-only network subscription estimates, distinct from provider API usage."""
from __future__ import annotations

from datetime import date, datetime, timezone
from zoneinfo import ZoneInfo

from .network_profiles import NetworkProfileService
from .providers import ProviderError


def resolve_network_costs(scenario, *, data_dir):
    # A forecast must never mutate a saved scenario or authenticate a proxy.
    from .budget import BudgetScenario
    value=scenario.model_dump(mode='json')
    report={'channels':{},'warnings':[], 'method':'One subscription per explicit billing account (otherwise per network profile); equal channel shares for fixed-only plans.',
            'live_billing_verified':False}
    service=NetworkProfileService(data_dir) if any(c.get('network_profile_id') and c['enabled'] for c in value['channels']) else None
    accounts={a['account_id']:a for a in value['accounts']}
    generated=set()
    first=date.fromisoformat(value['month']+'-01')
    next_year,next_month=(first.year+1,1) if first.month==12 else (first.year,first.month+1)
    for channel in value['channels']:
        prior=channel['billing_accounts'].get('network')
        if prior in accounts and str(accounts[prior].get('source','')).startswith('felinema-network:'):
            channel['billing_accounts'].pop('network',None)
        if not channel['enabled'] or not channel.get('network_profile_id'):continue
        snap=service.snapshot(channel['network_profile_id'],channel.get('network_profile_version'))
        channel['network_profile_version']=snap['version']
        if snap['mode']!='proxy':continue
        account_id='network:'+str(snap.get('billing_account_id') or snap['id'])
        fee=float(snap.get('monthly_cost_usd',0))
        if account_id in accounts:
            old=accounts[account_id]
            if old['provider']!='network' or float(old.get('monthly_fee_usd',0))!=fee or old.get('annual_upfront_usd') is not None:
                raise ProviderError('Общий сетевой аккаунт имеет противоречивые тарифы. Согласуйте версии профилей и смету: '+account_id)
        else:
            accounts[account_id]={'account_id':account_id,'provider':'network','name':'Сеть · '+snap['label'],
                                  'monthly_fee_usd':fee,'source':'felinema-network:'+account_id,'user_estimate':True}
        generated.add(account_id)
        channel['billing_accounts']['network']=account_id
        costs_known=True
        expiry=datetime.fromisoformat(snap['expires_at'].replace('Z','+00:00')) if snap.get('expires_at') else None
        if expiry is not None and expiry.tzinfo is None:expiry=expiry.replace(tzinfo=timezone.utc)
        month_end=datetime(next_year,next_month,1,tzinfo=ZoneInfo(channel['timezone']))
        if expiry is not None and expiry<month_end:
            costs_known=False
            report['warnings'].append('Сеть '+snap['label']+': срок профиля не покрывает весь месяц; стоимость продления/замены неизвестна.')
        for plan in channel['formats']:
            # Explicit calculator traffic assumptions take precedence. Legacy
            # 0/None means no assumption was entered, not free proxy traffic.
            if plan.get('proxy_gb_per_video') in (0,None) and plan.get('proxy_usd_per_gb') is None:
                plan['proxy_gb_per_video']=snap.get('traffic_gb_per_video')
                plan['proxy_usd_per_gb']=snap.get('traffic_usd_per_gb')
        if channel['fixed_monthly_usd'] and fee:
            report['warnings'].append('Канал '+channel['name']+': сеть учтена отдельной общей подпиской. Проверьте, что прочие фиксированные расходы не включают её повторно.')
        report['channels'][channel['channel_id']]={'profile_id':snap['id'],'profile_version':snap['version'],
            'account_id':account_id,'monthly_subscription_usd':fee,'traffic_limit_gb':snap.get('traffic_limit_gb',0),
            'costs_known':costs_known,'tariff_status':'user_estimate','traffic_usage_verified':False}
    # Obsolete auto-generated bindings must not keep charging after a route change.
    used={c['billing_accounts'].get('network') for c in value['channels'] if c['enabled']}
    value['accounts']=[a for key,a in accounts.items() if not str(a.get('source','')).startswith('felinema-network:') or key in used or key in generated]
    return BudgetScenario.model_validate(value),report
