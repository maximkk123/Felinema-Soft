"""Review exact synthesis inputs before the first voice/image request.

The renderer owns preparation/translation and actual TTS phrase boundaries.
This module only binds their final text to the original evidence and the
existing bounded editorial adapters. No automatic repair loop is introduced.
"""
from __future__ import annotations

import json
from pathlib import Path

from .factual import digest


def preparation_identity(config):
    value=config.model_dump()
    # Only prepared words/selection inputs; visual/timing/voice delivery changes
    # do not authorize replacing the source, commentary or translation.
    fields=('title','script_text','input_mode','adapt_script','generation_count','clip_seconds','language','language_profile','translations',
            'pronunciation','text_provider','text_model','local_text_model','local_text_endpoint','gemini','openai_text')
    data={key:value.get(key) for key in fields}
    data['blocks']=[{'block_id':item['block_id'],'text':item['text'],'heading':item['heading']} for item in value['story_blocks']]
    data['commentary']=value['audio']['commentary']
    data['subtitle_texts']=[cue['text'] for cue in value['subtitle_cues']] if value['subtitle_cues'] is not None else None
    data['hook']={key:item for key,item in value['hook'].items() if key not in {'approved','budget_usd','request_estimate'}}
    return digest(data)


def check_preparation_binding(config,ctx):
    binding=ctx.execution_context.get('factual_review')
    if binding and (digest(config.script_text)!=binding['original_script_sha256'] or preparation_identity(config)!=binding['preparation_sha256']):
        raise ValueError('Factual source or speech preparation inputs changed; create an explicit episode revision before any new request')
    if binding:
        from .service import AutoTubeService
        from .config import Production
        from .factual import source_rows
        service=AutoTubeService(Path(ctx.data_dir),lambda _:None,lambda:[],lambda _:None)
        episode=service.episode(binding['episode_id'])
        original=json.loads((service.directory/'episodes'/episode['id']/'quality_report.json').read_text())
        if episode['channel']!=binding['channel_id'] or digest(original)!=binding['original_review_sha256'] or original['sources_sha256']!=binding['sources_sha256']:
            raise ValueError('Original factual evidence changed; completed replay and new requests remain blocked')
        policy=Production.model_validate(json.loads(episode['config'])['production']).factual
        if policy.source_mode=='provided' and digest(source_rows(policy,ctx.data_dir))!=binding['sources_sha256']:
            raise ValueError('Original factual sources changed; completed replay and new requests remain blocked')



def render_binding(workflow,story):
    from studio.runtime import atomic_json
    report=json.loads((workflow.directory/'quality_report.json').read_text(encoding='utf-8'))
    if report.get('status')!='automated_review_passed' or not report.get('claim_ledger'):
        raise ValueError('Final spoken review requires the original accepted factual ledger')
    value={'version':1,'episode_id':workflow.episode['id'],'channel_id':workflow.episode['channel'],
           'original_review_sha256':digest(report),'original_script_sha256':report['script_sha256'],
           'sources_sha256':report['sources_sha256'],'preparation_sha256':preparation_identity(story)}
    path=workflow.directory/'factual-render-binding.json'
    if path.exists() and json.loads(path.read_text())!=value:
        raise ValueError('Original factual review binding changed; create an explicit episode revision')
    atomic_json(path,value)
    return value


