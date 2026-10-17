"""Official Gemini Developer REST text adapter with explicit project policy.

No SDK environment auto-discovery, key rotation, paid fallback or tools. Tier and
price attestations describe the selected project/model; an API key cannot prove
billing status. Durable quotas are conservative local limits, not provider quota.
"""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
from decimal import Decimal
import hashlib
import json
import os
from pathlib import Path
import random
import re
import sqlite3
import time
from typing import Literal

import httpx
from pydantic import BaseModel, ConfigDict, Field, field_validator

from studio.providers import ProviderError, ProviderDeferred, MissingKey, _secure_keyring

ENDPOINT = "https://generativelanguage.googleapis.com/v1beta/models/"
PRICING_SOURCE = "https://ai.google.dev/gemini-api/docs/pricing"


class GeminiTextConfig(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False, validate_assignment=True)
    profile_id: str = Field("default", pattern=r"^[A-Za-z0-9_-]{1,64}$")
    key_env: str = Field("GEMINI_API_KEY", pattern=r"^[A-Z][A-Z0-9_]{1,100}$")
    project_id: str = Field("", max_length=100)
    model: str = Field("", max_length=150)
    spend_policy: Literal["free_only", "free_first", "paid_allowed"] = "free_only"
    billing_tier: Literal["unknown", "free", "paid"] = "unknown"
    tier_confirmed_at: str = ""
    tier_source: str = "https://aistudio.google.com/"
    model_free_tier_confirmed: bool = False
    price_confirmed_at: str = ""
    price_source: str = PRICING_SOURCE
    input_usd_per_million: float | None = Field(None, ge=0, le=1000)
    output_usd_per_million: float | None = Field(None, ge=0, le=1000)
    paid_fallback_approved: bool = False
    data_use_accepted: bool = False
    max_output_tokens: int = Field(8192, ge=128, le=32768)
    input_token_limit: int | None = Field(None, ge=1, le=1048576, strict=True)
    thinking_budget: int | None = Field(None, ge=0, le=32768, strict=True)
    count_tokens_reservation_usd: float | None = Field(None, ge=0, le=100)
    count_tokens_price_confirmed_at: str = ""
    count_tokens_price_source: str = PRICING_SOURCE
    requests_per_minute: int = Field(5, ge=1, le=10000)
    max_parallel: int = Field(1, ge=1, le=16)
    timeout_seconds: int = Field(120, ge=5, le=600)

    @field_validator("model")
    @classmethod
    def model_id(cls, value):
        if value and not re.fullmatch(r"gemini-[A-Za-z0-9._-]+", value):
            raise ValueError("Enter an exact Gemini text model ID, without an endpoint or credentials.")
        return value

    @field_validator("project_id")
    @classmethod
    def project(cls, value):
        if re.search(r"AIza[0-9A-Za-z_-]{35}", value):
            raise ValueError("This looks like a Google API key. Use the protected credential setting, not project_id.")
        if value and not re.fullmatch(r"[A-Za-z0-9_.:-]{1,100}", value):
            raise ValueError("Use a stable Google project ID or number, not a key.")
        return value


def _recent(value: str) -> bool:
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
        if parsed.tzinfo is None:
            parsed = parsed.replace(tzinfo=timezone.utc)
        return 0 <= (datetime.now(timezone.utc) - parsed).total_seconds() <= 30 * 86400
    except (ValueError, TypeError):
        return False


def selected_key(config: GeminiTextConfig) -> str | None:
    """Resolve the explicit variable/profile without implicit SDK key precedence."""
    value = os.environ.get(config.key_env, "").strip()
    if value:
        return value
    backend = _secure_keyring()
    if backend:
        try:
            value = backend.get_password("Felinema", "gemini:" + config.profile_id)
            if not value and config.profile_id == "default" and config.key_env == "GEMINI_API_KEY":
                value = backend.get_password("Felinema", "gemini")
            return value
        except Exception:
            pass
    return None


