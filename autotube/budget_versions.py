"""Saved forecast progression and local consent proofs, never billing settlement."""
from __future__ import annotations

from contextlib import closing
from copy import deepcopy
from datetime import date, datetime
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import sqlite3
from zoneinfo import ZoneInfo

from studio.providers import ProviderError


def digest(value):
    return hashlib.sha256(json.dumps(value,sort_keys=True,separators=(',',':'),ensure_ascii=False,allow_nan=False).encode()).hexdigest()


def config_revision(db):
    row=db.execute("SELECT value FROM settings WHERE key='config'").fetchone()
    if row is None:raise ProviderError('Конфигурация бюджета планировщика недоступна.')
    courses=[tuple(row) for row in db.execute('SELECT channel,course_id FROM course_active ORDER BY channel')]
    return digest({'config':json.loads(row[0]),'courses':courses})


def pricing_revision(directory,ledger=None):
    from studio.providers import model_catalog
    def quotes(db):
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='model_tariffs'").fetchone():return []
        return [tuple(row) for row in db.execute('SELECT model,quote_json FROM model_tariffs ORDER BY model')]
    path=Path(directory)/'provider-ledger.sqlite3'
    if ledger is not None:rows=quotes(ledger)
    elif path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=30)) as db:rows=quotes(db)
    else:rows=[]
    return digest({'catalog':model_catalog(),'reviewed_quotes':rows})


def project_saved(record,month,*,data_dir):
    """Advance one immutable, complete shared-account cohort to target opening."""
    from studio.budget import project_budget
    saved=deepcopy(record['scenario'])
    beginning=date.fromisoformat(saved['month']+'-01');target=date.fromisoformat(month+'-01')
    distance=(target.year-beginning.year)*12+target.month-beginning.month
    if not 0<=distance<24:
        raise ValueError('Сохранённая смета допускает последовательный прогноз от исходного месяца на 24 месяца; выберите новую версию для другого периода.')
    proof={'basis':'sequential_forecast_not_provider_settlement','scenario_id':record['id'],
        'source_sha256':digest(saved),'origin_month':saved['month'],'target_month':month,
        'prior_months':distance,'complete':True,'provider_balance_confirmed':False,
        'source_balance_mutated':False,'limitations':[
            'Предыдущие месяцы рассчитаны по сохранённому сценарию и текущему каталогу цен; это не фактические расходы.',
            'Остатки после первого месяца прогнозные. Денежные резервы исполнения не уменьшаются.']}
    if not distance:return saved,proof
    unknown_annual=[p['account_id'] for p in saved.get('accounts',[]) if p.get('annual_upfront_usd') is not None and not p.get('annual_payment_due')]
    if unknown_annual:raise ValueError('Неизвестна дата следующей годовой предоплаты: '+', '.join(unknown_annual))
    chain=project_budget(saved,data_dir=data_dir,months=distance)
    if not chain['complete']:
        raise ValueError('Последовательный бюджет неизвестен: '+'; '.join(chain['blockers']))
    projected=chain['projected_next_scenario']
    for plan in projected['accounts']:
        if plan.get('annual_upfront_usd') is not None:plan['annual_payment_due']=distance%12==0
    proof['prior_forecast_sha256']=digest([{'month':r['month'],'accounts':r['accounts'],'total':r['total']} for r in chain['months']])
    return projected,proof


SCOPE_KEYS={'api':'monthly_usd','operating':'operational_monthly_usd','payments':'cash_payment_monthly_usd'}