def review_spoken(config,segments,ctx,output_dir,*,hook_manifest=None,display_segments=None):
    binding=ctx.execution_context.get('factual_review')
    if not binding:return None
    check_preparation_binding(config,ctx)
    from .config import AutoTubeConfig, Production
    from .service import AutoTubeService
    from .workflows import Workflow
    from .story import voice_phrase_plan
    from studio.language_profiles import resolve_languages
    from studio.runtime import atomic_json
    service=AutoTubeService(Path(ctx.data_dir),lambda _:None,lambda:[],lambda _:None)
    episode=service.episode(binding['episode_id'])
    if episode['channel']!=binding['channel_id']:
        raise ValueError('Final spoken review belongs to another channel')
    frozen=json.loads(episode['config'])
    original_config=AutoTubeConfig.model_validate(frozen['config'])
    production=Production.model_validate(frozen['production'])
    workflow=Workflow(service,episode,original_config,production)
    original=json.loads((workflow.directory/'quality_report.json').read_text(encoding='utf-8'))
    if digest(original)!=binding['original_review_sha256'] or original['sources_sha256']!=binding['sources_sha256']:
        raise ValueError('Original factual evidence changed before final spoken review')
    languages=resolve_languages(config.language_profile,config.language)
    voice_config=config.model_copy(update={'language':languages['voice_locale']})
    rows=[]
    for item in segments:
        selected_voice=voice_config
        voiced=item['kind']!='hook' or config.hook.voice_provider!='none'
        if item['kind']=='hook':
            selected_voice=voice_config.model_copy(deep=True)
            if config.hook.voice_provider=='local':
                selected_voice.tts_provider='local';selected_voice.voice=config.hook.voice_id or languages['voice_locale']
            elif config.hook.voice_id:selected_voice.voice=config.hook.voice_id
        plan=voice_phrase_plan(item['text'],selected_voice)
        synthesis=' '.join(part['synthesis_text'] for part in plan['parts']) if voiced else item['text']
        source=item.get('source_text',item['text'])
        rows.append({'id':item['id'],'block_id':item.get('block_id'),'kind':item['kind'],'voiced':voiced,
                     'source_text':source,'source_sha256':digest(source),'display_text':item['text'],
                     'display_sha256':digest(item['text']),'synthesis_text':synthesis,'synthesis_sha256':digest(synthesis),
                     'synthesis_parts':plan['parts'] if voiced else [],'source_language':languages['script_language'],
                     'voice_language':languages['voice_locale'],'pronunciation':plan['pronunciation'] if voiced else None})
    rows.extend(display_segments or [])
    payload={'version':1,'segments':rows,'original_review_sha256':digest(original),'sources_sha256':original['sources_sha256'],
             'hook':hook_manifest,'truth_guarantee':False,'scope':'Exact final narration/commentary/hook synthesis, caption text and packaging content; measured timing is attached later'}
    identity=digest(payload)
    path=workflow.directory/'final-spoken'/'input.json'
    if path.exists():
        saved=json.loads(path.read_text())
        if saved.get('input_sha256')!=identity or saved.get('input')!=payload:
            raise ValueError('Final spoken inputs changed after review preparation; create an explicit episode revision before new requests')
    atomic_json(path,{'input_sha256':identity,'input':payload})
    text='\n\n'.join(row['synthesis_text'] for row in rows)
    scenes=[{'narration':row['synthesis_text'],'segment_id':row['id'],'block_id':row['block_id'],'kind':row['kind']} for row in rows]
    workflow.context=ctx;workflow.roles.ctx=ctx
    workflow._final_spoken_context={'original_review':original,'provenance':payload,'input_sha256':identity,
                                    'media_job_id':ctx.job_id,'cache_only':config.generation_policy=='cache_only'}
    report=workflow.review(text,prefix='final-spoken/',scenes=scenes,final_spoken=workflow._final_spoken_context)
    result={'version':1,'input_sha256':identity,'input':payload,'review':report,'review_sha256':digest(report),
            'spoken_text':'\n\n'.join(row['synthesis_text'] for row in rows if row['voiced']),
            'spoken_sha256':digest('\n\n'.join(row['synthesis_text'] for row in rows if row['voiced']))}
    atomic_json(output_dir/'spoken-review.json',result)
    atomic_json(workflow.directory/'final-spoken'/'accepted.json',{'input_sha256':identity,'review_sha256':digest(report),
                                                                  'spoken_sha256':result['spoken_sha256']})
    return result


def packaging_segments(metadata):
    rows=[{'id':key,'text':metadata[key]} for key in ('title','description') if metadata.get(key)]
    rows.extend({'id':f'tag-{index+1:03d}','text':text} for index,text in enumerate(metadata.get('tags',[])) if text)
    rows.extend({'id':f'chapter-{index+1:03d}','text':chapter['title']} for index,chapter in enumerate(metadata.get('chapters',[])) if chapter.get('title'))
    return rows


def prepare_display(config,scenes,speech,hook,ctx,text_client,text_identity,cache_stage):
    from .story import voice_phrase_plan,prepare_packaging_text
    from studio.language_profiles import resolve_languages,translate_segments
    languages=resolve_languages(config.language_profile,config.language)
    voice_config=config.model_copy(update={'language':languages['voice_locale']})
    if config.subtitle_cues is not None:
        captions=[{'id':f'cue-{index+1:06d}','text':cue['text']} for index,cue in enumerate(config.subtitle_cues)]
    else:
        phrases=[part['text'] for item in speech if item['kind']!='hook' for part in voice_phrase_plan(item['text'],voice_config)['parts']]
        captions=[{'id':f'cue-{index+1:06d}','text':text} for index,text in enumerate(phrases)]
    if hook and hook['selected']['text']:captions.append({'id':'hook','text':hook['selected']['text']})
    localized,_=translate_segments(config,'subtitles',captions,languages['voice_locale'],languages['subtitle_language'],cache_stage=cache_stage,client=text_client)
    narration='\n\n'.join(scene['narration'] for scene in scenes)
    metadata=prepare_packaging_text(config,narration,[scene['heading'] for scene in scenes],ctx,text_client,text_identity)
    packaging=packaging_segments(metadata)
    for row in packaging:
        if row['id'].startswith('chapter-') or (row['id']=='title' and config.resolved_text_provider()=='local_rules'):
            row['language']=languages['script_language']
    localized_packaging,_=translate_segments(config,'packaging',packaging,languages['voice_locale'],languages['packaging_language'],cache_stage=cache_stage,client=text_client)
    result=[]
    for kind,values in [('caption',localized),('packaging',localized_packaging)]:
        for item in values:
            result.append({'id':kind+':'+item['id'],'display_id':item['id'],'block_id':None,'kind':kind,'voiced':False,
                           'source_text':item['source_text'],'source_sha256':item['source_sha256'],
                           'display_text':item['text'],'display_sha256':digest(item['text']),
                           'synthesis_text':item['text'],'synthesis_sha256':digest(item['text']),'synthesis_parts':[],
                           'source_language':item.get('language',languages['voice_locale']),
                           'voice_language':languages['subtitle_language'] if kind=='caption' else languages['packaging_language'],
                           'pronunciation':None})
    return result


