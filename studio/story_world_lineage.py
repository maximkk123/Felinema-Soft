"""Server-issued, pinned reuse of a reviewed world in a cache-only child.

A public execution_context claim alone is insufficient: the nonce must match a
persisted receipt and this job's unique external_id. No paid permission is copied.
"""
from __future__ import annotations
import json
from pathlib import Path
from uuid import uuid4
from filelock import FileLock
from .store import Store,Conflict
from .story_world_extraction import _binding,_job_config,_root,digest,read_extraction,validate_candidate

KEY='world_extraction_lineage'
MAX_DEPTH=8


def _source(directory,ident,visited):
    if ident in visited or len(visited)>=MAX_DEPTH:raise Conflict('Цепочка исходных миров циклическая или слишком длинная; пересоберите от исходного проверенного задания.')
    store=Store(directory);job=store.job(ident)
    if job['status'] in {'queued','running'}:raise Conflict('Исходное задание снова выполняется; прежний мир нельзя переносить одновременно с изменением.')
    config=_job_config(job);record=read_extraction(directory,ident);decision=record.get('decision') or {}
    if decision.get('revoked') is True:raise Conflict('Исходное разрешение мира отозвано.')
    if decision.get('expires_at'):
        from datetime import datetime,timezone
        if not isinstance(decision['expires_at'],str):raise Conflict('Срок разрешения мира некорректен.')
        try:expiry=datetime.fromisoformat(decision['expires_at'].replace('Z','+00:00'))
        except (ValueError,TypeError):raise Conflict('Срок разрешения мира некорректен.') from None
        if expiry.tzinfo is None or expiry<=datetime.now(timezone.utc):raise Conflict('Разрешение мира истекло; требуется новое явное решение.')
    if config.world_extraction.mode!='review' or record.get('status')!='approved' or not record.get('candidate'):raise Conflict('Исходное решение о мире отсутствует или отозвано.')
    if decision.get('job_revision')!=job['revision'] or decision.get('candidate_sha256')!=record['candidate_sha256'] or decision.get('source_sha256')!=record['source']['sha256'] or decision.get('baseline_world_sha256')!=record['binding']['baseline_world_sha256']:
        raise Conflict('Разрешение исходного мира больше не соответствует его версии, кандидату или источнику.')
    if digest(_binding(config,record['source']))!=record['identity']:raise Conflict('Подготовленный исходник или авторский мир изменился после проверки.')
    validate_candidate(config,record['source'],record['candidate'])
    if decision.get('kind')=='inherited_source_approval':
        validate_lineage(directory,job,config,visited=visited|{ident})
    elif decision.get('kind')!='explicit_user_review':raise Conflict('Нет проверяемого явного решения пользователя об исходном мире.')
    # Proof must exist in the immutable journal as well as its mutable pointer.
    proof=_root(directory,ident)/'world-extraction-history'/(digest(record)+'.json')
    if not proof.is_file() or proof.is_symlink() or json.loads(proof.read_text())!=record:raise Conflict('Неизменяемое доказательство одобрения мира отсутствует или повреждено.')
    return job,config,record


def _pins(job,record):
    return {'source_job_id':job['id'],'source_revision':job['revision'],
        'source_config_sha256':digest(job['config']),'source_execution_context_sha256':digest(job.get('execution_context') or {}),
        'source_identity_sha256':record['identity'],'source_sha256':record['source']['sha256'],
        'candidate_sha256':record['candidate_sha256'],'world_sha256':digest(record['candidate']['world']),
        'baseline_world_sha256':record['binding']['baseline_world_sha256'],
        'decision_sha256':digest(record['decision']),'source_record_sha256':digest(record)}


def issue_receipt(directory,source,child_config,external_id):
    """Only called by the source-job rebuild route; returns no spending grant."""
    original=_job_config(source)
    if original.world_extraction.mode=='off' and child_config.world_extraction.mode=='off':return None
    if original.world_extraction.mode!=child_config.world_extraction.mode:raise Conflict('Пересборка не включает и не отключает извлечение мира; требуется отдельная явная проверка.')
    if child_config.generation_policy!='cache_only' or child_config.paid_generation_approved:raise Conflict('Перенос решения мира разрешён только без новой генерации.')
    from .job_revisions import _edit_lock
    root=_root(directory,source['id']);store=Store(directory)
    with _edit_lock(root),FileLock(str(root/'.world-extraction.lock'),timeout=0):
        current,_,record=_source(directory,source['id'],set())
        if current['revision']!=source['revision']:raise Conflict('Исходное задание изменилось при подготовке пересборки.')
        identity=digest(_binding(child_config,record['source']))
        if identity!=record['identity']:raise Conflict('Смысловые входы сценария/мира изменены. Нужна новая явная проверка; cache_only не покупает новый анализ.')
        receipt={'version':2,'external_id':external_id,'child_preparation_identity_sha256':identity,**_pins(current,record)}
        with store.connection(write=True) as db:
            db.execute('CREATE TABLE IF NOT EXISTS world_extraction_lineage(token TEXT PRIMARY KEY,external_id TEXT UNIQUE NOT NULL,receipt_json TEXT NOT NULL)')
            prior=db.execute('SELECT token,receipt_json FROM world_extraction_lineage WHERE external_id=?',(external_id,)).fetchone()
            if prior:
                if json.loads(prior['receipt_json'])!=receipt:raise Conflict('Этот запрос пересборки уже связан с другим решением мира.')
                token=prior['token']
            else:
                token=uuid4().hex
                db.execute('INSERT INTO world_extraction_lineage VALUES(?,?,?)',(token,external_id,json.dumps(receipt,sort_keys=True)))
    return {'token':token,**receipt}


