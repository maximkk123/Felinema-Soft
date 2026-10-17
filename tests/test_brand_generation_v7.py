"""Real image HTTP contracts and ledger accounting; no paid external request."""
import base64
from datetime import datetime,timezone
import io
import json
import uuid
import httpx
from PIL import Image
import pytest
from autotube.service import AutoTubeService
from autotube.onboarding_projects import OnboardingProjects
from studio import brand_generation as bg
from studio.cloud import BudgetLedger
from studio.openai_images import OpenAIImageConfig,image_allowance_scope
from studio.providers import ProviderError


@pytest.fixture
def project(tmp_path,monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','synthetic-contract-key')
    service=AutoTubeService(tmp_path,lambda _:pytest.fail('No render'),lambda:[],lambda _:None)
    config=service.config();config.budget.paid_operations_approved=True;service.save_config(config.model_dump())
    settings=OpenAIImageConfig(request_cost_usd=.1,full_cost_allowance_confirmed=True,price_verified_at=datetime.now(timezone.utc).isoformat())
    settings.allowance_scope=image_allowance_scope(settings,width=256,height=256)
    projects=OnboardingProjects(service)
    row=projects.create({'generator':{'mode':'api','provider':'openai','count':3,'width':256,'height':256,'setup_budget_usd':.5,'openai_image':settings.model_dump()}})
    return service,projects,row,str(uuid.uuid4())


def response(index):
    data=io.BytesIO();Image.new('RGB',(256,256),(index*40,70,120)).save(data,'PNG')
    return httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(data.getvalue()).decode()}]})


def transport(monkeypatch,handler):
    actual=bg.generate_openai_image
    monkeypatch.setattr(bg,'generate_openai_image',lambda *a,**kw:actual(*a,**kw,transport=httpx.MockTransport(handler)))


def run(project):
    service,_,row,request=project
    return bg.generate_backgrounds(service,row,request,row['revision'],bg.quote_generation(service,row)['input_sha256'])


def test_full_batch_reserved_before_http_then_replay_keyless_and_cap_shared(project,monkeypatch):
    service,projects,row,request=project;calls=[];ledger=BudgetLedger(service.data_dir)
    def handle(req):
        calls.append(req)
        accounted=ledger.summary(job_id='brand-setup:'+row['id'])['total_accounted_usd']
        assert accounted==pytest.approx(.3)
        return response(len(calls))
    transport(monkeypatch,handle)
    result=run(project)
    assert result['status']=='completed' and len(calls)==3
    hashes=set()
    for variant in result['variants']:
        asset=__import__('studio.store',fromlist=['Store']).Store(service.data_dir).asset(variant['asset_id'])
        with Image.open(asset['path']) as image:assert image.size==(256,256)
        hashes.add(variant['sha256'])
    assert len(hashes)==3
    summary=ledger.summary(job_id='brand-setup:'+row['id'])
    assert summary['operation_count']==3 and summary['total_accounted_usd']==pytest.approx(.3)
    monkeypatch.delenv('OPENAI_API_KEY')
    cfg=service.config();cfg.budget.paid_operations_approved=False;service.save_config(cfg.model_dump())
    assert run(project)==result and len(calls)==3
    quote=bg.quote_generation(service,row)
    assert any('уже учтёнными' in error for error in quote['errors'])
    with pytest.raises(ProviderError):bg.generate_backgrounds(service,row,str(uuid.uuid4()),1,quote['input_sha256'])
    assert len(calls)==3


def test_no_permission_or_whole_batch_budget_means_zero_http(project,monkeypatch):
    service,projects,row,request=project
    transport(monkeypatch,lambda _:pytest.fail('No HTTP before full approval/reserve'))
    cfg=service.config();cfg.budget.paid_operations_approved=False;service.save_config(cfg.model_dump())
    with pytest.raises(ProviderError,match='не разрешены'):run(project)
    assert BudgetLedger(service.data_dir).summary(job_id='brand-setup:'+row['id'])['total_accounted_usd']==0
    cfg.budget.paid_operations_approved=True;cfg.budget.monthly_limit_usd=.2;service.save_config(cfg.model_dump())
    with pytest.raises(ProviderError,match='Месячного лимита'):run(project)
    assert BudgetLedger(service.data_dir).summary(job_id='brand-setup:'+row['id'])['total_accounted_usd']==0


def test_unknown_response_never_blind_resubmits_cancel_only_frees_remaining_hold(project,monkeypatch):
    service,_,row,request=project;calls=[]
    def handler(req):calls.append(req);raise httpx.ReadTimeout('accepted result unknown',request=req)
    transport(monkeypatch,handler)
    with pytest.raises(ProviderError):run(project)
    assert len(calls)==1
    assert bg.list_generations(service,row['id'])[0]['status']=='outcome_unknown'
    with pytest.raises(ProviderError):run(project)
    assert len(calls)==1
    cancelled=bg.cancel_generation(service,row['id'],request)
    assert cancelled['cancel_requested']
    assert BudgetLedger(service.data_dir).summary(job_id='brand-setup:'+row['id'])['total_accounted_usd']==pytest.approx(.1)
    assert len(calls)==1


