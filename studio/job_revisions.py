"""Transactional pause/edit/resume and immutable configuration history."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import tempfile
import zipfile
from uuid import uuid4
from contextlib import contextmanager

from filelock import FileLock, Timeout

from .paths import contained_file
from .store import Conflict, NotFound, encoded, timestamp


def _row(db, ident):
    row = db.execute("SELECT * FROM jobs WHERE id=?", (ident,)).fetchone()
    if row is None:
        raise NotFound("Задание не найдено.")
    config = json.loads(row["config"])
    if row["mode"] != "story" and not (row["mode"] == "faceless" and config.get("faceless", {}).get("source_mode") == "generated"):
        raise ValueError("Редактирование сохранённого задания доступно для Story и generated Faceless.")
    return row


def _paused(row, revision):
    if row["status"] != "paused" or row["cancel"]:
        raise Conflict("Изменять или продолжать задание можно только после подтверждённой паузы worker.")
    if row["revision"] != revision:
        raise Conflict("Версия задания уже изменилась в другом окне. Загрузите актуальную версию; ваши правки не записаны.")


@contextmanager
def _edit_lock(root):
    lock = FileLock(str(contained_file(root,".story-config.lock",required=False)))
    try:
        lock.acquire(timeout=0)
    except Timeout:
        raise Conflict("Материалы задания ещё изменяются другим процессом. Дождитесь завершения активного запроса.") from None
    try:
        yield
    finally:
        lock.release()


def pause_job(store, ident):
    with store.connection(write=True) as db:
        row = _row(db, ident)
        if row["status"] not in {"queued", "running", "paused", "failed", "interrupted", "cancelled"} or (row["cancel"] and row["status"] in {"queued", "running"}):
            raise Conflict("Пауза доступна для ожидающего, выполняющегося или остановленного задания.")
        status = "running" if row["status"] == "running" else "paused"
        db.execute("UPDATE jobs SET pause_requested=1,cancel=0,status=?,stage=?,updated=? WHERE id=?",
                   (status, "pause_requested" if status == "running" else "paused", timestamp(), ident))
        db.execute("INSERT INTO events(job_id,at,stage,message) VALUES(?,?,'pause_requested',?)",
                   (ident, timestamp(), "Пауза запрошена: активный запрос завершится и сохранит результат, новые этапы не начнутся."))
    return store.job(ident)


def acknowledge_pause(store, ident):
    with store.connection(write=True) as db:
        row = _row(db, ident)
        if row["status"] != "running" or not row["pause_requested"]:
            raise Conflict("Worker не может подтвердить эту паузу.")
        status = "cancelled" if row["cancel"] else "paused"
        db.execute("UPDATE jobs SET status=?,stage=?,error=NULL,updated=? WHERE id=?", (status, status, timestamp(), ident))
        db.execute("INSERT INTO events(job_id,at,stage,message) VALUES(?,?,?,?)", (ident,timestamp(),status,
            "Активный этап завершён; ресурсы worker освобождены, материалы сохранены."))
    return store.job(ident)


def _sha(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024*1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _snapshot(store, ident, revision, *, portable=False, include_reference_sources=False, include_factual_sources=False, include_font_source=False):
    if portable:
        # Extend the same revision-config/manifest ZIP contract. Immutable
        # pause/edit snapshots retain their original exact bytes and schema.
        from .story_job_archives import export_job,ExportRequest
        if store.job(ident)['revision']!=revision:
            raise Conflict('Версия задания изменилась перед экспортом.')
        return export_job(store,ident,ExportRequest(include_reference_sources=include_reference_sources,include_factual_sources=include_factual_sources,include_font_source=include_font_source))
    root = store.directory/"jobs"/ident
    folder = root/"history"; folder.mkdir(parents=True,exist_ok=True)
    target = contained_file(root, f"history/revision-{revision:06d}-{uuid4().hex}.zip", required=False)
    # An orphan from a lost cancellation race must never be reused after a retry.
    if not target.exists():
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(dir=folder, suffix=".partial", delete=False) as handle:
                temporary = Path(handle.name)
            files = []
            with zipfile.ZipFile(temporary, "w", compression=zipfile.ZIP_STORED) as archive:
                job = store.job(ident)
                archive.writestr("revision-config.json", encoded({key:job[key] for key in ("id","mode","kind","revision","config","execution_context")}))
                for path in sorted(root.iterdir()):
                    if not path.is_file() or path.name in {"revision-config.json","revision-manifest.json"} or path.name.startswith(".") or ".partial" in path.name or path.suffix not in {".json",".mp4",".wav",".png",".jpg",".srt",".vtt",".ass",".diff",".ffconcat"}:
                        continue
                    safe = contained_file(root, path.name)
                    archive.write(safe, path.name)
                    files.append({"name":path.name,"sha256":_sha(safe),"bytes":safe.stat().st_size})
                archive.writestr("revision-manifest.json", encoded({"job_id":ident,"revision":revision,"files":files}))
            temporary.replace(target)
        finally:
            if temporary and temporary.exists(): temporary.unlink()
    return {"file":f"history/{target.name}","sha256":_sha(target),"bytes":target.stat().st_size}


def save_job_draft(store, ident, config, expected_revision):
    root = store.directory/"jobs"/ident
    root.mkdir(parents=True,exist_ok=True)
    with _edit_lock(root):
        from .story_variants import assert_variants_settled
        assert_variants_settled(store.directory,ident)
        with store.connection() as db:
            row = _row(db, ident); _paused(row, expected_revision)
            if row["config"] == encoded(config): return store.job(ident)
        snapshot = _snapshot(store, ident, expected_revision)
        try:
            with store.connection(write=True) as db:
                row = _row(db, ident); _paused(row, expected_revision)
                now = timestamp(); revision = expected_revision+1
                db.execute("UPDATE job_config_history SET snapshot=COALESCE(snapshot,?) WHERE job_id=? AND revision=?", (encoded(snapshot),ident,expected_revision))
                db.execute("INSERT INTO job_config_history(job_id,revision,config,created) VALUES(?,?,?,?)", (ident,revision,encoded(config),now))
                db.execute("UPDATE jobs SET config=?,revision=?,updated=? WHERE id=?", (encoded(config),revision,now,ident))
                db.execute("INSERT INTO events(job_id,at,stage,message) VALUES(?,?,'draft_saved',?)", (ident,now,f"Сохранена версия {revision}; предыдущие настройки и материалы доступны в истории."))
        except BaseException:
            contained_file(root,snapshot["file"]).unlink()
            raise
    return store.job(ident)


def resume_job(store, ident, expected_revision):
    root = store.directory/"jobs"/ident; root.mkdir(parents=True,exist_ok=True)
    with _edit_lock(root):
        from .story_variants import assert_variants_settled
        assert_variants_settled(store.directory,ident)
        with store.connection(write=True) as db:
            row = _row(db, ident); _paused(row, expected_revision)
            if row["project_id"] and db.execute("SELECT 1 FROM project_trash WHERE project_id=?", (row["project_id"],)).fetchone():
                raise Conflict("Сначала восстановите проект из корзины.")
            db.execute("UPDATE jobs SET status='queued',stage='queued',pause_requested=0,cancel=0,error=NULL,next_attempt_at=0,updated=? WHERE id=?", (timestamp(),ident))
            db.execute("INSERT INTO events(job_id,at,stage,message) VALUES(?,?,'queued',?)", (ident,timestamp(),f"Продолжение того же задания с версии {expected_revision}."))
    return store.job(ident)


def history(store, ident):
    with store.connection() as db:
        current = _row(db,ident)
        rows = db.execute("SELECT revision,config,created,snapshot FROM job_config_history WHERE job_id=? ORDER BY revision DESC", (ident,)).fetchall()
    return {"job_id":ident,"revision":current["revision"],"status":current["status"],"entries":[{
        "revision":row["revision"],"config":json.loads(row["config"]),"created":row["created"],
        "snapshot":json.loads(row["snapshot"]) if row["snapshot"] else None} for row in rows]}
