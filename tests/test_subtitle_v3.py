"""V3 subtitle contracts plus actual offline renderer checks (no cloud mocks)."""
import json
from pathlib import Path

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient

from studio.models import Cue, Subtitles, Word
from studio.runtime import JobContext
from studio.media import probe
from studio.subtitle_styles import StyleStore, builtin_templates, create_router, render_style_preview
from studio.subtitles import parse_subtitles, write_subtitles


def context(path):
    return JobContext(path, "captions-v3", lambda _: None, lambda: False, lambda *_: None)


def speech_cue():
    return Cue(start=.2, end=2.8, text="Александра Станиславовна нашла 1200000 рублей.", speaker="Анна", words=[
        Word(start=.2,end=.55,text="Александра"), Word(start=.7,end=1.3,text="Станиславовна"),
        Word(start=1.4,end=1.7,text="нашла"), Word(start=1.8,end=2.2,text="1200000"), Word(start=2.3,end=2.8,text="рублей.")])


def test_catalog_preserves_legacy_and_has_distinct_behaviors():
    catalog=builtin_templates()
    assert len(catalog)>=30
    assert len({item["behavior_family"] for item in catalog})>=12
    assert {"cinematic_typography","word_highlight","karaoke","large_accent","bounce_easing","phrase_reveal",
            "typewriter","sliding_plate","focus_word","keyword_highlight","speaker_dialogue","documentary_lower_third"} <= {i["behavior_family"] for i in catalog}
    assert len({json.dumps(i["style"],sort_keys=True) for i in catalog})==len(catalog)
    assert len({i["style"]["animation"] for i in catalog})>=12


@pytest.mark.parametrize("ident", [item["id"] for item in builtin_templates()])
def test_every_preset_has_actual_offline_video(tmp_path, ident):
    output=render_style_preview(StyleStore(tmp_path).apply(ident),tmp_path/ident,context(tmp_path))
    metadata=probe(output)
    assert metadata["width"]==640 and metadata["height"]==360
    assert 2.9<metadata["duration"]<3.1 and output.stat().st_size>1000
    sample=json.loads((output.parent/"preview.json").read_text())
    assert sample["timing_source"]=="illustrative_not_ASR" and not sample["sample_speech"]


@pytest.mark.parametrize("ident", ["word_highlight","focus_word","karaoke","word_pop"])
def test_word_effects_use_real_intervals_and_keep_silence(tmp_path,ident):
    write_subtitles([speech_cue()],StyleStore(tmp_path).apply(ident),tmp_path,1080,1920)
    body=(tmp_path/"captions.ass").read_text()
    assert "0:00:00.20" in body
    assert "0:00:02.80" in body
    metadata=json.loads((tmp_path/"captions.json").read_text())
    assert metadata["word_timing_source"]=="provided"
    if ident in {"word_highlight","focus_word"}:
        assert "0:00:00.55,0:00:00.70" in body  # real gap retains the phrase without a highlighted word
        assert r"\1c&H006BD5FF" not in body  # no unrelated preset/color injected


@pytest.mark.parametrize("word_mode", ["single","karaoke","focus","highlight"])
def test_missing_alignment_is_explicit_phrase_fallback(tmp_path,word_mode):
    cue=Cue(start=0,end=2,text="Никаких придуманных меток")
    write_subtitles([cue],Subtitles(word_mode=word_mode),tmp_path,1920,1080)
    metadata=json.loads((tmp_path/"captions.json").read_text())
    assert metadata["word_timing_source"]=="unavailable_phrase_fallback" and metadata["warnings"]
    with pytest.raises(ValueError,match="timestamps"):
        write_subtitles([cue],Subtitles(word_mode=word_mode,word_timing_fallback="error"),tmp_path,1920,1080)


