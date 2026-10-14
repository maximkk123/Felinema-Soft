from concurrent.futures import ThreadPoolExecutor
import sqlite3
import threading

from studio.store import Store


def test_simultaneous_api_worker_migration_keeps_one_valid_backup(tmp_path):
    store = Store(tmp_path)
    store.save_project("Keep my project", "general", {"mode": "general"})
    with sqlite3.connect(store.path) as db:
        db.execute("ALTER TABLE jobs DROP COLUMN execution_context")
        db.execute("PRAGMA user_version=2")
    gate = threading.Barrier(16)

    def start(_):
        gate.wait()
        return Store(tmp_path).projects()[0]["name"]

    with ThreadPoolExecutor(16) as pool:
        assert list(pool.map(start, range(16))) == ["Keep my project"] * 16
    backups = list((tmp_path / "backups").glob("studio-v2-*.sqlite3"))
    assert len(backups) == 1
    with sqlite3.connect(backups[0]) as db:
        assert db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
        assert db.execute("PRAGMA user_version").fetchone()[0] == 2
        assert "execution_context" not in {r[1] for r in db.execute("PRAGMA table_info(jobs)")}
    with sqlite3.connect(store.path) as db:
        assert db.execute("PRAGMA user_version").fetchone()[0] == 3
        assert "execution_context" in {r[1] for r in db.execute("PRAGMA table_info(jobs)")}
