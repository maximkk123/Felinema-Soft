"""Loopback-only desktop API. Every render is a durable job, not an HTTP task."""
from __future__ import annotations

import argparse
from contextlib import asynccontextmanager
import hashlib
import json
import logging
import mimetypes
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
from typing import Literal, Any
from urllib.parse import urlparse
import uuid

from fastapi import FastAPI, HTTPException, Request, Body
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError
from starlette.concurrency import run_in_threadpool
from starlette.datastructures import UploadFile

from .paths import data_root, resource_root, contained_file
from .runtime import ffmpeg, ffprobe, redact, JobContext
from .store import Store, Conflict, NotFound, new_id
from .version import __version__
from .providers import ProviderError
from .asset_rights import AssetRights, RightsDeclaration
from . import media


Mode = Literal["edits", "general", "faceless", "autocut", "story"]


class ProjectPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=200)
    mode: Mode = "general"
    config: dict


class JobPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    mode: Mode = "general"
    config: dict
    kind: Literal["automatic", "preview", "export", "plan", "autocut", "transcribe", "film_index"] = "automatic"
    project_id: str | None = None
    plan: dict | None = None
    external_id: str | None = Field(default=None, max_length=200)
    execution_context: dict = Field(default_factory=dict)


def validate_config(mode: str, config: dict) -> dict:
    if mode == "story":
        from autotube.models import StoryConfig
        return StoryConfig.model_validate(config).model_dump(mode="json")
    from .models import ProjectConfig
    return ProjectConfig.model_validate({**config, "mode": mode}).model_dump(mode="json")


