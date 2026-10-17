"""Local admission for explicitly applied shared billing-account plans.

The policy is a user-entered ceiling, not a provider invoice or proof of API
availability. Monetary reservations remain in the existing provider ledger.
"""
from __future__ import annotations

from contextlib import closing
from datetime import datetime, timezone
from decimal import Decimal
import json
from pathlib import Path
import sqlite3
import time
from urllib.parse import urlsplit
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field

from .providers import ProviderError, ProviderDeferred


class AccountRequestLimits(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    requests_per_minute: int | None = Field(default=None, ge=1, le=1000000, strict=True)
    max_parallel: int | None = Field(default=None, ge=1, le=1000, strict=True)


def _setting(path, key, *, key_column='key'):
    if not path.exists():
        return None
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro', uri=True, timeout=30)) as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='settings'").fetchone():
            return None
        row = db.execute('SELECT value FROM settings WHERE '+key_column+'=?', (key,)).fetchone()
        return json.loads(row[0]) if row else None


def runtime_snapshot(directory):
    """Read current applied scenarios; never initialize services or mutate config."""
    directory = Path(directory)
    try:
        raw = _setting(directory/'autotube'/'state.sqlite3', 'config')
        if raw is None:
            return {'policies': {}, 'bindings': [], 'authority': None}
        from autotube.config import AutoTubeConfig
        from .budget import BudgetScenario
        config = AutoTubeConfig.model_validate(raw)
        authority = {'paid_approved': config.budget.paid_operations_approved,
                     'monthly_limit_usd': config.budget.monthly_limit_usd,
                     'channels': {c.id: {'hard_per_video_usd': c.budget.hard_per_video_usd,
                                       'daily_limit_usd': c.budget.daily_limit_usd,
                                       'monthly_limit_usd': c.budget.monthly_limit_usd,
                                       'timezone': c.timezone} for c in config.channels}}
        selected = {c.budget.selected_scenario_id for c in config.channels if c.budget.selected_scenario_id}
        if not selected:
            return {'policies': {}, 'bindings': [], 'authority': authority}
        records = _setting(directory/'studio.sqlite3', 'budget_scenarios', key_column='name') or []
        scenarios = {}
        for record in records:
            if record.get('id') not in selected:
                continue
            if record['id'] in scenarios:
                raise ValueError('Duplicate applied scenario identity')
            scenarios[record['id']] = BudgetScenario.model_validate(record['scenario'])
        policies, bindings = {}, []
        for channel in config.channels:
            ident = channel.budget.selected_scenario_id
            if not ident:
                continue
            if ident not in scenarios:
                raise ValueError('Applied account scenario is unavailable: '+ident)
            scenario = scenarios[ident]
            own = next((row for row in scenario.channels if row.channel_id==channel.id), None)
            if own is None:
                raise ValueError('Applied scenario does not own its channel')
            accounts = {row.account_id: row for row in scenario.accounts}
            for provider, account_id in own.billing_accounts.items():
                if provider in {'network', 'local'}:
                    continue
                plan = accounts.get(account_id)
                # A missing plan is an ordinary PAYG binding with unknown
                # request ceilings; it grants no price reduction or API access.
                candidate = {'provider': provider, 'api_access': plan.api_access if plan else None,
                             'request_limits': plan.request_limits.model_dump() if plan else AccountRequestLimits().model_dump(),
                             'sources': [ident], 'user_estimate': plan.user_estimate if plan else True}
                candidate['graduated_rates']=[rate.model_dump(mode='json') for rate in plan.graduated_rates] if plan else []
                prior = policies.get(account_id)
                if prior:
                    if prior['provider'] != provider:
                        raise ValueError('Shared account mixes different providers')
                    # A second channel/older scenario cannot loosen a common
                    # ceiling. Unknown limits are not interpreted as zero.
                    for key, value in candidate['request_limits'].items():
                        previous = prior['request_limits'][key]
                        prior['request_limits'][key] = value if previous is None else previous if value is None else min(previous, value)
                    if candidate['api_access'] is False:
                        prior['api_access'] = False
                    elif candidate['api_access'] is None and prior['api_access'] is True:
                        prior['api_access'] = None
                    prior['sources'] = sorted(set(prior['sources']+[ident]))
                    prior['user_estimate'] |= candidate['user_estimate']
                    merged={json.dumps(rate,sort_keys=True):rate for rate in prior['graduated_rates']+candidate['graduated_rates']}
                    prior['graduated_rates']=[merged[key] for key in sorted(merged)]
                else:
                    policies[account_id] = candidate
                bindings.append((channel.id, provider, account_id, ident))
        return {'policies': policies, 'bindings': bindings, 'authority': authority}
    except (sqlite3.Error, OSError, ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ProviderError('Не удалось проверить применённые тарифы общего аккаунта; новый запрос не отправлен: '+str(exc)) from exc


def sync_snapshot(db, snapshot):
    """Called only inside the ledger's BEGIN IMMEDIATE transaction."""
    revisions = {}
    for account_id, policy in snapshot['policies'].items():
        document = json.dumps(policy, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)
        current = db.execute('SELECT a.revision,a.provider,p.document FROM billing_accounts a JOIN billing_account_revisions p ON p.account_id=a.account_id AND p.revision=a.revision WHERE a.account_id=?', (account_id,)).fetchone()
        if current and current['provider'] != policy['provider']:
            raise ProviderError('Платёжный аккаунт уже связан с другим провайдером; его история не переназначена.')
        if current and current['document'] == document:
            revision = current['revision']
        else:
            revision = current['revision']+1 if current else 1
            db.execute('INSERT INTO billing_account_revisions(account_id,revision,document) VALUES(?,?,?)', (account_id,revision,document))
            db.execute('INSERT INTO billing_accounts(account_id,provider,revision) VALUES(?,?,?) ON CONFLICT(account_id) DO UPDATE SET revision=excluded.revision', (account_id,policy['provider'],revision))
        revisions[account_id] = revision
    db.execute('DELETE FROM channel_billing_bindings')
    db.executemany('INSERT INTO channel_billing_bindings(channel_id,provider,account_id,revision,scenario_id) VALUES(?,?,?,?,?)',
                   [(channel,provider,account,revisions[account],scenario) for channel,provider,account,scenario in snapshot['bindings']])
    # Remember a conservative association separately from financial identity.
    # Rebinding a channel must not make its old unknown remote request vanish
    # from an account's occupied slots. This claims no historical billing fact.
    recent=datetime.fromtimestamp(time.time()-60,timezone.utc).isoformat()
    for row in db.execute("SELECT * FROM operations WHERE billing_account_id IS NULL AND batch_total_micros IS NULL AND status!='reserved' AND channel_id IS NOT NULL AND (status IN ('submitting','submitted','running','outcome_unknown') OR updated>=?)", (recent,)):
        binding=binding_for(db,row['channel_id'],row['provider'],row['endpoint'])
        if binding:
            db.execute('INSERT OR IGNORE INTO billing_legacy_associations(operation_id,account_id) VALUES(?,?)', (row['operation_id'],binding['account_id']))


def binding_for(db, channel_id, provider, endpoint):
    if provider=='openai_compatible' and urlsplit(endpoint).hostname=='api.openai.com':
        provider='openai'
    return db.execute('SELECT account_id,revision FROM channel_billing_bindings WHERE channel_id=? AND provider=?', (channel_id,provider)).fetchone()


def policies_for(db, account_id, revision):
    frozen = db.execute('SELECT document FROM billing_account_revisions WHERE account_id=? AND revision=?', (account_id,revision)).fetchone()
    current = db.execute('SELECT p.document FROM billing_accounts a JOIN billing_account_revisions p ON p.account_id=a.account_id AND p.revision=a.revision WHERE a.account_id=?', (account_id,)).fetchone()
    if not frozen or not current:
        raise ProviderError('История тарифа операции повреждена; новый запрос не отправлен.')
    return [json.loads(row[0]) for row in (frozen,current)]


def assert_api_access(policies):
    if any(policy['api_access'] is False for policy in policies):
        raise ProviderError('Применённый тариф общего аккаунта явно не включает API-доступ; новый запрос не отправлен.')


def _registry_model(model):
    return 'openai/whisper-1' if model=='whisper-1' else model


def _rates_for(policies,model):
    return [rate for policy in policies for rate in policy.get('graduated_rates',[]) if _registry_model(rate['model_id'])==_registry_model(model)]


def explicit_reservation_basis(model, amount, source):
    """An existing conservative whole-request allowance, never a verified rate."""
    return {'id':_registry_model(model),'basis':'explicit_call_reserve','pricing_verified':False,
            'price':{'usd':str(amount),'unit':'reserved_call'},'source':source}


def component_tariff(basis, model, reservation_micros=None):
    """Validate a captured Gemini two-rate bound, including under Python -O."""
    if not basis or basis.get('basis')!='gemini_token_components':
        return None
    from autotube.gemini import _recent
    from autotube.gemini_tokens import THINKING_BOUNDS, PRICING_SOURCE
    from .cloud import _money
    import re
    def require(condition):
        if not condition:raise ValueError('Invalid token basis')
    try:
        require(basis['id']==model and basis['pricing_verified'] is True)
        require(basis['source']==PRICING_SOURCE and _recent(basis['checked_at']))
        require(re.fullmatch('[0-9a-f]{64}',basis['request_sha256']) is not None)
        require(re.fullmatch('gemini:[0-9a-f]{64}',basis['count_operation']) is not None)
        limits=THINKING_BOUNDS[model]
        thinking=basis['thinking_budget'];candidate=basis['candidate_token_limit'];input_limit=basis['input_token_limit']
        require(type(thinking) is int and limits[0]<=thinking<=limits[1])
        require(type(candidate) is int and 1<=candidate<=32768)
        require(type(input_limit) is int and 1<=input_limit<=1048576)
        parts=basis['components'];require(len(parts)==2)
        rates={};amount=Decimal(0)
        for part in parts:
            unit=part['unit'];quantity=part['quantity'];rate=Decimal(part['usd_per_unit'])
            require(unit in {'input_token','output_token'} and unit not in rates)
            require(type(quantity) is int and quantity>=0 and rate.is_finite() and 0<=rate<=Decimal('.001'))
            require(quantity<=input_limit if unit=='input_token' else quantity==candidate+thinking and rate>0)
            rates[unit]=rate;amount+=quantity*rate
        require(reservation_micros is None or _money(amount)<=reservation_micros)
        return rates
    except (KeyError,TypeError,ValueError,ArithmeticError,AttributeError) as exc:
        raise ProviderError('Gemini: frozen token pricing basis не подтверждает денежный резерв; новый POST запрещён.') from exc


def assert_tariff_ceiling(policies, model, basis):
    """No plan discount changes a reserve; an unsupported premium fails closed.

    The existing provider adapter computes quantity and its monetary reserve
    from a reviewed model tariff. Prove every possible plan band fits that
    same unit ceiling; no provider consumption/settlement is guessed here.
    """
    rates=_rates_for(policies,model)
    components=component_tariff(basis,model)
    if components is not None:
        for rate in rates:
            if rate['unit'] not in components or rate['bands'][-1]['up_to'] is not None or any(Decimal(str(band['price_usd']))/Decimal(str(rate['quantity']))>components.get(rate['unit'],Decimal(-1)) for band in rate['bands']):
                raise ProviderError('Gemini: единица или ступень плана превышает исходную входную/выходную ставку; новый POST запрещён.')
        return bool(rates)
    if not rates:return False
    explicit=basis and basis.get('basis')=='explicit_call_reserve' and basis.get('price',{}).get('unit')=='reserved_call'
    if not basis or basis.get('id')!=_registry_model(model) or not (basis.get('pricing_verified') or explicit) or basis.get('price',{}).get('usd') is None:
        raise ProviderError('Для ступенчатого плана нет подтверждённой тарифной основы резерва; новый запрос не отправлен. Нужен проверенный тариф модели и новый план операции.')
    ceiling=Decimal(str(basis['price']['usd']))
    for rate in rates:
        if rate['unit']!=basis['price']['unit'] or rate['bands'][-1]['up_to'] is not None:
            raise ProviderError('Единица или полное покрытие ступенчатого плана не подтверждает достаточность резерва; новый запрос не отправлен.')
        if any(Decimal(str(band['price_usd']))/Decimal(str(rate['quantity']))>ceiling for band in rate['bands']):
            raise ProviderError('Ступенчатый план дороже проверенного тарифа модели; достаточность резерва не подтверждена. Обновите проверенный тариф и создайте новый план операции; новый запрос не отправлен.')
    return True


def reservation_tariff(directory, policies, model, captured):
    if not _rates_for(policies,model) and not (captured and captured.get('basis')=='gemini_token_components'):return None
    assert_tariff_ceiling(policies,model,captured)
    if captured.get('basis') in {'explicit_call_reserve','gemini_token_components'}:return captured
    from .cloud import pricing_model
    basis=pricing_model(directory,_registry_model(model))
    if captured['price']['unit']=='image_4k' and 'price_4k_usd' in basis:
        basis={**basis,'price':{'usd':basis['price_4k_usd'],'unit':'image_4k'}}
    assert_tariff_ceiling(policies,model,basis)
    return captured


def assert_current_period(operation, timezone_name):
    from .cloud import _month, BudgetExceeded
    local = datetime.now(timezone.utc).astimezone(ZoneInfo(timezone_name))
    day = local.replace(hour=0,minute=0,second=0,microsecond=0)
    if operation['reservation_micros'] and (operation['month'] != _month() or operation['created'] < day.astimezone(timezone.utc).isoformat()):
        raise BudgetExceeded('Денежный резерв относится к предыдущему бюджетному периоду; перед новой отправкой нужна сверка и новый план выпуска.')


def recheck_authority(db, operation, authority):
    """An old reservation cannot override revoked current paid permission/caps."""
    from .cloud import _money, _month, BudgetExceeded
    channel = (authority or {}).get('channels',{}).get(operation['channel_id'])
    if not channel:
        raise ProviderError('Текущие разрешения канала общего аккаунта недоступны; новый запрос не отправлен.')
    if operation['reservation_micros'] and not authority['paid_approved']:
        raise ProviderError('Разрешение платных операций workspace отозвано; новый запрос не отправлен.')
    now = datetime.now(timezone.utc)
    local = now.astimezone(ZoneInfo(channel['timezone']))
    day = local.replace(hour=0,minute=0,second=0,microsecond=0)
    # A wait can cross a budget boundary. Preserve the original financial row;
    # never silently move a prior-period reservation into fresh spending room.
    assert_current_period(operation,channel['timezone'])
    workspace = db.execute("SELECT value FROM settings WHERE key='monthly_limit_micros'").fetchone()[0]
    used = db.execute('SELECT COALESCE(SUM(COALESCE(confirmed_micros,reservation_micros)),0) FROM operations WHERE month=?', (_month(),)).fetchone()[0]
    if used > min(workspace,_money(authority['monthly_limit_usd'])):
        raise BudgetExceeded('Месячный лимит workspace снижен ниже сохранённых обязательств; новый запрос не отправлен.')
    saved = db.execute('SELECT daily_micros,monthly_micros FROM channel_limits WHERE channel_id=?', (operation['channel_id'],)).fetchone()
    for boundary,key,column in ((day,'daily_limit_usd','daily_micros'),(day.replace(day=1),'monthly_limit_usd','monthly_micros')):
        total = db.execute('SELECT COALESCE(SUM(COALESCE(confirmed_micros,reservation_micros)),0) FROM operations WHERE channel_id=? AND created>=?', (operation['channel_id'],boundary.astimezone(timezone.utc).isoformat())).fetchone()[0]
        cap = min(_money(channel[key]),saved[column]) if saved else _money(channel[key])
        if total > cap:
            raise BudgetExceeded('Денежный лимит канала снижен ниже сохранённых обязательств; новый запрос не отправлен.')
    # Branding/course research has its own approved setup cap. The original
    # job-level reservation remains; do not reinterpret it as a rendered video.
    from .cost_attribution import is_setup_operation
    if not is_setup_operation(operation):
        job = db.execute('SELECT COALESCE(SUM(COALESCE(confirmed_micros,reservation_micros)),0) FROM operations WHERE job_id=?', (operation['job_id'],)).fetchone()[0]
        if job > _money(channel['hard_per_video_usd']):
            raise BudgetExceeded('Лимит выпуска снижен ниже сохранённых обязательств; новый запрос не отправлен.')


def admit(db, operation, directory):
    """Atomically consume attempt quota immediately before changing to submitting."""
    account_id, revision = operation['billing_account_id'], operation['billing_policy_revision']
    policies = policies_for(db,account_id,revision)
    assert_api_access(policies)
    if _rates_for(policies,operation['model']):
        saved=db.execute('SELECT document FROM billing_reservation_tariffs WHERE operation_id=?',(operation['operation_id'],)).fetchone()
        reservation_tariff(directory,policies,operation['model'],json.loads(saved[0]) if saved else None)
    limits = {}
    for key in AccountRequestLimits.model_fields:
        known = [policy['request_limits'][key] for policy in policies if policy['request_limits'][key] is not None]
        limits[key] = min(known) if known else None
    now = time.time()
    # Already sent legacy rows cannot be retrospectively assigned to an
    # account. Conservatively include relevant channels' active/recent work
    # after a plan is applied, without rewriting that financial identity.
    legacy=db.execute('SELECT o.* FROM operations o JOIN billing_legacy_associations a ON a.operation_id=o.operation_id WHERE a.account_id=? AND o.billing_account_id IS NULL', (account_id,)).fetchall()
    if limits['max_parallel'] is not None:
        active = db.execute("SELECT COUNT(*) FROM operations WHERE billing_account_id=? AND status IN ('submitting','submitted','running','outcome_unknown')", (account_id,)).fetchone()[0]
        active += sum(row['status'] in {'submitting','submitted','running','outcome_unknown'} for row in legacy)
        if active >= limits['max_parallel']:
            raise ProviderDeferred('Общий аккаунт: ожидание свободного слота. Неизвестные исходы требуют сверки.', now+5)
    if limits['requests_per_minute'] is not None:
        recent = db.execute('SELECT submitted_at FROM billing_submission_attempts WHERE account_id=? AND submitted_at>? ORDER BY submitted_at', (account_id,now-60)).fetchall()
        recent_times=[row[0] for row in recent]+[datetime.fromisoformat(row['updated']).timestamp() for row in legacy if datetime.fromisoformat(row['updated']).timestamp()>now-60]
        if len(recent_times) >= limits['requests_per_minute']:
            raise ProviderDeferred('Общий аккаунт: ожидание минутного лимита запросов.', min(recent_times)+60)
    db.execute('INSERT INTO billing_submission_attempts(operation_id,account_id,policy_revision,submitted_at) VALUES(?,?,?,?)',
               (operation['operation_id'],account_id,revision,now))
