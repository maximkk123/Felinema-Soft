import threading
import time

import pytest

from studio.runtime import JobContext
from studio.store import Store, Conflict
from studio.worker import Worker


def test_recovery_honors_cancel_requested_before_worker_crash(tmp_path):
    store = Store(tmp_path)
    cancelled = store.enqueue({"mode": "general", "config": {}})
    interrupted = store.enqueue({"mode": "general", "config": {}})
    store.claim_job()
    store.claim_job()
    store.cancel_job(cancelled["id"])
    Store(tmp_path).recover_interrupted()
    assert store.job(cancelled["id"])["status"] == "cancelled"
    assert store.job(interrupted["id"])["status"] == "interrupted"
    assert store.claim_job() is None


def test_waiting_local_models_do_not_block_cpu_queue(tmp_path):
    store = Store(tmp_path)
    first = store.enqueue({"mode": "story", "config": {"animation_provider": "local"}})
    second = store.enqueue({"mode": "story", "config": {"animation_provider": "local"}})
    cpu = store.enqueue({"mode": "general", "config": {}})
    assert store.claim_job()["id"] == first["id"]
    assert store.claim_job(allow_local_animation=False)["id"] == cpu["id"]
    assert store.claim_job(allow_local_animation=False) is None
    assert store.claim_job()["id"] == second["id"]


def test_context_persists_across_retry_and_rejects_identity_reuse(tmp_path):
    store = Store(tmp_path)
    ctx = {"channel_id": "A", "channel_daily_limit_usd": 2, "network_snapshot": {"id": "network-A", "version": 2}}
    payload = {"mode": "general", "config": {}, "external_id": "episode-1", "execution_context": ctx}
    job = store.enqueue(payload)
    assert store.enqueue(payload)["id"] == job["id"]
    with pytest.raises(Conflict, match="каналом"):
        store.enqueue({**payload, "execution_context": {**ctx, "channel_id": "B"}})
    store.finish_job(job["id"], "failed", error="simulated interruption")
    assert store.retry_job(job["id"])["execution_context"] == ctx
    runtime = JobContext(tmp_path, job["id"], lambda _: None, lambda: False, lambda *args: None, execution_context=ctx)
    assert runtime.channel_id == "A" and runtime.channel_daily_limit_usd == 2


def test_parallel_worker_respects_setting_and_claims_once(tmp_path, monkeypatch):
    store = Store(tmp_path)
    store.set_setting("render_concurrency", 3)
    for i in range(12):
        store.enqueue({"mode": "general", "config": {"index": i}, "execution_context": {"channel_id": str(i % 3)}})
    worker = Worker(tmp_path)
    lock = threading.Lock()
    active, peak, processed = 0, 0, []

    def execute(job):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(peak, active)
            processed.append(job["id"])
        time.sleep(0.08)
        store.finish_job(job["id"], "completed", result={"channel": job["execution_context"]["channel_id"]})
        with lock:
            active -= 1
            if len(processed) == 12 and active == 0:
                worker.stopping.set()

    monkeypatch.setattr(worker, "execute_job", execute)
    thread = threading.Thread(target=worker.run)
    thread.start()
    thread.join(12)
    if thread.is_alive():
        worker.stopping.set()
        thread.join(2)
        pytest.fail("worker did not drain its queue")
    assert peak == 3
    assert len(processed) == len(set(processed)) == 12
    assert all(job["status"] == "completed" for job in store.jobs())


@pytest.mark.parametrize('failure', ['directory', 'config_write', 'context'])
def test_job_preparation_failure_is_terminal_and_pool_continues(tmp_path, monkeypatch, failure):
    import studio.worker as worker_module

    store = Store(tmp_path)
    bad = store.enqueue({'mode': 'general', 'config': {}})
    good = store.enqueue({'mode': 'general', 'config': {}})
    worker = Worker(tmp_path)
    if failure == 'directory':
        (tmp_path / 'jobs' / bad['id']).write_text('Conflicting file, not a directory.', encoding='utf-8')
    elif failure == 'config_write':
        original = worker_module.atomic_json
        def write(path, value):
            if path.parent.name == bad['id']:
                raise OSError('Simulated project configuration write failure')
            return original(path, value)
        monkeypatch.setattr(worker_module, 'atomic_json', write)
    else:
        original = worker_module.JobContext
        def context(directory, ident, *args, **kwargs):
            if ident == bad['id']:
                raise OSError('Simulated context/cache initialization failure')
            return original(directory, ident, *args, **kwargs)
        monkeypatch.setattr(worker_module, 'JobContext', context)

    rendered = []
    def render(config, kind, directory, context, plan=None):
        rendered.append(context.job_id)
        worker.stopping.set()
        return {'verification': {'worker_test': True}}
    monkeypatch.setattr('studio.render.execute', render)
    errors = []
    def run():
        try:
            worker.run()
        except Exception as exc:
            errors.append(exc)
    thread = threading.Thread(target=run)
    thread.start()
    thread.join(10)
    if thread.is_alive():
        worker.stopping.set()
        thread.join(3)
        pytest.fail('Worker stopped draining after a job preparation failure')
    assert not errors
    assert store.job(bad['id'])['status'] == 'failed'
    assert store.job(bad['id'])['error']
    assert store.job(good['id'])['status'] == 'completed'
    assert rendered == [good['id']]
    assert not worker.active_jobs and worker.active_job is None
