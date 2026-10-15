"""Durable local queue tests; the provider wait is explicitly simulated."""
import sqlite3
import time

from autotube.gemini import GeminiDeferred
from autotube.story import demo_config
from studio.store import Store
from studio.worker import Worker


def test_provider_wait_survives_restart_does_not_block_other_jobs_and_respects_cancel(tmp_path):
    store = Store(tmp_path)
    frozen = {"channel_id": "channel-a", "channel_daily_limit_usd": 1.2}
    delayed = store.enqueue({"mode": "story", "config": demo_config().model_dump(), "execution_context": frozen})
    assert store.claim_job()["id"] == delayed["id"]
    store.update_progress(delayed["id"], .25, "script", "first part cached")
    store.defer_job(delayed["id"], time.time() + 60, "Quota, retry later")
    other = store.enqueue({"mode": "general", "config": {}})
    restarted = Store(tmp_path)
    assert restarted.claim_job()["id"] == other["id"]
    assert restarted.claim_job() is None
    persisted = restarted.job(delayed["id"])
    assert persisted["stage"] == "waiting_quota" and persisted["progress"] == .25
    assert persisted["execution_context"] == frozen and persisted["config"] == delayed["config"]
    restarted.cancel_job(delayed["id"])
    assert restarted.job(delayed["id"])["status"] == "cancelled"
    with restarted.connection(write=True) as db:
        db.execute("UPDATE jobs SET next_attempt_at=0 WHERE id=?", (delayed["id"],))
    assert restarted.claim_job() is None


def test_worker_automatically_resumes_same_frozen_job_after_due(tmp_path, monkeypatch):
    store = Store(tmp_path)
    job = store.enqueue({"mode": "story", "config": demo_config().model_dump(), "execution_context": {"channel_id":"a"}})
    calls = []
    def run(config, directory, ctx):
        calls.append(ctx.job_id)
        checkpoint = directory / "part-001.txt"
        if not checkpoint.exists():
            checkpoint.write_text("Saved complete part, not regenerated")
            raise GeminiDeferred("simulated provider quota", time.time() + 60)
        assert checkpoint.read_text() == "Saved complete part, not regenerated"
        return {"local_queue_contract_test": True}
    monkeypatch.setattr("autotube.story.run_story", run)
    Worker(tmp_path).run(once=True)
    assert store.job(job["id"])["stage"] == "waiting_quota"
    Worker(tmp_path).run(once=True)
    assert len(calls) == 1
    with store.connection(write=True) as db:
        db.execute("UPDATE jobs SET next_attempt_at=0 WHERE id=?", (job["id"],))
    Worker(tmp_path).run(once=True)
    assert calls == [job["id"], job["id"]]
    assert store.job(job["id"])["status"] == "completed"


def test_v3_migration_backs_up_and_preserves_existing_jobs(tmp_path):
    store = Store(tmp_path)
    job = store.enqueue({"mode":"general","config":{},"execution_context":{"channel_id":"old"}})
    with sqlite3.connect(store.path) as db:
        db.execute("DROP INDEX jobs_due")
        db.execute("ALTER TABLE jobs DROP COLUMN next_attempt_at")
        db.execute("PRAGMA user_version=3")
    migrated = Store(tmp_path)
    assert migrated.job(job["id"])["next_attempt_at"] == 0
    assert migrated.job(job["id"])["execution_context"] == {"channel_id":"old"}
    backups = list((tmp_path/"backups").glob("studio-v3-*.sqlite3"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3