def test_crash_after_paid_response_recovers_cache_without_key_or_approval(project,monkeypatch):
    service,projects,row,request=project;calls=[]
    row=projects.save(row['id'],row['document']|{'generator':row['document']['generator']|{'count':1}},1)
    project=(service,projects,row,request)
    transport(monkeypatch,lambda req:(calls.append(req),response(1))[1])
    register=bg._register
    monkeypatch.setattr(bg,'_register',lambda *a,**kw:(_ for _ in ()).throw(RuntimeError('crash before asset registration')))
    with pytest.raises(RuntimeError,match='crash'):run(project)
    monkeypatch.setattr(bg,'_register',register)
    monkeypatch.delenv('OPENAI_API_KEY')
    cfg=service.config();cfg.budget.paid_operations_approved=False;service.save_config(cfg.model_dump())
    result=run(project)
    assert result['status']=='completed' and len(calls)==1
    assert BudgetLedger(service.data_dir).summary(job_id='brand-setup:'+row['id'])['total_accounted_usd']==pytest.approx(.1)


def test_cancel_during_first_response_keeps_paid_asset_and_stops_remaining(project,monkeypatch):
    service,_,row,request=project;calls=[]
    def handler(req):
        calls.append(req);bg.cancel_generation(service,row['id'],request)
        return response(1)
    transport(monkeypatch,handler)
    with pytest.raises(Exception):run(project)
    result=bg.list_generations(service,row['id'])[0]
    assert result['cancel_requested'] and result['status']=='cancelled'
    assert len(calls)==1
    assert BudgetLedger(service.data_dir).summary(job_id='brand-setup:'+row['id'])['total_accounted_usd']==pytest.approx(.1)


def test_changed_tariff_invalidates_quote_before_new_request(project,monkeypatch):
    service,projects,row,request=project
    row=projects.save(row['id'],row['document']|{'generator':{'mode':'api','provider':'fal'}},1)
    quote=bg.quote_generation(service,row)
    actual=bg.pricing_model
    def revised(*a):
        info=actual(*a);info['price']={**info['price'],'usd':info['price']['usd']*2};return info
    monkeypatch.setattr(bg,'pricing_model',revised)
    from studio.store import Conflict
    with pytest.raises(Conflict,match='Смета относится'):bg.generate_backgrounds(service,row,request,row['revision'],quote['input_sha256'])
    assert BudgetLedger(service.data_dir).summary(job_id='brand-setup:'+row['id'])['operation_count']==0


def test_lowered_project_cap_blocks_new_calls_but_preserves_cached_first_result(project,monkeypatch):
    service,projects,row,request=project;calls=[]
    transport(monkeypatch,lambda req:(calls.append(req),response(1))[1])
    actual=bg._register
    monkeypatch.setattr(bg,'_register',lambda *a,**kw:(_ for _ in ()).throw(RuntimeError('crash')))
    with pytest.raises(RuntimeError,match='crash'):run(project)
    monkeypatch.setattr(bg,'_register',actual)
    current=projects.save(row['id'],row['document']|{'generator':row['document']['generator']|{'setup_budget_usd':.15}},1)
    with pytest.raises(ProviderError,match='Бюджет выпуска превышен'):run((service,projects,current,request))
    assert len(calls)==1
    result=bg.list_generations(service,row['id'])[0]
    assert len(result['variants'])==1 and result['variants'][0]['status']=='ready'


@pytest.mark.parametrize('cancel',[False,True])
def test_promoted_channel_batch_release_uses_its_original_channel_scope(project,monkeypatch,cancel):
    service,projects,row,request=project;calls=[]
    projects.promote(row['id'],1);row=projects.get(row['id']);project=(service,projects,row,request)
    def handler(req):
        calls.append(req)
        if cancel:bg.cancel_generation(service,row['id'],request)
        return response(len(calls))
    transport(monkeypatch,handler)
    if cancel:
        from studio.runtime import Cancelled
        with pytest.raises(Cancelled):run(project)
    else:
        first=run(project)
        assert run(project)==first and len(calls)==3
    hold=BudgetLedger(service.data_dir).get('brand-hold:'+bg._hash([row['id'],request]))
    assert hold['channel_id']==row['channel_id'] and hold['status']=='batch_released' and hold['reservation_micros']==0


def test_cancel_before_batch_reserve_does_not_leave_unspent_hold(project,monkeypatch):
    service,_,row,request=project
    actual=BudgetLedger.reserve_batch
    def reserve(ledger,*args,**kwargs):
        bg.cancel_generation(service,row['id'],request)
        return actual(ledger,*args,**kwargs)
    monkeypatch.setattr(BudgetLedger,'reserve_batch',reserve)
    transport(monkeypatch,lambda _:pytest.fail('Cancelled before any provider request'))
    from studio.runtime import Cancelled
    with pytest.raises(Cancelled):run(project)
    hold=BudgetLedger(service.data_dir).get('brand-hold:'+bg._hash([row['id'],request]))
    assert hold['status']=='batch_released' and hold['reservation_micros']==0
    assert BudgetLedger(service.data_dir).summary(job_id='brand-setup:'+row['id'])['total_accounted_usd']==0


def test_stale_read_cannot_send_after_edit_or_project_deletion(project,monkeypatch):
    service,projects,row,request=project
    transport(monkeypatch,lambda _:pytest.fail('No stale provider call'))
    projects.save(row['id'],row['document']|{'name':'Edited since initial read'},1)
    from studio.store import Conflict,NotFound
    with pytest.raises(Conflict,match='изменился после сметы'):run(project)
    with pytest.raises(ValueError,match='история|История'):projects.delete(row['id'],2)
    other=projects.create(row['document']);projects.delete(other['id'],1)
    with pytest.raises(NotFound,match='не найден'):run((service,projects,other,request))