def consent_status(channel,report,baseline=None):
    baseline=baseline if baseline is not None else channel.budget.baseline
    scope=channel.budget.limit_scope
    current=report['baseline'].get(SCOPE_KEYS[scope])
    reasons=[]
    accepted=None;permitted=None
    if not baseline:reasons.append('Не принята исходная смета регулярного производства.')
    else:
        accepted_scope=baseline.get('accepted_scope','api')
        if accepted_scope!=scope:reasons.append('Выбран другой вид бюджета; нужна явно принятая смета этого вида.')
        else:accepted=baseline.get('accepted_amount_usd',baseline.get(SCOPE_KEYS[scope]))
        if accepted is None:reasons.append('Принятый предел выбранного вида расходов неизвестен.')
        else:permitted=Decimal(str(accepted))*(1+Decimal(str(channel.budget.allowed_variance_pct))/100)
    if current is None or not report['baseline']['prices_known']:reasons.append('Текущий прогноз содержит неизвестные цены или условия аккаунта.')
    elif permitted is not None and Decimal(str(current))>permitted:reasons.append('Текущий прогноз превышает принятую сумму и разрешённое отклонение; новый месяц не расширяет разрешение.')
    own=next(row for row in report['forecast']['channels'] if row['channel_id']==channel.id)
    if not own['within_budget']:reasons.append('Превышен действующий месячный лимит канала выбранного вида.')
    if not report['forecast']['workspace_within_limit']:reasons.append('Превышен общий денежный лимит рабочего пространства.')
    return {'scope':scope,'accepted_usd':accepted,'permitted_usd':float(permitted) if permitted is not None else None,
        'current_usd':current,'within_allowed_range':not reasons,'reasons':reasons,
        'baseline_hash':baseline.get('forecast_hash') if baseline else None,
        'original_baseline_hash':baseline.get('original_forecast_hash',baseline.get('forecast_hash')) if baseline else None}


def assert_first_reservation(directory,ledger,*,job_id,channel_id,operation_id=None):
    """Recheck the frozen quote immediately before first reserve/submit.

    These databases do not share a transaction. A completed first submission
    marks already-started work; its frozen course survives later edits, while
    the ordinary ledger still enforces current permission and monetary caps.
    """
    if not channel_id:return
    directory=Path(directory);path=directory/'autotube'/'state.sqlite3'
    if not path.exists():return
    with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=30)) as db:
        db.row_factory=sqlite3.Row
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='episodes'").fetchone():return
        episode_id=job_id.removeprefix('autotube:') if job_id.startswith('autotube:') else None
        episode=db.execute('SELECT id,config FROM episodes WHERE channel=? AND (id=? OR job_id=?)',(channel_id,episode_id,job_id)).fetchone()
        # A worker can start after enqueue commits but before AutoTube stores
        # the returned job ID. The durable external ID closes that handoff gap.
        jobs=directory/'studio.sqlite3'
        if episode is None and jobs.exists():
            with closing(sqlite3.connect(jobs.resolve().as_uri()+'?mode=ro',uri=True,timeout=30)) as studio:
                if studio.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='jobs'").fetchone():
                    job=studio.execute('SELECT external_id FROM jobs WHERE id=?',(job_id,)).fetchone()
                    if job and job[0] and job[0].startswith('autotube:'):
                        episode=db.execute('SELECT id,config FROM episodes WHERE channel=? AND id=?',(channel_id,job[0][len('autotube:'):])).fetchone()
                        if episode is None:raise ProviderError('Снимок бюджета связанного выпуска недоступен; новый запрос запрещён.')
        if not episode:return
        frozen=json.loads(episode['config'])
        if frozen.get('publish_policy')!='scheduled':return
        aliases=(job_id,'autotube:'+episode['id'])
        started=ledger.execute("SELECT 1 FROM operations WHERE job_id IN (?,?) AND COALESCE(confirmed_micros,reservation_micros)>0 AND status NOT IN ('reserved','batch_reserved','batch_released') AND (? IS NULL OR operation_id!=?) LIMIT 1",(*aliases,operation_id,operation_id)).fetchone()
        if started:return
        proof=frozen.get('budget_version')
        if not proof:raise ProviderError('Запланированный выпуск не имеет проверенной версии бюджета; обновите прогноз перед новой платной операцией.')
        if proof.get('config_revision')!=config_revision(db):raise ProviderError('Настройки изменились после проверки бюджета выпуска; новая платная операция приостановлена до повторной проверки.')
        if proof.get('pricing_revision')!=pricing_revision(directory,ledger):raise ProviderError('Тариф изменился после проверки бюджета выпуска; новый запрос требует повторного расчёта.')
        if proof.get('month')!=datetime.now(ZoneInfo(proof['timezone'])).strftime('%Y-%m'):
            raise ProviderError('Наступил другой бюджетный месяц; требуется повторная проверка прогноза перед первой платной операцией.')
        if not proof.get('consent',{}).get('within_allowed_range'):raise ProviderError('Прогноз выпуска не укладывается в принятую смету.')
