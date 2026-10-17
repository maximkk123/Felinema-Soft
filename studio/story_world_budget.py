"""World-scope money/proof attribution without rewriting historical operations."""
from __future__ import annotations
import hashlib
import json
from decimal import Decimal,ROUND_CEILING
from .cloud import UnknownOutcome


def world_operations(ledger, job_id):
    """Include linked legacy CountTokens; never charge another job's cached count.

    Unlinked legacy counts cannot be assigned a purpose reliably. Count them
    conservatively in this job's world scope; a known other-purpose link excludes
    them. Original stage, request hash and reservation remain immutable.
    """
    with ledger.connect() as db:
        rows=[dict(row) for row in db.execute('SELECT o.*,t.document AS tariff_document FROM operations o LEFT JOIN billing_reservation_tariffs t ON t.operation_id=o.operation_id WHERE o.job_id=? ORDER BY o.created',(job_id,))]
    links={}
    for row in rows:
        basis=json.loads(row['tariff_document']) if row['tariff_document'] else {}
        if basis.get('count_operation'):links.setdefault(basis['count_operation'],[]).append(row['stage'])
    result=[]
    for row in rows:
        scope=row['stage'] if row['stage'].startswith('world_extract:') else None
        if row['provider']=='gemini' and row['stage']=='gemini_count_tokens':
            destinations=links.get(row['request_hash'],[])
            world=[stage for stage in destinations if stage.startswith('world_extract:')]
            if world:
                row['world_scope_stages']=[stage+':count_tokens' for stage in world]
                row['world_attribution']='linked_legacy_count'
            elif not destinations:
                row['world_scope_stages']=[]
                row['world_attribution']='unattributed_same_job_count_conservative'
            else:continue
        elif scope:row['world_scope_stages']=[scope]
        else:continue
        row.pop('tariff_document',None)
        result.append(row)
    return result


def phase_operations(rows, stage):
    return [row for row in rows if any(item==stage or item.startswith(stage+':') for item in row['world_scope_stages']) or row.get('world_attribution')=='unattributed_same_job_count_conservative']


def operation_proofs(rows):
    fields={'operation_id','request_hash','job_id','provider','model','status','stage','reservation_micros','confirmed_micros','world_scope_stages','world_attribution'}
    return [{key:value for key,value in row.items() if key in fields} for row in rows]


def accounted(rows):
    return sum(row['confirmed_micros'] if row['confirmed_micros'] is not None else row['reservation_micros'] for row in rows)/1e6


def request_profile(config):
    """Semantic request controls; approval, money and key contents are not copied."""
    provider=config.resolved_text_provider()
    result={'provider':provider,'model':config.text_model,'output_tokens':config.world_extraction.max_output_tokens}
    if provider=='gemini':
        result.update(config.gemini.model_dump(include={'model','max_output_tokens','project_id','profile_id','key_env','thinking_budget','billing_tier'}))
    elif provider=='openai':result.update(config.openai_text.model_dump(include={'model','max_output_tokens','key_env'}))
    elif provider=='local_model':result.update(model=config.local_text_model,endpoint=config.local_text_endpoint)
    return result


def guard_new_request(config, saved, rows):
    # Cross-model/profile/revision changes cannot hide an unresolved paid call.
    for row in rows:
        uncertain=row['status']=='outcome_unknown' or (row['provider']=='gemini' and row['status'] in {'submitting','submitted'})
        if uncertain and row['confirmed_micros'] is None and row['reservation_micros']>0:
            raise UnknownOutcome('Исход прежней операции анализа мира неизвестен; смена модели, профиля или версии не разрешает новую оплату. Нужна сверка.')
    expected=request_profile(config)
    frozen=saved.get('request_profile')
    if frozen is not None and frozen!=expected:
        raise ValueError('Профиль незавершённого анализа мира изменился; задайте новую версию анализа явно после сверки прежних операций.')
    # Older unfinished records did not freeze thinking. Do not infer a new
    # request profile from mutable settings or silently change an old request.
    if frozen is None and saved.get('status') not in {None,'not_started'} and rows and expected['provider']=='gemini':
        raise ValueError('Незавершённый прежний анализ не имеет закреплённого профиля запроса; проверьте журнал и задайте новую версию явно.')
    return expected


def count_credit(config, prompt, ledger):
    """Current exact cached CountTokens removes only its quoted remaining cost."""
    if config.resolved_text_provider()!='gemini' or config.gemini.billing_tier!='paid':return 0.
    chosen=config.gemini
    payload={'contents':[{'role':'user','parts':[{'text':prompt}]}], 'generationConfig':{
        'maxOutputTokens':min(config.world_extraction.max_output_tokens,chosen.max_output_tokens),
        'responseMimeType':'application/json','thinkingConfig':{'thinkingBudget':chosen.thinking_budget}}}
    full={'model':'models/'+chosen.model,**payload}
    digest=hashlib.sha256(json.dumps({'project':chosen.project_id,'full_request':full,'method':'countTokens'},sort_keys=True).encode()).hexdigest()
    row=ledger.get('gemini:'+digest)
    if not row or row['status']!='succeeded' or not row.get('response_json'):return 0.
    try:
        text=json.loads(row['response_json'])['text'];receipt=json.loads(text)
        sha=hashlib.sha256(json.dumps(full,sort_keys=True,separators=(',',':')).encode()).hexdigest()
        if receipt['request_sha256']!=sha or type(receipt['total_tokens']) is not int or receipt['total_tokens']<0:return 0.
    except (ValueError,KeyError,TypeError):return 0.
    return ceil_money(chosen.count_tokens_reservation_usd or 0.)


def ceil_money(amount):
    return float((Decimal(str(amount))*1000000).to_integral_value(rounding=ROUND_CEILING)/1000000)


def remaining_reserve(config, quote, phases, current, rows, prompt, ledger):
    total=0.
    for stage in phases[phases.index(current):]:
        generation=[row for row in rows if row['stage']==stage]
        if any(row['status'] not in {'failed_confirmed','cancelled'} for row in generation):continue
        amount=ceil_money(quote['unit_estimated_usd'])
        if config.resolved_text_provider()=='gemini' and config.gemini.billing_tier=='paid':
            count=Decimal(str(config.gemini.count_tokens_reservation_usd))
            generation=sum((Decimal(part['unit_price_usd'])*Decimal(str(part['units']))/quote['units'] for part in quote['components'] if part['unit'] in {'input_token','output_token'}),Decimal(0))
            amount=ceil_money(generation)+ceil_money(count)
        if stage==current:amount=max(0.,amount-count_credit(config,prompt,ledger))
        total+=amount
    return total


def request_errors(quote):
    # A fresh all-pass quote is useful for planning, but current runtime cap
    # compares actual prior spend + only remaining work after cached recovery.
    return [error for error in quote['errors'] if error!='Резерв всех частей и согласования превышает лимит извлечения мира.']
