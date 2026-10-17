"""Human review of retained Story visuals after source narration changes.

This is an immutable, file-hash-bound review trail, not a semantic AI evaluator.
No provider, budget reservation or generation is invoked here.
"""
from __future__ import annotations

import copy
import hashlib
import json
from pathlib import Path
import unicodedata
import sqlite3
from datetime import datetime, timezone

from filelock import FileLock
from pydantic import BaseModel, ConfigDict, Field

from .paths import contained_file
from .runtime import atomic_json

INTENT_VERSION = 3


class VisualReviewBinding(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    approved_for: str | None = Field(default=None, pattern=r"^[0-9a-f]{64}$")


class ReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    config: dict
    block_id: str = Field(min_length=1, max_length=80)
    confirm: bool = False


def _dump(value):
    return value.model_dump(mode="json") if hasattr(value, "model_dump") else value


def _hash(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False).encode()).hexdigest()


def _text(value):
    return " ".join(unicodedata.normalize("NFC", value).split())


def _config(value):
    from autotube.models import StoryConfig
    return value if isinstance(value, StoryConfig) else StoryConfig.model_validate(value)


def _context(config, block):
    """Original text plus supplied spoken translation/commentary, never timing."""
    from .language_profiles import resolve_languages
    from .languages import base_language
    block = _dump(block)
    comments = [{"id": item.id, "text": _text(item.text)} for item in config.audio.commentary if item.after_block_id == block["block_id"]]
    identifiers = {block["block_id"], *("commentary:" + item["id"] for item in comments)}
    segments = [{"id": item.source_id, "source": _text(item.source_text), "text": _text(item.text)}
                for item in config.translations.narration.segments if item.source_id in identifiers]
    languages = resolve_languages(config.language_profile, config.language)
    return {"text": _text(block["text"]), "commentary": comments, "provided_narration": segments,
            "script_language": base_language(languages["script_language"]), "voice_language": languages["voice_language"],
            "translation_mode": config.translations.narration.mode}


def _asset_content(directory, ident):
    """Read verified asset bytes; a second database ID is not new imagery."""
    database = contained_file(Path(directory), "studio.sqlite3")
    with sqlite3.connect(database.resolve().as_uri() + "?mode=ro", uri=True) as db:
        row = db.execute("SELECT path,hash FROM assets WHERE id=?", (ident,)).fetchone()
    if not row:
        raise ValueError("Импортированный материал для проверки не найден: " + ident)
    root = Path(directory).absolute() / "assets"
    try:
        relative = Path(row[0]).absolute().relative_to(root)
    except ValueError:
        raise ValueError("Импортированный материал находится вне хранилища проекта.") from None
    path = contained_file(root, relative.as_posix())
    value = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1024 * 1024), b""): value.update(chunk)
    digest = value.hexdigest()
    if row[1] and digest != row[1]:
        raise ValueError("Импортированный материал изменён после сохранения; импортируйте проверенную версию.")
    return {"sha256": digest}


