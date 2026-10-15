"""Official-schema/real-image transport contracts. Never calls a paid endpoint."""
import base64
from datetime import datetime,timezone
import hashlib
import io
import json
from pathlib import Path

import httpx
from PIL import Image
import pytest
from pydantic import ValidationError

from studio.cloud import BudgetLedger,UnknownOutcome,BudgetExceeded
from studio.openai_images import OpenAIImageConfig,generate_openai_image,openai_image_estimate,openai_image_preflight,image_allowance_scope
from studio.providers import ProviderError
from studio.runtime import JobContext


def png(width=64,height=48,color='#123456'):
    output=io.BytesIO();Image.new('RGB',(width,height),color).save(output,format='PNG');return output.getvalue()


def settings(**kwargs):
    width=kwargs.pop('width',64);height=kwargs.pop('height',48);hashes=kwargs.pop('reference_sha256',[]);count=kwargs.pop('max_reference_count',len(hashes))
    value=OpenAIImageConfig(request_cost_usd=.25,full_cost_allowance_confirmed=True,price_verified_at=datetime.now(timezone.utc).isoformat(),**kwargs)
    value.allowance_scope=image_allowance_scope(value,width=width,height=height,reference_sha256=hashes,max_reference_count=count)
    return value


def context(root,job='image-job',channel='channel-A'):
    return JobContext(root,job,lambda _:None,lambda:False,lambda *_:None,{'channel_id':channel,'channel_daily_limit_usd':2,'channel_monthly_limit_usd':5})


def generate(root,config,transport,**kwargs):
    return generate_openai_image(config,'A newly painted harbor at dusk.',root/'image.png',context(root),width=64,height=48,budget_usd=2,paid_approved=True,scene_id='scene-001',transport=httpx.MockTransport(transport),**kwargs)


def test_unknown_price_is_not_zero_and_no_request_without_approval(tmp_path,monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','contract-test-key')
    unverified=OpenAIImageConfig()
    quote=openai_image_estimate(unverified,count=20,paid_approved=True)
    assert quote['estimated_usd'] is None and quote['price_status']=='unverified'
    with pytest.raises(ProviderError,match='неизвестная цена'):
        generate(tmp_path,unverified,lambda _:pytest.fail('Unknown-price request'))
    with pytest.raises(ProviderError,match='не разрешена'):
        generate_openai_image(settings(),'scene',tmp_path/'never.png',context(tmp_path),width=64,height=48,budget_usd=2,paid_approved=False,transport=httpx.MockTransport(lambda _:pytest.fail('Unapproved request')))


@pytest.mark.parametrize('quality',['low','medium','high','xhigh','max','auto'])
def test_official_sunburst_generation_schema_and_decoded_image(tmp_path,monkeypatch,quality):
    monkeypatch.setenv('OPENAI_API_KEY','contract-test-key');calls=[]
    def transport(request):
        calls.append(request);body=json.loads(request.content)
        assert request.url=='https://api.openai.com/v1/images/generations'
        assert body['model']=='gpt-image-2.5-sunburst-2026-09-08'
        assert body['quality']==quality and body['size']=='64x48' and body['n']==1
        assert body['moderation']=='auto'
        assert not {'response_format','style','input_fidelity','seed'} & body.keys()
        return httpx.Response(200,json={'created':1,'data':[{'b64_json':base64.b64encode(png()).decode()}],'usage':{'input_tokens':10,'output_tokens':20,'total_tokens':30}},headers={'x-request-id':'req-contract-1'})
    result=generate(tmp_path,settings(quality=quality),transport)
    assert len(calls)==1 and result['request_id']=='req-contract-1'
    with Image.open(result['path']) as image:assert image.size==(64,48) and image.format=='PNG'
    ledger=BudgetLedger(tmp_path).summary('image-job')
    assert ledger['total_accounted_usd']==.25 and ledger['billing_reconciled'] is False
    assert result['billing_confirmed_usd'] is None and result['usage']['total_tokens']==30


def test_actual_reference_bytes_are_multipart_edits_and_cache_survives_key_removal(tmp_path,monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','contract-test-key');calls=[]
    refs=[]
    for n in range(2):
        path=tmp_path/f'ref{n}.png';path.write_bytes(png(color=['red','blue'][n]));refs.append(path)
    def transport(request):
        calls.append(request)
        assert request.url=='https://api.openai.com/v1/images/edits'
        assert request.headers['content-type'].startswith('multipart/form-data; boundary=')
        assert request.content.count(b'name="image[]"')==2
        assert all(path.read_bytes() in request.content for path in refs)
        assert b'name="input_fidelity"' not in request.content and b'name="moderation"' not in request.content
        return httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(png()).decode()}]})
    cfg=settings(reference_sha256=[hashlib.sha256(path.read_bytes()).hexdigest() for path in refs]);result=generate(tmp_path,cfg,transport,references=refs)
    assert result['reference_sha256']==[hashlib.sha256(path.read_bytes()).hexdigest() for path in refs]
    Path(result['path']).unlink();monkeypatch.delenv('OPENAI_API_KEY')
    cfg.full_cost_allowance_confirmed=False;cfg.allowance_scope=None
    # Cached paid bytes need neither a new API key nor new spending permission.
    replay=generate_openai_image(cfg,'A newly painted harbor at dusk.',tmp_path/'restored.png',context(tmp_path),width=64,height=48,references=refs,budget_usd=2,paid_approved=False,scene_id='scene-001',transport=httpx.MockTransport(lambda _:pytest.fail('Replay sent a POST')))
    assert Path(replay['path']).read_bytes()==png() and len(calls)==1
    assert BudgetLedger(tmp_path).summary('image-job')['operation_count']==1


