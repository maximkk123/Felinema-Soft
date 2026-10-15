"""Actual decoding/PTS/cache boundaries, not live VLM or full-film acceptance."""
import base64
import json
import shutil
import socket
import subprocess
from io import BytesIO

import httpx
import numpy as np
from PIL import Image
import pytest
from fastapi.testclient import TestClient
from pydantic import ValidationError

from studio.runtime import ffmpeg, ffprobe, JobContext, Cancelled
from studio.story_reference_models import ReferenceAnalysisRequest, ProfileApproval, StoryReferenceBinding
from studio.story_reference_analysis import (analyze_reference, file_hash, read_analysis, analysis_identity,
                                            analysis_root, measure_motion, _Session)
from studio.story_reference_profiles import approve_profile, compile_story_reference_directives, apply_scene_directives
from studio.store import Conflict
from autotube.models import StoryConfig, StoryBlock
from autotube.story import run_story


@pytest.fixture
def source(tmp_path):
    path=tmp_path/"reference.mp4"
    subprocess.run([ffmpeg(),"-v","error","-y","-f","lavfi","-i","color=red:s=192x128:r=24:d=1",
        "-f","lavfi","-i","color=blue:s=192x128:r=24:d=1","-f","lavfi","-i","color=green:s=192x128:r=24:d=1",
        "-filter_complex","[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]","-map","[v]","-c:v","libx264","-threads","1","-pix_fmt","yuv420p",str(path)],check=True)
    return path


def request_for(source,**kwargs):
    return ReferenceAnalysisRequest(asset_id="registered-source",expected_sha256=file_hash(source),start_seconds=.13,end_seconds=2.8,
        **{"roles":["style","rhythm"],"fields":["palette","lighting","rhythm"],"max_frames":6,**kwargs})


def approve(directory,report,**changes):
    return approve_profile(directory,ProfileApproval(analysis_id=report["id"],title="Selected reference",observations=report["observations"],**changes))


def binding(profile,fields=None,blocks=None):
    return StoryReferenceBinding(profile_id=profile["id"],revision=profile["revision"],digest=profile["digest"],
                                 fields=fields or ["palette"],block_ids=blocks or [])


def test_actual_selected_interval_pts_cuts_and_no_network(source,tmp_path,monkeypatch):
    monkeypatch.setattr(socket,"create_connection",lambda *a,**k:pytest.fail("No network for local reference measurement"))
    result=analyze_reference(source,tmp_path,request_for(source))
    actual=json.loads(subprocess.check_output([ffprobe(),"-v","error","-select_streams","v:0","-show_frames","-show_entries","frame=best_effort_timestamp_time","-of","json",str(source)]))
    pts=[float(f["best_effort_timestamp_time"]) for f in actual["frames"]]
    assert result["frames"][0]["pts_seconds"]==pytest.approx(4/24,abs=1e-6)
    assert all(.13<=f["pts_seconds"]<2.8 and any(abs(f["pts_seconds"]-p)<1e-6 for p in pts) for f in result["frames"])
    assert result["measurements"]["cuts_seconds"]==[1.,2.]
    assert result["coverage"]["scene_scan_complete"] is True
    assert result["cost"]["paid_requests"]==result["cost"]["api_usd"]==0
    assert result["measurements"]["audio"]=={"mode":"off","speech_fraction":None,"transcription":None}
    assert all(row["provenance"]=="measured" for row in result["observations"])
    for frame in result["frames"]:
        with Image.open(analysis_root(tmp_path,result["id"])/frame["file"]) as image:
            assert image.width<=480 and image.height<=480


def test_vfr_non_keyframe_pts_are_original_frame_timestamps(tmp_path):
    path=tmp_path/"vfr.mp4"
    subprocess.run([ffmpeg(),"-v","error","-y","-f","lavfi","-i","testsrc2=s=192x128:r=24:d=3",
        "-vf","select='not(mod(n,5))'","-fps_mode","vfr","-c:v","libx264","-threads","1",str(path)],check=True)
    result=analyze_reference(path,tmp_path,request_for(path,roles=["style"],fields=["palette"]))
    assert result["frames"][0]["pts_seconds"]==pytest.approx(5/24,abs=1e-6)
    assert all(abs(f["pts_seconds"]*24/5-round(f["pts_seconds"]*24/5))<1e-5 for f in result["frames"])