def gemini_preflight(config: GeminiTextConfig, *, check_key: bool = True, paid_approved: bool = False) -> list[str]:
    errors = []
    if not config.project_id or not config.model:
        errors.append("Gemini: укажите точный ID модели и общий Google project ID для учёта квоты.")
    if check_key and not selected_key(config):
        errors.append("Gemini: отсутствует выбранный credential profile / переменная " + config.key_env + ".")
    if config.billing_tier == "unknown" or not _recent(config.tier_confirmed_at) or config.tier_source not in {"https://aistudio.google.com/", "https://ai.google.dev/gemini-api/docs/billing"}:
        errors.append("Gemini: подтвердите тариф выбранного проекта в AI Studio; ключ сам по себе не подтверждает Free Tier (сверка до 30 дней).")
    if not _recent(config.price_confirmed_at) or config.price_source != PRICING_SOURCE:
        errors.append("Gemini: сверьте модель и тариф с официальным прайсом, сохранив дату проверки (до 30 дней).")
    if not config.data_use_accepted:
        errors.append("Gemini: подтвердите допустимость передачи материала и условия обработки данных выбранного тарифа.")
    if config.billing_tier == "free":
        if not config.model_free_tier_confirmed:
            errors.append("Gemini: бесплатность выбранной текстовой модели не подтверждена.")
    elif config.billing_tier == "paid":
        if config.spend_policy == "free_only":
            errors.append("Gemini: политика «Только бесплатно» запрещает платный проект, даже при общем бюджете.")
        if config.spend_policy == "free_first" and not config.paid_fallback_approved:
            errors.append("Gemini: «Сначала бесплатно» требует отдельного разрешения платного варианта.")
        if not paid_approved:
            errors.append("Gemini: платные операции этого выпуска не разрешены.")
        if config.input_usd_per_million is None or config.output_usd_per_million is None or config.output_usd_per_million <= 0:
            errors.append("Gemini: укажите проверенные входной/выходной тарифы конкретной модели.")
    return errors


def gemini_estimate(config: GeminiTextConfig, *, calls: int, input_characters: int, paid_approved: bool = False) -> dict:
    # A quote never authorizes an operation. Execution preflight still requires
    # the distinct paid approval; displaying a known price must not require it.
    errors = gemini_preflight(config, check_key=False, paid_approved=True)
    free = config.billing_tier == "free" and not errors
    parts = []
    if not free:
        from .gemini_tokens import token_policy_errors, components
        errors += token_policy_errors(config)
        if not errors:
            parts = components(config, calls=calls)
    amount = 0. if free else float(sum((Decimal(str(p['estimated_usd'])) for p in parts), Decimal(0))) if not errors else None
    return {"estimated_usd": amount, "price_status": "user_confirmed_free_tier" if free else "user_confirmed_paid_tariff" if not errors else "unverified",
            "input_token_range": {"lower": 0, "expected": None, "conservative": config.input_token_limit},
            "components": parts, "estimate_method": "configured_input_ceiling_before_count_tokens" if parts else "project_tier",
            "model": config.model, "source": config.price_source, "checked_at": config.price_confirmed_at,
            "project_tier_source": config.tier_source, "project_tier_checked_at": config.tier_confirmed_at,
            "errors": errors, "provider_quota_remaining": None}


def project_limit_status(config: GeminiTextConfig, data_dir=None) -> dict:
    """Read local project policy without creating/updating a queue or contacting Google."""
    stored = None
    path = Path(data_dir) / "gemini-text.sqlite3" if data_dir is not None else None
    if path is not None and path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            columns={row[1] for row in db.execute('PRAGMA table_info(projects)')}
            extras=',revision,explicit_policy' if 'revision' in columns else ',0,0'
            stored = db.execute("SELECT rpm,parallel,blocked_until"+extras+" FROM projects WHERE project=?", (config.project_id,)).fetchone()
    return {"project_id": config.project_id, "persisted": stored is not None,
            "effective_requests_per_minute": stored[0] if stored else None,
            "effective_max_parallel": stored[1] if stored else None,
            "blocked_until": stored[2] if stored else 0,
            "requested_requests_per_minute": config.requests_per_minute,
            "requested_max_parallel": config.max_parallel,
            "next_requests_per_minute": min(stored[0], config.requests_per_minute) if stored else config.requests_per_minute,
            "next_max_parallel": min(stored[1], config.max_parallel) if stored else config.max_parallel,
            "revision":stored[3] if stored else 0,
            "policy": "explicit_project_policy" if stored and stored[4] else "persisted_conservative_minimum",
            "increase_supported": True,
            "provider_quota_remaining": None}