def _intents(config, block, index, directory):
    """Sufficient generation inputs: a retained image cannot hide behind timing.

    Keep only fields actually controlling the source, not delivery/camera/voice.
    Approved profile properties use the exact execution prompt projection. Only
    selected values for this block participate, never profile titles/revisions.
    Image-conditioning references remain conservative here; their identity is
    independently validated before generation and retained bytes after rendering.
    """
    block = _dump(block)
    image_id, clip_id = block.get("image_asset_id"), block.get("clip_asset_id")
    if not image_id and not clip_id and config.image_provider == "assets" and index < len(config.image_asset_ids):
        image_id = config.image_asset_ids[index]
    style = config.visual_style + (". Style profile: " + json.dumps(config.style_profile, ensure_ascii=False) if config.style_profile else "")
    characters = "" if config.character_mode == "none" else config.characters + (" Recurring character bible: " + json.dumps(config.recurring_characters, ensure_ascii=False) if config.character_mode == "recurring" else "")
    prompt = block.get("visual_prompt") or f"{style}. {characters}. {block['text']}"
    motion_prompt = block.get("motion_prompt") or "Subtle breathing, soft wind in the environment, gently moving light. Stable framing; repeatable cyclic motion, no irreversible actions."
    if config.reference_profiles:
        from .story_reference_profiles import compile_story_reference_directives, scene_reference_properties, reference_prompt
        properties=scene_reference_properties(compile_story_reference_directives(config,directory),block["block_id"])
        prompt=reference_prompt(prompt,properties["visual"])
        motion_prompt=reference_prompt(motion_prompt,properties["motion"])
    from .story_world import world_scene_properties, world_prompt
    world = world_scene_properties(config, block['block_id'])
    prompt = world_prompt(prompt, world)
    motion_prompt = world_prompt(motion_prompt, world)
    seed = block.get("image_seed") if block.get("image_seed") is not None else (config.seed + index) % 2147483648
    if image_id:
        image = {"kind": "asset", **_asset_content(directory, image_id)}
    elif clip_id:
        image = {"kind": "clip_frame", **_asset_content(directory, clip_id)}
    else:
        model = config.openai_image.model if config.image_provider == "openai" else "local_diffusers" if config.image_provider == "local" else config.image_model
        image = {"kind": "generated", "provider": config.image_provider, "model": model, "prompt": prompt,
                 "seed": seed, "revision": block.get("image_revision", 0), "size": list(config.image_size())}
        if config.image_provider == "local":
            from .local_images import local_image_identity
            image["local_image"] = local_image_identity(config.local_image)
        elif config.image_provider == "openai":
            image["openai_image"] = {key: getattr(config.openai_image, key) for key in ("model", "quality", "background", "output_format")}
    motion_seed = block.get("motion_seed") if block.get("motion_seed") is not None else (config.seed + index * 1000) % 2147483648
    if clip_id:
        motion = {"kind": "asset", **_asset_content(directory, clip_id)}
    elif index not in config.animation_indices() or config.animation_provider == "camera":
        motion = {"kind": "camera", "image": image}
    else:
        motion = {"kind": "generated", "image": image, "provider": config.animation_provider, "model": config.animation_model,
                  "prompt": motion_prompt,
                  "seed": motion_seed, "revision": block.get("motion_revision", 0), "resolution": config.animation_resolution, "seconds": config.clip_seconds}
    return {"image": image, "motion": motion}


def _root(directory, group):
    return Path(directory) / "cache" / "story" / group


def _load(directory, group, ident):
    path = contained_file(_root(directory, group), ident + ".json")
    value = json.loads(path.read_text(encoding="utf-8"))
    if _hash(value["payload"]) != ident:
        raise ValueError("Сохранённое доказательство проверки изображения повреждено.")
    return value["payload"]


def source_binding(directory, job_id, config, index, block, scene):
    """Called with actual hash-checked scene artifacts, before editing the text."""
    from .story_editor import _path
    config = _config(config)
    refs = {"image": scene.get("image"), "clips": scene.get("clips", [])}
    if not refs["image"] or not refs["image"].get("sha256"):
        return None
    for ref in [refs["image"], *refs["clips"]]:
        _path(Path(directory), Path(directory) / "jobs" / job_id, ref, verify_hash=True)
    refs = {"image": {key: refs["image"][key] for key in ("path", "sha256")},
            "clips": [{key: ref[key] for key in ("path", "sha256")} for ref in refs["clips"]]}
    key = _hash({"intent_version": INTENT_VERSION, "job": job_id, "block": block["block_id"], "text": _text(block["text"]), "refs": refs})
    root = _root(directory, "visual-review-sources")
    index_path = contained_file(root, key + ".index", required=False)
    root.mkdir(parents=True, exist_ok=True)
    with FileLock(str(index_path) + ".lock", timeout=15):
        if index_path.exists():
            ident = json.loads(index_path.read_text())["source_id"]
            # Reject corrupt old proof instead of silently recapturing from a new draft.
            old = _load(directory, "visual-review-sources", ident)
            if old["source_job_id"] != job_id or old["block_id"] != block["block_id"]:
                raise ValueError("Источник проверки не соответствует сцене.")
            return {"source_id": ident, "approved_for": None}
        payload = {"version": 1, "intent_version": INTENT_VERSION, "source_job_id": job_id, "block_id": block["block_id"],
                   "context_sha256": _hash(_context(config, block)), "text_sha256": _hash(_text(block["text"])),
                   "intents": _intents(config, block, index, directory), "media": refs}
        ident = _hash(payload)
        atomic_json(contained_file(root, ident + ".json", required=False), {"payload": payload})
        atomic_json(index_path, {"source_id": ident})
        return {"source_id": ident, "approved_for": None}