def test_rename_cache_replay_invalidations_and_corruption(source,tmp_path,monkeypatch):
    request=request_for(source);report=analyze_reference(source,tmp_path,request)
    renamed=source.with_name("unrelated-filename.mp4");shutil.copy2(source,renamed)
    monkeypatch.setattr(_Session,"run",lambda *a:pytest.fail("unchanged analysis must not decode/infer again"))
    assert analyze_reference(renamed,tmp_path,request.model_copy(update={"asset_id":"renamed"}))["cache_hit"] is True
    for changes in ({"end_seconds":2.5},{"roles":["style"]},{"max_frames":7},{"scene_threshold":.4}):
        assert analysis_identity(request.model_copy(update=changes))!=report["id"]
    root=analysis_root(tmp_path,report["id"]);(root/report["frames"][0]["file"]).write_bytes(b"damaged")
    with pytest.raises(ValueError,match="кадра"):
        analyze_reference(renamed,tmp_path,request)


@pytest.mark.parametrize("change",[{"end_seconds":5},{"start_seconds":2.99,"end_seconds":3.0},{"max_interval_seconds":1}])
def test_interval_bounds_do_not_silently_truncate(source,tmp_path,change):
    request=request_for(source).model_copy(update=change)
    with pytest.raises(ValueError):analyze_reference(source,tmp_path,request)


def test_strict_roles_semantic_endpoint_and_narrative_opt_in():
    for changes in ({"fields":["narrative"]},{"roles":["style"],"fields":["character"]},
                    {"semantic_executor":"api"},{"semantic_executor":"local_vlm","local_model":"m","local_endpoint":"https://example.com/v1"}):
        with pytest.raises((ValidationError,ValueError,RuntimeError)):
            ReferenceAnalysisRequest(asset_id="a",expected_sha256="a"*64,**changes)


def test_cancel_keeps_failure_status_and_no_approval(source,tmp_path):
    class Context:
        calls=0
        def check_cancel(self):
            self.calls+=1
            if self.calls>=5:raise Cancelled("explicit test cancellation")
    request=request_for(source)
    with pytest.raises(Cancelled):analyze_reference(source,tmp_path,request,Context())
    assert read_analysis(tmp_path,analysis_identity(request))["status"]=="cancelled"
    with pytest.raises(ValueError,match="завершите"):
        approve_profile(tmp_path,ProfileApproval(analysis_id=analysis_identity(request),title="Incomplete",observations=[{"field":"palette","value":"#000000 #FFFFFF"}]))


def test_motion_distinguishes_global_camera_from_local_residual(tmp_path):
    import cv2
    rng=np.random.default_rng(71)
    base=rng.integers(0,255,(160,240),dtype=np.uint8)
    base=cv2.GaussianBlur(base,(3,3),0)
    translated=cv2.warpAffine(base,np.float32([[1,0,4],[0,1,2]]),(240,160),borderMode=cv2.BORDER_REFLECT)
    local=base.copy();local[35:120,60:160]=np.roll(base[35:120,60:160],7,axis=1)
    paths=[]
    for n,image in enumerate((base,translated,local)):
        path=tmp_path/f"flow-{n}.png";Image.fromarray(image).save(path);paths.append(path)
    global_motion=measure_motion(paths[0],paths[1],.25);local_motion=measure_motion(paths[0],paths[2],.25)
    assert global_motion["status"]==local_motion["status"]=="measured"
    assert global_motion["global_translation_fraction_per_second"][0]>.05
    assert abs(local_motion["global_translation_fraction_per_second"][0])<.01
    assert local_motion["residual_moving_track_fraction"]>global_motion["residual_moving_track_fraction"]+.15


def test_local_vlm_receives_real_pngs_and_only_allowed_evidence(source,tmp_path):
    captured=[]
    def handler(request):
        data=json.loads(request.content);captured.append(data)
        parts=data["messages"][1]["content"]
        for part in parts[1:]:
            with Image.open(BytesIO(base64.b64decode(part["image_url"]["url"].split(",",1)[1]))) as image:image.verify()
        result={"observations":[{"field":"rendering_technique","value":"Transport fixture, not actual model interpretation","evidence_frame_ids":["frame-000"],"limitations":"Offline transport test"}]}
        return httpx.Response(200,json={"choices":[{"message":{"content":json.dumps(result)}}]})
    request=request_for(source,roles=["style"],fields=["rendering_technique"],semantic_executor="local_vlm",local_model="fixture-vision")
    report=analyze_reference(source,tmp_path,request,semantic_transport=httpx.MockTransport(handler))
    assert len(captured)==1 and len(captured[0]["messages"][1]["content"])==len(report["frames"])+1
    assert report["observations"][0]["provenance"]=="model"
    assert report["cost"]["paid_requests"]==0


@pytest.mark.parametrize("row",[{"field":"narrative","value":"Unexpected plot","evidence_frame_ids":["frame-000"]},
                               {"field":"genre","value":"Unknown","evidence_frame_ids":["invented-frame"]}])
