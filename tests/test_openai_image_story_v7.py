"""Real Story render using official-adapter HTTP fixtures, not live AI output."""
import base64
from datetime import datetime,timezone
import hashlib
import io
import json
from pathlib import Path

import httpx
from PIL import Image,ImageDraw

from autotube.models import StoryConfig
from autotube.story import run_story
from studio.cloud import BudgetLedger
from studio.media import probe
from studio.runtime import JobContext


def test_real_story_uses_gpt_images_reference_bytes_and_thumbnail_without_network(tmp_path,monkeypatch):
    import studio.openai_images as adapter
    monkeypatch.setenv('OPENAI_API_KEY','offline-contract-key')
    reference=tmp_path/'style.png'
    Image.new('RGB',(256,256),'#f0d0a0').save(reference)
    asset={'id':'style','category':'image','path':str(reference),'hash':hashlib.sha256(reference.read_bytes()).hexdigest()}
    calls=[]
    def transport(request):
        assert request.url=='https://api.openai.com/v1/images/edits'
        assert reference.read_bytes() in request.content
        calls.append(request)
        image=Image.new('RGB',(256,256),['#153450','#305028','#403059'][len(calls)-1])
        painter=ImageDraw.Draw(image);painter.ellipse((50,70,190,210),fill='#f4bd62');painter.rectangle((115,30,140,100),fill='#fff3ca')
        raw=io.BytesIO();image.save(raw,format='PNG')
        return httpx.Response(200,json={'data':[{'b64_json':base64.b64encode(raw.getvalue()).decode()}]},headers={'x-request-id':f'fixture-{len(calls)}'})
    actual_generate=adapter.generate_openai_image
    def offline_generate(*args,**kwargs):
        return actual_generate(*args,**kwargs,transport=httpx.MockTransport(transport))
    monkeypatch.setattr(adapter,'generate_openai_image',offline_generate)
    blocks=[{'block_id':'light','text':'A light glows in the harbor.','heading':'The light','visual_prompt':'A bright harbor light.','motion_prompt':'Slow atmospheric movement.'},
            {'block_id':'gate','text':'Then a gate opens near the water.','heading':'The gate','visual_prompt':'An open harbor gate.','motion_prompt':'Gentle environmental movement.'}]
    config=StoryConfig(mode='faceless',language='en',voice='en',script_text='\n\n'.join(block['text'] for block in blocks),story_blocks=blocks,
        generation_count=2,text_provider='local_rules',image_provider='openai',image_size_mode='custom',image_width=256,image_height=256,
        animation_provider='camera',output_resolution='480p',target_duration_seconds=10,clip_seconds=3,paid_generation_approved=True,
        visual_references=[{'asset_id':'style','role':'style','version':2,'sha256':asset['hash']}],
        openai_image={'request_cost_usd':.10,'full_cost_allowance_confirmed':True,'price_verified_at':datetime.now(timezone.utc).isoformat()},
        thumbnail_style={'source':'generate','generation_prompt':'A harbor light and open gate','title':'Harbor lights'})
    config.openai_image.allowance_scope=adapter.image_allowance_scope(config.openai_image,width=256,height=256,reference_sha256=[asset['hash']],max_reference_count=1)
    ctx=JobContext(tmp_path,'gpt-story-contract',lambda ident:asset if ident=='style' else None,lambda:False,lambda *_:None)
    result=run_story(config,tmp_path/'output',ctx)
    output=tmp_path/'output';media=probe(output/'output.mp4')
    assert media['has_audio'] and media['width']==854 and media['height']==480 and media['duration']>2
    assert len(calls)==3
    timeline=json.loads((output/'blocks.json').read_text())
    assert [scene['block_id'] for scene in timeline['scenes']]==['light','gate']
    assert all(scene['image']['actual_provider']['provider']=='openai' for scene in timeline['scenes'])
    assert all(scene['image']['actual_provider']['reference_sha256']==[asset['hash']] for scene in timeline['scenes'])
    assert (output/'thumbnail.jpg').is_file() and (output/'thumbnail-source.png').is_file()
    summary=BudgetLedger(tmp_path).summary('gpt-story-contract')
    assert summary['operation_count']==3 and summary['total_accounted_usd']==.3
    assert summary['confirmed_spend_usd']==0 and summary['billing_reconciled'] is False
    assert result['plan']['is_ai_i2v'] is False
    # Completed physical artifacts remain usable after spending permission and
    # credentials are revoked. This must not enter any generation adapter.
    monkeypatch.delenv('OPENAI_API_KEY')
    def unexpected_generation(*args,**kwargs):
        raise AssertionError('Completed receipt must bypass image generation')
    monkeypatch.setattr(adapter,'generate_openai_image',unexpected_generation)
    revoked=config.model_copy(update={'paid_generation_approved':False,'max_video_budget_usd':0})
    resumed=run_story(revoked,output,ctx)
    assert resumed['completed_result_reused'] is True and resumed['paid_api_calls']==0
    assert len(calls)==3
    assert BudgetLedger(tmp_path).summary('gpt-story-contract')==summary
    # A changed export is a real cache-only render, not a completed-result
    # shortcut: reuse source images and full voices without any API adapter.
    cached=revoked.model_copy(update={'generation_policy':'cache_only','output_resolution':'720p','subtitle_font_size':54})
    cached.openai_image=cached.openai_image.model_copy(update={'allowance_scope':None,'full_cost_allowance_confirmed':False,'price_verified_at':''})
    rebuilt=run_story(cached,tmp_path/'cached-render',ctx)
    rebuilt_media=probe(tmp_path/'cached-render'/'output.mp4')
    assert (rebuilt_media['width'],rebuilt_media['height'])==(1280,720)
    assert rebuilt['cache_hits']=={'audio':2,'images':2,'motion':0}
    assert rebuilt['paid_api_calls']==0 and len(calls)==3
    assert BudgetLedger(tmp_path).summary('gpt-story-contract')==summary
    # This is transport + physical render evidence. The endpoint was never contacted.
