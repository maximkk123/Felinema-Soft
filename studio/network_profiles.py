"""Versioned per-channel transports. No process-wide proxy changes or fallback."""
from __future__ import annotations

from contextlib import contextmanager
from datetime import datetime, timezone
import ipaddress
import json
from pathlib import Path
import re
import socket
import sqlite3
import ssl
import time
from typing import Literal
import uuid

import httpx
from fastapi import APIRouter, Body
from pydantic import BaseModel, ConfigDict, Field, model_validator

from .paths import data_root
from .providers import _secure_keyring, ProviderError
from .store import Conflict, NotFound


IP_DIAGNOSTIC_ENDPOINT = "https://api.ipify.org?format=json"


class NetworkProfileError(ProviderError):
    """Safe local prerequisite failures, distinct from transport failures."""

    def __init__(self, category, message):
        super().__init__(message)
        self.category = category


def diagnostic_failure(exc):
    """Classify errors without returning exception URLs, headers or credentials.

    httpcore/httpx wrap the original socket/TLS errors. Inspect those causes
    instead of treating every failed connection as an unavailable proxy.
    An IP diagnostic's HTTP denial is not evidence of a YouTube sanction.
    """
    chain = []
    current = exc
    while current is not None and all(current is not item for item in chain):
        chain.append(current)
        current = current.__cause__ or current.__context__
    if isinstance(exc, NetworkProfileError):
        return exc.category, None
    for item in chain:
        if isinstance(item, (ssl.SSLError, ssl.CertificateError)):
            return "tls", None
        if isinstance(item, socket.gaierror):
            return "dns", None
    if any(isinstance(item, (httpx.TimeoutException, TimeoutError)) for item in chain):
        return "timeout", None
    if isinstance(exc, httpx.HTTPStatusError):
        status = exc.response.status_code
        category = {401: "endpoint_auth", 403: "endpoint_forbidden", 407: "proxy_auth", 429: "rate_limited"}.get(status, "endpoint_server_error" if status >= 500 else "http_error")
        return category, status
    if isinstance(exc, httpx.ProxyError):
        # CONNECT rejection has no Response object. The text is used only for
        # classification, never included in the report or exception URL.
        if re.search(r"\b407\b", str(exc)):
            return "proxy_auth", 407
        return "proxy_connection", None
    if any(isinstance(item, ConnectionRefusedError) for item in chain):
        return "connection_refused", None
    if isinstance(exc, (ValueError, KeyError, TypeError)):
        return "invalid_response", None
    return "connection_failed", None


_DIAGNOSTIC_MESSAGES = {
    "tls": "Проверка TLS не пройдена. Проверьте сертификат и доверенные центры сертификации; проверка сертификатов остаётся включённой.",
    "dns": "Не удалось разрешить имя сервера. Проверьте DNS и настройки выбранного сетевого профиля.",
    "timeout": "Соединение превысило время ожидания.",
    "proxy_auth": "Прокси отклонил авторизацию. Замените логин/пароль и повторите проверку.",
    "proxy_connection": "Прокси отклонил или не смог установить туннель к диагностическому серверу.",
    "connection_refused": "Сервер отказал в соединении. Проверьте адрес, порт и доступность прокси.",
    "endpoint_auth": "Диагностический сервер требует авторизацию. Токены канала ему не отправлялись.",
    "endpoint_forbidden": "Диагностический сервер вернул HTTP 403. Это не ответ YouTube и не подтверждение ограничения канала.",
    "rate_limited": "Диагностический сервер ограничил частоту запросов. Повторите проверку позже.",
    "endpoint_server_error": "Диагностический сервер сообщил об ошибке.",
    "http_error": "Диагностический сервер вернул неожиданный HTTP-статус.",
    "invalid_response": "Диагностический сервер не вернул корректный внешний IP.",
    "credential_store": "Защищённое хранилище учётных данных недоступно.",
    "credentials_missing": "Пароль выбранной версии прокси недоступен. Сохраните новый секрет и повторите проверку.",
    "profile_expired": "Срок действия сетевого профиля истёк.",
    "connection_failed": "Соединение не установлено. Проверьте настройки и доступность выбранного маршрута.",
}