def validate_lineage(directory,job,config,*,visited=None):
    claim=(job.get('execution_context') or {}).get(KEY)
    if not claim:return None
    if not isinstance(claim,dict) or not isinstance(claim.get('token'),str):raise Conflict('Некорректное серверное подтверждение переноса мира.')
    if config.generation_policy!='cache_only' or config.paid_generation_approved:raise Conflict('Перенесённый мир не даёт разрешения на новую платную или локальную генерацию.')
    store=Store(directory)
    with store.connection() as db:
        if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='world_extraction_lineage'").fetchone():raise Conflict('Серверное подтверждение переноса мира отсутствует.')
        row=db.execute('SELECT receipt_json FROM world_extraction_lineage WHERE token=?',(claim.get('token'),)).fetchone()
    if not row:raise Conflict('Неизвестное серверное подтверждение переноса мира.')
    receipt=json.loads(row['receipt_json'])
    if claim!={'token':claim['token'],**receipt} or job.get('external_id')!=receipt['external_id'] or (job.get('execution_context') or {}).get('story_rebuild_source_job_id')!=receipt['source_job_id']:
        raise Conflict('Подтверждение мира принадлежит другому заданию или было изменено.')
    source,_,record=_source(directory,receipt['source_job_id'],visited or {job['id']})
    if _pins(source,record)!={key:receipt.get(key) for key in _pins(source,record)}:raise Conflict('Исходный мир, решение или версия изменились после постановки пересборки.')
    if digest(_binding(config,record['source']))!=receipt['child_preparation_identity_sha256']:raise Conflict('Подготовленный текст/мир дочернего задания изменён; нужна новая явная проверка.')
    return record


def validate_job_lineage(config,ctx):
    store=Store(ctx.data_dir);job=store.job(ctx.job_id)
    if (getattr(ctx,'execution_context',{}) or {}).get(KEY)!=job.get('execution_context',{}).get(KEY):raise Conflict('Контекст переноса мира отличается от сохранённого задания.')
    return validate_lineage(ctx.data_dir,job,config)


def reuse_parent_world(config,source,root,ctx):
    """Validate again against the actual prepared blocks, then copy provenance."""
    from .story_world_extraction import _save_record,compiled_config
    record=validate_job_lineage(config,ctx)
    if record is None:return None
    if source!=record['source']:raise Conflict('Подготовленные слова/ID не совпали с полным исходником проверенного мира.')
    candidate,_=validate_candidate(config,source,record['candidate']);job=Store(ctx.data_dir).job(ctx.job_id)
    parent=job['execution_context'][KEY]['source_job_id']
    proofs=[{'response_file':record['response_file'],'response_sha256':record['response_sha256']},*record.get('part_responses',[])]
    from .runtime import atomic_json
    import hashlib
    for proof in proofs:
        raw=_root(ctx.data_dir,parent)/proof['response_file'];destination=Path(root)/proof['response_file']
        raw_value=json.loads(raw.read_text())
        if destination.exists() and (destination.is_symlink() or json.loads(destination.read_text())!=raw_value):raise Conflict('Скопированный исходный ответ мира повреждён.')
        if not destination.exists():atomic_json(destination,raw_value)
        if hashlib.sha256(destination.read_bytes()).hexdigest()!=proof['response_sha256']:raise Conflict('Контрольная сумма перенесённого ответа мира не совпала.')
    copied={**record,'job_id':ctx.job_id,'status':'approved','lineage':job['execution_context'][KEY],
        'provider_operations_origin_job_id':parent,'new_provider_operations':[],
        'cost_scope':'reused_parent_analysis_no_new_charge',
        'decision':{'kind':'inherited_source_approval','job_revision':job['revision'],'source_sha256':source['sha256'],
                    'baseline_world_sha256':record['binding']['baseline_world_sha256'],'candidate_sha256':record['candidate_sha256'],
                    'lineage_receipt_sha256':digest(job['execution_context'][KEY])}}
    _save_record(Path(root),copied)
    return compiled_config(config,source,candidate.world)
