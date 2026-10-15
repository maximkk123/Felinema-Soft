"""Import safeguards for real externally supplied caption/word timestamps."""
import json

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio.subtitle_import import CaptionImport,validate_caption_import
from studio.subtitle_styles import create_router


def cue():
    return {'start':.1,'end':2,'text':'Маяк дома.', 'words':[{'start':.1,'end':.8,'text':'Маяк'},{'start':1.2,'end':2,'text':'дома.'}]}


def imported(value,**kwargs):
    return validate_caption_import(CaptionImport(document=json.dumps(value,ensure_ascii=False),**kwargs))


def test_external_intervals_survive_gaps_and_explicit_offset():
    result=imported({'cues':[cue()],'style':{'approved':True,'budget_usd':999}},offset_seconds=.4,audio_duration=3)
    words=result['cues'][0]['words']
    assert words==[{'start':.5,'end':1.2000000000000002,'text':'Маяк'},{'start':1.6,'end':2.4,'text':'дома.'}]
    assert result['report']['word_count']==2 and result['report']['alignment_performed'] is False
    assert result['report']['timing_source']=='user_supplied_unverified'
    assert 'style' not in result and 'approved' not in result['cues'][0]


def test_whisper_segments_aliases_preserve_actual_word_times():
    value=cue();value['id']=0;value['tokens']=[1,2];value['words']=[{**word,'word':word['text'],'probability':.9} for word in value['words']]
    for word in value['words']:del word['text']
    result=imported({'segments':[value],'language':'ru'})
    assert result['cues'][0]['words']==cue()['words']
    assert result['report']['format']=='whisper_segments'


@pytest.mark.parametrize('mutation',[
    lambda value:value['words'][1].update(start=.5),
    lambda value:value['words'][0].update(start=-.1),
    lambda value:value['words'][1].update(end=3),
    lambda value:value['words'][1].update(start=float('nan')),
    lambda value:value['words'][1].update(text='чужие слова'),
    lambda value:value.update(text=' ',words=[]),
    lambda value:value.update(approved=True),
])
def test_invalid_external_payloads_do_not_produce_import_candidate(mutation):
    value=cue();mutation(value)
    with pytest.raises(ValueError):imported([value])


def test_negative_shift_and_audio_overrun_and_unsorted_cues_are_rejected():
    with pytest.raises(ValueError):imported([cue()],offset_seconds=-1)
    with pytest.raises(ValueError,match='длительность'):imported([cue()],audio_duration=1)
    with pytest.raises(ValueError,match='возрастанию'):imported([cue(),{**cue(),'start':0}])


def test_phrase_only_import_does_not_invent_words_and_reports_missing_audio():
    value=cue();value['words']=[]
    result=imported([value])
    assert result['cues'][0]['words']==[] and result['report']['word_count']==0
    assert len(result['report']['warnings'])==3


def test_real_recorded_fixture_matches_source_clip_intervals_and_is_not_called_alignment():
    from pathlib import Path
    root=Path(__file__).resolve().parents[1]/'docs/demo/v7/subtitle-import'
    document=json.loads((root/'timestamps.json').read_text());meta=json.loads((root/'fixture.json').read_text())
    result=imported(document,audio_duration=meta['audio_duration'])
    assert result['cues'][0]['words']==document['cues'][0]['words']
    assert result['report']['alignment_performed'] is False
    for word,source in zip(result['cues'][0]['words'],meta['source_words']):
        assert word['end']-word['start']==pytest.approx(source['kept_samples']/meta['sample_rate'])


def test_api_preview_is_read_only_and_returns_actionable_errors(tmp_path):
    app=FastAPI();app.include_router(create_router(tmp_path));client=TestClient(app)
    response=client.post('/api/subtitle-styles/cues/validate',json={'document':json.dumps([cue()]),'audio_duration':3})
    assert response.status_code==200 and response.json()['report']['word_count']==2
    invalid=client.post('/api/subtitle-styles/cues/validate',json={'document':json.dumps([cue()]),'audio_duration':1})
    assert invalid.status_code==422 and 'длительность' in invalid.json()['detail']
    assert not (tmp_path/'outputs').exists()