def test_long_name_number_and_unsafe_speaker_survive_roundtrip(tmp_path):
    cue=speech_cue().model_copy(update={"speaker":r"{\pos(0,0)} Анна"})
    config=Subtitles(show_speaker=True,size=100,max_words=8,keywords=["нашла"])
    write_subtitles([cue],config,tmp_path,360,640)
    output=(tmp_path/"captions.ass").read_text()
    assert r"{\pos(0,0)}" not in output
    assert "Станиславовна" in output and "1200000" in output
    assert r"\1c" in output
    assert parse_subtitles(tmp_path/"captions.vtt")[0].text==cue.text
    assert parse_subtitles(tmp_path/"captions.srt")[0].text==cue.text
    assert "1200\\N000" not in output


def test_custom_draft_video_uses_edited_config_and_survives_restart(tmp_path):
    app=FastAPI();app.include_router(create_router(tmp_path));client=TestClient(app)
    style=StyleStore(tmp_path).apply("bounce_caption").model_dump()
    style.update(size=81,color="#00ffcc",exit_animation="slide")
    result=client.post("/api/subtitle-styles/preview",json={"style":style,"text":"Изменённая фраза","format":"9:16"})
    assert result.status_code==200,result.text
    video=client.get(result.json()["video_url"])
    assert video.status_code==200 and video.headers["content-type"]=="video/mp4"
    key=Path(result.json()["video_url"]).stem
    metadata=json.loads((tmp_path/"style-previews"/key/"preview.json").read_text())
    assert metadata["style"]["size"]==81 and metadata["style"]["color"]=="#00ffcc"
    saved=client.post("/api/subtitle-styles/custom",json={"name":"Мой движущийся титр","style":style}).json()
    assert StyleStore(tmp_path).apply(saved["id"]).exit_animation=="slide"
    assert client.get("/api/subtitle-styles/previews/invalid.mp4").status_code==404


def test_custom_line_spacing_moves_baselines_without_altering_time(tmp_path):
    cue=Cue(start=.2,end=2,text="Александра Станиславовна рассказывает историю")
    config=Subtitles(size=80,max_words=10,max_lines=4,line_spacing=1.8)
    write_subtitles([cue],config,tmp_path,1080,1080)
    events=[line for line in (tmp_path/"captions.ass").read_text().splitlines() if line.startswith("Dialogue:")]
    assert len(events)>=2
    assert all("0:00:00.20,0:00:02.00" in event for event in events)
    assert all(r"\pos(" in event for event in events)
    assert len({event.split(r"\pos(",1)[1].split(")",1)[0] for event in events})==len(events)


@pytest.mark.parametrize("words", [
    [{"start":1,"end":2,"text":"second"},{"start":0,"end":.5,"text":"first"}],
    [{"start":0,"end":1,"text":"first"},{"start":.9,"end":2,"text":"overlap"}],
])
def test_imported_overlapping_or_reversed_words_are_rejected(words):
    with pytest.raises(ValueError,match="ordered and non-overlapping"):
        Cue(start=0,end=3,text="Untrusted transcript",words=words)


def test_phrase_group_boundaries_prefer_provided_word_times(tmp_path):
    cue=speech_cue()
    write_subtitles([cue],Subtitles(max_words=2),tmp_path,1920,1080)
    metadata=json.loads((tmp_path/"captions.json").read_text())
    assert [event["start"] for event in metadata["renderer_cues"]]==[.2,1.4,2.3]
    assert [event["end"] for event in metadata["renderer_cues"]]==[1.4,2.3,2.8]
    assert not metadata["warnings"]


def test_custom_line_spacing_does_not_override_outgoing_motion(tmp_path):
    cue=Cue(start=0,end=2,text="Александра Станиславовна рассказывает историю")
    write_subtitles([cue],Subtitles(size=80,max_lines=4,line_spacing=1.8,exit_animation="slide"),tmp_path,1080,1080)
    events=[line for line in (tmp_path/"captions.ass").read_text().splitlines() if line.startswith("Dialogue:")]
    moving=[line for line in events if r"\move(" in line]
    assert len(moving)>=2 and all(r"\pos(" not in line for line in moving)
