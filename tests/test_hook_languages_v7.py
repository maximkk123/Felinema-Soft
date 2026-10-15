"""Language-specific hook proposals and actual multilingual Story rendering."""
import json
from types import SimpleNamespace

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio.hooks import generate_hook_events
from studio.models import HookConfig
from studio.runtime import JobContext
from scripts.verify_content_languages import settings,variant


@pytest.mark.parametrize('language,text',[('en-US','What happened next?'),('de-DE','Was geschah danach?'),('ar','ماذا حدث بعد ذلك؟')])
def test_rule_question_uses_requested_language(language,text):
    result=generate_hook_events(HookConfig(mode='auto',type='question'),[{'id':'scene-001','text':'A light appeared.'}],None,language=language)
    assert result['selected']['text']==text
    assert not result['selected']['verified_quote']
    assert result['provenance']['language']==language


def test_unknown_question_language_stops_before_model_call_but_keeps_actual_questions(monkeypatch):
    monkeypatch.setattr('studio.cloud.semantic_json',lambda *a,**k:pytest.fail('Unsupported question must stop before paid inference'))
    with pytest.raises(ValueError,match='Введите хук'):
        generate_hook_events(HookConfig(mode='auto',type='question',executor='api'),[{'id':'scene-001','text':'A light appeared.'}],None,language='cy')
    text='Beth ddigwyddodd wedyn?'
    result=generate_hook_events(HookConfig(mode='auto',type='question'),[{'id':'scene-001','text':text},{'id':'scene-002','text':'Mae golau.'}],None,language='cy')
    assert result['selected']['text']==text and result['selected']['verified_quote']


def test_arabic_question_mark_and_saved_other_language_question():
    evidence=[{'id':'scene-001','text':'أين القارب؟'}]
    result=generate_hook_events(HookConfig(mode='auto',type='question'),evidence,None,language='ar')
    assert result['selected']['text']==evidence[0]['text'] and result['selected']['verified_quote']
    saved=HookConfig(mode='auto',type='question',selected_id='old',candidates=[{'id':'old','text':'Что произошло дальше?','evidence_ids':['scene-001']}])
    with pytest.raises(ValueError,match='не соответствует выбранному языку'):
        generate_hook_events(saved,evidence,None,language='en-US')


def test_story_hook_api_uses_provided_voice_track_without_implicit_translation(tmp_path):
    from studio.editor_api import create_router
    app=FastAPI();app.include_router(create_router(tmp_path,SimpleNamespace(asset=lambda _:None),lambda _:pytest.fail('No implicit job')))
    client=TestClient(app);cfg=settings().model_dump()
    cfg['hook'].update(mode='auto',type='question')
    response=client.post('/api/hooks/propose',json={'mode':'story','config':cfg})
    assert response.status_code==200,response.text
    assert response.json()['selected']['text']=='What happened next?'
    assert response.json()['selected']['evidence_ids']==['scene-001']
    cfg['translations']['narration']={'mode':'auto','segments':[]}
    response=client.post('/api/hooks/propose',json={'mode':'story','config':cfg})
    assert response.status_code==422 and 'готовые переводы' in response.text


@pytest.mark.integration
def test_real_english_question_hook_has_arabic_display_and_full_spoken_track(tmp_path):
    from autotube.story import run_story
    from autotube.models import StoryConfig
    cfg=settings().model_dump()
    cfg['hook'].update(mode='auto',type='question',executor='rules',voice_provider='local',voice_id='en-us',duration=2,duration_mode='extend')
    cfg['translations']['subtitles']['segments'].append(variant('hook','What happened next?','ماذا حدث بعد ذلك؟'))
    result=run_story(StoryConfig.model_validate(cfg),tmp_path/'output',JobContext(tmp_path,'localized-question',lambda _:None,lambda:False,lambda *_:None))
    hook=json.loads((tmp_path/'output/hook.json').read_text())
    assert hook['selected']['text']=='What happened next?'
    assert hook['display_text']=='ماذا حدث بعد ذلك؟'
    assert hook['provenance']['language']=='en-US'
    cues=json.loads((tmp_path/'output/captions.json').read_text())['cues']
    assert cues[0]['text']=='ماذا حدث بعد ذلك؟' and cues[0]['words']==[]
    spoken=json.loads((tmp_path/'output/spoken-cues.json').read_text())['cues']
    assert spoken[0]['text']=='What happened next?'
    assert result['paid_api_calls']==0
    assert json.loads((tmp_path/'output/verification.json').read_text())['decoded'] is True