def test_vlm_rejects_unselected_properties_and_invented_evidence(source,tmp_path,row):
    transport=httpx.MockTransport(lambda request:httpx.Response(200,json={"choices":[{"message":{"content":json.dumps({"observations":[row]})}}]}))
    request=request_for(source,roles=["style"],fields=["genre"],semantic_executor="local_vlm",local_model="fixture")
    with pytest.raises(ValueError,match="кадр|свойство"):
        analyze_reference(source,tmp_path,request,semantic_transport=transport)


def test_approval_cas_immutable_versions_and_property_isolation(source,tmp_path):
    report=analyze_reference(source,tmp_path,request_for(source));profile=approve(tmp_path,report)
    with pytest.raises(Conflict):approve(tmp_path,report)
    altered={**report,"observations":[{**row,"value":"#111111 #EEEEEE"} if row["field"]=="palette" else row for row in report["observations"]]}
    second=approve(tmp_path,altered,expected_revision=1)
    assert second["revision"]==2 and second["digest"]!=profile["digest"]
    assert next(r for r in second["observations"] if r["field"]=="palette")["provenance"]=="user"
    config=StoryConfig(script_text="Complete words.",generation_count=1,reference_profiles=[binding(profile)])
    selected=compile_story_reference_directives(config,tmp_path)
    scenes=[{"block_id":"scene-001","visual_prompt":"New island","motion_prompt":"Wind","narration":"Complete words."}]
    apply_scene_directives(scenes,selected)
    assert "Palette colours" in scenes[0]["visual_prompt"] and "luminance" not in scenes[0]["visual_prompt"]
    assert "cut candidates" not in scenes[0]["motion_prompt"] and scenes[0]["narration"]=="Complete words."
    assert selected[0]["profile"]["revision"]==1
    with pytest.raises(ValueError,match="I2V"):
        compile_story_reference_directives(config.model_copy(update={"reference_profiles":[binding(profile,["rhythm"])]}),tmp_path)
    with pytest.raises(ValueError,match="процедурные"):
        compile_story_reference_directives(config.model_copy(update={"reference_profiles":[binding(profile,["lighting"])]}),tmp_path)


def test_api_only_registered_media_and_verified_frames(source,tmp_path):
    from studio.api import create_app
    app=create_app(tmp_path/"data")
    with TestClient(app,headers={"X-Felinema":"1"}) as client:
        upload=client.post("/api/assets",files={"file":("reference.mp4",source.read_bytes(),"video/mp4")}).json()["assets"][0]
        body=request_for(source).model_copy(update={"asset_id":upload["id"]}).model_dump()
        response=client.post("/api/story/references/analyze",json=body);assert response.status_code==200,response.text
        report=response.json();frame=client.get(report["frames"][0]["url"])
        assert frame.status_code==200 and frame.content.startswith(b"\x89PNG")
        assert client.post("/api/story/references/analyze",json={**body,"asset_id":"../../private"}).status_code==404
        assert client.get(f"/api/story/references/analyses/{report['id']}/frames/absent").status_code==400
        approved=client.post("/api/story/references/profiles",json={"analysis_id":report["id"],"expected_revision":0,"title":"API profile","observations":report["observations"]})
        assert approved.status_code==200,approved.text
        assert client.get(f"/api/story/references/profiles/{report['id']}").json()["revision"]==1


def test_actual_new_story_palette_full_words_cache_only_and_changed_subset(source,tmp_path,monkeypatch):
    report=analyze_reference(source,tmp_path,request_for(source,roles=["style"],fields=["palette"]));profile=approve(tmp_path,report)
    blocks=[StoryBlock(block_id="one",text="Мара вернулась к маяку."),StoryBlock(block_id="two",text="Огонь освещал тихую гавань.")]
    config=StoryConfig(script_text="\n\n".join(b.text for b in blocks),story_blocks=blocks,generation_count=2,
        reference_profiles=[binding(profile,blocks=["one"])],animation_provider="camera",animated_scene_count=0,
        image_size_mode="custom",image_width=320,image_height=320,output_resolution="480p",orientation="square",thumbnail=False)
    context=lambda job:JobContext(tmp_path,job,lambda _:None,lambda:False,lambda *_:None)
    first=run_story(config,tmp_path/"first",context("first"));scenes=first["plan"]["scenes"]
    assert [s["source_narration"] for s in scenes]==[b.text for b in blocks]
    assert scenes[0]["image"]["actual_provider"]["provider"]=="procedural_palette"
    with Image.open(scenes[0]["image"]["path"]) as image:
        actual={"#"+"".join(f"{v:02X}" for v in rgb) for rgb in set(image.getdata())}
    assert actual<=set(scenes[0]["reference_palette"])
    assert all(file_hash(source)!=s["image"]["sha256"] for s in scenes)
    import autotube.illustrations
    original_render=autotube.illustrations.render_illustration
    monkeypatch.setattr(autotube.illustrations,"render_illustration",lambda *a:pytest.fail("cache-only must not generate"))
    rebuilt=run_story(config.model_copy(update={"generation_policy":"cache_only","subtitles":False}),tmp_path/"rebuilt",context("rebuilt"))
    assert rebuilt["cache_hits"]["images"]==rebuilt["cache_hits"]["audio"]==2
    assert [s["image"]["sha256"] for s in rebuilt["plan"]["scenes"]]==[s["image"]["sha256"] for s in scenes]
    changed=approve(tmp_path,{**report,"observations":[{**report["observations"][0],"value":"#050505 #F8F8F8"}]},expected_revision=1)
    revised=config.model_copy(update={"reference_profiles":[binding(changed,blocks=["one"])],"generation_policy":"cache_only"})
    with pytest.raises(ValueError,match="изображение"):
        run_story(revised,tmp_path/"missing",context("missing"))
    calls=[]
    def render(*args,**kwargs):
        calls.append(args[0]);return original_render(*args,**kwargs)
    monkeypatch.setattr(autotube.illustrations,"render_illustration",render)
    changed_result=run_story(revised.model_copy(update={"generation_policy":"allow"}),tmp_path/"changed",context("changed"))
    assert len(calls)==1 and changed_result["cache_hits"]["images"]==1 and changed_result["cache_hits"]["audio"]==2
    assert changed_result["plan"]["scenes"][1]["image"]["sha256"]==scenes[1]["image"]["sha256"]
    assert changed_result["plan"]["scenes"][0]["image"]["sha256"]!=scenes[0]["image"]["sha256"]


