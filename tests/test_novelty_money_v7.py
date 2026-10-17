"""Real adapter/SQLite contracts with synthetic HTTP; no paid live requests."""
import json
import socket

import httpx
import pytest

from autotube.models import StoryConfig
from autotube.openai_text import OpenAITextClient
from autotube.originality import reserve_semantic_plot
from autotube.novelty_catalog import connect,NoveltyIncomplete
from autotube.novelty_review import accepted_review
from studio.cloud import ProviderClient,BudgetLedger,UnknownOutcome
from studio.runtime import JobContext
from novelty_fixture import novelty_reply
from test_novelty_catalog_v7 import reservation


def setup(path,monkeypatch,handler,*,budget=2,model='fixture-semantic-v1',approved=True):
    monkeypatch.setenv('OPENAI_API_KEY','contract-key-only')
    monkeypatch.setattr('studio.cloud.socket.getaddrinfo',lambda *a,**kw:[(socket.AF_INET,socket.SOCK_STREAM,6,'',('93.184.216.34',443))])
    ctx=JobContext(path,'owned-review',lambda _:None,lambda:False,lambda *_:None)
    cfg=StoryConfig(text_provider='openai',openai_text={'model':model,'reservation_usd_per_call':.1},max_video_budget_usd=budget,paid_generation_approved=approved)
    provider=ProviderClient(path,ctx.job_id,budget,approved=approved,ctx=ctx,transport=httpx.MockTransport(handler))
    ctx._story_text_client=OpenAITextClient(cfg.openai_text,ctx,budget_usd=budget,paid_approved=approved,provider_client=provider)
    return cfg,ctx,provider


def run(path,cfg,ctx,source='A complete story crosses the harbor and reaches its final ending.'):
    return reserve_semantic_plot(path,'candidate','main','The crossing',source,ctx=ctx,config=cfg)


def answer(request):
    assert request.method=='POST' and request.url.path=='/v1/chat/completions'
    prompt=json.loads(request.content)['messages'][0]['content']
    return httpx.Response(200,json={'choices':[{'finish_reason':'stop','message':{'content':json.dumps(novelty_reply(prompt))}}]})


def test_full_allpass_budget_blocks_before_http_and_success_restores_keyless(tmp_path,monkeypatch):
    with connect(tmp_path) as db:
        for i in range(81):reservation(db,f'old-{i:03d}')
    calls=[]
    def handle(request):calls.append(request);return answer(request)
    cfg,ctx,client=setup(tmp_path,monkeypatch,handle,budget=.39)
    with pytest.raises(NoveltyIncomplete,match='ALL remaining'):run(tmp_path,cfg,ctx)
    assert calls==[] and BudgetLedger(tmp_path).summary()['operation_count']==0
    client.close()
    cfg,ctx,client=setup(tmp_path,monkeypatch,handle,budget=.4)
    report=run(tmp_path,cfg,ctx)
    assert len(calls)==4 and report['comparison_count']==81
    assert BudgetLedger(tmp_path).summary()['total_accounted_usd']==pytest.approx(.4)
    client.close();monkeypatch.delenv('OPENAI_API_KEY')
    cfg.paid_generation_approved=False
    del ctx._story_text_client
    assert run(tmp_path,cfg,ctx)['cache_hit']
    assert len(calls)==4


def test_unknown_outcome_blocks_source_model_and_profile_alias_repurchase(tmp_path,monkeypatch):
    with connect(tmp_path) as db:reservation(db,'old')
    calls=[]
    def handle(request):
        calls.append(request)
        if len(calls)==2:raise httpx.ReadTimeout('Synthetic lost response after submission',request=request)
        return answer(request)
    cfg,ctx,client=setup(tmp_path,monkeypatch,handle)
    with pytest.raises(UnknownOutcome):run(tmp_path,cfg,ctx)
    assert len(calls)==2 and accepted_review(tmp_path,'candidate','main','A complete story crosses the harbor and reaches its final ending.') is None
    client.close()
    for changes in ({},{'openai_text':cfg.openai_text.model_copy(update={'model':'fixture-semantic-v2'})}):
        changed=cfg.model_copy(update=changes)
        with pytest.raises(UnknownOutcome,match='previous paid novelty'):run(tmp_path,changed,ctx,'Changed full narration and ending.')
    replacement=JobContext(tmp_path,'replacement-job',lambda _:None,lambda:False,lambda *_:None)
    replacement._story_text_client=ctx._story_text_client
    with pytest.raises(UnknownOutcome,match='previous paid novelty'):run(tmp_path,cfg,replacement,'Another revision under a replacement job ID.')
    assert len(calls)==2 and len(BudgetLedger(tmp_path).summary()['unknown_operations'])==1


