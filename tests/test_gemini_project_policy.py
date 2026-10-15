"""Local queue policy updates never contact Google or erase its cooldown."""
from concurrent.futures import ThreadPoolExecutor
import sqlite3
import time
from types import SimpleNamespace

import httpx
import pytest
from fastapi.testclient import TestClient

from autotube.gemini import GeminiTextConfig,GeminiTextClient,GeminiDeferred,project_limit_status,update_project_limits
from studio.api import create_app


def client(path,**values):
    config=GeminiTextConfig(project_id='queue-project',model='gemini-fixture',**values)
    ctx=SimpleNamespace(data_dir=path,job_id='policy-test',check_cancel=lambda:None)
    return GeminiTextClient(config,ctx,transport=httpx.MockTransport(lambda _:pytest.fail('No provider request is allowed')))


def update(path,**values):
    return update_project_limits(path,project_id='queue-project',requests_per_minute=12,max_parallel=2,expected_revision=0,confirm=True,**values)


def test_explicit_increase_keeps_cooldown_usage_and_old_profile_cannot_lower_project(tmp_path):
    first=client(tmp_path,requests_per_minute=2);first.close()
    blocked=time.time()+120
    with sqlite3.connect(tmp_path/'gemini-text.sqlite3') as db:
        db.execute('UPDATE projects SET blocked_until=?',(blocked,))
        db.execute('INSERT INTO attempts VALUES(?,?)',('queue-project',time.time()))
    result=update(tmp_path)
    assert result['effective_requests_per_minute']==12 and result['revision']==1
    assert result['blocked_until']==blocked and result['policy']=='explicit_project_policy'
    low=client(tmp_path,requests_per_minute=2,max_parallel=1)
    high=client(tmp_path,requests_per_minute=500,max_parallel=16)
    assert project_limit_status(low.config,tmp_path)['effective_requests_per_minute']==12
    assert project_limit_status(low.config,tmp_path)['next_requests_per_minute']==2
    assert project_limit_status(high.config,tmp_path)['next_requests_per_minute']==12
    with pytest.raises(GeminiDeferred):high._claim('waiting','script')
    with sqlite3.connect(tmp_path/'gemini-text.sqlite3') as db:
        assert db.execute('SELECT count(*) FROM attempts').fetchone()[0]==1
        assert db.execute('SELECT count(*) FROM requests').fetchone()[0]==0
        assert db.execute('SELECT count(*) FROM policy_changes').fetchone()[0]==1
    low.close();high.close()


def test_updates_reject_active_requests_and_stale_revision(tmp_path):
    first=client(tmp_path,requests_per_minute=4,max_parallel=1)
    first._claim('active','script')
    with pytest.raises(ValueError,match='завершения текущих'):update(tmp_path)
    first._update('active','complete',text='preserved')
    result=update(tmp_path)
    assert result['revision']==1
    with pytest.raises(ValueError,match='изменилась'):update(tmp_path)
    with sqlite3.connect(tmp_path/'gemini-text.sqlite3') as db:
        assert db.execute('SELECT text FROM requests WHERE digest=?',('active',)).fetchone()[0]=='preserved'
    first.close()


def test_conservative_decrease_invalidates_old_policy_view(tmp_path):
    high=client(tmp_path,requests_per_minute=20);high.close()
    low=client(tmp_path,requests_per_minute=2);low.close()
    with pytest.raises(ValueError,match='изменилась'):update(tmp_path)
    assert project_limit_status(high.config,tmp_path)['revision']==1


def test_two_policy_editors_cannot_overwrite_each_other(tmp_path):
    first=client(tmp_path);first.close()
    def change(_):
        try:return update(tmp_path)['revision']
        except ValueError:return 'stale'
    with ThreadPoolExecutor(max_workers=2) as pool:results=list(pool.map(change,range(2)))
    assert sorted(results,key=str)==[1,'stale']


def test_mixed_timeout_profile_and_legacy_migration_keep_running_lease(tmp_path):
    path=tmp_path/'gemini-text.sqlite3'
    with sqlite3.connect(path) as db:
        db.executescript("""CREATE TABLE projects(project TEXT PRIMARY KEY,rpm INTEGER NOT NULL,parallel INTEGER NOT NULL,blocked_until REAL NOT NULL DEFAULT 0);
        CREATE TABLE requests(digest TEXT PRIMARY KEY,project TEXT NOT NULL,model TEXT NOT NULL,stage TEXT NOT NULL,state TEXT NOT NULL,started REAL NOT NULL,retry_at REAL NOT NULL DEFAULT 0,text TEXT,details TEXT);
        INSERT INTO projects VALUES('queue-project',5,1,0);""")
        db.execute('INSERT INTO requests VALUES(?,?,?,?,?,?,0,NULL,NULL)',('legacy','queue-project','gemini-fixture','script','running',time.time()-120))
    before=project_limit_status(GeminiTextConfig(project_id='queue-project'),tmp_path)
    assert before['revision']==0 and before['effective_requests_per_minute']==5
    short=client(tmp_path,timeout_seconds=5)
    with pytest.raises(GeminiDeferred):short._claim('new','script')
    with pytest.raises(ValueError,match='завершения текущих'):update(tmp_path)
    with sqlite3.connect(path) as db:
        row=db.execute("SELECT deadline-started FROM requests WHERE digest='legacy'").fetchone()
        assert row[0]==660
    short.close()


def test_policy_http_requires_explicit_change_and_preserves_free_only_profiles(tmp_path):
    app=create_app(tmp_path);http=TestClient(app);headers={'X-Felinema':'1'}
    profile_before=http.get('/api/autotube/config').json()
    response=http.get('/api/gemini/project-policy',params={'project_id':'queue-project'})
    assert response.status_code==200 and not response.json()['persisted']
    assert not (tmp_path/'gemini-text.sqlite3').exists()
    body={'project_id':'queue-project','requests_per_minute':12,'max_parallel':2,'expected_revision':0,'confirm':False}
    assert http.post('/api/gemini/project-policy',headers=headers,json=body).status_code==400
    assert not (tmp_path/'gemini-text.sqlite3').exists()
    body['confirm']=True
    assert http.post('/api/gemini/project-policy',json=body).status_code==403
    result=http.post('/api/gemini/project-policy',headers=headers,json=body)
    assert result.status_code==200 and result.json()['revision']==1
    assert http.post('/api/gemini/project-policy',headers=headers,json=body).status_code==400
    assert http.get('/api/autotube/config').json()==profile_before
