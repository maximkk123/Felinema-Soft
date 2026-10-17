"""CountTokens financial attribution; original hashes/old rows remain immutable."""
import hashlib
import json

import httpx
import pytest

from studio.cloud import BudgetLedger,BudgetExceeded
from studio.account_admission import explicit_reservation_basis
from studio.providers import ProviderError
from test_gemini_token_budget_v7 import client,config,response


def old_count(chosen, *, prompt='World source', stage='gemini_count_tokens'):
    cfg=chosen.config
    full={'model':'models/'+cfg.model,'contents':[{'role':'user','parts':[{'text':prompt}]}],
        'generationConfig':{'maxOutputTokens':cfg.max_output_tokens,'responseMimeType':'application/json',
                            'thinkingConfig':{'thinkingBudget':cfg.thinking_budget}}}
    digest=hashlib.sha256(json.dumps({'project':cfg.project_id,'full_request':full,'method':'countTokens'},sort_keys=True).encode()).hexdigest()
    return chosen._execute_request({'generateContentRequest':full},digest,stage,None,cfg.count_tokens_reservation_usd,
        explicit_reservation_basis(cfg.model+':countTokens',cfg.count_tokens_reservation_usd,'User-reviewed CountTokens allowance; not proof of free tokenization'),
        method='countTokens',operation_model=cfg.model+':countTokens'),digest


def test_new_count_charge_is_in_caller_scope_even_without_generation_reserve(tmp_path,monkeypatch):
    calls=[]
    def handler(request):calls.append(request);return response(request)
    chosen=client(tmp_path,monkeypatch,handler=handler);chosen.budget_usd=.0012
    stage='world_extract:synthetic-plan:chunk:001'
    with pytest.raises(BudgetExceeded):chosen.generate_text('World source',stage=stage)
    chosen.close()
    assert len(calls)==1
    with BudgetLedger(tmp_path).connect() as db:
        rows=db.execute("SELECT * FROM operations WHERE job_id=? AND stage LIKE ?",('token-test','world_extract:synthetic-plan:%')).fetchall()
        assert len(rows)==1 and rows[0]['stage']==stage+':count_tokens'
        assert rows[0]['reservation_micros']==1000 and rows[0]['status']=='succeeded' and rows[0]['confirmed_micros'] is None


def test_original_generic_count_replays_same_hash_and_links_without_rewriting_charge(tmp_path,monkeypatch):
    calls=[]
    def handler(request):calls.append(request);return response(request)
    chosen=client(tmp_path,monkeypatch,handler=handler)
    _,digest=old_count(chosen);ledger=BudgetLedger(tmp_path);before=ledger.get('gemini:'+digest)
    assert before['stage']=='gemini_count_tokens'
    assert chosen.generate_text('World source',stage='world_extract:synthetic-plan:reconcile')
    chosen.close()
    assert len(calls)==2 and sum(request.url.path.endswith(':countTokens') for request in calls)==1
    assert ledger.get('gemini:'+digest)==before
    with ledger.connect() as db:
        row=db.execute("SELECT * FROM operations WHERE stage='world_extract:synthetic-plan:reconcile'").fetchone()
        basis=json.loads(db.execute('SELECT document FROM billing_reservation_tariffs WHERE operation_id=?',(row['operation_id'],)).fetchone()[0])
        assert basis['count_operation']==before['request_hash']
        assert db.execute('SELECT COUNT(*) FROM operations').fetchone()[0]==2


def test_shared_count_cache_stays_with_first_purchasing_job_not_double_attributed(tmp_path,monkeypatch):
    calls=[]
    def handler(request):calls.append(request);return response(request)
    first=client(tmp_path,monkeypatch,handler=handler)
    first.generate_text('World source',stage='world_extract:first:chunk:001');first.close()
    second=client(tmp_path,monkeypatch,handler=handler);second.ctx.job_id='second-job'
    second.generate_text('World source',stage='world_extract:second:chunk:001');second.close()
    assert len(calls)==3 and sum(request.url.path.endswith(':countTokens') for request in calls)==1
    ledger=BudgetLedger(tmp_path)
    assert ledger.summary('token-test')['total_accounted_usd']==.001401
    assert ledger.summary('second-job')['total_accounted_usd']==.000401
    with ledger.connect() as db:
        row=db.execute("SELECT * FROM operations WHERE endpoint LIKE '%:countTokens'").fetchone()
        assert row['job_id']=='token-test' and row['stage']=='world_extract:first:chunk:001:count_tokens'


def test_legacy_unresolved_generic_count_cannot_escape_through_new_stage(tmp_path,monkeypatch):
    calls=[]
    def handler(request):calls.append(request);raise httpx.ReadTimeout('Synthetic unknown local outcome')
    chosen=client(tmp_path,monkeypatch,handler=handler)
    with pytest.raises(ProviderError):old_count(chosen)
    with pytest.raises(ProviderError):chosen.generate_text('World source',stage='world_extract:new:chunk:001')
    chosen.close();assert len(calls)==1
    with BudgetLedger(tmp_path).connect() as db:
        rows=db.execute('SELECT stage,status FROM operations').fetchall()
        assert [(row['stage'],row['status']) for row in rows]==[('gemini_count_tokens','outcome_unknown')]
