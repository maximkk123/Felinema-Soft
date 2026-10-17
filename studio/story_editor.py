"""Read-only scene cards backed by saved Story artifacts, never arbitrary paths."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import zipfile
from urllib.parse import quote
from uuid import UUID

from fastapi.responses import FileResponse
from pydantic import BaseModel, ConfigDict, Field

from .paths import contained_file
from .store import Conflict, NotFound


class RebuildPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    config: dict
    request_id: UUID


class RevisionPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expected_revision: int = Field(ge=0, strict=True)


class DraftPayload(RevisionPayload):
    config: dict


def story_config(job):
    """Return the executed Story configuration without losing its parent job."""
    if job["mode"] == "story":
        return job["config"]
    faceless = job["config"].get("faceless", {})
    if job["mode"] == "faceless" and faceless.get("source_mode") == "generated":
        return {**faceless["story_config"], "mode": "faceless"}
    raise ValueError("Карточки сцен доступны для Story и Faceless с созданием из сценария.")


def _read(path):
    return json.loads(Path(path).read_text(encoding="utf-8"))


def _hash(path):
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _document(directory, store, ident):
    job = store.job(ident)
    story_config(job)
    root = directory / "jobs" / job["id"]
    try:
        document = _read(contained_file(root, "blocks.json"))
    except FileNotFoundError:
        try:
            document = _read(contained_file(root, "script.json"))
        except FileNotFoundError:
            document = {"scenes": [], "status": "pending"}
    return job, root, document


def _reference(scene, kind, index):
    if kind == "image" and index == 0:
        return scene.get("image")
    if kind == "voice" and index == 0:
        voice = scene.get("voice") or {}
        return {**voice, "path": voice.get("source")}
    if kind == "clip" and 0 <= index < len(scene.get("clips", [])):
        return scene["clips"][index]
    raise NotFound("Материал сцены не найден.")


def _path(directory, job_root, reference, *, verify_hash=False):
    if not reference or not reference.get("path") or not reference.get("sha256"):
        raise NotFound("Материал сцены ещё не готов.")
    source = Path(reference["path"]).absolute()
    for root in (directory / "cache" / "story", directory / "assets", job_root):
        try:
            relative = source.relative_to(root.absolute())
        except ValueError:
            continue
        path = contained_file(root, relative.as_posix())
        if path.suffix.lower() not in {".png", ".jpg", ".jpeg", ".webp", ".mp4", ".mov", ".mkv", ".wav", ".mp3", ".m4a", ".ogg"}:
            raise ValueError("Недопустимый тип материала сцены.")
        if verify_hash and _hash(path) != reference["sha256"]:
            raise ValueError("Материал сцены изменён или повреждён. Повторная генерация не запускалась.")
        return path
    raise ValueError("Материал сцены находится вне хранилища проекта.")


def _media(directory, root, ident, scene, kind, index=0):
    try:
        ref = _reference(scene, kind, index)
        path = _path(directory, root, ref)
    except (NotFound, ValueError, FileNotFoundError):
        return None
    result = {key: ref[key] for key in ("sha256", "cache_key", "source_provider", "source_quality", "width", "height", "duration", "metadata", "cached", "measured_seconds", "render_seconds", "tempo_ratio", "padding_seconds", "motion_check", "requested_motion_mode") if key in ref}
    actual = ref.get("actual_provider") or {}
    result["provider"] = actual.get("provider") or ref.get("source_provider")
    result["ai_generated"] = actual.get("ai_generated")
    result["url"] = f"/api/story/jobs/{quote(ident, safe='')}/scenes/{quote(scene['block_id'], safe='')}/media/{kind}/{index}"
    # Seeds from the actual cache recipe preserve assets when blocks move.
    if path.parent.is_relative_to((directory / "cache" / "story").absolute()):
        try:
            manifest = _read(contained_file(path.parent, "manifest.json"))
            seed = manifest.get("base_seed", manifest.get("seed"))
            if isinstance(seed, int):
                result["seed"] = seed
        except (OSError, ValueError):
            pass
    return result


def _operations(directory, ident):
    path = directory / "provider-ledger.sqlite3"
    if not path.is_file():
        return []
    path = contained_file(directory, "provider-ledger.sqlite3")
    # No ledger creation, migration, reservation or API traffic on a read.
    with sqlite3.connect(f"file:{quote(str(path), safe='/')}?mode=ro", uri=True) as db:
        db.row_factory = sqlite3.Row
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='operations'").fetchone() is None:
            # A simultaneous estimate can create the database file just before
            # its schema transaction commits. A read must neither migrate it nor
            # turn this valid empty snapshot into a broken scene gallery.
            return []
        columns = {row[1] for row in db.execute("PRAGMA table_info(operations)")}
        hold = "batch_total_micros" if "batch_total_micros" in columns else "NULL AS batch_total_micros"
        return [dict(row) for row in db.execute(
            f"SELECT scene_id,stage,status,reservation_micros,confirmed_micros,output_hash,{hold} FROM operations WHERE job_id=?", (ident,))]


def _cost(rows):
    return {"confirmed_usd": sum(row["confirmed_micros"] or 0 for row in rows) / 1e6,
            "unconfirmed_reserved_usd": sum(row["reservation_micros"] for row in rows if row["confirmed_micros"] is None) / 1e6,
            "operation_count": sum(row.get("batch_total_micros") is None for row in rows),
            "batch_hold_count": sum(row.get("batch_total_micros") is not None for row in rows),
            "batch_reserved_usd": sum(row["reservation_micros"] for row in rows if row.get("batch_total_micros") is not None and row["confirmed_micros"] is None) / 1e6,
            "billing_reconciled": False}


def _source_config(store, job, root, document):
    """Resolve the settings of these artifacts, never a newer saved draft."""
    reference = document.get("config_snapshot")
    if reference:
        path = contained_file(root, reference["file"])
        if _hash(path) != reference["sha256"]:
            raise ValueError("Снимок настроек исходных сцен повреждён.")
        return _read(path)
    if job.get("revision", 0):
        # Older workers had no artifact-bound snapshot. A failed resume could
        # overwrite config.json while leaving the old blocks.json intact.
        # The first immutable history archive containing the exact old document
        # preserves its source context before subsequent drafts were saved.
        from .job_revisions import history
        document_hash = _hash(contained_file(root, "blocks.json"))
        for entry in sorted(history(store, job["id"])["entries"], key=lambda row: row["revision"]):
            snapshot = entry.get("snapshot")
            if not snapshot:
                continue
            archive_path = contained_file(root, snapshot["file"])
            if _hash(archive_path) != snapshot["sha256"]:
                raise ValueError("Архив исходных настроек повреждён.")
            with zipfile.ZipFile(archive_path) as archive:
                def read(name):
                    info = archive.getinfo(name)
                    if info.file_size > 16 * 1024 * 1024:
                        raise ValueError("Слишком большой документ исходных настроек.")
                    return archive.read(info)
                manifest = json.loads(read("revision-manifest.json"))
                if manifest.get("job_id") != job["id"]:
                    raise ValueError("Архив настроек принадлежит другому заданию.")
                files = {row["name"]: row for row in manifest["files"]}
                if files.get("blocks.json", {}).get("sha256") != document_hash:
                    continue
                if hashlib.sha256(read("blocks.json")).hexdigest() != document_hash:
                    raise ValueError("Сохранённые сцены в архиве повреждены.")
                if "config.json" not in files:
                    continue
                encoded = read("config.json")
                if hashlib.sha256(encoded).hexdigest() != files["config.json"]["sha256"]:
                    raise ValueError("Сохранённые настройки в архиве повреждены.")
                execution = json.loads(encoded)
                return story_config({"mode": execution["mode"], "config": execution["config"]})
        raise ValueError("Настройки прежних сцен нельзя достоверно связать с текущим черновиком; ручное подтверждение недоступно.")
    try:
        execution = _read(contained_file(root, "config.json"))
        return story_config({"mode": execution["mode"], "config": execution["config"]})
    except FileNotFoundError:
        return story_config(job)  # Unedited legacy artifacts before worker snapshots.


def scene_cards(directory, store, ident):
    job, root, document = _document(directory, store, ident)
    config = story_config(job)
    authored = {item["block_id"]: item for item in config.get("story_blocks", [])}
    try:
        source_config = _source_config(store, job, root, document)
        source_error = None
    except (OSError, ValueError, KeyError, zipfile.BadZipFile) as exc:
        source_config, source_error = {}, str(exc)
    source_authored = {item["block_id"]: item for item in source_config.get("story_blocks", [])}
    operations = _operations(directory, ident)
    try:
        saved_reviews = {item["block_id"]: item for item in _read(contained_file(root, "visual-review.json"))["blocks"]}
    except (OSError, ValueError, KeyError):
        saved_reviews = {}
    cards, blocks = [], []
    matched_operations = set()
    for index, scene in enumerate(document.get("scenes", [])):
        scene = {**scene, "block_id": scene.get("block_id") or scene["id"]}
        image = _media(directory, root, ident, scene, "image")
        voice = _media(directory, root, ident, scene, "voice")
        clips = [_media(directory, root, ident, scene, "clip", i) for i in range(len(scene.get("clips", [])))]
        clips = [item for item in clips if item]
        hashes = {item["sha256"] for item in [image, voice, *clips] if item}
        voice_key = (voice or {}).get("cache_key")
        selected = []
        for row_index, row in enumerate(operations):
            if row_index in matched_operations:
                continue
            scene_id = row["scene_id"] or ""
            if scene_id == scene["id"] or scene_id.startswith(scene["id"] + "-") or (voice_key and scene_id == voice_key) or (row["output_hash"] and row["output_hash"] in hashes):
                selected.append(row)
                matched_operations.add(row_index)
        block = {**authored.get(scene["block_id"], {}), "block_id": scene["block_id"],
                 "text": scene.get("source_narration", scene["narration"]), "heading": scene.get("heading", ""),
                 "visual_prompt": scene.get("reference_base_visual_prompt", scene.get("visual_prompt", "")), "motion_prompt": scene.get("reference_base_motion_prompt", scene.get("motion_prompt", "")),
                 "target_duration_seconds": scene.get("target_duration_seconds"),
                 "image_seed": scene.get("image_seed") if scene.get("image_seed") is not None else (image or {}).get("seed", config.get("seed", 42) + index),
                 "motion_seed": scene.get("motion_seed") if scene.get("motion_seed") is not None else (clips[0] if clips else {}).get("seed", config.get("seed", 42) + index * 1000)}
        from .story_visual_review import source_binding
        review = None
        try:
            if source_error:
                raise ValueError(source_error)
            source_block = {"image_asset_id": None, "clip_asset_id": None, "image_revision": 0, "motion_revision": 0,
                            **source_authored.get(scene["block_id"], {}),
                            "block_id": block["block_id"], "text": scene.get("source_narration", scene["narration"]),
                            "visual_prompt": scene.get("reference_base_visual_prompt", scene.get("visual_prompt", "")), "motion_prompt": scene.get("reference_base_motion_prompt", scene.get("motion_prompt", "")),
                            "image_seed": block["image_seed"], "motion_seed": block["motion_seed"]}
            review = source_binding(directory, ident, source_config, index, source_block, scene)
        except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
            # A gallery remains readable when one source is damaged; approval
            # cannot be created from this missing/invalid proof.
            # Keep an explicit unavailable binding: dropping it would make a
            # known old source appear to be a brand-new, merely unreviewed one.
            unavailable = hashlib.sha256(json.dumps({"unavailable_source": ident, "block": scene["block_id"],
                                                     "image": scene.get("image"), "reason": str(exc)}, sort_keys=True).encode()).hexdigest()
            block["visual_review"] = {"source_id": unavailable, "approved_for": None}
            review_error = str(exc)
        else:
            review_error = None
            if review:
                current = block.get("visual_review")
                block["visual_review"] = current if current and current.get("source_id") == review["source_id"] else review
        blocks.append(block)
        cards.append({**{key: scene[key] for key in ("id", "block_id", "heading", "narration", "start", "end", "duration", "render_start", "render_end", "status", "requested_motion_mode", "motion_validation_status", "camera", "camera_analysis") if key in scene},
                      "image": image, "voice": voice, "clips": clips, "cost": _cost(selected),
                      "world_state": scene.get('world_state'),
                      "visual_review": {"source_available": bool(review), "error": review_error, "semantic_ai_verified": False},
                      "visual_review_saved": {key: value for key, value in saved_reviews.get(scene["block_id"], {}).items()
                                              if key in {"status", "reason", "semantic_ai_verified", "actual_media_sha256"}},
                      "visual_references": [{key: ref[key] for key in ("asset_id", "role", "label", "version", "sha256") if key in ref} for ref in scene.get("visual_references", [])]})
    return {"job_id": ident, "job_status": job["status"], "status": document.get("status", "prepared"),
            "scenes": cards, "authored_blocks": blocks, "cost": _cost(operations), "error": job.get("error"),
            "unallocated_cost": _cost([row for i, row in enumerate(operations) if i not in matched_operations]),
            "cost_scope": "Журнал запросов этого задания; резерв не является счётом. Повторно используемые материалы могли быть оплачены в прежнем задании."}


def register_story_editor(app, directory, store, enqueue, preflight):
    from .story_visual_review import register_visual_review_api, bind_existing_sources
    register_visual_review_api(app, directory)
    from .story_job_archives import register_job_archives
    register_job_archives(app,directory,store)

    def controlled_config(source, draft, *, cache_only=False):
        from autotube.models import StoryConfig
        from .creative_policies import resolve_creative
        original = story_config(source)
        draft = bind_existing_sources(draft, scene_cards(directory, store, source["id"]))
        config = StoryConfig.model_validate({**draft,
            **({"pipeline": original["pipeline"]} if "pipeline" in original else {}),
            **({"generation_policy":"cache_only", "paid_generation_approved":False} if cache_only else {}),
            "mode": original.get("mode", "story"),
            "channel_id": original.get("channel_id", ""),
            "episode_id": original.get("episode_id", "")})
        # An explicit saved edit is a new configuration, just like enqueue.
        # Validate its pins/ranges first, then freeze the actual edited values;
        # the incoming snapshot still describes the preceding revision. History
        # preserves that revision, and the worker continues checking its digest.
        config = resolve_creative(config).model_dump(mode="json")
        return {**source["config"], "faceless": {**source["config"]["faceless"], "story_config": config}} if source["mode"] == "faceless" else config

    @app.post("/api/story/jobs/{ident}/pause")
    def pause(ident: str):
        return store.pause_job(ident)

    @app.put("/api/story/jobs/{ident}/draft")
    def draft(ident: str, payload: DraftPayload):
        source = store.job(ident)
        config = controlled_config(source, payload.config)
        return store.save_job_draft(ident, config, payload.expected_revision)

    @app.post("/api/story/jobs/{ident}/resume")
    def resume(ident: str, payload: RevisionPayload):
        source = store.job(ident)
        if source["status"] != "paused" or source["revision"] != payload.expected_revision:
            raise Conflict("Задание ещё не приостановлено либо его версия изменилась. Обновите данные перед продолжением.")
        report = preflight({"mode":source["mode"], "kind":source["kind"], "config":source["config"], "execution_context":source.get("execution_context",{})})
        if not report["ok"]:
            raise ValueError("; ".join(str(item) for item in report["errors"]))
        return store.resume_job(ident, payload.expected_revision)

    @app.get("/api/story/jobs/{ident}/history")
    def revisions(ident: str):
        from .job_revisions import history
        return history(store, ident)

    @app.get("/api/story/jobs/{ident}/history/{revision}/snapshot")
    def revision_snapshot(ident: str, revision: int):
        from .job_revisions import history
        entry = next((entry for entry in history(store,ident)["entries"] if entry["revision"] == revision),None)
        if not entry or not entry["snapshot"]:
            raise NotFound("Архив этой версии ещё не создан.")
        path = contained_file(directory/"jobs"/ident,entry["snapshot"]["file"])
        if _hash(path) != entry["snapshot"]["sha256"]:
            raise Conflict("Архив версии изменён или повреждён.")
        return FileResponse(path,filename=f"{ident}-revision-{revision}.zip",content_disposition_type="attachment")

    @app.post("/api/story/jobs/{ident}/rebuild")
    def rebuild(ident: str, payload: RebuildPayload):
        source = store.job(ident)
        story_config(source)
        if source["status"] in {"queued", "running"}:
            raise Conflict("Дождитесь остановки исходного задания перед пересборкой его материалов.")
        # The endpoint only queues a local assembly. It never enters AutoTube's
        # editorial workflow, changes its episode pointer or grants publication.
        config = controlled_config(source,payload.config,cache_only=True)
        context = {**source.get("execution_context", {}), "publish_policy": "never",
                   "story_rebuild_source_job_id": ident}
        from .story_world_lineage import KEY,issue_receipt
        from .story_world_extraction import _job_config
        context.pop(KEY,None)
        external_id=f"story-rebuild:{ident}:{payload.request_id}"
        child_story=_job_config({"mode":source["mode"],"config":config})
        receipt=issue_receipt(directory,source,child_story,external_id)
        if receipt:context[KEY]=receipt
        from .story_factual_archives import LINEAGE_KEY,issue_lineage
        if receipt:=issue_lineage(directory,source,child_story,external_id):
            context[LINEAGE_KEY]=receipt
        from .story_font_lineage import LINEAGE_KEY as FONT_LINEAGE_KEY,issue_receipt as issue_font_receipt
        if receipt:=issue_font_receipt(directory,source,StoryConfig.model_validate(config),external_id):
            context[FONT_LINEAGE_KEY]=receipt
        return enqueue({"mode": source["mode"], "config": config, "kind": "automatic",
                        "project_id": source.get("project_id"), "execution_context": context,
                        "external_id": external_id})

    @app.get("/api/story/jobs/{ident}/scenes")
    def scenes(ident: str):
        return scene_cards(directory, store, ident)

    @app.get("/api/story/jobs/{ident}/captions")
    def captions(ident: str):
        job, root, document = _document(directory, store, ident)
        script = _read(contained_file(root, "script.json"))
        saved = _read(contained_file(root, "subtitle_cues.json"))
        try:
            spoken = _read(contained_file(root, "spoken-cues.json"))
        except FileNotFoundError:
            spoken = None
        cues = spoken["cues"] if spoken else saved["cues"]
        display_cues = saved["cues"]
        shift = 0
        if saved.get("text_source") == "narration_script_plus_explicit_hook":
            hook = _read(contained_file(root, "hook.json"))
            shift = hook["time_map"]["prefix_seconds"]
        if shift:
            def without_prefix(values):
                return [{**cue, "start": cue["start"] - shift, "end": cue["end"] - shift,
                     "words": [{**word, "start": word["start"] - shift, "end": word["end"] - shift} for word in cue.get("words", [])]}
                    for cue in values if cue["start"] >= shift - 1e-6]
            cues = without_prefix(cues)
            display_cues = without_prefix(display_cues)
        from autotube.story import validate_cues
        from studio.language_profiles import resolve_languages
        duration = sum(scene.get("duration", 0) for scene in document.get("scenes", []))
        narration = " ".join(scene["narration"] for scene in document.get("scenes", [])) if spoken else script["narration_script"]
        validate_cues(cues, narration, duration)
        config = story_config(job)
        languages = resolve_languages(config.get("language_profile",{}),config.get("language","ru"))
        contained_file(root, "narration.wav")
        return {"cues": cues, "display_cues": display_cues, "languages": languages,
                "editable_track": "spoken_narration", "time_basis": "narration", "hook_prefix_removed_seconds": shift,
                "audio_url": f"/api/jobs/{quote(ident, safe='')}/files/narration.wav"}

    @app.get("/api/story/jobs/{ident}/scenes/{block_id}/media/{kind}/{index}")
    def scene_media(ident: str, block_id: str, kind: str, index: int):
        _, root, document = _document(directory, store, ident)
        scene = next((row for row in document.get("scenes", []) if (row.get("block_id") or row.get("id")) == block_id), None)
        if scene is None:
            raise NotFound("Сцена не найдена.")
        reference = _reference(scene, kind, index)
        path = _path(directory, root, reference, verify_hash=True)
        return FileResponse(path, content_disposition_type="inline")
