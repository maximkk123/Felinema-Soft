"""C.2–C.5: real PCM/media checks, distinct from live neural generation."""
import json
import math
from pathlib import Path
from types import SimpleNamespace
import wave

import pytest
from pydantic import ValidationError

from autotube.models import StoryBlock, StoryConfig
from autotube.story import _block_durations, _prepare_script, run_story, split_script
from studio.runtime import JobContext


def context(path):
    return JobContext(path, "v7-story", lambda _: None, lambda: False, lambda *_: None)


@pytest.mark.integration
def test_aac_delivery_retains_complete_tail_after_loudness_normalization(tmp_path):
    """This 10-second boundary reproduced the long Story's missing AAC tail."""
    import numpy as np
    from autotube.story import _narration_export_filter
    from studio.runtime import ffmpeg
    samples = 499971
    clock = np.arange(samples) / 48000
    pcm = (np.sin(clock * 2 * np.pi * 350) * np.where(clock % 2 < 1.5, 6000, 0)).astype('<i2')
    source, encoded, decoded = (tmp_path / name for name in ('source.wav', 'delivery.m4a', 'decoded.wav'))
    with wave.open(str(source), 'wb') as handle:
        handle.setnchannels(1); handle.setsampwidth(2); handle.setframerate(48000); handle.writeframes(pcm.tobytes())
    duration = math.ceil(samples / 48000 * 24) / 24
    ctx = context(tmp_path)
    ctx.run([ffmpeg(), '-nostdin', '-v', 'error', '-y', '-i', str(source), '-c:a', 'aac', '-b:a', '192k',
             '-ar', '48000', '-af', _narration_export_filter(duration), '-t', str(duration), str(encoded)], timeout=60)
    ctx.run([ffmpeg(), '-nostdin', '-v', 'error', '-y', '-i', str(encoded), '-c:a', 'pcm_s16le', str(decoded)], timeout=60)
    with wave.open(str(decoded), 'rb') as handle:
        assert handle.getnframes() >= samples, 'Container duration must not hide missing final PCM samples'
        actual = np.frombuffer(handle.readframes(handle.getnframes()), dtype='<i2')
    # The final 200 ms contain an audible tone: silence padding alone cannot pass.
    tail = slice(samples - 9600, samples)
    assert np.corrcoef(pcm[tail], actual[tail])[0, 1] > .98