def _queue_schema(db):
    db.executescript("""
        CREATE TABLE IF NOT EXISTS projects(project TEXT PRIMARY KEY, rpm INTEGER NOT NULL, parallel INTEGER NOT NULL, blocked_until REAL NOT NULL DEFAULT 0, revision INTEGER NOT NULL DEFAULT 0, explicit_policy INTEGER NOT NULL DEFAULT 0);
        CREATE TABLE IF NOT EXISTS requests(digest TEXT PRIMARY KEY, project TEXT NOT NULL, model TEXT NOT NULL, stage TEXT NOT NULL, state TEXT NOT NULL, started REAL NOT NULL, retry_at REAL NOT NULL DEFAULT 0, text TEXT, details TEXT, deadline REAL NOT NULL DEFAULT 0);
        CREATE INDEX IF NOT EXISTS project_request_time ON requests(project,started);
        CREATE TABLE IF NOT EXISTS attempts(project TEXT NOT NULL, started REAL NOT NULL);
        CREATE INDEX IF NOT EXISTS project_attempt_time ON attempts(project,started);
        CREATE TABLE IF NOT EXISTS policy_changes(project TEXT NOT NULL, revision INTEGER NOT NULL, changed REAL NOT NULL, previous TEXT NOT NULL, policy TEXT NOT NULL, PRIMARY KEY(project,revision));
    """)
    # Serialize schema upgrades with both claims and explicit policy updates.
    db.execute('BEGIN IMMEDIATE')
    columns={row[1] for row in db.execute('PRAGMA table_info(projects)')}
    for column in ('revision','explicit_policy'):
        if column not in columns:db.execute('ALTER TABLE projects ADD COLUMN '+column+' INTEGER NOT NULL DEFAULT 0')
    columns={row[1] for row in db.execute('PRAGMA table_info(requests)')}
    if 'deadline' not in columns:
        db.execute('ALTER TABLE requests ADD COLUMN deadline REAL NOT NULL DEFAULT 0')
        # Old requests lack their originating timeout; use the largest supported
        # timeout plus grace, never a new profile's shorter timeout.
        db.execute('UPDATE requests SET deadline=started+660 WHERE deadline=0')
    if 'attempt_id' not in columns:
        db.execute('ALTER TABLE requests ADD COLUMN attempt_id INTEGER')


def update_project_limits(data_dir,*,project_id,requests_per_minute,max_parallel,expected_revision,confirm=False):
    """Explicit local queue policy; never resets provider cooldown or usage."""
    if confirm is not True:raise ValueError('Подтвердите изменение общей локальной политики этого Google-проекта')
    config=GeminiTextConfig(project_id=project_id,requests_per_minute=requests_per_minute,max_parallel=max_parallel)
    if not config.project_id:raise ValueError('Укажите Google project ID')
    if type(expected_revision) is not int or expected_revision<0:raise ValueError('Нужна текущая версия общей политики')
    path=Path(data_dir)/'gemini-text.sqlite3';path.parent.mkdir(parents=True,exist_ok=True)
    with closing(sqlite3.connect(path,timeout=30)) as db:
        db.row_factory=sqlite3.Row
        try:
            _queue_schema(db)
            row=db.execute('SELECT * FROM projects WHERE project=?',(config.project_id,)).fetchone()
            revision=row['revision'] if row else 0
            if revision!=expected_revision:raise ValueError('Общая политика изменилась; перечитайте текущие пределы перед сохранением')
            active=db.execute("SELECT count(*) FROM requests WHERE project=? AND state='running' AND deadline>?",(config.project_id,time.time())).fetchone()[0]
            if active:raise ValueError('Дождитесь завершения текущих запросов этого проекта перед изменением общей политики')
            previous={'requests_per_minute':row['rpm'],'max_parallel':row['parallel'],'explicit':bool(row['explicit_policy'])} if row else {}
            policy={'requests_per_minute':config.requests_per_minute,'max_parallel':config.max_parallel}
            db.execute('INSERT INTO projects(project,rpm,parallel,revision,explicit_policy) VALUES(?,?,?,?,1) ON CONFLICT(project) DO UPDATE SET rpm=excluded.rpm,parallel=excluded.parallel,revision=excluded.revision,explicit_policy=1',
                (config.project_id,config.requests_per_minute,config.max_parallel,revision+1))
            db.execute('INSERT INTO policy_changes VALUES(?,?,?,?,?)',(config.project_id,revision+1,time.time(),json.dumps(previous),json.dumps(policy)))
            db.commit()
        except Exception:
            db.rollback();raise
    return project_limit_status(config,data_dir)


