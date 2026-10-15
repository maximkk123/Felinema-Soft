"""Read-only scene cards backed by saved Story artifacts, never arbitrary paths."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
from urllib.parse import quote

from fastapi.responses import FileResponse

from .paths import contained_file
from .store import NotFound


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
    if job["mode"] != "story":
        raise ValueError("Карточки сцен доступны для самостоятельного задания Story.")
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


def scene_cards(directory, store, ident):
    job, root, document = _document(directory, store, ident)
    authored = {item["block_id"]: item for item in job["config"].get("story_blocks", [])}
    operations = _operations(directory, ident)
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
                 "text": scene["narration"], "heading": scene.get("heading", ""),
                 "visual_prompt": scene.get("visual_prompt", ""), "motion_prompt": scene.get("motion_prompt", ""),
                 "target_duration_seconds": scene.get("target_duration_seconds"),
                 "image_seed": scene.get("image_seed") if scene.get("image_seed") is not None else (image or {}).get("seed", job["config"].get("seed", 42) + index),
                 "motion_seed": scene.get("motion_seed") if scene.get("motion_seed") is not None else (clips[0] if clips else {}).get("seed", job["config"].get("seed", 42) + index * 1000)}
        blocks.append(block)
        cards.append({**{key: scene[key] for key in ("id", "block_id", "heading", "narration", "start", "end", "duration", "render_start", "render_end", "status", "requested_motion_mode", "motion_validation_status") if key in scene},
                      "image": image, "voice": voice, "clips": clips, "cost": _cost(selected),
                      "visual_references": [{key: ref[key] for key in ("asset_id", "role", "label", "version", "sha256") if key in ref} for ref in scene.get("visual_references", [])]})
    return {"job_id": ident, "job_status": job["status"], "status": document.get("status", "prepared"),
            "scenes": cards, "authored_blocks": blocks, "cost": _cost(operations), "error": job.get("error"),
            "unallocated_cost": _cost([row for i, row in enumerate(operations) if i not in matched_operations]),
            "cost_scope": "Журнал запросов этого задания; резерв не является счётом. Повторно используемые материалы могли быть оплачены в прежнем задании."}


def register_story_editor(app, directory, store):
    @app.get("/api/story/jobs/{ident}/scenes")
    def scenes(ident: str):
        return scene_cards(directory, store, ident)

    @app.get("/api/story/jobs/{ident}/captions")
    def captions(ident: str):
        _, root, document = _document(directory, store, ident)
        script = _read(contained_file(root, "script.json"))
        saved = _read(contained_file(root, "subtitle_cues.json"))
        cues = saved["cues"]
        shift = 0
        if saved.get("text_source") == "narration_script_plus_explicit_hook":
            hook = _read(contained_file(root, "hook.json"))
            shift = hook["time_map"]["prefix_seconds"]
            cues = [{**cue, "start": cue["start"] - shift, "end": cue["end"] - shift,
                     "words": [{**word, "start": word["start"] - shift, "end": word["end"] - shift} for word in cue.get("words", [])]}
                    for cue in cues if cue["start"] >= shift - 1e-6]
        from autotube.story import validate_cues
        duration = sum(scene.get("duration", 0) for scene in document.get("scenes", []))
        validate_cues(cues, script["narration_script"], duration)
        contained_file(root, "narration.wav")
        return {"cues": cues, "time_basis": "narration", "hook_prefix_removed_seconds": shift,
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
