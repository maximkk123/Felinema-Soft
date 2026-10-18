"""Real local pixels/OCR/camera geometry, plus failure and cache contracts."""
import json
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFont
import pytest

from studio.camera import CameraTransform, camera_path, resolve_auto_camera, _path_contains
from studio.camera_analysis import analyze_composition, capabilities, digest


def image(path, edge=False):
    canvas = Image.new("RGB", (640, 360), "#f6f6f6")
    draw = ImageDraw.Draw(canvas)
    draw.rectangle((240, 100, 380, 260), fill="#bd173c")
    if edge:
        draw.line((2, 10, 2, 340), fill="black", width=3)
        font = ImageFont.truetype(str(Path(__file__).resolve().parents[1] / "assets/fonts/DejaVuSans.ttf"), 20)
        draw.text((4, 5), "IMPORTANT AXIS 2026", fill="black", font=font)
    canvas.save(path)
    return path


def resolve(path, tmp_path, **kwargs):
    return resolve_auto_camera(CameraTransform(enabled=True, **kwargs.pop("camera", {})), source=path,
                               data_dir=tmp_path, width=kwargs.pop("width", 640), height=kwargs.pop("height", 360),
                               fit=kwargs.pop("fit", "pad"), duration=kwargs.pop("duration", 12), scene_index=0, **kwargs)


def test_real_foreground_geometry_duration_neighbours_and_all_path_containment(tmp_path):
    source = image(tmp_path/"object.png")
    first, report = resolve(source, tmp_path)
    assert report["status"] == "motion" and report["choice"] == "focus"
    assert any(r["kind"] == "foreground_geometry" for r in report["regions"])
    second, after = resolve(source, tmp_path, previous_path=report["path"])
    assert after["choice"] == "reveal" and after["analysis"]["cache_hit"]
    shorter, brief = resolve(source, tmp_path, duration=2)
    assert camera_path(shorter)["zoom_end"] < camera_path(first)["zoom_end"]
    # Independently check every delivered frame, including clamped edge paths.
    for camera in (first, second, shorter):
        path = camera_path(camera)
        for t in np.linspace(0, 1, 720):
            t=t*t*(3-2*t); z=path["zoom_start"]+(path["zoom_end"]-path["zoom_start"])*t
            x,y=[a+(b-a)*t for a,b in zip(path["center_start"],path["center_end"])]
            l=max(0,min(1-1/z,x-.5/z));top=max(0,min(1-1/z,y-.5/z))
            assert all(a>=l-1e-8 and b>=top-1e-8 and c<=l+1/z+1e-8 and d<=top+1/z+1e-8
                       for a,b,c,d in report["protected_regions"])


def test_real_edge_chart_stays_visible_and_base_crop_is_blocked(tmp_path):
    source=image(tmp_path/"chart.png", edge=True)
    chosen, report=resolve(source,tmp_path)
    assert chosen.preset=="static" and not report["fit_blocked"]
    assert any(region["bbox"][0] == 0 for region in report["regions"])
    _, portrait=resolve(source,tmp_path,width=360,height=640,fit="crop")
    assert portrait["fit_blocked"] and portrait["lost_by_base_fit"]
    _, padded=resolve(source,tmp_path,width=360,height=640,fit="pad")
    assert not padded["fit_blocked"]


def test_actual_english_ocr_and_honest_capability_labels(tmp_path):
    source=image(tmp_path/"text.png",edge=True)
    evidence=analyze_composition(source,tmp_path)
    if capabilities()["ocr"]["available"]:
        assert any(r["kind"]=="text_candidate" for r in evidence["regions"])
        assert evidence["coverage"]["text"]=="english_ocr_only_other_scripts_unverified"
    assert evidence["coverage"]["object_semantics"]=="unavailable"
    assert evidence["api_requests"]==0 and evidence["semantic_quality_verified"] is False


def test_cached_pixels_survive_export_but_changes_and_corruption_reanalyse(tmp_path):
    source=image(tmp_path/"source.png")
    _,first=resolve(source,tmp_path)
    _,fourk=resolve(source,tmp_path,width=3840,height=2160)
    assert fourk["analysis"]["cache_hit"] and first["decision_key"]==fourk["decision_key"]
    target=tmp_path/"cache"/"camera-composition"/(first["analysis"]["cache_key"]+".json")
    saved=json.loads(target.read_text());saved["analysis"]["regions"]=[];target.write_text(json.dumps(saved))
    fresh=analyze_composition(source,tmp_path)
    assert not fresh["cache_hit"] and fresh["regions"]
    image(source,edge=True)
    changed=analyze_composition(source,tmp_path)
    assert not changed["cache_hit"] and changed["source_sha256"]!=first["analysis"]["source_sha256"]


def test_missing_detectors_and_unknown_complex_background_are_static(tmp_path,monkeypatch):
    import studio.camera_analysis as analysis
    monkeypatch.setattr(analysis,"capabilities",lambda:{"face":{"available":False},"ocr":{"available":False},"version":"absent"})
    rng=np.random.default_rng(44)
    source=tmp_path/"noise.png";Image.fromarray(rng.integers(0,255,(180,320,3),dtype=np.uint8)).save(source)
    chosen, report=resolve(source,tmp_path)
    assert chosen.preset=="static" and report["analysis"]["coverage"]["face"]=="unavailable"
    assert report["analysis"]["coverage"]["text"]=="unavailable"


def test_video_auto_never_claims_still_evidence_and_manual_path_unchanged(tmp_path):
    selected,report=resolve(tmp_path/"unread-video.mp4",tmp_path,is_video=True)
    assert selected.preset=="static" and "analysis" not in report
    _, cropped=resolve(tmp_path/"unread-video.mp4",tmp_path,is_video=True,fit="crop")
    assert cropped['fit_blocked']
    selected,report=resolve(tmp_path/"not-read.png",tmp_path,camera={"preset":"pan_left"})
    assert selected.preset=="pan_left" and report["status"]=="explicit_manual_path"


def test_concurrent_same_source_analysis_writes_one_intact_cached_result(tmp_path):
    from concurrent.futures import ThreadPoolExecutor
    source=image(tmp_path/'concurrent.png')
    with ThreadPoolExecutor(max_workers=2) as pool:
        results=list(pool.map(lambda _:analyze_composition(source,tmp_path),range(2)))
    assert sorted(value['cache_hit'] for value in results)==[False,True]
    assert results[0]['cache_key']==results[1]['cache_key'] and results[0]['regions']==results[1]['regions']


def test_real_photo_face_and_stylized_missed_face_are_not_universal_claims(tmp_path):
    photo=Path('/opt/codex/runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/site-packages/matplotlib/mpl-data/sample_data/grace_hopper.jpg')
    if not photo.is_file() or not capabilities()["face"]["available"]:
        pytest.skip("Optional installed Matplotlib photo/OpenCV required; no download.")
    report=analyze_composition(photo,tmp_path)
    assert any(r["kind"]=="face_candidate" and r["confidence"]=="supported" for r in report["regions"])
    assert report["coverage"]["face"]=="frontal_haar_only_not_all_faces"
    stylized=analyze_composition(Path('examples/local_models/sintel-frame-012.jpg'),tmp_path)
    assert not any(r["kind"]=="face_candidate" for r in stylized["regions"])
    assert stylized["semantic_quality_verified"] is False