class NetworkProfile(BaseModel):
    model_config = ConfigDict(extra="forbid", allow_inf_nan=False)
    label: str = Field(min_length=1, max_length=120)
    mode: Literal["direct", "proxy"] = "direct"
    scheme: Literal["http", "https", "socks5"] = "http"
    host: str = Field(default="", max_length=253)
    port: int = Field(default=8080, ge=1, le=65535)
    username: str | None = Field(default=None, max_length=512)
    password: str | None = Field(default=None, max_length=2048)
    required: bool = True
    dns: Literal["remote"] = "remote"
    scope: Literal["publishing"] = "publishing"
    monthly_cost_usd: float = Field(default=0, ge=0, le=100000)
    billing_account_id: str = Field(default="", max_length=120, pattern=r"^[A-Za-z0-9_-]*$")
    traffic_gb_per_video: float | None = Field(default=None, ge=0, le=1000)
    traffic_usd_per_gb: float | None = Field(default=None, ge=0, le=1000)
    traffic_limit_gb: float = Field(default=0, ge=0)
    expires_at: str = ""

    @model_validator(mode="after")
    def valid(self):
        self.label = self.label.strip()
        if not self.label:
            raise ValueError("Введите название сетевого профиля.")
        self.host = self.host.strip().strip("[]")
        if self.mode == "proxy":
            try:
                ipaddress.ip_address(self.host)
            except ValueError:
                if not re.fullmatch(r"(?=.{1,253}$)[A-Za-z0-9](?:[A-Za-z0-9.-]*[A-Za-z0-9])?", self.host):
                    raise ValueError("Укажите только IP или имя прокси, без URL, пути и пароля.")
            if not self.required:
                raise ValueError("Прокси-профиль всегда обязателен: автоматический переход на прямой доступ отключён.")
        if self.expires_at:
            datetime.fromisoformat(self.expires_at.replace("Z", "+00:00"))
        return self