def _block_report(config, directory, block, index):
    value = _dump(block); binding = value.get("visual_review")
    base = {"block_id": value["block_id"], "semantic_ai_verified": False, "paid_calls": 0,
            "coverage": "source narration, supplied spoken translation and commentary; no automatic semantic evaluation"}
    if not binding:
        return {**base, "status": "unreviewed", "reason": "Соответствие нового изображения смыслу текста ещё не проверено человеком."}
    if directory is None:
        return {**base, "status": "source_unavailable", "error": "Для проверки сохранённой картинки требуется исходное хранилище проекта."}
    try:
        from .story_visual_archives import load_source
        source = load_source(directory, binding["source_id"])
        if source.get("intent_version") != INTENT_VERSION:
            raise ValueError("Версия доказательства устарела; заново возьмите сохранённые сцены для проверки.")
        if source["block_id"] != value["block_id"]:
            raise ValueError("Доказательство проверки принадлежит другому блоку.")
        current = _intents(config, block, index, directory)
        changed = source["context_sha256"] != _hash(_context(config, block))
        retained = [kind for kind in ("image", "motion") if current[kind] == source["intents"][kind]]
        if not changed:
            return {**base, "status": "source_unchanged", "source_id": binding["source_id"], "reason": "Смысловой источник не менялся; это не автоматическая оценка картинки."}
        if not retained:
            return {**base, "status": "new_material_planned", "source_id": binding["source_id"],
                    "source_image_sha256": source["media"]["image"]["sha256"], "source_clip_sha256": [ref["sha256"] for ref in source["media"]["clips"]],
                    "reason": "Для изменённого текста выбраны другие исходные материалы или новые входы генерации; их соответствие ещё не проверено."}
        from .story_editor import _path
        refs = ([source["media"]["image"]] if "image" in retained else []) + (source["media"]["clips"] if "motion" in retained else [])
        for ref in refs:
            _path(Path(directory), Path(directory) / "jobs" / source["source_job_id"], ref, verify_hash=True)
        payload = {"source_id": binding["source_id"], "block_id": value["block_id"], "context_sha256": _hash(_context(config, block)),
                   "intents": current, "retained": retained, "media_sha256": [ref["sha256"] for ref in refs], "reviewer": "user"}
        token = _hash(payload)
        approved = False
        if binding.get("approved_for") == token:
            try: approved = _load(directory, "visual-review-approvals", token) == payload
            except (OSError, ValueError, KeyError): approved = False
        return {**base, "status": "user_confirmed" if approved else "requires_review", "source_id": binding["source_id"],
                "source_job_id": source["source_job_id"], "retained": retained, "media_sha256": payload["media_sha256"],
                "approval_payload": payload, "approval_sha256": token,
                "reason": "Человек подтвердил соответствие сохранённых материалов текущему тексту." if approved else "Текст или озвучиваемый контекст изменён. Просмотрите сохранённую картинку и клип: подтвердите соответствие или измените исходные материалы/промпт.",
                **({} if approved else {"error": f"Блок {value['block_id']}: требуется ручная проверка сохранённой картинки/клипа после изменения текста. Генерация не запускалась."})}
    except (OSError, ValueError, KeyError, sqlite3.Error) as exc:
        return {**base, "status": "source_unavailable", "error": "Источник ручной проверки отсутствует, изменён или повреждён: " + str(exc)}


