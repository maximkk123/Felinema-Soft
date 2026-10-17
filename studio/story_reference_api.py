"""Local-only reference analysis/approval APIs; GET never starts inference."""
from pathlib import Path
import json
from fastapi.responses import FileResponse

from .paths import contained_file
from .runtime import atomic_json
from .story_reference_models import ReferenceAnalysisRequest, ProfileApproval
from .story_reference_analysis import analyze_reference, analysis_identity, analysis_root, read_analysis, file_hash
from .story_reference_profiles import approve_profile, read_profile, _root


def _public(value):
    value={**value}
    for key in ("frames","motion_frames"):
        if key in value:
            value[key]=[{**frame,"url":f"/api/story/references/analyses/{value['id']}/frames/{frame['id']}"} for frame in value[key]]
    return value


def register_story_reference_api(app, directory, store):
    from .story_reference_archives import register_reference_archives, profile_origin
    register_reference_archives(app,directory,store)
    def source(request):
        asset=store.asset(request.asset_id)
        if asset["category"] not in {"image","video"}:
            raise ValueError("Выберите импортированное изображение или видео.")
        if asset["hash"]!=request.expected_sha256:
            raise ValueError("Выбранная версия исходника изменилась.")
        root=Path(directory)/"assets"
        try:
            relative=Path(asset["path"]).absolute().relative_to(root.absolute()).as_posix()
        except ValueError:
            raise ValueError("Исходник находится вне медиатеки.") from None
        return contained_file(root,relative)

    @app.post("/api/story/references/identity")
    def identity(body:ReferenceAnalysisRequest):
        source(body)
        return {"id":analysis_identity(body),"api_cost_usd":0,"paid_mode_available":False}

    @app.post("/api/story/references/analyze")
    def analyze(body:ReferenceAnalysisRequest):
        value=analyze_reference(source(body),directory,body)
        return {**_public(value),'archive_origin':profile_origin(directory,value['id'])}

    @app.get("/api/story/references/analyses/{ident}")
    def read(ident:str):
        root=analysis_root(directory,ident)
        value=read_analysis(directory,ident)
        if value["status"]=="running" and (root/"progress.json").exists():
            value.update(json.loads(contained_file(root,"progress.json").read_text(encoding="utf-8")))
        return {**_public(value),'archive_origin':profile_origin(directory,ident)}

    @app.post("/api/story/references/analyses/{ident}/cancel")
    def cancel(ident:str):
        root=analysis_root(directory,ident)
        value=read_analysis(directory,ident)
        if value["status"]=="completed":
            return {"status":"completed"}
        atomic_json(contained_file(root,"cancel.json",required=False),{"cancel_requested":True})
        return {"status":"cancel_requested"}

    @app.get("/api/story/references/analyses/{ident}/frames/{frame_id}")
    def frame(ident:str,frame_id:str):
        value=read_analysis(directory,ident)
        frames=value.get("frames",[])+value.get("motion_frames",[])
        selected=next((item for item in frames if item["id"]==frame_id),None)
        if selected is None:
            raise ValueError("Кадр отсутствует в проверенной выборке.")
        path=contained_file(analysis_root(directory,ident),selected["file"])
        if file_hash(path)!=selected["sha256"]:
            raise ValueError("Кадр референса изменился.")
        return FileResponse(path,media_type="image/png")

    @app.post("/api/story/references/profiles")
    def approve(body:ProfileApproval):
        value=approve_profile(directory,body)
        return {**value,'archive_origin':profile_origin(directory,value['id'])}

    @app.get("/api/story/references/profiles/{ident}")
    def latest_profile(ident:str):
        index=json.loads(contained_file(_root(directory,ident),"index.json").read_text(encoding="utf-8"))
        return {**read_profile(directory,ident,index["latest_revision"]),'archive_origin':profile_origin(directory,ident)}

    @app.get("/api/story/references/profiles/{ident}/revisions/{revision}")
    def profile(ident:str,revision:int):
        return {**read_profile(directory,ident,revision),'archive_origin':profile_origin(directory,ident)}