@pytest.mark.integration
@pytest.mark.parametrize('hook_voice', ['none', 'local'])
def test_extended_hook_keeps_full_narration_at_exact_declared_sample_boundary(tmp_path, hook_voice):
    import numpy as np
    from studio.models import HookConfig
    from studio.runtime import ffmpeg
    config = StoryConfig(script_text='The harbor lights guided Mara home. She kept every page of the ledger.',
                         generation_count=1, language='en', voice='en', animation_provider='camera',
                         output_resolution='480p', thumbnail=False,
                         hook=HookConfig(mode='manual', text='Begin.', duration=2, duration_mode='extend', voice_provider=hook_voice))
    ctx = context(tmp_path)
    output = tmp_path / 'output'
    result = run_story(config, output, ctx)
    decoded = tmp_path / 'decoded.wav'
    ctx.run([ffmpeg(), '-nostdin', '-v', 'error', '-y', '-i', str(output / 'output.mp4'), '-vn', '-ar', '48000',
             '-ac', '1', '-c:a', 'pcm_s16le', str(decoded)], timeout=60)
    def read(path):
        with wave.open(str(path), 'rb') as handle:
            return np.frombuffer(handle.readframes(handle.getnframes()), dtype='<i2').astype(np.float64)
    narration, full, actual = read(output / 'narration.wav'), read(output / 'narration-with-hook.wav'), read(decoded)
    shift = round(result['plan']['scenes'][0]['start'] * 48000)
    assert shift == 96000 and len(full) == shift + len(narration)
    assert np.array_equal(full[shift:], narration)
    assert len(actual) >= len(full)
    correlations = []
    for position in (0, len(narration)//2, max(0, len(narration)-48000)):
        length = min(48000, len(narration)-position)
        expected = narration[position:position+length]
        delivered = actual[shift+position:shift+position+length]
        correlation = float(np.corrcoef(expected, delivered)[0, 1])
        assert correlation > .94, 'AAC priming must not move narration after the declared hook boundary'
        correlations.append(correlation)
    if hook_voice == 'local':
        assert np.corrcoef(full[:shift], actual[:shift])[0, 1] > .94
    report = {'hook_voice':hook_voice, 'declared_prefix_samples':shift, 'full_pcm_samples':len(full),
              'decoded_samples':len(actual), 'narration_preserved_after_prefix':True,
              'beginning_middle_end_correlation':correlations, 'final_video':str(output/'output.mp4')}
    (tmp_path/'alignment.json').write_text(json.dumps(report, indent=2))


def test_paragraph_boundaries_preserve_every_character():
    text = "  Анна долго искала ключ. Потом открыла дверь.\n\nНаутро пошёл снег.\n\nФинал.  "
    blocks = split_script(text, 3)
    assert "".join(blocks) == text
    assert [b.strip() for b in blocks] == ["Анна долго искала ключ. Потом открыла дверь.", "Наутро пошёл снег.", "Финал."]
    assert len(split_script(text, 5)) == 5
    assert "".join(split_script(text, 5)) == text


def test_manual_blocks_keep_identity_prompts_and_text_versions(tmp_path):
    config = StoryConfig(script_text="Кот дома. Море шумит.", generation_count=2, story_blocks=[
        {"block_id":"cat-home", "text":"Кот дома.", "heading":"Дом", "visual_prompt":"Cat inside warm house"},
        {"block_id":"sea", "text":"Море шумит.", "motion_prompt":"Repeating waves", "target_duration_seconds":2}])
    text, scenes = _prepare_script(config, tmp_path, context(tmp_path), None)
    assert text == config.script_text
    assert [s["block_id"] for s in scenes] == ["cat-home", "sea"]
    assert scenes[0]["visual_prompt"] == "Cat inside warm house"
    assert scenes[1]["target_duration_seconds"] == 2
    assert scenes[0]["text_version"] != scenes[1]["text_version"]
    with pytest.raises(ValidationError):
        StoryConfig(script_text="Другой текст.", generation_count=2, story_blocks=config.story_blocks)


def test_episode_range_and_fixed_blocks_share_measured_sample_clock():
    config = StoryConfig(duration_mode="range", duration_min_seconds=22, duration_max_seconds=25)
    scenes = [{"id":"one", "target_duration_seconds":11}, {"id":"two", "target_duration_seconds":None}]
    voices = [{"duration":10}, {"duration":10}]
    assert _block_durations(config, scenes, voices) == [11,11]
    natural = config.model_copy(update={"duration_mode":"natural"})
    assert _block_durations(natural, scenes, voices) == [11,10]
    tolerant = config.model_copy(update={"duration_mode":"exact","target_duration_seconds":22,"duration_tolerance_seconds":2})
    assert _block_durations(tolerant, scenes, voices) == [11,10]
    with pytest.raises(ValueError, match="темпа"):
        _block_durations(config.model_copy(update={"duration_min_seconds":100,"duration_max_seconds":120}), scenes, voices)
    with pytest.raises(ValueError, match="несовместима"):
        _block_durations(config, [{"id":"one","target_duration_seconds":10},{"id":"two","target_duration_seconds":10}], voices)


def test_prefix_hook_counts_towards_whole_episode_range():
    from studio.models import HookConfig
    config=StoryConfig(duration_mode="range",duration_min_seconds=23,duration_max_seconds=23,
                       hook=HookConfig(mode="manual",text="Начало",duration_mode="extend",duration=3))
    assert _block_durations(config,[{"id":"one"},{"id":"two"}],[{"duration":10},{"duration":10}]) == [10,10]


def test_generated_channel_script_retains_measured_duration_contract():
    from autotube.story import _validate_generated_duration
    config=StoryConfig(script_source="generated",script_text="Кот уснул.",generation_count=1,target_duration_seconds=600)
    with pytest.raises(ValueError,match="Изображения ещё не создавались"):
        _validate_generated_duration(config,30)
    _validate_generated_duration(config,600)
    _validate_generated_duration(config.model_copy(update={"script_source":"user"}),30)
    ranged=config.model_copy(update={"duration_mode":"range","duration_min_seconds":100,"duration_max_seconds":120})
    _validate_generated_duration(ranged,105)
    with pytest.raises(ValueError,match="диапазон"):
        _validate_generated_duration(ranged,30)
    exact=config.model_copy(update={"duration_mode":"exact","target_duration_seconds":100,"duration_tolerance_seconds":10})
    _validate_generated_duration(exact,85)
    with pytest.raises(ValueError,match="диапазон"):
        _validate_generated_duration(exact,150)


def test_prepared_script_is_durable_across_delivery_changes(tmp_path):
    config=StoryConfig(script_text="Кот открыл дверь и увидел море.",generation_count=1,text_provider="local_model",local_text_model="fixture")
    calls=[]
    class Director:
        def generate_text(self,*args,**kwargs):
            calls.append(kwargs)
            return json.dumps({"scenes":[{"id":"scene-001","end_quote":config.script_text,"heading":"Море",
                                "visual_prompt":f"Sea, take {len(calls)}","motion_prompt":"Waves move"}]})
    client=Director()
    first=_prepare_script(config,tmp_path/"first",context(tmp_path),client)
    edited=config.model_copy(update={"output_resolution":"2160p","duration_mode":"exact","target_duration_seconds":50,"subtitles":False})
    second=_prepare_script(edited,tmp_path/"second",context(tmp_path),client)
    assert second==first and len(calls)==1
    assert json.loads((tmp_path/"second"/"script.json").read_text())["prepared_script_cached"] is True
    changed=config.model_copy(update={"visual_style":"watercolor"})
    assert _prepare_script(changed,tmp_path/"third",context(tmp_path),client)!=first
    assert len(calls)==2
    key=json.loads((tmp_path/"first"/"script.json").read_text())["prepared_script_cache_key"]
    (tmp_path/"cache"/"story"/"prepared-script"/key/"script.json").write_text("corrupt")
    with pytest.raises(ValueError,match="повторная генерация"):
        _prepare_script(config,tmp_path/"fourth",context(tmp_path),client)
    assert len(calls)==2


@pytest.mark.integration
def test_completed_story_reuses_verified_video_without_generation_and_rejects_corruption(tmp_path,monkeypatch):
    from autotube import story
    config=StoryConfig(script_text="Кот уснул.",generation_count=1,animation_provider="camera",output_resolution="480p",thumbnail=False)
    output=tmp_path/"output"
    first=run_story(config,output,context(tmp_path))
    def forbidden(*args,**kwargs):
        pytest.fail("completed restore must not run generation or preflight")
    monkeypatch.setattr(story,"_run_story_impl",forbidden)
    restored=run_story(config.model_copy(update={"max_video_budget_usd":0,"paid_generation_approved":False}),output,context(tmp_path))
    assert restored["completed_result_reused"] and restored["paid_api_calls"]==0
    assert restored["duration"]==first["duration"]
    with (output/"output.mp4").open("ab") as stream:
        stream.write(b"changed")
    with pytest.raises(ValueError,match="не прошёл проверку"):
        run_story(config,output,context(tmp_path))


@pytest.mark.integration
def test_cache_only_rerenders_changed_delivery_and_stops_on_every_media_miss(tmp_path,monkeypatch):
    from autotube import story, illustrations, local_animation
    config=StoryConfig(script_text="Кот уснул.",generation_count=1,animation_provider="demo",output_resolution="480p",clip_seconds=3,thumbnail=False,
                       image_size_mode="custom",image_width=512,image_height=288)
    first=run_story(config,tmp_path/"first",context(tmp_path))
    def forbidden(*args,**kwargs):
        pytest.fail("cache-only must not synthesize or generate media")
    monkeypatch.setattr(story,"_local_speech",forbidden)
    monkeypatch.setattr(illustrations,"render_illustration",forbidden)
    monkeypatch.setattr(local_animation,"procedural_animation",forbidden)
    edited=config.model_copy(update={"generation_policy":"cache_only","output_resolution":"720p","subtitle_font_size":60,"max_video_budget_usd":0})
    second=run_story(edited,tmp_path/"rebuilt",context(tmp_path))
    assert not second.get("completed_result_reused")
    assert second["plan"]["output"]["width"]==1280 and second["plan"]["output"]["height"]==720
    assert second["cache_hits"]=={"audio":1,"images":1,"motion":1}
    assert second["paid_api_calls"]==0
    saved=first["plan"]["scenes"][0]
    for kind, path in [("изображение",Path(saved["image"]["path"])),("анимация",Path(saved["clips"][0]["path"]))]:
        raw=path.read_bytes();path.unlink()
        with pytest.raises(ValueError,match=kind):
            run_story(edited,tmp_path/("missing-"+kind),context(tmp_path))
        path.write_bytes(raw)
    # A full voice can be assembled from saved chunks, but no missing chunk may
    # invoke local speech even though it would be free.
    voice_path=Path(saved["voice"]["source"])
    voice_path.unlink()
    phrase_path=next((voice_path.parent.parent/"phrase-cache").glob("*/voice.wav"))
    phrase_path.unlink()
    with pytest.raises(ValueError,match="озвучка фрагмента"):
        run_story(edited,tmp_path/"missing-voice",context(tmp_path))


def test_cache_only_blocks_missing_semantic_stages_before_client_call(tmp_path):
    from autotube.story import _cached_stage
    config=StoryConfig(script_text="Кот уснул.",generation_count=1,text_provider="local_model",local_text_model="missing",generation_policy="cache_only")
    class Forbidden:
        def generate_text(self,*args,**kwargs):
            pytest.fail("missing prepared model script must not invoke inference")
    with pytest.raises(ValueError,match="подготовленный сценарий"):
        _prepare_script(config,tmp_path/"script",context(tmp_path),Forbidden())
    for stage in ("metadata","originality","hook"):
        with pytest.raises(ValueError,match=stage):
            _cached_stage(config,context(tmp_path),stage,{"text":"new"},lambda:pytest.fail("missing stage invoked model"))


@pytest.mark.integration
def test_manual_block_revisions_reorder_and_imported_media_keep_other_assets(tmp_path,monkeypatch):
    from PIL import Image
    from autotube import story, illustrations, local_animation
    config=StoryConfig(script_text="Кот уснул.\n\nМоре шумит.",generation_count=2,animation_provider="demo",output_resolution="480p",clip_seconds=3,thumbnail=False,
                       image_size_mode="custom",image_width=512,image_height=288)
    first=run_story(config,tmp_path/"first",context(tmp_path))
    original=first["plan"]["scenes"]
    blocks=[{key:scene[key] for key in ("block_id","heading","visual_prompt","motion_prompt","image_seed","motion_seed")}|{"text":scene["narration"]} for scene in original]
    motion_blocks=[dict(block) for block in blocks];motion_blocks[0]["motion_revision"]=1
    motion=run_story(config.model_copy(update={"story_blocks":[StoryBlock(**block) for block in motion_blocks]}),tmp_path/"motion-revision",context(tmp_path))
    assert motion["cache_hits"]=={"audio":2,"images":2,"motion":1}
    assert motion["plan"]["scenes"][0]["clips"][0]["sha256"]!=original[0]["clips"][0]["sha256"]
    assert motion["plan"]["scenes"][1]["clips"][0]["sha256"]==original[1]["clips"][0]["sha256"]
    image_blocks=[dict(block) for block in blocks];image_blocks[1]["image_revision"]=1
    image_config=StoryConfig.model_validate({**config.model_dump(),"story_blocks":image_blocks})
    image=run_story(image_config,tmp_path/"image-revision",context(tmp_path))
    assert image["cache_hits"]=={"audio":2,"images":1,"motion":1}
    assert image["plan"]["scenes"][1]["image"]["sha256"]!=original[1]["image"]["sha256"]
    def forbidden(*args,**kwargs):
        pytest.fail("manual cached assembly generated new material")
    monkeypatch.setattr(story,"_local_speech",forbidden)
    monkeypatch.setattr(illustrations,"render_illustration",forbidden)
    monkeypatch.setattr(local_animation,"procedural_animation",forbidden)
    reordered=StoryConfig.model_validate({**config.model_dump(),"generation_policy":"cache_only","story_blocks":list(reversed(blocks)),"script_text":" ".join(block["text"] for block in reversed(blocks))})
    result=run_story(reordered,tmp_path/"reordered",context(tmp_path))
    assert result["cache_hits"]=={"audio":2,"images":2,"motion":2}
    assert [s["block_id"] for s in result["plan"]["scenes"]]==[blocks[1]["block_id"],blocks[0]["block_id"]]
    own_image=tmp_path/"own.png";Image.new("RGB",(600,400),"#bd8041").save(own_image)
    assets={"own-image":{"category":"image","path":str(own_image)},"own-clip":{"category":"video","path":original[0]["clips"][0]["path"]}}
    imported_blocks=[dict(block) for block in blocks];imported_blocks[0]["clip_asset_id"]="own-clip";imported_blocks[1]["image_asset_id"]="own-image"
    imported_config=StoryConfig.model_validate({**config.model_dump(),"generation_policy":"cache_only","animation_provider":"camera","story_blocks":imported_blocks})
    ctx=JobContext(tmp_path,"manual-import",lambda key:assets[key],lambda:False,lambda *_:None)
    imported=run_story(imported_config,tmp_path/"imported",ctx)
    assert imported["plan"]["imported_clip_scene_count"]==1 and imported["plan"]["is_ai_i2v"] is False
    scenes=imported["plan"]["scenes"]
    assert scenes[0]["requested_motion_mode"]=="asset"
    assert scenes[0]["clips"][0]["actual_provider"]["provider"]=="user_clip"
    assert scenes[0]["image"]["actual_provider"]["provider"]=="user_clip_frame"
    assert scenes[1]["image"]["actual_provider"]["provider"]=="user_image"
    assert imported["paid_api_calls"]==0


@pytest.mark.integration
def test_explicit_same_text_voice_revision_is_scoped_and_reuses_other_media(tmp_path,monkeypatch):
    from autotube import story
    blocks=[{"block_id":"home","text":"Кот уснул."},{"block_id":"sea","text":"Море шумит."}]
    config=StoryConfig(script_text=" ".join(b["text"] for b in blocks),story_blocks=blocks,generation_count=2,
        animation_provider="demo",output_resolution="480p",clip_seconds=3,thumbnail=False,image_size_mode="custom",image_width=512,image_height=288)
    first=run_story(config,tmp_path/"first",context(tmp_path))
    with pytest.raises(ValidationError,match="UUID"):
        StoryBlock(block_id="home",text=blocks[0]["text"],voice_revision=1)
    revised=[dict(block) for block in blocks]
    revised[0].update(voice_revision=1,voice_revision_scope="d54bb0e7-a1d2-4e64-886d-559b97797731")
    changed=StoryConfig.model_validate({**config.model_dump(),"story_blocks":revised})
    actual=story._local_speech;calls=[]
    def tracked(text,*args,**kwargs):
        calls.append(text)
        return actual(text,*args,**kwargs)
    monkeypatch.setattr(story,"_local_speech",tracked)
    result=run_story(changed,tmp_path/"revoiced",context(tmp_path))
    assert calls==[blocks[0]["text"]]
    assert result["cache_hits"]=={"audio":1,"images":2,"motion":2}
    before=first["plan"]["scenes"];after=result["plan"]["scenes"]
    assert before[0]["voice"]["cache_key"]!=after[0]["voice"]["cache_key"]
    assert before[1]["voice"]["cache_key"]==after[1]["voice"]["cache_key"]
    assert after[0]["voice"]["request_revision"]=={"block_id":"home","version":1,"scope":revised[0]["voice_revision_scope"]}
    cached=run_story(changed.model_copy(update={"generation_policy":"cache_only"}),tmp_path/"resumed",context(tmp_path))
    assert cached["cache_hits"]=={"audio":2,"images":2,"motion":2} and calls==[blocks[0]["text"]]


@pytest.mark.integration
def test_real_manual_timing_reuses_motion_and_preserves_entire_narration(tmp_path):
    config=StoryConfig(script_text="Кот подошёл к окну.\n\nУ моря светил маяк.",generation_count=2,
                       animation_provider="demo",output_resolution="480p",clip_seconds=3,thumbnail=False)
    first=run_story(config,tmp_path/"natural",context(tmp_path))
    durations=[s["duration"] for s in first["plan"]["scenes"]]
    blocks=[{"block_id":f"block-{i}","text":s["narration"],"target_duration_seconds":durations[i]*.96,
             "visual_prompt":s["visual_prompt"],"motion_prompt":s["motion_prompt"]} for i,s in enumerate(first["plan"]["scenes"])]
    second_config=StoryConfig.model_validate({**config.model_dump(),"story_blocks":blocks,"duration_mode":"range",
        "duration_min_seconds":sum(durations)*.95,"duration_max_seconds":sum(durations)*.98})
    second=run_story(second_config,tmp_path/"manual",context(tmp_path))
    assert second["cache_hits"] == {"audio":2,"images":2,"motion":2}
    planned=second["plan"]["scenes"]
    assert [s["block_id"] for s in planned] == ["block-0","block-1"]
    assert all(s["voice"]["padding_seconds"] <= 1/config.fps for s in planned)
    assert all(s["voice"]["measured_seconds"] >= s["voice"]["render_seconds"] for s in planned)
    assert planned[0]["end"] == planned[1]["start"]
    with wave.open(str(tmp_path/"manual"/"narration.wav")) as wav:
        assert wav.getnframes() == round(sum(s["duration"] for s in planned)*48000)
    captions=json.loads((tmp_path/"manual"/"subtitle_cues.json").read_text())["cues"]
    assert " ".join(c["text"] for c in captions).split() == config.script_text.split()
    assert [c["block_id"] for c in captions] == ["block-0","block-1"]
    report=json.loads((tmp_path/"manual"/"blocks.json").read_text())
    assert report["status"] == "rendered_and_decoded"
    assert all(s["clips"][0]["metadata"]["decoded"] for s in report["scenes"])
    assert second["duration"] >= sum(s["duration"] for s in planned)
    assert second["duration"]-sum(s["duration"] for s in planned) <= 1/config.fps


@pytest.mark.integration
def test_twenty_blocks_keep_all_late_scene_lineage_and_resume(tmp_path):
    # This is explicit procedural local media, not a neural Story quality claim.
    blocks=[{"block_id":f"event-{i:02d}","text":f"Кот увидел {i+1} огоньков."} for i in range(20)]
    config=StoryConfig(script_text=" ".join(b["text"] for b in blocks),story_blocks=blocks,generation_count=20,
                       animation_provider="demo",output_resolution="480p",animation_resolution="160p",clip_seconds=3,
                       thumbnail=False,image_size_mode="custom",image_width=512,image_height=288)
    result=run_story(config,tmp_path/"twenty",context(tmp_path))
    scenes=result["plan"]["scenes"]
    assert len(scenes)==20 and result["plan"]["animated_scene_count"]==20
    assert all(s["requested_motion_mode"]=="demo" and s["motion_validation_status"]=="procedural_demo" for s in scenes)
    assert len({s["image"]["sha256"] for s in scenes})==20
    assert len({s["clips"][0]["sha256"] for s in scenes})==20
    assert all(a["end"]==b["start"] for a,b in zip(scenes,scenes[1:]))
    assert all(s["clips"][0]["metadata"]["decoded"] for s in scenes)
    resumed=run_story(config,tmp_path/"resumed",context(tmp_path))
    assert resumed["cache_hits"] == {"audio":20,"images":20,"motion":20}
    assert [s["block_id"] for s in resumed["plan"]["scenes"]]==[b["block_id"] for b in blocks]
    assert resumed["plan"]["scenes"][-1]["requested_motion_mode"]=="demo"


def _diagnostic_video(path, moving_object):
    cv2=pytest.importorskip("cv2")
    import numpy as np
    background=np.random.default_rng(42).integers(40,170,(180,320,3),dtype=np.uint8)
    background=cv2.GaussianBlur(background,(5,5),0)
    writer=cv2.VideoWriter(str(path),cv2.VideoWriter_fourcc(*"mp4v"),24,(320,180))
    for i in range(72):
        angle=(i/72)*.2
        affine=cv2.getRotationMatrix2D((160,90),angle,1+i*.0006)
        frame=cv2.warpAffine(background,affine,(320,180),borderMode=cv2.BORDER_REFLECT)
        if moving_object:
            x=20+i*2
            cv2.rectangle(frame,(x,70),(x+35,115),(235,245,245),-1)
            for y in range(75,111,7):
                cv2.line(frame,(x+4,y),(x+30,y),(20,20,20),2)
        writer.write(frame)
    writer.release()


@pytest.mark.integration
def test_motion_diagnostic_distinguishes_global_camera_from_object(tmp_path):
    from autotube.motion_validation import inspect_local_motion
    camera=tmp_path/"camera.mp4"; objects=tmp_path/"objects.mp4"
    _diagnostic_video(camera,False); _diagnostic_video(objects,True)
    assert inspect_local_motion(camera)["status"]=="camera_or_static"
    result=inspect_local_motion(objects)
    assert result["status"]=="local_motion_observed"
    assert result["visual_reviewed"] is False and result["semantic_motion_verified"] is False


@pytest.mark.integration
def test_tts_resume_reuses_completed_technical_chunks_without_repaying(tmp_path):
    from autotube.story import _voice, _local_speech, _phrases
    text="Смотритель поднялся на башню и посмотрел на море. Затем он увидел далёкий корабль и зажёг старый фонарь. Рыбаки заметили свет и вернулись в тихую гавань."
    config=StoryConfig().model_copy(update={"tts_provider":"openai"})
    calls=[]
    class Client:
        fail=True
        def synthesize_voice(self, phrase, voice, raw, **kwargs):
            calls.append(phrase)
            if self.fail and len(calls)==2:
                raise RuntimeError("simulated provider interruption")
            _local_speech(phrase,raw,StoryConfig(),context(tmp_path))
            return {}
    client=Client()
    with pytest.raises(RuntimeError,match="interruption"):
        _voice(text,config,tmp_path/"voice"/"block",context(tmp_path),client)
    completed=calls[0]
    client.fail=False
    result=_voice(text,config,tmp_path/"voice"/"block",context(tmp_path),client)
    assert calls.count(completed)==1
    assert len(calls)==len(_phrases(text))+1
    assert " ".join(c["text"] for c in result["cues"]).split()==text.split()
    with wave.open(str(result["path"])) as audio:
        assert audio.getnframes()/audio.getframerate()==result["duration"]


@pytest.mark.integration
def test_i2v_success_response_with_camera_clip_fails_before_export(tmp_path,monkeypatch):
    from autotube import local_animation
    monkeypatch.setattr(local_animation,"local_status",lambda *a,**k:{"ready":True,"errors":[]})
    def fake_i2v(image,prompt,output,**kwargs):
        local_animation.camera_animation(image,output,width=288,height=160,seconds=3,seed=42,ctx=kwargs["ctx"])
        return {"provider":"local_ltx","ai_generated":True}
    monkeypatch.setattr(local_animation,"generate_local_animation",fake_i2v)
    model_dir=tmp_path/"model";model_dir.mkdir()
    config=StoryConfig(script_text="Кот уснул у окна.",generation_count=1,animation_provider="local",
        local_model_dir=str(model_dir),local_python="test-contract-only",animation_resolution="160p",output_resolution="480p",clip_seconds=3)
    with pytest.raises(ValueError,match="движение|Движение"):
        run_story(config,tmp_path/"rejected",context(tmp_path))
    assert not (tmp_path/"rejected"/"output.mp4").exists()
    blocks=json.loads((tmp_path/"rejected"/"blocks.json").read_text())
    assert blocks["scenes"][0]["motion_validation_status"] in {"camera_or_static","inconclusive"}
    assert json.loads((tmp_path/"rejected"/"failure.json").read_text())["cache_preserved"]


def test_semantic_model_anchors_change_boundaries_without_rewriting():
    from autotube.story import _semantic_storyboard_blocks
    original="Кот вошёл домой. Он сел у окна. Потом взошло солнце. Рыбак вышел к морю."
    provisional=split_script(original,2)
    batch=[{"id":f"scene-{i}","narration":text,"source_start":0 if not i else len(provisional[0])} for i,text in enumerate(provisional)]
    _semantic_storyboard_blocks(batch,[{"end_quote":"Кот вошёл домой."},{"end_quote":"Рыбак вышел к морю."}])
    assert batch[0]["narration"].strip()=="Кот вошёл домой."
    assert "".join(s["narration"] for s in batch)==original
    assert batch[0]["source_end"]==batch[1]["source_start"]
    assert all(s["boundary_source"]=="model_exact_quote" for s in batch)
    with pytest.raises(ValueError,match="потеряла"):
        _semantic_storyboard_blocks(batch,[{"end_quote":"Кот вошёл домой."},{"end_quote":"Потом взошло солнце."}])
    with pytest.raises(ValueError,match="неоднозначна"):
        _semantic_storyboard_blocks([{"narration":"Кот спит. Кот спит."}],[{"end_quote":"Кот спит."}])


def test_semantic_cjk_anchors_preserve_unspaced_source():
    from autotube.story import _semantic_storyboard_blocks
    text="小猫走进森林。它看见灯光，然后回到家中。"
    provisional=split_script(text,2)
    batch=[{"id":f"scene-{i}","narration":value,"source_start":0 if not i else len(provisional[0])} for i,value in enumerate(provisional)]
    _semantic_storyboard_blocks(batch,[{"end_quote":"小猫走进森林。"},{"end_quote":"然后回到家中。"}])
    assert [s["narration"] for s in batch]==["小猫走进森林。","它看见灯光，然后回到家中。"]
    assert "".join(s["narration"] for s in batch)==text


@pytest.mark.integration
def test_historical_neural_source_loop_uses_measured_shorter_period(tmp_path):
    from autotube.story import _cycle
    from studio.media import probe, verify_video
    from studio.runtime import ffmpeg
    source=Path(__file__).resolve().parents[1]/"docs/demo/0.8/story-ltx/clip-01-motion.mp4"
    cycle=tmp_path/"cycle.mp4"
    _cycle(source,cycle,context(tmp_path))
    original=probe(source); prepared=verify_video(cycle)
    assert prepared["decoded"] and 0<prepared["duration"]<original["duration"]
    # Real historical neural media replay; this does not run a model.
    output=tmp_path/"repeated.mp4"
    context(tmp_path).run([ffmpeg(),"-nostdin","-v","error","-y","-stream_loop","-1","-i",str(cycle),
       "-t",str(prepared["duration"]*3),"-an","-c:v","copy",str(output)])
    repeated=verify_video(output)
    assert abs(repeated["duration"]-prepared["duration"]*3)<.1


@pytest.mark.integration
def test_concurrent_blocks_share_one_complete_tts_chunk(tmp_path,monkeypatch):
    from concurrent.futures import ThreadPoolExecutor
    import threading,time
    import numpy as np
    from autotube import story
    requests=[];guard=threading.Lock();start=threading.Barrier(2)
    def synthesize(text,output,config,ctx):
        with guard: requests.append(text)
        time.sleep(.05)
        samples=(np.sin(np.arange(24000)*2*np.pi*440/48000)*10000).astype('<i2')
        with wave.open(str(output),'wb') as wav:
            wav.setnchannels(1);wav.setsampwidth(2);wav.setframerate(48000);wav.writeframes(samples.tobytes())
    monkeypatch.setattr(story,'_local_speech',synthesize)
    def run(index):
        start.wait(timeout=3)
        return story._voice('Одна и та же реплика.',StoryConfig(),tmp_path/'voice'/f'block-{index}',context(tmp_path))
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(run,range(2)))
    assert requests==['Одна и та же реплика.']
    assert all(r['duration']==.5 for r in results)
    assert Path(results[0]['path']).read_bytes()==Path(results[1]['path']).read_bytes()