def create_app(data_dir: str | Path | None = None) -> FastAPI:
    directory = data_root(data_dir)
    store = Store(directory)
    auto_router = None
    manual_router = None

    @asynccontextmanager
    async def lifespan(app):
        if auto_router is not None:
            auto_router.service.start_scheduler_thread()
        try:
            yield
        finally:
            if auto_router is not None:
                auto_router.service.close()
            if manual_router is not None:
                manual_router.service.close()

    app = FastAPI(title="Felinema Desktop", version=__version__, lifespan=lifespan)
    app.state.store = store
    app.state.data_dir = directory

    @app.middleware("http")
    async def local_boundary(request: Request, call_next):
        request_id = uuid.uuid4().hex[:16]
        hostname = request.url.hostname
        if hostname not in {"127.0.0.1", "localhost", "::1", "testserver"}:
            return JSONResponse({"detail": "Felinema принимает только локальные запросы.", "error_id": request_id}, status_code=400)
        if request.method in {"POST", "PUT", "PATCH", "DELETE"}:
            if request.headers.get("x-felinema") != "1" and request.headers.get("x-vidforge") != "1":
                return JSONResponse({"detail": "Отсутствует заголовок локального приложения X-Felinema.", "error_id": request_id}, status_code=403)
            origin = request.headers.get("origin")
            if origin:
                parsed = urlparse(origin)
                if parsed.scheme != "http" or parsed.hostname not in {"127.0.0.1", "localhost", "::1", "testserver"} or parsed.port not in {request.url.port or 80, 5173, 8765}:
                    return JSONResponse({"detail": "Этот origin не относится к локальному приложению.", "error_id": request_id}, status_code=403)
        try:
            response = await call_next(request)
        except Exception as exc:
            logging.error("request %s: %s", request_id, redact(str(exc)))
            response = JSONResponse({"detail": redact(str(exc))[:2000] or "Внутренняя ошибка приложения.", "error_id": request_id}, status_code=500)
        response.headers["X-Request-ID"] = request_id
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        return response

    @app.exception_handler(NotFound)
    async def missing(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=404)

    @app.exception_handler(Conflict)
    async def conflict(_, exc):
        return JSONResponse({"detail": str(exc)}, status_code=409)

    @app.exception_handler(ProviderError)
    async def provider_error(_, exc):
        from .cloud import BudgetExceeded, UnknownOutcome
        return JSONResponse({"detail": redact(str(exc))}, status_code=409 if isinstance(exc, (BudgetExceeded, UnknownOutcome)) else 400)

    @app.exception_handler(FileNotFoundError)
    async def missing_file(_, exc):
        return JSONResponse({"detail": "Файл не найден."}, status_code=404)

    @app.exception_handler(ValueError)
    async def invalid(_, exc):
        if isinstance(exc, ValidationError):
            # Omit raw input from validation output; settings can contain secrets.
            return JSONResponse({"detail": [{"loc": err["loc"], "msg": err["msg"], "type": err["type"]} for err in exc.errors(include_input=False)]}, status_code=422)
        return JSONResponse({"detail": redact(str(exc))}, status_code=400)

    @app.exception_handler(RequestValidationError)
    async def request_invalid(_, exc):
        return JSONResponse({"detail": [{"loc": err["loc"], "msg": err["msg"], "type": err["type"]} for err in exc.errors()]}, status_code=422)

    def public_asset(asset: dict) -> dict:
        return {key: asset[key] for key in ("id", "name", "category", "hash", "metadata", "created") if key in asset} | {"url": f"/api/assets/{asset['id']}/file"}

    def public_job(job: dict) -> dict:
        result = dict(job.get("result") or {})
        output = result.get("output")
        if output:
            # The result is internally generated; every file request still performs
            # a containment and symlink check below.
            result["output_url"] = f"/api/jobs/{job['id']}/files/{output}"
        outputs = []
        for value in result.get("outputs", []):
            item = dict(value)
            filename = item.get("filename") or item.get("file")
            if filename:
                item["url"] = f"/api/jobs/{job['id']}/files/{filename}"
            outputs.append(item)
        if outputs:
            result["outputs"] = outputs
        return {**job, "result": result or None}

    def preflight(payload: JobPayload, *, resolved=False) -> dict:
        config = validate_config(payload.mode, payload.config)
        selection = None
        nested_story=payload.mode=="faceless" and config.get("faceless",{}).get("source_mode")=="generated"
        if (payload.mode == "story" or nested_story) and not resolved:
            from .pipelines import resolve_pipeline
            source=config["faceless"]["story_config"] if nested_story else config
            effective, selection = resolve_pipeline(source, directory, reuse_snapshot=bool(payload.execution_context.get("pipeline_frozen")))
            from .creative_policies import resolve_creative
            effective = resolve_creative(effective)
            if nested_story:config["faceless"]["story_config"]=effective.model_dump(mode="json")
            else:config = effective.model_dump(mode="json")
        errors, warnings = [], []
        try:
            ffmpeg()
            ffprobe()
        except RuntimeError as exc:
            errors.append(str(exc))
        estimate = None
        if payload.mode == "story":
            from autotube.models import StoryConfig
            from autotube.story import estimate_story
            cfg = StoryConfig.model_validate(config)
            estimate = estimate_story(cfg, data_dir=directory)
            if cfg.generation_policy != "cache_only" and not estimate.get("within_budget", True):
                errors.append("Смета Story превышает лимит или содержит неподтверждённые тарифы.")
            from autotube import story
            checker = getattr(story, "preflight_story", None)
            if checker:
                report = checker(cfg, data_dir=directory)
                errors.extend(report.get("errors", []))
                warnings.extend(report.get("warnings", []))
        else:
            from .models import ProjectConfig
            from .render import preflight as editor_preflight
            context = JobContext(directory, "preflight", store.asset, lambda: False, lambda *args: None)
            report = editor_preflight(ProjectConfig.model_validate(config), payload.kind, context)
            errors.extend(report.get("errors", []))
            warnings.extend(report.get("warnings", []))
        return {"ok": not errors, "errors": errors, "warnings": warnings, "estimate": estimate, "config": config, "pipeline_comparison": selection}

    def enqueue(payload: dict):
        parsed = JobPayload.model_validate(payload)
        normalized = parsed.model_dump(mode="json")
        normalized["config"] = validate_config(parsed.mode, parsed.config)
        # Preflight belongs to the user-visible request; enqueue is also used by
        # the scheduler and must enforce the same checks.
        report = preflight(parsed)
        if not report["ok"]:
            raise ValueError("; ".join(str(item) for item in report["errors"]))
        normalized["config"] = report["config"]
        source=normalized["config"] if parsed.mode=="story" else normalized["config"].get("faceless",{}).get("story_config",{}) if parsed.mode=="faceless" else {}
        if source.get("pipeline", {}).get("snapshot"):
            normalized["execution_context"]["pipeline_frozen"] = True
        return public_job(store.enqueue(normalized))

    @app.get("/api/health")
    def health():
        worker = store.setting("worker", {})
        worker["alive"] = bool(worker.get("alive") and time.time() - worker.get("at", 0) < 5)
        engines = {}
        for name, finder in (("ffmpeg", ffmpeg), ("ffprobe", ffprobe)):
            try:
                finder()
                engines[name] = True
            except RuntimeError:
                engines[name] = False
        return {"ok": True, "version": __version__, "worker": worker, **engines}

    @app.get("/api/capabilities")
    def capabilities():
        return {"version": __version__, "desktop": True, "modes": ["edits", "general", "faceless", "autocut", "story", "autotube"],
                "output_resolutions": [360, 480, 720, 1080, 1440, 2160], "local_rendering": True,
                "story_demo": "procedural_local_animation", "cloud_generation_tested": False,
                "windows_execution_verified": False, "gpu_generation_verified": False,
                "publication_tested": False, "reference_parity_verified": False,
                "limitations": ["Локальная демонстрация использует программную анимацию, а не нейросеть.",
                                "Платные модели, GPU и Windows проверяются отдельно от локального рендера."]}

    @app.get("/api/defaults/{mode}")
    def defaults(mode: Literal["edits", "general", "faceless", "autocut"]):
        from .models import ProjectConfig
        return ProjectConfig(mode=mode).model_dump(mode="json")

    @app.get("/api/assets")
    def assets():
        return [public_asset(asset) for asset in store.assets()]

    @app.post("/api/assets")
    async def upload(request: Request):
        form = await request.form(max_files=200, max_fields=30)
        files = [value for _, value in form.multi_items() if isinstance(value, UploadFile)]
        if not files:
            raise HTTPException(400, "Выберите файлы для импорта.")
        imported, errors = [], []
        for item in files:
            name = (item.filename or "file").replace("\\", "/").rsplit("/", 1)[-1]
            suffix = Path(name).suffix.lower()
            target = directory / "assets" / (new_id() + suffix)
            temporary = target.with_suffix(target.suffix + ".partial")
            try:
                if suffix not in media.SUPPORTED_EXTENSIONS:
                    raise ValueError("Неподдерживаемый формат файла.")
                if item.size and item.size > 64 * 1024 ** 3:
                    raise ValueError("Один материал не может превышать 64 ГиБ.")
                if item.size and shutil.disk_usage(directory).free < item.size + 64 * 1024 ** 2:
                    raise OSError("Недостаточно свободного места для импорта.")
                digest = hashlib.sha256()
                size = 0
                with temporary.open("xb") as out:
                    while chunk := await item.read(1024 * 1024):
                        size += len(chunk)
                        if size > 64 * 1024 ** 3:
                            raise ValueError("Материал превышает 64 ГиБ.")
                        await run_in_threadpool(out.write, chunk)
                        digest.update(chunk)
                if not size:
                    raise ValueError("Файл пустой.")
                # Probe by its real extension, never register unverified partials.
                temporary.replace(target)
                metadata = await run_in_threadpool(media.probe, target)
                metadata["bytes"] = size
                metadata["role"] = "ad" if form.get("role") == "ad" else "media"
                asset = store.add_asset({"id": target.stem, "name": name[:255], "path": str(target),
                                         "category": metadata["type"], "hash": digest.hexdigest(), "metadata": metadata})
                imported.append(public_asset(asset))
            except Exception as exc:
                temporary.unlink(missing_ok=True)
                target.unlink(missing_ok=True)
                errors.append({"name": name, "error": redact(str(exc))[:1200]})
            finally:
                await item.close()
        return {"assets": imported, "errors": errors}

    @app.get("/api/assets/{ident}/file")
    def asset_file(ident: str):
        asset = store.asset(ident)
        filename = Path(asset["path"]).name
        path = contained_file(directory / "assets", filename)
        return FileResponse(path, media_type=mimetypes.guess_type(asset["name"])[0], content_disposition_type="inline")

    @app.delete("/api/assets/{ident}")
    def delete_asset(ident: str):
        store.delete_asset(ident)
        return {"ok": True, "bytes_preserved": True}

    @app.get("/api/assets/{ident}/rights")
    def asset_rights(ident: str, offset: int = 0, limit: int = 25):
        return AssetRights(directory).view(store.asset(ident), offset=offset, limit=limit)

    @app.put("/api/assets/{ident}/rights")
    def save_asset_rights(ident: str, declaration: RightsDeclaration):
        return AssetRights(directory).save(store.asset(ident), declaration)

    @app.get("/api/fonts")
    def fonts():
        values = [{"family": "DejaVu Sans", "bundled": True}]
        values.extend({"id": asset["id"], "family": asset["metadata"]["family"], "bundled": False} for asset in store.assets() if asset["category"] == "font")
        return values

    @app.get("/api/projects")
    def projects(trash: bool = False, q: str = "", sort: str = "updated"):
        return store.projects(trash=trash, query=q, sort=sort)

    @app.post("/api/projects")
    def create_project(payload: ProjectPayload):
        return store.save_project(payload.name, payload.mode, validate_config(payload.mode, payload.config))

    @app.get("/api/projects/{ident}")
    def get_project(ident: str):
        return store.project(ident)

    @app.put("/api/projects/{ident}")
    def save_project(ident: str, payload: ProjectPayload):
        return store.save_project(payload.name, payload.mode, validate_config(payload.mode, payload.config), ident)

    @app.get("/api/projects/{ident}/deletion-preview")
    def deletion_preview(ident: str):
        return store.deletion_preview(ident)

    @app.delete("/api/projects/{ident}")
    def trash_project(ident: str, payload: dict = Body(...)):
        store.trash_project(ident, payload.get("confirm_name", ""))
        return {"ok": True}

    @app.post("/api/projects/{ident}/restore")
    def restore_project(ident: str):
        return store.restore_project(ident)

    @app.get("/api/presets")
    def presets():
        return store.presets()

    @app.post("/api/presets")
    def save_preset(payload: ProjectPayload):
        return store.save_preset(payload.name, payload.mode, validate_config(payload.mode, payload.config))

    @app.delete("/api/presets/{ident}")
    def delete_preset(ident: str):
        store.delete_preset(ident)
        return {"ok": True}

    @app.post("/api/config/validate")
    def config_validate(payload: dict = Body(...)):
        return validate_config(payload.get("mode", "general"), payload.get("config", {}))

    @app.post("/api/preflight")
    def check_preflight(payload: JobPayload):
        return preflight(payload)

    @app.post("/api/jobs")
    def enqueue_job(payload: JobPayload):
        return enqueue(payload.model_dump(mode="json"))

    @app.get("/api/jobs")
    def jobs():
        return [public_job(job) for job in store.jobs()]

    @app.get("/api/jobs/{ident}")
    def get_job(ident: str):
        return public_job(store.job(ident))

    @app.post("/api/jobs/{ident}/cancel")
    def cancel_job(ident: str):
        return public_job(store.cancel_job(ident))

    @app.post("/api/jobs/{ident}/retry")
    def retry_job(ident: str):
        return public_job(store.retry_job(ident))

    @app.get("/api/jobs/{ident}/files/{filename:path}")
    def job_file(ident: str, filename: str, download: bool = False):
        job = store.job(ident)
        path = contained_file(directory / "jobs" / job["id"], filename)
        # Avoid serving incomplete MP4s while a worker is still writing them.
        if path.suffix == ".mp4" and job["status"] not in {"completed", "partial"}:
            raise HTTPException(409, "Видео ещё не прошло итоговую проверку.")
        return FileResponse(path, filename=path.name if download else None,
                            content_disposition_type="attachment" if download else "inline")

    @app.get("/api/jobs/{ident}/outputs/{index}/{filename}")
    def output_file(ident: str, index: int, filename: str):
        if not 0 <= index <= 19:
            raise HTTPException(400, "Индекс ролика должен быть от 0 до 19.")
        return job_file(ident, f"clip-{index:02d}/{filename}")

    @app.post("/api/jobs/{ident}/open")
    def open_output(ident: str, payload: dict = Body(default={})):
        job = store.job(ident)
        if job["status"] not in {"completed", "partial"}:
            raise Conflict("Сначала дождитесь проверенного результата.")
        output = payload.get("file") or (job.get("result") or {}).get("output")
        if not output:
            raise ValueError("Это задание содержит план, а не готовое видео.")
        path = contained_file(directory / "jobs" / ident, output)
        if payload.get("folder"):
            path = path.parent
        if os.name == "nt":
            os.startfile(path)
        else:
            subprocess.Popen(["open" if sys.platform == "darwin" else "xdg-open", str(path)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return {"ok": True}

    @app.get("/api/story/defaults")
    def story_defaults():
        from autotube.models import StoryConfig
        # New projects use a minimum. The schema retains natural timing for
        # existing saved/API projects that never selected a duration constraint.
        defaults = StoryConfig()
        return defaults.model_copy(update={'duration_mode': 'minimum',
            'duration_min_seconds': defaults.target_duration_seconds}).model_dump(mode="json")

    from .creative_policies import register_creative_policy_api
    register_creative_policy_api(app)

    @app.get("/api/story/demo")
    def story_demo():
        from autotube.story import demo_config
        return demo_config().model_dump(mode="json")

    @app.post("/api/story/estimate")
    def story_estimate(payload: dict = Body(...)):
        from autotube.models import StoryConfig
        from autotube.story import estimate_story
        cfg=StoryConfig.model_validate(payload)
        if cfg.pipeline.mode=="cheapest" and cfg.generation_policy!="cache_only":
            from .pipelines import compare_pipelines
            comparison=compare_pipelines(cfg,directory,probe_runtime=True)
            chosen=next((row for row in comparison["candidates"] if row["id"]==comparison["selected_id"]),None)
            quote=chosen["quote"] if chosen else estimate_story(cfg,data_dir=directory)
            return {**quote,"pipeline_comparison":comparison,"effective_config":chosen["config"] if chosen else None,
                    "within_budget":bool(chosen) and quote.get("within_budget",False)}
        return estimate_story(cfg, data_dir=directory)

    @app.post("/api/story/run")
    def story_run(payload: dict = Body(...)):
        return enqueue({"mode": "story", "config": payload, "kind": "automatic"})

    @app.post('/api/story/world/preview')
    def story_world_preview(payload: dict = Body(...)):
        from autotube.models import StoryConfig
        from .story_world import effective_world_config, world_plan
        from .visual_references import snapshot_reference_bindings
        cfg = StoryConfig.model_validate(payload)
        effective = effective_world_config(cfg)
        bindings = snapshot_reference_bindings(effective.visual_references, store.asset)
        return {**world_plan(cfg), 'resolved_references':bindings, 'reference_bytes_checked':True}

    from .story_world_extraction import register_world_extraction
    register_world_extraction(app,directory,store)
    from .story_editor import register_story_editor
    register_story_editor(app, directory, store, enqueue, lambda payload: preflight(JobPayload.model_validate(payload)))
    from .story_variants import register_story_variants
    register_story_variants(app, directory, store)
    from .local_images import register_local_images
    register_local_images(app, directory)
    from .pipeline_api import register_pipeline_api
    register_pipeline_api(app, directory, store)
    from .camera_api import register_camera_api
    register_camera_api(app, directory, store)
    from .story_reference_api import register_story_reference_api
    register_story_reference_api(app, directory, store)
    from .story_reference_execution import register_reference_execution_api
    register_reference_execution_api(app, directory)

    @app.get("/api/connections")
    def connections():
        from .providers import connections
        return connections()

    @app.put("/api/providers/{provider}/key")
    def set_key(provider: str, payload: dict = Body(...)):
        from .providers import set_key, connections
        key = payload.get("key")
        if not isinstance(key, str) or len(key) > 10000:
            raise ValueError("Укажите корректный ключ.")
        set_key(provider, key.strip())
        return connections()

    @app.delete("/api/providers/{provider}/key")
    def delete_key(provider: str):
        from .providers import delete_key, connections
        delete_key(provider)
        return connections()

    @app.get("/api/provider-capabilities")
    def provider_capabilities():
        from .cloud import tariff_catalog
        return tariff_catalog(directory)

    @app.put("/api/provider-tariffs/{model_id:path}")
    def update_tariff(model_id: str, payload: dict = Body(...)):
        from .cloud import set_model_tariff
        allowed = {"usd", "unit", "source", "checked_at", "reviewed", "usd_4k", "note"}
        if set(payload) - allowed or not {"usd", "unit", "source", "checked_at"}.issubset(payload):
            raise ValueError("Укажите цену, единицу расчёта, официальный источник и дату проверки тарифа.")
        return set_model_tariff(directory, model_id, **payload)

    @app.get("/api/provider-budgets")
    def budgets():
        from .cloud import budget_summary
        return budget_summary(directory)

    @app.put("/api/provider-budgets")
    def set_budgets(payload: dict = Body(...)):
        from .cloud import set_budget, budget_summary
        set_budget(directory, payload["monthly_limit_usd"])
        return budget_summary(directory)

    @app.get("/api/local-models")
    def local_models():
        from .local_models import catalog
        return catalog(directory)

    @app.get("/api/local-models/{size}")
    def model_status(size: str):
        from .local_models import model_status
        return model_status(directory, size)

    @app.post("/api/local-models/{size}/install")
    def install_model(size: str, payload: dict = Body(default={})):
        from .local_models import start_install
        return start_install(directory, size, explicit=payload.get("explicit") is True)

    @app.get("/api/settings")
    def settings():
        return store.setting("ui", {"motion": "system", "language": "ru"})

    @app.put("/api/settings")
    def save_settings(payload: dict = Body(...)):
        if set(payload) - {"motion", "language"}:
            raise ValueError("Неизвестный параметр интерфейса.")
        value = {**settings(), **payload}
        if value.get("motion") not in {"system", "full", "reduced"} or value.get("language") not in {"ru", "en"}:
            raise ValueError("Некорректные настройки интерфейса.")
        store.set_setting("ui", value)
        return value

    @app.get("/api/diagnostics")
    def diagnostics():
        return {"health": health(), "capabilities": capabilities(), "connections": connections(),
                "disk_free_bytes": shutil.disk_usage(directory).free,
                "logs": [path.name for path in (directory / "logs").glob("*.log")]}

    from autotube.router import create_router
    auto_router = create_router(directory, enqueue, lambda: [public_job(job) for job in store.jobs()],
                                lambda ident: public_job(store.job(ident)),
                                retry_job=lambda ident: public_job(store.retry_job(ident)),
                                list_assets=lambda: [public_asset(asset) for asset in store.assets()])
    app.include_router(auto_router)
    from .provider_api import create_router as provider_router
    app.include_router(provider_router(directory, store))
    from .provider_packs import create_router as provider_packs_router
    app.include_router(provider_packs_router(directory, auto_router.service))
    from .gemini_policy import create_router as gemini_policy_router
    app.include_router(gemini_policy_router(directory))
    from .publishing_api import create_router as publishing_router
    manual_router = publishing_router(directory, store)
    app.include_router(manual_router)
    from .editor_api import create_router as editor_router
    app.include_router(editor_router(directory, store, enqueue))
    from .after_effects import create_router as after_effects_router
    app.include_router(after_effects_router(directory, store))
    from .network_profiles import create_router as network_router
    app.include_router(network_router(directory))
    from .subtitle_styles import create_router as subtitle_style_router
    app.include_router(subtitle_style_router(directory))
    from .thumbnail import create_router as thumbnail_router
    app.include_router(thumbnail_router(directory, store.asset))

    @app.get("/{relative:path}")
    def frontend(relative: str):
        if relative.startswith("api/"):
            raise HTTPException(404, "Маршрут API не найден.")
        dist = resource_root() / "frontend/dist"
        if not (dist / "index.html").is_file():
            raise HTTPException(503, "Интерфейс ещё не собран. Выполните npm ci && npm run build в frontend.")
        if relative:
            try:
                return FileResponse(contained_file(dist, relative))
            except FileNotFoundError:
                if "." in Path(relative).name:
                    raise HTTPException(404, "Ресурс интерфейса не найден.")
        return FileResponse(dist / "index.html")

    return app


def main(argv=None):
    parser = argparse.ArgumentParser(description="Felinema loopback API")
    parser.add_argument("--data-dir")
    parser.add_argument("--port", type=int, default=8765)
    args = parser.parse_args(argv)
    import uvicorn
    directory = data_root(args.data_dir)
    logging.basicConfig(filename=directory / "logs/api.log", level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s", encoding="utf-8")
    uvicorn.run(create_app(directory), host="127.0.0.1", port=args.port, access_log=False)


if __name__ == "__main__":
    raise SystemExit(main())