def test_unknown_network_outcome_retains_reserve_and_never_resubmits(tmp_path,monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','contract-test-key');calls=[]
    def fail(request):calls.append(request);raise httpx.ReadTimeout('response lost',request=request)
    with pytest.raises(UnknownOutcome):generate(tmp_path,settings(),fail)
    with pytest.raises(UnknownOutcome):generate(tmp_path,settings(),lambda _:pytest.fail('Duplicate paid generation'))
    assert len(calls)==1
    summary=BudgetLedger(tmp_path).summary('image-job')
    assert summary['total_accounted_usd']==.25 and len(summary['unknown_operations'])==1


def test_wrong_size_or_invalid_image_is_cached_without_second_payment(tmp_path,monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','contract-test-key')
    response=lambda _:httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(png(32,32)).decode()}]})
    with pytest.raises(ProviderError,match='requested format and size'):generate(tmp_path,settings(),response)
    with pytest.raises(ProviderError,match='requested format and size'):generate(tmp_path,settings(),lambda _:pytest.fail('Paid repair must be explicit'))
    assert not (tmp_path/'image.png').exists()
    assert BudgetLedger(tmp_path).summary('image-job')['total_accounted_usd']==.25


def test_size_reference_limit_and_budget_fail_before_http(tmp_path,monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','contract-test-key')
    assert any('16' in error for error in openai_image_preflight(settings(),paid_approved=True,width=100,height=64))
    assert openai_image_preflight(settings(width=3840,height=2160),paid_approved=True,width=3840,height=2160)==[]
    assert openai_image_preflight(settings(),paid_approved=True,width=4096,height=2160)
    with pytest.raises(ProviderError,match='16 референсных'):
        generate(tmp_path,settings(),lambda _:pytest.fail('Too many refs'),references=[tmp_path/'missing']*17)
    with pytest.raises(BudgetExceeded):
        generate_openai_image(settings(),'scene',tmp_path/'limited.png',context(tmp_path),width=64,height=48,budget_usd=.20,paid_approved=True,transport=httpx.MockTransport(lambda _:pytest.fail('Over-budget request')))
    with pytest.raises(ValidationError):OpenAIImageConfig(background='transparent',output_format='jpeg')


def test_official_schema_files_match_pinned_hashes_and_model_quality():
    folder=Path(__file__).resolve().parents[1]/'docs/provider-schemas/openai-images'
    manifest=json.loads((folder/'manifest.json').read_text())
    for item in manifest['files']:
        assert hashlib.sha256((folder/item['file']).read_bytes()).hexdigest()==item['sha256']
        assert manifest['commit'] in item['url']
    params=(folder/'image_generate_params.py').read_text()
    assert 'gpt-image-2.5-sunburst' in params and '"xhigh"' in params and '"max"' in params


def test_verified_estimate_available_before_permission_and_without_key(monkeypatch):
    monkeypatch.delenv('OPENAI_API_KEY',raising=False)
    quote=openai_image_estimate(settings(width=1280,height=720),count=4,paid_approved=False,width=1280,height=720)
    assert quote['estimated_usd']==1 and quote['billing_confirmed'] is False
    assert quote['errors']==[]


def test_allowance_is_bound_to_dimensions_quality_and_reference_bytes_before_request(tmp_path,monkeypatch):
    monkeypatch.setenv('OPENAI_API_KEY','offline-key')
    cfg=settings()
    assert openai_image_estimate(cfg,width=1280,height=720)['estimated_usd'] is None
    cfg.quality='max'
    with pytest.raises(ProviderError,match='подтверждённый резерв'):generate(tmp_path,cfg,lambda _:pytest.fail('Stale quality allowance'))
    cfg=settings()
    ref=tmp_path/'new.png';ref.write_bytes(png())
    with pytest.raises(ProviderError,match='подтверждённый резерв'):generate(tmp_path,cfg,lambda _:pytest.fail('Unquoted reference'),references=[ref])
    cfg.allowance_scope=None
    assert openai_image_estimate(cfg,width=64,height=48)['estimated_usd'] is None
    assert BudgetLedger(tmp_path).summary('image-job')['operation_count']==0


def test_scoped_plan_allowance_accepts_subsets_but_not_more_images_or_unknown_hashes():
    hashes=[hashlib.sha256(str(index).encode()).hexdigest() for index in range(20)]
    cfg=settings(reference_sha256=hashes,max_reference_count=10)
    assert openai_image_estimate(cfg,width=64,height=48,reference_count=10,reference_sha256=hashes)['estimated_usd']==.25
    assert openai_image_estimate(cfg,width=64,height=48,reference_count=2,reference_sha256=hashes[2:4])['estimated_usd']==.25
    assert openai_image_estimate(cfg,width=64,height=48,reference_count=11,reference_sha256=hashes)['estimated_usd'] is None
    assert openai_image_estimate(cfg,width=64,height=48,reference_count=1,reference_sha256=[None])['estimated_usd'] is None