def test_restart_reuses_canonical_and_current_cap_is_checked_before_next_post(tmp_path,monkeypatch):
    with connect(tmp_path) as db:
        for i in range(81):reservation(db,f'old-{i:03d}')
    calls=[];ctx_holder=[]
    def handle(request):
        calls.append(request)
        result=answer(request)
        if len(calls)==1:
            # Technical interruption between completed requests, no unknown payment.
            ctx_holder[0].config.max_video_budget_usd=.25
        return result
    cfg,ctx,client=setup(tmp_path,monkeypatch,handle,budget=.4)
    from types import SimpleNamespace
    ctx_holder.append(SimpleNamespace(config=cfg))
    # The Story cap is frozen for the invocation; emulate restart after the first
    # response using the current channel-cap callback in the shared executor.
    from autotube.novelty_review import review_and_reserve
    from autotube.novelty_quotes import story_profile,story_quote
    invoke=lambda prompt,stage:json.loads(ctx._story_text_client.generate_text(prompt,stage=stage))
    with pytest.raises(NoveltyIncomplete,match='ALL remaining'):
        review_and_reserve(tmp_path,'candidate','main','The crossing','Complete full source and its ending.',ctx=ctx,
            profile=story_profile(cfg),unit_quote=story_quote(cfg,tmp_path),invoke=invoke,budget_usd=lambda:cfg.max_video_budget_usd)
    assert len(calls)==1
    cfg.max_video_budget_usd=.25
    replacement=JobContext(tmp_path,'replacement-known',lambda _:None,lambda:False,lambda *_:None)
    replacement_client=ProviderClient(tmp_path,replacement.job_id,.4,approved=True,ctx=replacement,transport=httpx.MockTransport(handle))
    replacement._story_text_client=OpenAITextClient(cfg.openai_text,replacement,budget_usd=.4,paid_approved=True,provider_client=replacement_client)
    new_invoke=lambda prompt,stage:json.loads(replacement._story_text_client.generate_text(prompt,stage=stage))
    with pytest.raises(NoveltyIncomplete,match='ALL remaining'):
        review_and_reserve(tmp_path,'candidate','main','The crossing','Complete full source and its ending.',ctx=replacement,
            profile=story_profile(cfg),unit_quote=story_quote(cfg,tmp_path),invoke=new_invoke,budget_usd=lambda:cfg.max_video_budget_usd)
    assert len(calls)==1
    cfg.max_video_budget_usd=.4
    result=review_and_reserve(tmp_path,'candidate','main','The crossing','Complete full source and its ending.',ctx=ctx,
        profile=story_profile(cfg),unit_quote=story_quote(cfg,tmp_path),invoke=invoke,budget_usd=lambda:cfg.max_video_budget_usd)
    assert result['comparison_count']==81 and len(calls)==4
    assert BudgetLedger(tmp_path).summary()['operation_count']==4
    replacement_client.close();client.close()


def test_channel_ownership_and_changed_final_local_rules_cannot_reuse_approval(tmp_path,monkeypatch):
    calls=[]
    def handle(request):calls.append(request);return answer(request)
    cfg,ctx,client=setup(tmp_path,monkeypatch,handle)
    run(tmp_path,cfg,ctx);assert len(calls)==1
    with pytest.raises(NoveltyIncomplete,match='another channel'):
        reserve_semantic_plot(tmp_path,'candidate','other','Different','Another full source.',ctx=ctx,config=cfg)
    local=cfg.model_copy(update={'text_provider':'local_rules'})
    with pytest.raises(NoveltyIncomplete,match='Final narration differs'):run(tmp_path,local,ctx,'Commentary changed the actual final words.')
    assert len(calls)==1
    client.close()
