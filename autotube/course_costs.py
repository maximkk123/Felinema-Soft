"""Read-only setup attribution and durable attempts, separate from provider bills."""
from __future__ import annotations

from contextlib import closing, contextmanager
from datetime import datetime, timezone
import json
import sqlite3

from studio.cost_attribution import is_course_setup_job


def _now():
    return datetime.now(timezone.utc).isoformat(timespec='seconds')


def initialize(db):
    db.execute('''CREATE TABLE IF NOT EXISTS course_proposal_attempts(
        operation TEXT PRIMARY KEY,channel TEXT NOT NULL,provider TEXT NOT NULL,model TEXT NOT NULL,
        reference_job_id TEXT,phase TEXT NOT NULL,error TEXT,created TEXT NOT NULL,updated TEXT NOT NULL)''')


@contextmanager
def proposal_attempt(service, channel_id, operation, provider, model, reference_job_id=None):
    with service.db() as db:
        db.execute('BEGIN IMMEDIATE')
        prior=db.execute('SELECT channel,provider,model,reference_job_id FROM course_proposal_attempts WHERE operation=?',(operation,)).fetchone()
        if prior and tuple(prior)!=(channel_id,provider,model,reference_job_id):
            raise ValueError('This proposal identity already belongs to another executor or reference binding; create a new explicit proposal instead of relabeling its costs')
        db.execute('INSERT INTO course_proposal_attempts VALUES(?,?,?,?,?,?,?,?,?) ON CONFLICT(operation) DO UPDATE SET phase=excluded.phase,error=NULL,updated=excluded.updated',
                   (operation,channel_id,provider,model,reference_job_id,'preparing',None,_now(),_now()))
    try:
        yield
    except Exception as exc:
        from studio.runtime import redact
        with service.db() as db:
            db.execute('UPDATE course_proposal_attempts SET phase=?,error=?,updated=? WHERE operation=?',
                       ('failed',redact(str(exc))[:1200],_now(),operation))
        raise
    else:
        with service.db() as db:
            db.execute('UPDATE course_proposal_attempts SET phase=?,updated=? WHERE operation=?',('response_available',_now(),operation))


def course_setup_costs(service, channel_id):
    service.channel_config(channel_id)
    with service.db() as db:
        attempts=[dict(row) for row in db.execute('SELECT * FROM course_proposal_attempts WHERE channel=? ORDER BY created,operation',(channel_id,))]
        courses=[dict(row) for row in db.execute('SELECT id,version,state,method,evidence FROM courses WHERE channel=? ORDER BY version',(channel_id,))]
        reservations=[dict(row) for row in db.execute('SELECT label,amount,created FROM budget WHERE channel=? ORDER BY id',(channel_id,))]
    versions={}
    local_versions=[]
    for course in courses:
        evidence=json.loads(course.pop('evidence'))
        job=evidence.get('proposal_job_id')
        if job:versions.setdefault(job,[]).append(course)
        elif course['method']=='local':local_versions.append(course)
    attempts_by_job={'autotube:course-'+row['operation']:row for row in attempts}
    # No ledger initialization/migration and no reservation merely to view costs.
    operations=[]
    path=service.data_dir/'provider-ledger.sqlite3'
    if path.exists():
        with closing(sqlite3.connect(path.resolve().as_uri()+'?mode=ro',uri=True,timeout=30)) as db:
            db.row_factory=sqlite3.Row
            if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='operations'").fetchone():
                columns={row['name'] for row in db.execute('PRAGMA table_info(operations)')}
                if 'channel_id' in columns:
                    operations=[dict(row) for row in db.execute("SELECT operation_id,job_id,stage,provider,model,status,created,updated,reservation_micros,confirmed_micros FROM operations WHERE channel_id=? AND (job_id LIKE 'autotube:course-%' OR job_id LIKE 'reference-vision:%') ORDER BY created,operation_id",(channel_id,)) if is_course_setup_job(row['job_id'])]
    groups={job:{'job_id':job,'attempt':attempt,'versions':versions.get(job,[]),'operations':[]} for job,attempt in attempts_by_job.items()}
    for operation in operations:
        job=operation['job_id'];group=groups.setdefault(job,{'job_id':job,'attempt':None,'versions':versions.get(job,[]),'operations':[]})
        group['operations'].append({key:operation[key] for key in ('operation_id','stage','provider','model','status','created','updated')}
            | {'reserved_estimate_usd':operation['reservation_micros']/1e6,
               'confirmed_spend_usd':None if operation['confirmed_micros'] is None else operation['confirmed_micros']/1e6})
    selected_reservations=[row for row in reservations if (
        row['label'].startswith('role:course-') or row['label'].startswith('reference-vision:'))]
    for group in groups.values():
        group['known_local_only']=bool(group['attempt'] and group['attempt']['provider']=='local_model' and group['attempt']['phase']=='response_available' and not group['operations'])
        group['unknown_outcome']=any(row['status'] in ('submitting','outcome_unknown') for row in group['operations'])
        group['status']='outcome_unknown' if group['unknown_outcome'] else 'candidate_saved' if group['versions'] else group['attempt']['phase'] if group['attempt'] else 'historical_provider_operation'
        group['attribution']='original_channel_owner; shared cached reference analysis counted once'
    confirmed=[row['confirmed_micros'] for row in operations if row['confirmed_micros'] is not None]
    return {'channel_id':channel_id,'currency':'USD','scope':'all_recorded_periods','no_generation':True,
        'billing_reconciled':False,'groups':list(groups.values()),'local_rule_versions':local_versions,
        'provider_confirmed_spend_usd':sum(confirmed)/1e6 if confirmed else None,
        'provider_unconfirmed_estimate_usd':sum(row['reservation_micros'] for row in operations if row['confirmed_micros'] is None)/1e6,
        'provider_operation_count':len(operations),'provider_receipt_absent':not operations,
        'unknown_operation_ids':[row['operation_id'] for row in operations if row['status'] in ('submitting','outcome_unknown')],
        'workflow_reservation_usd':round(sum(row['amount'] for row in selected_reservations),6),
        'accounting':'Workflow reservations and provider amounts are separate records of the same work; never add them. Missing receipts do not establish zero cost.'}
