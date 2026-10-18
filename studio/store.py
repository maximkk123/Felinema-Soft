"""Transactional local projects, media and a durable single-worker queue."""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
from pathlib import Path
import sqlite3
import time
import uuid
from typing import Any

from filelock import FileLock

from .paths import data_root
from .runtime import redact


class Conflict(ValueError):
    pass


class NotFound(LookupError):
    pass


def timestamp() -> str:
    return datetime.now(timezone.utc).isoformat()


def encoded(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def new_id() -> str:
    return uuid.uuid4().hex


def contains_reference(value: Any, ident: str) -> bool:
    if isinstance(value, dict):
        return any(contains_reference(item, ident) for item in value.values())
    if isinstance(value, list):
        return any(contains_reference(item, ident) for item in value)
    return value == ident


class Store:
    def __init__(self, directory: str | Path):
        self.directory = data_root(directory)
        self.path = self.directory / "studio.sqlite3"
        self._initialize()

    @contextmanager
    def connection(self, *, write: bool = False):
        db = sqlite3.connect(self.path, timeout=30)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys=ON")
        db.execute("PRAGMA busy_timeout=30000")
        try:
            if write:
                db.execute("BEGIN IMMEDIATE")
            yield db
            if write:
                db.commit()
        except BaseException:
            if write:
                db.rollback()
            raise
        finally:
            db.close()

    def _initialize(self):
        # The API and worker start independently. SQLite's individual DDL locks
        # do not protect the read-schema/ALTER sequence or the backup decision.
        with FileLock(str(self.directory / "schema.lock"), timeout=60):
            self._initialize_unlocked()

    def _initialize_unlocked(self):
        db = sqlite3.connect(self.path, timeout=30)
        try:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > 5:
                raise RuntimeError("База создана новой версией Felinema. Понижение версии недопустимо.")
            tables = db.execute("SELECT name FROM sqlite_master WHERE type='table'").fetchall()
            if tables and version < 5:
                backup = self.directory / "backups" / f"studio-v{version}-{time.time_ns()}.sqlite3"
                with sqlite3.connect(backup) as target:
                    db.backup(target)
                with sqlite3.connect(backup) as target:
                    if target.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                        raise RuntimeError("Резервная копия базы не прошла проверку. Миграция остановлена.")
            db.execute("PRAGMA journal_mode=WAL")
            db.executescript("""
                CREATE TABLE IF NOT EXISTS assets (
                    id TEXT PRIMARY KEY,name TEXT NOT NULL,path TEXT NOT NULL,category TEXT NOT NULL,
                    hash TEXT NOT NULL,metadata TEXT NOT NULL,created TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS projects (
                    id TEXT PRIMARY KEY,name TEXT NOT NULL,mode TEXT NOT NULL,config TEXT NOT NULL,updated TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS project_trash(project_id TEXT PRIMARY KEY,deleted_at TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS presets (
                    id TEXT PRIMARY KEY,name TEXT NOT NULL,mode TEXT NOT NULL,config TEXT NOT NULL,updated TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS jobs (
                    id TEXT PRIMARY KEY,project_id TEXT,mode TEXT NOT NULL,config TEXT NOT NULL,kind TEXT NOT NULL,
                    plan TEXT,status TEXT NOT NULL,stage TEXT NOT NULL,progress REAL NOT NULL DEFAULT 0,
                    cancel INTEGER NOT NULL DEFAULT 0,error TEXT,result TEXT,created TEXT NOT NULL,updated TEXT NOT NULL,
                    external_id TEXT);
                CREATE TABLE IF NOT EXISTS events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,job_id TEXT NOT NULL,at TEXT NOT NULL,stage TEXT NOT NULL,message TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS settings (name TEXT PRIMARY KEY,value TEXT NOT NULL);
                CREATE INDEX IF NOT EXISTS jobs_project_status ON jobs(project_id,status);
                CREATE INDEX IF NOT EXISTS events_job ON events(job_id,id);
                CREATE TABLE IF NOT EXISTS job_config_history (
                    job_id TEXT NOT NULL,revision INTEGER NOT NULL,config TEXT NOT NULL,created TEXT NOT NULL,
                    snapshot TEXT,PRIMARY KEY(job_id,revision));
            """)
            # Deterministic migration of an ordinary-editor v1 database.
            for table in ("projects", "presets", "jobs"):
                columns = {row[1] for row in db.execute(f"PRAGMA table_info({table})")}
                if "mode" not in columns:
                    db.execute(f"ALTER TABLE {table} ADD COLUMN mode TEXT NOT NULL DEFAULT 'general'")
                    for ident, config in db.execute(f"SELECT id,config FROM {table}").fetchall():
                        mode = json.loads(config).get("mode", "general")
                        db.execute(f"UPDATE {table} SET mode=? WHERE id=?", ("general" if mode == "banners" else mode, ident))
                if table == "jobs" and "plan" not in columns:
                    db.execute("ALTER TABLE jobs ADD COLUMN plan TEXT")
                if table == "jobs" and "external_id" not in columns:
                    db.execute("ALTER TABLE jobs ADD COLUMN external_id TEXT")
                if table == "jobs" and "execution_context" not in columns:
                    db.execute("ALTER TABLE jobs ADD COLUMN execution_context TEXT NOT NULL DEFAULT '{}'")
                if table == "jobs" and "next_attempt_at" not in columns:
                    db.execute("ALTER TABLE jobs ADD COLUMN next_attempt_at REAL NOT NULL DEFAULT 0")
                if table == "jobs" and "pause_requested" not in columns:
                    db.execute("ALTER TABLE jobs ADD COLUMN pause_requested INTEGER NOT NULL DEFAULT 0")
                if table == "jobs" and "revision" not in columns:
                    db.execute("ALTER TABLE jobs ADD COLUMN revision INTEGER NOT NULL DEFAULT 0")
            db.execute("INSERT OR IGNORE INTO job_config_history(job_id,revision,config,created) SELECT id,revision,config,created FROM jobs")
            db.execute("CREATE UNIQUE INDEX IF NOT EXISTS jobs_external_id ON jobs(external_id) WHERE external_id IS NOT NULL")
            db.execute("CREATE INDEX IF NOT EXISTS jobs_due ON jobs(status,next_attempt_at)")
            db.execute("PRAGMA user_version=5")
            db.commit()
        finally:
            db.close()

    @staticmethod
    def _row(row) -> dict | None:
        if row is None:
            return None
        value = dict(row)
        for field in ("config", "metadata", "result", "plan", "execution_context"):
            if field in value and value[field] is not None:
                value[field] = json.loads(value[field])
        return value

    def assets(self) -> list[dict]:
        with self.connection() as db:
            return [self._row(row) for row in db.execute("SELECT * FROM assets ORDER BY created DESC")]

    def asset(self, ident: str) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT * FROM assets WHERE id=?", (ident,)).fetchone()
        if row is None:
            raise NotFound("Материал не найден.")
        return self._row(row)

    def add_asset(self, value: dict) -> dict:
        value = {**value, "created": value.get("created", timestamp())}
        with self.connection(write=True) as db:
            db.execute("INSERT INTO assets VALUES(?,?,?,?,?,?,?)",
                       (value["id"], value["name"], value["path"], value["category"], value["hash"], encoded(value["metadata"]), value["created"]))
        return value

    def delete_asset(self, ident: str):
        with self.connection(write=True) as db:
            if db.execute("SELECT id FROM assets WHERE id=?", (ident,)).fetchone() is None:
                raise NotFound("Материал не найден.")
            for table in ("projects", "presets", "jobs"):
                for row in db.execute(f"SELECT config FROM {table}"):
                    if contains_reference(json.loads(row[0]), ident):
                        raise Conflict("Материал используется проектом, пресетом или заданием. Его файл сохранён.")
            db.execute("DELETE FROM assets WHERE id=?", (ident,))

    def project(self, ident: str, *, allow_trash: bool = False) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT p.*,t.deleted_at FROM projects p LEFT JOIN project_trash t ON p.id=t.project_id WHERE p.id=?", (ident,)).fetchone()
        if row is None:
            raise NotFound("Проект не найден.")
        if row["deleted_at"] and not allow_trash:
            raise Conflict("Проект в корзине. Сначала восстановите его.")
        return self._row(row)

    def projects(self, *, trash: bool = False, query: str = "", sort: str = "updated") -> list[dict]:
        with self.connection() as db:
            rows = db.execute("SELECT p.*,t.deleted_at FROM projects p LEFT JOIN project_trash t ON p.id=t.project_id").fetchall()
        values = [self._row(row) for row in rows if bool(row["deleted_at"]) == trash and query.casefold() in row["name"].casefold()]
        return sorted(values, key=lambda item: item["name"].casefold() if sort == "name" else item["updated"], reverse=sort != "name")

    def save_project(self, name: str, mode: str, config: dict, ident: str | None = None) -> dict:
        if not name.strip() or len(name) > 200:
            raise ValueError("Название проекта: от 1 до 200 символов.")
        is_new = ident is None
        ident = ident or new_id()
        with self.connection(write=True) as db:
            if not is_new:
                if not db.execute("SELECT id FROM projects WHERE id=?", (ident,)).fetchone():
                    raise NotFound("Проект не найден.")
                if db.execute("SELECT project_id FROM project_trash WHERE project_id=?", (ident,)).fetchone():
                    raise Conflict("Позднее сохранение отклонено: проект находится в корзине.")
            db.execute("INSERT INTO projects VALUES(?,?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,mode=excluded.mode,config=excluded.config,updated=excluded.updated",
                       (ident, name.strip(), mode, encoded(config), timestamp()))
        return self.project(ident)

    def deletion_preview(self, ident: str) -> dict:
        with self.connection() as db:
            project = db.execute("SELECT * FROM projects WHERE id=?", (ident,)).fetchone()
            if not project:
                raise NotFound("Проект не найден.")
            jobs = db.execute("SELECT id FROM jobs WHERE status IN ('queued','running') AND (project_id=? OR (project_id IS NULL AND config=?))", (ident, project["config"])).fetchall()
        return {"id": ident, "name": project["name"], "can_delete": not jobs, "active_jobs": [job[0] for job in jobs]}

    def trash_project(self, ident: str, confirm_name: str):
        with self.connection(write=True) as db:
            project = db.execute("SELECT * FROM projects WHERE id=?", (ident,)).fetchone()
            if not project:
                raise NotFound("Проект не найден.")
            if project["name"] != confirm_name:
                raise Conflict("Имя подтверждения не совпадает с актуальным названием проекта.")
            active = db.execute("SELECT id FROM jobs WHERE status IN ('queued','running') AND (project_id=? OR (project_id IS NULL AND config=?))", (ident, project["config"])).fetchone()
            if active:
                raise Conflict("Дождитесь завершения или отмените активное задание этого проекта.")
            db.execute("INSERT OR IGNORE INTO project_trash VALUES(?,?)", (ident, timestamp()))

    def restore_project(self, ident: str) -> dict:
        with self.connection(write=True) as db:
            if not db.execute("SELECT id FROM projects WHERE id=?", (ident,)).fetchone():
                raise NotFound("Проект не найден.")
            db.execute("DELETE FROM project_trash WHERE project_id=?", (ident,))
        return self.project(ident)

    def presets(self) -> list[dict]:
        with self.connection() as db:
            return [self._row(row) for row in db.execute("SELECT * FROM presets ORDER BY updated DESC")]

    def save_preset(self, name: str, mode: str, config: dict) -> dict:
        ident = new_id()
        value = {"id": ident, "name": name[:200], "mode": mode, "config": config, "updated": timestamp()}
        with self.connection(write=True) as db:
            db.execute("INSERT INTO presets VALUES(?,?,?,?,?)", (ident, value["name"], mode, encoded(config), value["updated"]))
        return value

    def delete_preset(self, ident: str):
        with self.connection(write=True) as db:
            if db.execute("DELETE FROM presets WHERE id=?", (ident,)).rowcount == 0:
                raise NotFound("Пресет не найден.")

    def enqueue(self, payload: dict) -> dict:
        ident = new_id()
        created = timestamp()
        project_id = payload.get("project_id")
        with self.connection(write=True) as db:
            external_id = payload.get("external_id")
            if external_id:
                if len(external_id) > 200:
                    raise ValueError("Идентификатор внешнего задания слишком длинный.")
                existing = db.execute("SELECT * FROM jobs WHERE external_id=?", (external_id,)).fetchone()
                if existing:
                    if existing["config"] != encoded(payload["config"]) or existing["mode"] != payload["mode"] or existing["kind"] != payload.get("kind", "automatic"):
                        raise Conflict("Идентификатор задания уже связан с другими параметрами.")
                    if existing["execution_context"] != encoded(payload.get("execution_context") or {}):
                        raise Conflict("Идентификатор задания уже связан с другим каналом или сетевым профилем.")
                    return self._row(existing)
            if project_id:
                project = db.execute("SELECT id FROM projects WHERE id=?", (project_id,)).fetchone()
                if not project:
                    raise NotFound("Проект задания не найден.")
                if db.execute("SELECT project_id FROM project_trash WHERE project_id=?", (project_id,)).fetchone():
                    raise Conflict("Нельзя запускать проект из корзины.")
            else:
                trashed = db.execute("SELECT p.id FROM projects p JOIN project_trash t ON t.project_id=p.id WHERE p.config=?", (encoded(payload["config"]),)).fetchone()
                if trashed:
                    raise Conflict("Проект с этими настройками находится в корзине.")
            db.execute("INSERT INTO jobs(id,project_id,mode,config,kind,plan,status,stage,created,updated,external_id,execution_context) VALUES(?,?,?,?,?,?,'queued','queued',?,?,?,?)",
                       (ident, project_id, payload["mode"], encoded(payload["config"]), payload.get("kind", "automatic"), encoded(payload["plan"]) if payload.get("plan") is not None else None, created, created, external_id, encoded(payload.get("execution_context") or {})))
            db.execute("INSERT INTO events(job_id,at,stage,message) VALUES(?,?,'queued','Задание добавлено в очередь')", (ident, created))
            db.execute("INSERT INTO job_config_history(job_id,revision,config,created) VALUES(?,0,?,?)", (ident, encoded(payload["config"]), created))
        return self.job(ident)

    def jobs(self) -> list[dict]:
        with self.connection() as db:
            return [self._row(row) for row in db.execute("SELECT * FROM jobs ORDER BY created DESC LIMIT 500")]

    def job(self, ident: str) -> dict:
        with self.connection() as db:
            row = db.execute("SELECT * FROM jobs WHERE id=?", (ident,)).fetchone()
            if not row:
                raise NotFound("Задание не найдено.")
            value = self._row(row)
            value["events"] = [dict(event) for event in db.execute("SELECT at,stage,message FROM (SELECT id,at,stage,message FROM events WHERE job_id=? ORDER BY id DESC LIMIT 500) ORDER BY id", (ident,))]
        return value

    def _channel_retired(self, ident: str, execution_context: str | None) -> bool:
        automation_path = self.directory / "autotube" / "state.sqlite3"
        if not automation_path.is_file():
            return False
        # Prefer the durable episode binding, including older jobs without
        # execution_context; the snapshot also covers an interrupted handoff.
        with closing(sqlite3.connect(automation_path, timeout=30)) as automation:
            row = automation.execute("SELECT value FROM settings WHERE key='retired_channel_ids'").fetchone()
            retired = set(json.loads(row[0])) if row else set()
            if not retired:
                return False
            episode = automation.execute("SELECT channel FROM episodes WHERE job_id=? LIMIT 1", (ident,)).fetchone()
        context = json.loads(execution_context or "{}")
        channel = episode[0] if episode else context.get("channel_id") if context.get("autotube_episode_id") else None
        return channel in retired

    def claim_job(self, *, allow_local_animation: bool = True) -> dict | None:
        with self.connection(write=True) as db:
            # A waiting GPU/model job must not consume every CPU render slot.
            resource_filter = "" if allow_local_animation else " AND COALESCE(json_extract(config,'$.animation_provider'),'') != 'local'"
            while True:
                row = db.execute("SELECT * FROM jobs WHERE status='queued' AND cancel=0 AND next_attempt_at<=?" + resource_filter + " ORDER BY created LIMIT 1", (time.time(),)).fetchone()
                if row is None:
                    return None
                if self._channel_retired(row["id"], row["execution_context"]):
                    now = timestamp()
                    message = "Профиль канала удалён. История и готовые файлы сохранены; запуск ожидавшего задания отменён."
                    db.execute("UPDATE jobs SET status='cancelled',stage='cancelled',cancel=1,pause_requested=0,error=?,updated=? WHERE id=?", (message, now, row["id"]))
                    db.execute("INSERT INTO events(job_id,at,stage,message) VALUES(?,?,'cancelled',?)", (row["id"], now, message))
                    continue
                db.execute("UPDATE jobs SET status='running',stage='prepare',updated=? WHERE id=?", (timestamp(), row["id"]))
                break
        return self.job(row["id"])

    def defer_job(self, ident: str, retry_at: float, message: str):
        """Persist a provider wait without losing frozen config, progress or cache."""
        import math
        if not math.isfinite(retry_at) or retry_at < 0:
            raise ValueError("Provider retry time must be a finite timestamp.")
        now = timestamp()
        with self.connection(write=True) as db:
            row = db.execute("SELECT cancel,status FROM jobs WHERE id=?", (ident,)).fetchone()
            if not row:
                raise NotFound("Задание не найдено.")
            if row["status"] != "running":
                raise Conflict("Отложить можно только выполняющееся задание.")
            status, stage = ("cancelled", "cancelled") if row["cancel"] else ("queued", "waiting_quota")
            db.execute("UPDATE jobs SET status=?,stage=?,next_attempt_at=?,error=?,updated=? WHERE id=?",
                       (status, stage, max(time.time() + .1, retry_at), redact(message), now, ident))
            db.execute("INSERT INTO events(job_id,at,stage,message) VALUES(?,?,?,?)", (ident, now, stage, redact(message[:4000])))
        return self.job(ident)

    def update_progress(self, ident: str, value: float, stage: str, message: str = ""):
        now = timestamp()
        with self.connection(write=True) as db:
            db.execute("UPDATE jobs SET progress=?,stage=?,updated=? WHERE id=?", (max(0, min(1, value)), stage, now, ident))
            if message:
                db.execute("INSERT INTO events(job_id,at,stage,message) VALUES(?,?,?,?)", (ident, now, stage, redact(message[:4000])))

    def finish_job(self, ident: str, status: str, *, result: dict | None = None, error: str | None = None):
        now = timestamp()
        with self.connection(write=True) as db:
            db.execute("UPDATE jobs SET status=?,stage=?,pause_requested=0,progress=CASE WHEN ?='completed' THEN 1 ELSE progress END,result=COALESCE(?,result),error=?,updated=? WHERE id=?",
                       (status, status, status, encoded(result) if result is not None else None, redact(error) if error else None, now, ident))
            db.execute("INSERT INTO events(job_id,at,stage,message) VALUES(?,?,?,?)", (ident, now, status, redact(error or ("Готово" if status == "completed" else status))))

    def is_cancelled(self, ident: str) -> bool:
        with self.connection() as db:
            row = db.execute("SELECT cancel FROM jobs WHERE id=?", (ident,)).fetchone()
        return not row or bool(row[0])

    def cancel_job(self, ident: str) -> dict:
        with self.connection(write=True) as db:
            row = db.execute("SELECT status FROM jobs WHERE id=?", (ident,)).fetchone()
            if not row:
                raise NotFound("Задание не найдено.")
            if row[0] in {"queued", "running", "paused"}:
                status = "running" if row[0] == "running" else "cancelled"
                db.execute("UPDATE jobs SET cancel=1,status=?,updated=? WHERE id=?", (status, timestamp(), ident))
        return self.job(ident)

    def retry_job(self, ident: str) -> dict:
        with self.connection(write=True) as db:
            row = db.execute("SELECT status,project_id,config,execution_context FROM jobs WHERE id=?", (ident,)).fetchone()
            if not row:
                raise NotFound("Задание не найдено.")
            if row[0] not in {"failed", "interrupted", "cancelled", "partial"}:
                raise Conflict("Повтор доступен только для остановленного или неуспешного задания.")
            if row[1] and db.execute("SELECT project_id FROM project_trash WHERE project_id=?", (row[1],)).fetchone():
                raise Conflict("Сначала восстановите проект из корзины.")
            if not row[1] and db.execute("SELECT p.id FROM projects p JOIN project_trash t ON t.project_id=p.id WHERE p.config=?", (row[2],)).fetchone():
                raise Conflict("Сначала восстановите проект из корзины.")
            if self._channel_retired(ident, row["execution_context"]):
                raise Conflict("Профиль канала удалён. История и готовые файлы сохранены; повторный запуск его заданий отключён.")
            db.execute("UPDATE jobs SET status='queued',stage='queued',cancel=0,pause_requested=0,error=NULL,progress=0,next_attempt_at=0,updated=? WHERE id=?", (timestamp(), ident))
            db.execute("INSERT INTO events(job_id,at,stage,message) VALUES(?,?,'queued','Продолжение с сохранёнными материалами')", (ident, timestamp()))
        return self.job(ident)

    def recover_interrupted(self):
        with self.connection(write=True) as db:
            db.execute("UPDATE jobs SET status='cancelled',stage='cancelled',error='Отмена сохранена до завершения предыдущего worker.',updated=? WHERE status='running' AND cancel=1", (timestamp(),))
            db.execute("UPDATE jobs SET status='paused',stage='paused',error=NULL,updated=? WHERE status='running' AND cancel=0 AND pause_requested=1", (timestamp(),))
            db.execute("UPDATE jobs SET status='interrupted',stage='interrupted',error='Предыдущий worker завершился. Доступно продолжение с сохранёнными материалами.',updated=? WHERE status='running' AND cancel=0", (timestamp(),))

    def is_pause_requested(self, ident: str) -> bool:
        with self.connection() as db:
            row = db.execute("SELECT pause_requested FROM jobs WHERE id=?", (ident,)).fetchone()
        return bool(row and row[0])

    def pause_job(self, ident: str) -> dict:
        from .job_revisions import pause_job
        return pause_job(self, ident)

    def acknowledge_pause(self, ident: str) -> dict:
        from .job_revisions import acknowledge_pause
        return acknowledge_pause(self, ident)

    def save_job_draft(self, ident: str, config: dict, expected_revision: int) -> dict:
        from .job_revisions import save_job_draft
        return save_job_draft(self, ident, config, expected_revision)

    def resume_job(self, ident: str, expected_revision: int) -> dict:
        from .job_revisions import resume_job
        return resume_job(self, ident, expected_revision)

    def setting(self, name: str, default=None):
        with self.connection() as db:
            row = db.execute("SELECT value FROM settings WHERE name=?", (name,)).fetchone()
        return json.loads(row[0]) if row else default

    def set_setting(self, name: str, value):
        with self.connection(write=True) as db:
            db.execute("INSERT INTO settings VALUES(?,?) ON CONFLICT(name) DO UPDATE SET value=excluded.value", (name, encoded(value)))