class NetworkProfileService:
    def __init__(self, directory: str | Path, *, secret_store=None):
        self.directory = data_root(directory)
        self.path = self.directory / "network.sqlite3"
        self._secret_store = secret_store
        with self.connection(write=True) as db:
            db.execute("CREATE TABLE IF NOT EXISTS profiles(id TEXT NOT NULL,version INTEGER NOT NULL,body TEXT NOT NULL,secret_ref TEXT,deleted INTEGER NOT NULL DEFAULT 0,PRIMARY KEY(id,version))")
            db.execute("CREATE TABLE IF NOT EXISTS diagnostics(id TEXT NOT NULL,version INTEGER NOT NULL,body TEXT NOT NULL,PRIMARY KEY(id,version))")

    @contextmanager
    def connection(self, *, write=False):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _secrets(self):
        backend = self._secret_store if self._secret_store is not None else _secure_keyring()
        if backend is None:
            raise NetworkProfileError("credential_store", "Защищённое хранилище паролей ОС недоступно. Сетевой пароль не сохранён; настройте keyring или используйте прокси без авторизации.")
        return backend

    def _row(self, ident: str, version: int | None = None, *, include_deleted=False):
        with self.connection() as db:
            row = db.execute("SELECT * FROM profiles WHERE id=?" + (" AND version=?" if version is not None else " ORDER BY version DESC LIMIT 1"), (ident, version) if version is not None else (ident,)).fetchone()
        if not row or (row["deleted"] and not include_deleted):
            raise NotFound("Сетевой профиль не найден.")
        return row

    def _public(self, row):
        body = json.loads(row["body"])
        with self.connection() as db:
            diag = db.execute("SELECT body FROM diagnostics WHERE id=? AND version=?", (row["id"], row["version"])).fetchone()
        return {**body, "id": row["id"], "version": row["version"], "credentials_configured": bool(row["secret_ref"]), "last_check": json.loads(diag[0]) if diag else None}

    def list(self):
        with self.connection() as db:
            rows = db.execute("SELECT p.* FROM profiles p JOIN (SELECT id,MAX(version) v FROM profiles GROUP BY id) latest ON latest.id=p.id AND latest.v=p.version WHERE p.deleted=0 ORDER BY p.id").fetchall()
        return [self._public(row) for row in rows]

    def save(self, value: dict, ident: str | None = None):
        cfg = NetworkProfile.model_validate(value)
        previous = self._row(ident) if ident else None
        ident = ident or uuid.uuid4().hex
        previous_ref = previous["secret_ref"] if previous else None
        secret_ref = previous_ref
        if cfg.mode == "direct":
            secret_ref = None
        elif cfg.username is not None or cfg.password is not None:
            if cfg.username == "" and cfg.password == "":
                secret_ref = None
            else:
                backend = self._secrets()
                prior = json.loads(backend.get_password("Felinema.Network", previous_ref) or "{}") if previous_ref else {}
                credentials = {"username": cfg.username if cfg.username is not None else prior.get("username", ""), "password": cfg.password if cfg.password is not None else prior.get("password", "")}
                if not credentials["username"]:
                    raise ValueError("Для пароля прокси требуется имя пользователя.")
                secret_ref = uuid.uuid4().hex
                backend.set_password("Felinema.Network", secret_ref, json.dumps(credentials))
        body = cfg.model_dump(exclude={"username", "password"})
        with self.connection(write=True) as db:
            # Allocate versions inside the transaction, retaining immutable old credentials.
            version = db.execute("SELECT COALESCE(MAX(version),0)+1 FROM profiles WHERE id=?", (ident,)).fetchone()[0]
            db.execute("INSERT INTO profiles(id,version,body,secret_ref) VALUES(?,?,?,?)", (ident, version, json.dumps(body, ensure_ascii=False), secret_ref))
        return self._public(self._row(ident, version))

    def delete(self, ident: str):
        self._row(ident)
        with self.connection(write=True) as db:
            db.execute("UPDATE profiles SET deleted=1 WHERE id=?", (ident,))
        # Versions and their secret references remain for already queued jobs/uploads.
        return {"deleted": True, "snapshots_retained": True}

    def snapshot(self, profile_id: str | None = None, version: int | None = None):
        if not profile_id:
            return {"id": None, "version": 0, "mode": "direct", "scope": "publishing"}
        row = self._row(profile_id, version, include_deleted=version is not None)
        body = json.loads(row["body"])
        return {**body, "id": row["id"], "version": row["version"]}

    def _resolve(self, snapshot: dict | None):
        snapshot = snapshot or self.snapshot()
        if not snapshot.get("id"):
            if snapshot.get("mode", "direct") != "direct":
                raise Conflict("У сетевого снимка отсутствует идентификатор.")
            return {"mode": "direct"}, None
        row = self._row(snapshot["id"], int(snapshot["version"]), include_deleted=True)
        body = json.loads(row["body"])
        # Never trust an endpoint or a credential reference supplied by a job/client.
        return body, row["secret_ref"]

    def assert_ready(self, snapshot: dict | None):
        body, secret_ref = self._resolve(snapshot)
        if body.get("expires_at"):
            expiry = datetime.fromisoformat(body["expires_at"].replace("Z", "+00:00"))
            if expiry.tzinfo is None:
                expiry = expiry.replace(tzinfo=timezone.utc)
            if expiry <= datetime.now(timezone.utc):
                raise NetworkProfileError("profile_expired", "Срок действия сетевого профиля истёк. Прямой доступ вместо прокси запрещён.")
        if secret_ref and not self._secrets().get_password("Felinema.Network", secret_ref):
            raise NetworkProfileError("credentials_missing", "Пароль выбранной версии прокси недоступен. Прямой доступ вместо прокси запрещён.")
        return True

    def client_for(self, snapshot: dict | None, channel_id: str = "", oauth_binding: str = "", **options):
        self.assert_ready(snapshot)
        body, secret_ref = self._resolve(snapshot)
        proxy = None
        if body["mode"] == "proxy":
            credentials = json.loads(self._secrets().get_password("Felinema.Network", secret_ref)) if secret_ref else {}
            auth = (credentials["username"], credentials.get("password", "")) if credentials else None
            host = f"[{body['host']}]" if ":" in body["host"] else body["host"]
            proxy = httpx.Proxy(f"{body['scheme']}://{host}:{body['port']}", auth=auth)
        # Per-instance transport. Changing a channel never mutates env or other clients.
        return httpx.Client(proxy=proxy, trust_env=False, follow_redirects=False, timeout=httpx.Timeout(30, connect=10), **options)

    def test(self, ident: str, kind="ip"):
        if kind not in {"ip", "connection"}:
            raise ValueError("Неизвестная сетевая проверка.")
        snap = self.snapshot(ident)
        start = time.monotonic()
        report = {"ok": False, "kind": kind, "at": datetime.now(timezone.utc).isoformat(), "ip": None, "oauth_browser_covered": False,
                  "endpoint": IP_DIAGNOSTIC_ENDPOINT, "profile_id": snap['id'], "profile_version": snap['version'],
                  "scope": snap.get('scope','publishing'), "route": snap['mode'], "dns": snap.get('dns'),
                  "observation_only": True, "direct_fallback": False}
        try:
            with self.client_for(snap) as client:
                response = client.get(IP_DIAGNOSTIC_ENDPOINT)
                response.raise_for_status()
                report["ip"] = str(ipaddress.ip_address(response.json()["ip"]))
            report["ok"] = True
        except Exception as exc:
            report['error'], status = diagnostic_failure(exc)
            if status is not None:
                report['http_status'] = status
            report['message'] = _DIAGNOSTIC_MESSAGES[report['error']] + " Прямого повтора не было."
        report["latency_ms"] = round((time.monotonic() - start) * 1000)
        with self.connection(write=True) as db:
            db.execute("INSERT OR REPLACE INTO diagnostics VALUES(?,?,?)", (ident, snap["version"], json.dumps(report)))
        report["same_observed_ip_profiles"] = [p["id"] for p in self.list() if p["id"] != ident and report["ip"] and (p.get("last_check") or {}).get("ip") == report["ip"]]
        return report


def create_router(directory):
    service = NetworkProfileService(directory)
    router = APIRouter(prefix="/api/network-profiles", tags=["network"])
    router.service = service

    @router.get("")
    def profiles():
        return {"profiles": service.list(), "supported_scopes": ["publishing"], "oauth_browser_covered": False, "dns": "remote", "credential_store_available": _secure_keyring() is not None}

    @router.post("")
    def add(payload: NetworkProfile):
        return service.save(payload.model_dump())

    @router.put("/{ident}")
    def edit(ident: str, payload: NetworkProfile):
        return service.save(payload.model_dump(), ident)

    @router.delete("/{ident}")
    def delete(ident: str):
        return service.delete(ident)

    @router.get("/{ident}/export")
    def export(ident: str):
        value = service.snapshot(ident)
        return {key: value[key] for key in NetworkProfile.model_fields if key in value}

    @router.post("/{ident}/test")
    def check(ident: str, payload: dict = Body(default={})):
        return service.test(ident, payload.get("kind", "ip"))

    return router