def _usage_counters(value) -> dict:
    """Persist documented numeric counters only, never arbitrary provider metadata."""
    if not isinstance(value, dict):
        return {}
    allowed = {"promptTokenCount", "candidatesTokenCount", "totalTokenCount", "cachedContentTokenCount",
               "thoughtsTokenCount", "toolUsePromptTokenCount"}
    return {key: count for key, count in value.items()
            if key in allowed and type(count) is int and 0 <= count <= 2**63 - 1}


class GeminiDeferred(ProviderDeferred):
    def __init__(self, message: str, retry_at: float):
        self.retry_at = retry_at
        super().__init__(message + " Стадия сохранена; повтор допустим после " + datetime.fromtimestamp(retry_at, timezone.utc).isoformat(), retry_at)


class GeminiTextClient:
    def __init__(self, config: GeminiTextConfig, ctx, *, transport=None, budget_usd: float = 0, paid_approved: bool = False):
        self.config, self.ctx = config, ctx
        self.budget_usd, self.paid_approved = budget_usd, paid_approved
        self.path = Path(ctx.data_dir) / "gemini-text.sqlite3"
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.client = httpx.Client(transport=transport, timeout=config.timeout_seconds, follow_redirects=False)
        with self.db() as db:
            _queue_schema(db)
            # A second channel/key must not expand a shared project's local cap.
            db.execute("INSERT INTO projects(project,rpm,parallel) VALUES(?,?,?) ON CONFLICT(project) DO UPDATE SET revision=revision+CASE WHEN explicit_policy=0 AND (excluded.rpm<rpm OR excluded.parallel<parallel) THEN 1 ELSE 0 END,rpm=CASE WHEN explicit_policy=1 THEN rpm ELSE min(rpm,excluded.rpm) END,parallel=CASE WHEN explicit_policy=1 THEN parallel ELSE min(parallel,excluded.parallel) END",
                       (config.project_id, config.requests_per_minute, config.max_parallel))

    @contextmanager
    def db(self):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            yield db
            db.commit()
        except Exception:
            db.rollback()
            raise
        finally:
            db.close()

    def close(self):
        self.client.close()

    def _update(self, digest, state, *, retry_at=0, text=None, details=None):
        with self.db() as db:
            db.execute("UPDATE requests SET state=?,retry_at=?,text=?,details=? WHERE digest=?", (state, retry_at, text, json.dumps(details or {}), digest))

    def _unsubmitted(self, digest, state, lease, *, retry_at=0):
        # The project claim precedes the shared-account/money gate. A denial
        # before HTTP must not spend project request quota or leave a live slot.
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            db.execute('DELETE FROM attempts WHERE rowid=? AND project=? AND started=?', (lease[0],self.config.project_id,lease[1]))
            db.execute("UPDATE requests SET state=?,retry_at=?,deadline=0,attempt_id=NULL WHERE digest=? AND state='running' AND attempt_id=? AND started=?", (state,retry_at,digest,*lease))

    def _claim(self, digest, stage, *, with_lease=False):
        now = time.time()
        with self.db() as db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT * FROM requests WHERE digest=?", (digest,)).fetchone()
            if previous and previous["state"] == "complete":
                return (previous['text'],None) if with_lease else previous['text']
            if previous and previous["state"] in {"incomplete", "blocked", "outcome_unknown"}:
                raise ProviderError("Gemini: предыдущий ответ неполон/заблокирован или его результат неизвестен; автоматическая повторная отправка запрещена.")
            policy = db.execute("SELECT * FROM projects WHERE project=?", (self.config.project_id,)).fetchone()
            due = max(policy["blocked_until"], previous["retry_at"] if previous else 0)
            running = db.execute("SELECT COUNT(*) FROM requests WHERE project=? AND (state='outcome_unknown' OR (state='running' AND (deadline>? OR ?)))", (self.config.project_id, now, self.config.billing_tier=='paid')).fetchone()[0]
            recent = db.execute("SELECT started FROM attempts WHERE project=? AND started>? ORDER BY started", (self.config.project_id, now - 60)).fetchall()
            if previous and previous["state"] == "running":
                if previous['deadline'] > now:
                    due = max(due, previous['deadline'])
                elif self.config.billing_tier == "paid":
                    raise ProviderError("Gemini: исход прерванного платного запроса неизвестен; повтор заблокирован.")
            if running >= min(policy["parallel"],self.config.max_parallel):
                due = max(due, now + 5)
            if len(recent) >= min(policy["rpm"],self.config.requests_per_minute):
                due = max(due, recent[0]["started"] + 60)
            if due > now:
                raise GeminiDeferred("Gemini: ожидание общей квоты/очереди проекта.", due)
            db.execute("INSERT INTO requests(digest,project,model,stage,state,started,retry_at,text,details,deadline) VALUES(?,?,?,?,?,?,0,NULL,NULL,?) ON CONFLICT(digest) DO UPDATE SET state='running',started=excluded.started,retry_at=0,deadline=excluded.deadline", (digest, self.config.project_id, self.config.model, stage, "running", now,now+self.config.timeout_seconds+60))
            attempt = db.execute("INSERT INTO attempts VALUES(?,?)", (self.config.project_id, now))
            db.execute('UPDATE requests SET attempt_id=? WHERE digest=?', (attempt.lastrowid,digest))
            db.execute("DELETE FROM attempts WHERE started<?", (now - 86400,))
        return (None,(attempt.lastrowid,now)) if with_lease else None

    def _previous(self, digest):
        # Read before tokenization: never spend on a completed/uncertain old
        # generation merely because a newly configured thinking cap changes JSON.
        with self.db() as db:
            row = db.execute('SELECT * FROM requests WHERE digest=?', (digest,)).fetchone()
        if not row:
            return None
        if row['state'] == 'complete':
            return row['text']
        if row['state'] in {'incomplete', 'blocked', 'outcome_unknown'} or (row['state']=='running' and self.config.billing_tier=='paid' and row['deadline']<=time.time()):
            raise ProviderError('Gemini: исход прежней операции неизвестен/неполон; новая tokenization или генерация без сверки запрещена.')
        if row['state']=='running':
            raise GeminiDeferred('Gemini: прежний запрос ещё выполняется.', row['deadline'])
        return None

    def generate_text(self, prompt, model=None, *, stage="script", scene_id=None, json_mode=True, max_output_tokens=None):
        errors = gemini_preflight(self.config, paid_approved=self.paid_approved)
        if errors:
            raise ProviderError(" ".join(errors))
        self.ctx.check_cancel()
        tokens = min(max_output_tokens or self.config.max_output_tokens, self.config.max_output_tokens)
        payload = {"contents": [{"role": "user", "parts": [{"text": prompt}]}], "generationConfig": {"maxOutputTokens": tokens}}
        if json_mode:
            payload["generationConfig"]["responseMimeType"] = "application/json"
        def identity(body):
            return hashlib.sha256(json.dumps({"project": self.config.project_id, "model": self.config.model, "payload": body, "stage": stage}, sort_keys=True).encode()).hexdigest()
        digest = identity(payload)
        cached = self._previous(digest)
        if cached is not None:
            return cached
        paid = self.config.billing_tier == 'paid'
        amount, basis = 0, None
        if paid:
            from .gemini_tokens import token_policy_errors, pricing_basis
            errors = token_policy_errors(self.config)
            if errors:
                raise ProviderError(' '.join(errors))
            payload['generationConfig']['thinkingConfig'] = {'thinkingBudget': self.config.thinking_budget}
            digest = identity(payload)
            cached = self._previous(digest)
            if cached is not None:
                return cached
            # Official CountTokensRequest alternative: full GenerateContentRequest,
            # not a contents-only approximation. No credential enters the hash.
            full = {'model': 'models/'+self.config.model, **payload}
            count_payload = {'generateContentRequest': full}
            request_sha = hashlib.sha256(json.dumps(full,sort_keys=True,separators=(',',':')).encode()).hexdigest()
            count_digest = hashlib.sha256(json.dumps({'project':self.config.project_id,'full_request':full,'method':'countTokens'},sort_keys=True).encode()).hexdigest()
            from studio.account_admission import explicit_reservation_basis
            count_model = self.config.model+':countTokens'
            receipt = json.loads(self._execute_request(count_payload,count_digest,stage+':count_tokens',scene_id,
                self.config.count_tokens_reservation_usd,
                explicit_reservation_basis(count_model,self.config.count_tokens_reservation_usd,'User-reviewed CountTokens allowance; not proof of free tokenization'),
                method='countTokens', operation_model=count_model, json_mode=True))
            from studio.cloud import BudgetLedger
            count_op=BudgetLedger(Path(self.ctx.data_dir)).get('gemini:'+count_digest)
            saved_result=json.loads(count_op['response_json']) if count_op and count_op['status']=='succeeded' and count_op['response_json'] else None
            if (receipt.get('request_sha256')!=request_sha or type(receipt.get('total_tokens')) is not int or receipt['total_tokens']<0
                    or not saved_result or json.loads(saved_result['text'])!=receipt):
                raise ProviderError('Gemini: token preflight cache повреждён; автоматический пересчёт и генерация запрещены.')
            if receipt['total_tokens'] > self.config.input_token_limit:
                raise ProviderError('Gemini: полный запрос превышает проверенный входной token limit; генерация не отправлена.')
            basis = pricing_basis(self.config,input_tokens=receipt['total_tokens'],output_tokens=tokens,
                                  request_sha256=request_sha,count_operation='gemini:'+count_digest)
            amount = sum(Decimal(str(p['quantity']))*Decimal(p['usd_per_unit']) for p in basis['components'])
        return self._execute_request(payload,digest,stage,scene_id,amount,basis,json_mode=json_mode)

    def _execute_request(self, payload, digest, stage, scene_id, amount, basis, *, method='generateContent', operation_model=None, json_mode=True):
        self.ctx.check_cancel()
        key = selected_key(self.config)
        if not key:
            raise MissingKey('Gemini credential profile unavailable.')
        cached, lease = self._claim(digest, stage, with_lease=True)
        if cached is not None:
            return cached
        from studio.cloud import BudgetLedger
        ledger = BudgetLedger(Path(self.ctx.data_dir))
        paid = self.config.billing_tier == "paid"
        from studio.account_admission import explicit_reservation_basis
        url = ENDPOINT + self.config.model + ":" + method
        try:
            op, _ = ledger.reserve(request_hash="gemini:" + digest, job_id=self.ctx.job_id, scene_id=scene_id, stage=stage, provider="gemini",
                                   model=operation_model or self.config.model, endpoint=url, amount_usd=amount, budget_usd=self.budget_usd,
                                   pricing_basis=basis or explicit_reservation_basis(self.config.model,amount,'Confirmed free project; not a paid token tariff'),
                                   monthly_limit_usd=(getattr(self.ctx, "execution_context", {}) or {}).get("workspace_monthly_limit_usd"),
                                   channel_id=getattr(self.ctx, "channel_id", None), channel_daily_limit_usd=getattr(self.ctx, "channel_daily_limit_usd", None),
                                   channel_monthly_limit_usd=getattr(self.ctx, "channel_monthly_limit_usd", None), channel_timezone=getattr(self.ctx, "channel_timezone", "UTC"))
            # reserve() returns immutable existing rows on retry. A new profile
            # must not attach a higher/current cost to that old smaller hold.
            from studio.cloud import _money
            if _money(amount)>op['reservation_micros']:
                raise ProviderError('Gemini: текущий тариф превышает сохранённый денежный резерв; требуется сверка, новый POST запрещён.')
            if basis and basis.get('basis')=='gemini_token_components':
                with ledger.connect() as db:
                    frozen=db.execute('SELECT document FROM billing_reservation_tariffs WHERE operation_id=?',(op['operation_id'],)).fetchone()
                original=json.loads(frozen[0]) if frozen else None
                # Renewing the same price attestation is allowed. Changing its
                # rates, quantities or full-request binding is not a migration.
                if original is None or {k:v for k,v in original.items() if k!='checked_at'}!={k:v for k,v in basis.items() if k!='checked_at'}:
                    raise ProviderError('Gemini: frozen token pricing basis отличается от нового плана; сверка обязательна до POST.')
        except Exception:
            self._unsubmitted(digest, "unsubmitted", lease)
            raise
        if op["status"] == "failed_confirmed" or (not paid and not op.get('billing_account_id') and op['status']=='outcome_unknown'):
            # The same reserved operation can resume after a confirmed 429.
            # Restore its positive reservation before submitting the paid retry.
            ledger.update(op["operation_id"], status="reserved", confirmed_micros=None)
        try:
            if not ledger.claim_submission(op['operation_id']):
                raise ProviderError('Gemini: операция уже отправлялась; новый POST без сверки запрещён.')
        except ProviderDeferred as exc:
            self._unsubmitted(digest,'waiting',lease,retry_at=exc.retry_at)
            raise
        except Exception:
            self._unsubmitted(digest,'unsubmitted',lease)
            raise
        try:
            response = self.client.post(url, headers={"x-goog-api-key": key}, json=payload)
        except httpx.HTTPError:
            retry_at = time.time() + 30 + random.uniform(0, 5)
            self._update(digest, "outcome_unknown" if paid else "waiting", retry_at=retry_at)
            ledger.update(op["operation_id"], status="outcome_unknown", diagnostic="Gemini transport outcome unknown")
            if paid:
                raise ProviderError("Gemini: исход платного запроса неизвестен; повторная оплата заблокирована.") from None
            raise GeminiDeferred("Gemini: временная транспортная ошибка бесплатного запроса.", retry_at) from None
        if response.status_code == 429 or (not paid and response.status_code in {500, 502, 503, 504}):
            delay = 30.
            try:
                delay = max(delay, float(response.headers.get("Retry-After", 0)))
                for item in response.json().get("error", {}).get("details", []):
                    if item.get("@type", "").endswith("google.rpc.RetryInfo"):
                        delay = max(delay, float(item.get("retryDelay", "0s").removesuffix("s")))
            except (ValueError, TypeError):
                pass
            retry_at = time.time() + min(86400, delay) + random.uniform(0, 5)
            self._update(digest, "waiting", retry_at=retry_at)
            with self.db() as db:
                db.execute("UPDATE projects SET blocked_until=max(blocked_until,?) WHERE project=?", (retry_at, self.config.project_id))
            ledger.update(op["operation_id"], status="failed_confirmed", confirmed_micros=None if paid else 0, diagnostic="Gemini quota/temporary HTTP " + str(response.status_code))
            raise GeminiDeferred("Gemini: квота/временная недоступность; платной подмены нет.", retry_at)
        if response.status_code >= 400 or response.is_redirect:
            unknown = response.is_redirect or response.status_code >= 500
            self._update(digest, "outcome_unknown" if unknown else "blocked")
            ledger.update(op["operation_id"], status="outcome_unknown" if unknown else "failed_confirmed", diagnostic="Gemini HTTP " + str(response.status_code))
            raise ProviderError("Gemini: HTTP " + str(response.status_code) + "; исходный ответ не записан в журнал, чтобы защитить секреты.")
        try:
            if len(response.content) > 4 * 1024 * 1024:
                raise ValueError
            result = response.json()
            if method == 'countTokens':
                count = result['totalTokens']
                if type(count) is not int or not 0 <= count <= 2**31-1:
                    raise ValueError
                text = json.dumps({'total_tokens': count,'request_sha256':hashlib.sha256(json.dumps(payload['generateContentRequest'],sort_keys=True,separators=(',',':')).encode()).hexdigest()})
            else:
                candidate = result["candidates"][0]
                if candidate.get("finishReason") != "STOP":
                    raise ValueError
                text = "".join(part.get("text", "") for part in candidate["content"]["parts"] if not part.get("thought"))
                if not text.strip():
                    raise ValueError
                if json_mode:
                    json.loads(text)
                usage = _usage_counters(result.get('usageMetadata'))
                if basis and basis.get('basis')=='gemini_token_components':
                    raw_usage=result.get('usageMetadata')
                    allowed={'promptTokenCount','candidatesTokenCount','totalTokenCount','cachedContentTokenCount','thoughtsTokenCount','toolUsePromptTokenCount'}
                    invalid=[name for name in allowed if isinstance(raw_usage,dict) and name in raw_usage and name not in usage]
                    malformed=raw_usage is not None and not isinstance(raw_usage,dict)
                    bounds = {'promptTokenCount': basis['components'][0]['quantity'],
                              'cachedContentTokenCount':basis['components'][0]['quantity'],
                              'totalTokenCount':sum(part['quantity'] for part in basis['components']),
                              'candidatesTokenCount': basis['candidate_token_limit'], 'thoughtsTokenCount':basis['thinking_budget'],
                              'toolUsePromptTokenCount':0}
                    if malformed or invalid or any(usage.get(name,0)>bound for name,bound in bounds.items()):
                        self._update(digest,'outcome_unknown',details={'usage':usage,'invalid_usage_fields':sorted(invalid),'malformed_usage':malformed,'basis':basis,'reason':'provider_usage_contradicts_bounds'})
                        ledger.update(op['operation_id'],status='outcome_unknown',response_json=json.dumps({'usage':usage,'invalid_usage_fields':sorted(invalid),'malformed_usage':malformed,'basis':basis}),diagnostic='Gemini usage exceeded frozen token bounds; reconciliation required')
                        raise ProviderError('Gemini: usage превысил frozen token bounds; результат и резерв требуют сверки, повтор не отправляется.')
        except (ValueError, KeyError, IndexError, TypeError):
            self._update(digest, "incomplete")
            ledger.update(op["operation_id"], status="outcome_unknown", diagnostic="Gemini incomplete/invalid response; not accepted as a script")
            raise ProviderError("Gemini: ответ обрезан, заблокирован или некорректен; готовый сценарий не подтверждён.") from None
        text = text.replace(key, "[REDACTED]")
        details = {"provider": "gemini", "model": self.config.model, "project_id": self.config.project_id, "profile_id": self.config.profile_id,
                   "tier": self.config.billing_tier, "tier_confirmation_source": self.config.tier_source, "tier_confirmed_at": self.config.tier_confirmed_at,
                   "usage": _usage_counters(result.get("usageMetadata")), "method": method, "pricing_basis": basis,
                   "counted_input_tokens": result.get("totalTokens") if method=="countTokens" else None, "reserved_micros": op["reservation_micros"], "api_cost_usd": None if paid else 0,
                   "project_limits": project_limit_status(self.config, self.ctx.data_dir), "provider_quota_remaining": None}
        self._update(digest, "complete", text=text, details=details)
        update = {"status": "succeeded", "response_json": json.dumps({"text": text, "provenance": details}, ensure_ascii=False)}
        if not paid:
            update["confirmed_micros"] = 0
        ledger.update(op["operation_id"], **update)
        return text