def visual_review_report(config, data_dir=None):
    config = _config(config)
    blocks = [_block_report(config, data_dir, block, index) for index, block in enumerate(config.story_blocks)]
    warnings = []
    if config.translations.narration.mode == "auto" and any(block.visual_review for block in config.story_blocks):
        warnings.append("Ручная проверка связывает исходный текст и предоставленные переводы; новый автоматический перевод требует отдельной смысловой оценки после получения.")
    return {"blocks": blocks, "errors": [block["error"] for block in blocks if block.get("error")], "warnings": warnings,
            "semantic_ai_verified": False, "no_generation": True}


def bind_existing_sources(draft, original_cards):
    """Prevent dropping a known baseline during same-job draft/rebuild edits."""
    value = copy.deepcopy(draft)
    known = {block["block_id"]: block for block in original_cards.get("authored_blocks", [])}
    for block in value.get("story_blocks", []):
        previous = known.get(block["block_id"], {})
        baseline = previous.get("visual_review")
        if baseline and (not block.get("visual_review") or block["visual_review"].get("source_id") != baseline["source_id"]):
            block["visual_review"] = baseline
    return value


def rendered_review_report(report, scenes):
    """A human review never transfers to newly rendered, different source bytes."""
    result = copy.deepcopy(report)
    actual = {scene["block_id"]: scene for scene in scenes}
    for row in result["blocks"]:
        scene = actual.get(row["block_id"], {})
        if row["status"] == "new_material_planned":
            same_image = scene.get("image", {}).get("sha256") == row.get("source_image_sha256")
            same_clips = bool(row.get("source_clip_sha256")) and [ref.get("sha256") for ref in scene.get("clips", [])] == row["source_clip_sha256"]
            if same_image or same_clips:
                row.update(status="retained_material_unreviewed", reason="Несмотря на новые параметры, фактически получены прежние исходные файлы. Их соответствие изменённому тексту человеком не подтверждено.")
            continue
        if row["status"] != "user_confirmed":
            continue
        refs = ([scene.get("image", {})] if "image" in row["retained"] else []) + (scene.get("clips", []) if "motion" in row["retained"] else [])
        if [ref.get("sha256") for ref in refs] != row["media_sha256"]:
            row.update(status="new_material_unreviewed", reason="Фактические исходные файлы изменились после ручной проверки; подтверждение относится только к прежним SHA256.")
        row["actual_media_sha256"] = [ref.get("sha256") for ref in refs]
    return result


def register_visual_review_api(app, directory):
    @app.post("/api/story/visual-review")
    def review(body: ReviewRequest):
        config = _config(body.config)
        report = visual_review_report(config, directory)
        block = next((item for item in report["blocks"] if item["block_id"] == body.block_id), None)
        if not block:
            raise ValueError("Блок для проверки не найден.")
        binding = None
        if body.confirm:
            if block["status"] not in {"requires_review", "user_confirmed"}:
                raise ValueError("Сначала выберите доступные сохранённые материалы и изменённый текст для проверки.")
            root = _root(directory, "visual-review-approvals")
            token = block["approval_sha256"]
            path = contained_file(root, token + ".json", required=False)
            root.mkdir(parents=True, exist_ok=True)
            with FileLock(str(root / (token + ".lock")), timeout=15):
                if path.exists(): _load(directory, "visual-review-approvals", token)
                else: atomic_json(path, {"payload": block["approval_payload"], "confirmed_at": datetime.now(timezone.utc).isoformat()})
            binding = {"source_id": block["source_id"], "approved_for": token}
        # Source paths and hidden approval payload are never sent to the browser.
        return {"block": {key: value for key, value in block.items() if key not in {"approval_payload", "approval_sha256"}},
                "binding": binding, "no_generation": True, "semantic_ai_verified": False}
