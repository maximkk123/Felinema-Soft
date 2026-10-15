"""Independent policy review: migration, claim/edit races and paid invariants.

No real credentials, provider requests, invoices or account access are involved.
"""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import json
import sqlite3
import threading
import time
from types import SimpleNamespace

import httpx
import pytest

from autotube.gemini import GeminiTextConfig,GeminiTextClient,project_limit_status,update_project_limits
from studio.cloud import BudgetLedger
from studio.providers import ProviderError


def client(path,**updates):
    cfg=GeminiTextConfig(project_id='review-project',model='gemini-test',requests_per_minute=20,max_parallel=2,**updates)
    context=SimpleNamespace(data_dir=path,job_id='paid-review',check_cancel=lambda:None)
    return GeminiTextClient(cfg,context,paid_approved=True,budget_usd=2,
        transport=httpx.MockTransport(lambda _:pytest.fail('No provider HTTP call was authorized by this test')))


def change(path,expected=0):
    return update_project_limits(path,project_id='review-project',requests_per_minute=100,max_parallel=4,
                                 expected_revision=expected,confirm=True)


def test_legacy_migration_and_policy_edit_preserve_unknown_paid_reserve_and_completed_cache(tmp_path):
    dbpath=tmp_path/'gemini-text.sqlite3';now=time.time()
    with sqlite3.connect(dbpath) as db:
        db.executescript('''CREATE TABLE projects(project TEXT PRIMARY KEY,rpm INTEGER NOT NULL,parallel INTEGER NOT NULL,blocked_until REAL NOT NULL DEFAULT 0);
        CREATE TABLE requests(digest TEXT PRIMARY KEY,project TEXT NOT NULL,model TEXT NOT NULL,stage TEXT NOT NULL,state TEXT NOT NULL,started REAL NOT NULL,retry_at REAL NOT NULL DEFAULT 0,text TEXT,details TEXT);
        CREATE TABLE attempts(project TEXT NOT NULL,started REAL NOT NULL);''')
        db.execute('INSERT INTO projects VALUES(?,?,?,?)',('review-project',5,1,now+120))
        db.execute('INSERT INTO attempts VALUES(?,?)',('review-project',now-2))
        for digest,state,text in [('paid-unknown','outcome_unknown',None),('cached','complete','Saved complete response'),('expired-paid','running',None)]:
            db.execute('INSERT INTO requests VALUES(?,?,?,?,?,?,?,?,?)',(digest,'review-project','gemini-test','writer',state,now-700,now+120,text,'{"legacy":true}'))
    ledger=BudgetLedger(tmp_path)
    operation,_=ledger.reserve(request_hash='paid-unknown',job_id='paid-review',scene_id=None,stage='writer',provider='gemini',
        model='gemini-test',endpoint='https://generativelanguage.googleapis.com/v1beta/models/gemini-test:generateContent',amount_usd=.5,budget_usd=2)
    ledger.update(operation['operation_id'],status='outcome_unknown',diagnostic='Interrupted paid fixture')
    with sqlite3.connect(tmp_path/'provider-ledger.sqlite3') as db:before=db.execute('SELECT * FROM operations').fetchall()
    result=change(tmp_path)
    assert result['blocked_until']==now+120 and result['revision']==1
    with sqlite3.connect(dbpath) as db:
        assert db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0]==1
        assert db.execute('SELECT digest,state,text,details FROM requests ORDER BY digest').fetchall()==[
            ('cached','complete','Saved complete response','{"legacy":true}'),('expired-paid','running',None,'{"legacy":true}'),('paid-unknown','outcome_unknown',None,'{"legacy":true}')]
        assert all(abs(value-(now-40))<.001 for (value,) in db.execute('SELECT deadline FROM requests'))
    with sqlite3.connect(tmp_path/'provider-ledger.sqlite3') as db:assert db.execute('SELECT * FROM operations').fetchall()==before
    paid=client(tmp_path,billing_tier='paid')
    assert paid._claim('cached','writer')=='Saved complete response'
    with pytest.raises(ProviderError,match='неизвестен'):paid._claim('paid-unknown','writer')
    with pytest.raises(ProviderError,match='платного запроса неизвестен'):paid._claim('expired-paid','writer')
    paid.close()


@pytest.mark.parametrize('iteration',range(4))
def test_policy_update_racing_request_claim_never_ignores_active_request(tmp_path,iteration):
    chosen=client(tmp_path);barrier=threading.Barrier(2)
    def claim():
        barrier.wait();chosen._claim('request','writer');return 'claimed'
    def edit():
        barrier.wait()
        try:return change(tmp_path)['revision']
        except ValueError as exc:
            assert 'завершения текущих' in str(exc)
            return 'active'
    with ThreadPoolExecutor(max_workers=2) as pool:
        a=pool.submit(claim);b=pool.submit(edit)
        assert a.result(timeout=10)=='claimed';edited=b.result(timeout=10)
    policy=project_limit_status(chosen.config,tmp_path)
    assert (policy['revision'],policy['effective_requests_per_minute'])==((1,100) if edited==1 else (0,20))
    with sqlite3.connect(tmp_path/'gemini-text.sqlite3') as db:
        assert db.execute('SELECT COUNT(*) FROM requests WHERE state="running"').fetchone()[0]==1
        assert db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0]==1
        assert db.execute('SELECT COUNT(*) FROM policy_changes').fetchone()[0]==int(edited==1)
    chosen.close()


def test_higher_project_policy_does_not_authorize_paid_call_under_free_only(tmp_path,monkeypatch):
    now=datetime.now(timezone.utc).isoformat();monkeypatch.setenv('GEMINI_API_KEY','test-only-key')
    chosen=client(tmp_path,billing_tier='paid',spend_policy='free_only',tier_confirmed_at=now,price_confirmed_at=now,
        input_usd_per_million=1,output_usd_per_million=2,data_use_accepted=True)
    before=chosen.config.model_dump()
    assert change(tmp_path)['revision']==1
    with pytest.raises(ProviderError,match='Только бесплатно'):chosen.generate_text('A paid request is forbidden')
    assert chosen.config.model_dump()==before and chosen.paid_approved is True
    assert not (tmp_path/'provider-ledger.sqlite3').exists()
    with sqlite3.connect(tmp_path/'gemini-text.sqlite3') as db:
        assert db.execute('SELECT COUNT(*) FROM attempts').fetchone()[0]==0
        assert db.execute('SELECT COUNT(*) FROM requests').fetchone()[0]==0
    chosen.close()
