"""Simultaneous first use of a real SQLite ledger must preserve every reserve."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
import multiprocessing
import threading
import sqlite3
import time

from studio.cloud import BudgetLedger


def _process_reservation(directory, ready, results, number):
    try:
        ready.wait(timeout=30)
        ledger = BudgetLedger(directory)
        operation, created = ledger.reserve(request_hash=f'process-{number}', job_id='shared-job',
            scene_id=None, stage='test', provider='test', model='test', endpoint='offline',
            amount_usd=.1, budget_usd=1)
        with closing(ledger.connect()) as db:
            journal = db.execute('PRAGMA journal_mode').fetchone()[0]
            synchronous = db.execute('PRAGMA synchronous').fetchone()[0]
            integrity = db.execute('PRAGMA integrity_check').fetchone()[0]
        results.put((operation['operation_id'], created, journal, synchronous, integrity))
    except BaseException as exc:
        results.put(('error', repr(exc)))


def test_separate_processes_initialize_one_ledger_without_losing_reservations(tmp_path):
    context = multiprocessing.get_context('spawn')
    ready = context.Barrier(6)
    results = context.Queue()
    processes = [context.Process(target=_process_reservation, args=(tmp_path, ready, results, number))
                 for number in range(6)]
    try:
        for process in processes:
            process.start()
        received = [results.get(timeout=60) for _ in processes]
        for process in processes:
            process.join(timeout=30)
        assert all(process.exitcode == 0 for process in processes)
        assert all(row[1:] == (True, 'wal', 2, 'ok') for row in received), received
        assert len({row[0] for row in received}) == 6
        report = BudgetLedger(tmp_path).summary()
        assert report['operation_count'] == 6
        assert report['total_accounted_usd'] == .6
    finally:
        for process in processes:
            if process.is_alive():
                process.terminate()
            if process.pid is not None:
                process.join(timeout=10)
        results.close()
        results.join_thread()


def test_concurrent_first_open_and_schema_migration_preserve_every_reservation(tmp_path, monkeypatch):
    connect = sqlite3.connect
    def simultaneous_connections(*args, **kwargs):
        connection = connect(*args, **kwargs)
        # Let independent real connections open before the journal transition,
        # as can happen under a loaded runner. No SQL/result/error is mocked.
        time.sleep(.005)
        return connection
    monkeypatch.setattr(sqlite3, 'connect', simultaneous_connections)
    # Independent new databases exercise the journal transition, not just a
    # previously initialized WAL database. All SQL and file locks are real.
    for attempt in range(12):
        directory = tmp_path/str(attempt)
        ready = threading.Barrier(8)
        def reserve(number):
            ready.wait(timeout=15)
            ledger = BudgetLedger(directory)
            operation, created = ledger.reserve(request_hash=f'request-{number}', job_id=f'job-{number}',
                scene_id=None, stage='test', provider='test', model='test', endpoint='offline',
                amount_usd=.1, budget_usd=1)
            assert created
            with closing(ledger.connect()) as db:
                assert db.execute('PRAGMA journal_mode').fetchone()[0] == 'wal'
                assert db.execute('PRAGMA synchronous').fetchone()[0] == 2
                assert db.execute('PRAGMA integrity_check').fetchone()[0] == 'ok'
            return operation['operation_id']
        with ThreadPoolExecutor(max_workers=8) as pool:
            ids = list(pool.map(reserve, range(8)))
        assert len(set(ids)) == 8
        report = BudgetLedger(directory).summary()
        assert report['operation_count'] == 8
        assert report['total_accounted_usd'] == .8