def test_nonzero_source_clock_and_sar_are_explicit(source,tmp_path):
    shifted=tmp_path/'shifted.mp4'
    subprocess.run([ffmpeg(),'-v','error','-y','-i',str(source),'-vf','setpts=PTS+5/TB,setsar=2','-fps_mode','passthrough','-c:v','libx264','-threads','1',str(shifted)],check=True)
    result=analyze_reference(shifted,tmp_path,request_for(shifted,roles=['style'],fields=['palette']))
    assert result['source']['timestamp_origin_seconds']==5
    first=result['frames'][0]
    assert first['source_pts_seconds']==pytest.approx(first['pts_seconds']+5,abs=1e-5)
    assert .13<=first['pts_seconds']<2.8
    assert first['width']/first['height']==pytest.approx(3,abs=.03)


def test_display_rotation_and_explicit_audio_energy(tmp_path):
    original=tmp_path/'with-audio.mp4';rotated=tmp_path/'rotated.mp4'
    subprocess.run([ffmpeg(),'-v','error','-y','-f','lavfi','-i','testsrc2=s=192x128:r=24:d=3',
        '-f','lavfi','-i','sine=f=440:sample_rate=8000:duration=3','-c:v','libx264','-threads','1','-c:a','aac','-shortest',str(original)],check=True)
    subprocess.run([ffmpeg(),'-v','error','-y','-display_rotation','90','-i',str(original),'-c','copy',str(rotated)],check=True)
    result=analyze_reference(rotated,tmp_path,request_for(rotated,roles=['style'],fields=['palette'],audio_mode='energy'))
    assert result['frames'][0]['height']>result['frames'][0]['width']
    assert result['measurements']['audio']['coverage_seconds']==pytest.approx(2.67,abs=.08)
    assert max(result['measurements']['audio']['rms'])>0
    assert result['measurements']['audio']['speech_fraction'] is None


def test_unknown_fields_stay_unknown_and_edited_provenance_cannot_be_forged(source,tmp_path):
    report=analyze_reference(source,tmp_path,request_for(source,roles=['character','style'],fields=['character','genre']))
    assert report['unknown_fields']==['character','genre'] and report['observations']==[]
    profile=approve_profile(tmp_path,ProfileApproval(analysis_id=report['id'],title='Human interpretation',observations=[
        {'field':'character','value':'Author described character','provenance':'measured','evidence_frame_ids':['frame-000']}]))
    assert profile['observations'][0]['provenance']=='user'
    with pytest.raises(ValueError,match='свойства'):
        approve_profile(tmp_path,ProfileApproval(analysis_id=report['id'],expected_revision=1,title='Bad extra',observations=[{'field':'narrative','value':'Should not escape selected roles'}]))


def test_analysis_unknown_lock_state_is_readonly_interrupted(tmp_path):
    from studio.runtime import atomic_json
    ident='a'*64;root=analysis_root(tmp_path,ident);root.mkdir(parents=True)
    atomic_json(root/'manifest.json',{'id':ident,'status':'running'})
    before=(root/'manifest.json').read_bytes()
    assert read_analysis(tmp_path,ident)['status']=='interrupted'
    assert (root/'manifest.json').read_bytes()==before