def verify_display(review,kind,actual):
    expected=[{'id':row['display_id'],'text':row['display_text']} for row in review['input']['segments'] if row['kind']==kind]
    if expected!=actual:
        raise ValueError('Actual '+kind+' words differ from the accepted factual final-text review; rendering remains blocked')


def verify_packaging_metadata(final_input,metadata,appendix):
    """Accept reviewed words plus deterministic measured chapters and disclosure."""
    rows={row['display_id']:row['display_text'] for row in final_input['segments'] if row['kind']=='packaging'}
    tags=[text for ident,text in rows.items() if ident.startswith('tag-')]
    labels=[text for ident,text in rows.items() if ident.startswith('chapter-')]
    chapters=metadata.get('chapters',[])
    from .metadata import time_label
    if any(chapter.get('title') not in labels or chapter.get('time',time_label(chapter['start']))!=time_label(chapter['start']) for chapter in chapters):
        raise ValueError('Factual chapter labels differ from reviewed packaging; a new bounded review is required')
    # Measured chapter rules may omit short sections, but never reorder or duplicate them.
    cursor=0
    for chapter in chapters:
        try:cursor=labels.index(chapter['title'],cursor)+1
        except ValueError as exc:raise ValueError('Factual chapter order differs from reviewed packaging') from exc
    body=rows.get('description','').strip()
    chapter_text='\n'.join(time_label(chapter['start'])+' '+chapter['title'] for chapter in chapters)
    bodies={body,body+'\n\n'+chapter_text} if chapter_text else {body}
    descriptions=bodies|{(value+'\n\n'+appendix).strip() for value in bodies}
    if metadata.get('title')!=rows.get('title') or metadata.get('tags',[])!=tags or metadata.get('description','').strip() not in descriptions or metadata.get('hashtags') or metadata.get('attributions'):
        raise ValueError('Factual packaging words changed after final-text review; metadata/publication remain blocked')


def check_preparation_allowance(config,ctx,stage):
    """Current authority before a missing, already quoted text-stage request."""
    binding=ctx.execution_context.get('factual_review')
    if not binding:return
    from .story import estimate_story
    rows=[row for row in estimate_story(config,data_dir=ctx.data_dir)['stages'] if row['stage']==stage]
    amount=sum(row['estimated_usd'] or 0 for row in rows)
    if not amount:return
    from .service import AutoTubeService
    from .config import AutoTubeConfig
    from .agents import role_reservation
    from studio.cloud import budget_summary
    service=AutoTubeService(Path(ctx.data_dir),lambda _:None,lambda:[],lambda _:None)
    current=service.config()
    channel=next((item for item in current.channels if item.id==binding['channel_id']),None)
    if channel is None:raise ValueError('Factual preparation channel no longer exists')
    if not current.budget.paid_operations_approved:
        raise ValueError('Current paid-operation permission does not authorize factual text preparation')
    episode=service.episode(binding['episode_id'])
    frozen=AutoTubeConfig.model_validate(json.loads(episode['config'])['config'])
    directory=service.directory/'episodes'/episode['id']
    pending=sum(role_reservation(frozen,role,ctx.data_dir) for role in ('researcher','quality') if not (directory/'final-spoken'/f'{role}.json').exists())
    used=sum(budget_summary(ctx.data_dir,ident)['total_accounted_usd'] for ident in {'autotube:'+episode['id'],ctx.job_id})
    cap=min(channel.budget.hard_per_video_usd,next(item.budget.hard_per_video_usd for item in frozen.channels if item.id==channel.id))
    if used+pending+amount>cap+1e-9:
        raise ValueError('Factual preparation and reserved final review exceed the remaining episode budget')
