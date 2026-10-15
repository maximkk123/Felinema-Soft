"""Explicit image alternatives for a saved scene; selection never generates media."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
import re
import shutil

from fastapi import Body
from PIL import Image
from pydantic import BaseModel, ConfigDict, Field

from autotube.models import StoryConfig
from .cloud import BudgetLedger, ProviderClient, UnknownOutcome, _hash, _money, pricing_model
from .paths import contained_file
from .providers import ProviderError, get_key
from .runtime import Cancelled, JobContext, atomic_json, redact
from .store import Conflict, NotFound
from .story_editor import _document, _path, story_config
from .visual_references import references_for_scene, resolve_visual_references


class VariantRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    count: int = Field(2, ge=1, le=4, strict=True)
    batch_id: str = Field(pattern=r"^[A-Za-z0-9_-]{8,80}$")
    expected_image_identity: str = Field(min_length=1, max_length=200)
    paid_approved: bool = Field(False, strict=True)


def _digest(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def _scene(directory, store, ident, block_id):
    job, root, document = _document(directory, store, ident)
    if job["status"] in {"running", "queued"}:
        raise Conflict("Дождитесь остановки задания: его сцены ещё изменяются.")
    scene = next((row for row in document.get("scenes", []) if (row.get("block_id") or row.get("id")) == block_id), None)
    if scene is None:
        raise NotFound("Сохранённая сцена не найдена.")
    image = scene.get("image") or {}
    identity = image.get("cache_key") or image.get("sha256")
    if not identity or not scene.get("visual_prompt"):
        raise ValueError("Для вариантов нужна сохранённая сцена с изображением и визуальным промптом.")
    return job, root, scene, identity


def _batch_root(root, block_id):
    return root / "image-variants" / _hash(block_id)


def _batch_id(value):
    if not isinstance(value, str) or not re.fullmatch(r"[A-Za-z0-9_-]{8,80}", value):
        raise ValueError("Некорректный ID партии.")
    return value


def _public_asset(asset):
    return {key: asset[key] for key in ("id", "name", "category", "hash", "metadata", "created") if key in asset} | {"url": f"/api/assets/{asset['id']}/file"}


def _public_batch(directory, store, manifest):
    result = {key: manifest[key] for key in ("batch_id", "block_id", "count", "status", "source_image_identity", "quote", "error", "cancel_requested") if key in manifest}
    result["variants"] = []
    for row in manifest.get("variants", []):
        item = {key: row[key] for key in ("index", "status", "error", "provider", "accounted_estimate_usd", "billing_confirmed_usd") if key in row}
        if row.get("asset_id"):
            try:
                asset = store.asset(row["asset_id"])
                path = contained_file(directory / "assets", Path(asset["path"]).name)
                if _digest(path) != asset["hash"] or asset["hash"] != row["sha256"]:
                    raise ValueError("Изображение варианта изменено.")
                with Image.open(path) as opened:
                    opened.verify()
                item["asset"] = _public_asset(asset)
            except (OSError, ValueError, NotFound):
                item.update(status="unavailable", error="Сохранённое изображение отсутствует или повреждено. Новая генерация не запускалась.")
        result["variants"].append(item)
    result["billing_reconciled"] = False
    return result


def _read_batches(directory, store, root, block_id):
    folder = _batch_root(root, block_id)
    if not folder.is_dir():
        return []
    result = []
    for path in sorted(folder.glob("*/batch.json")):
        manifest = json.loads(contained_file(folder, path.relative_to(folder).as_posix()).read_text(encoding="utf-8"))
        result.append(_public_batch(directory, store, manifest))
    return result


def _prepare(directory, store, job, root, scene, block_id, count):
    config = StoryConfig.model_validate(story_config(job))
    ctx = JobContext(directory, job["id"], store.asset, lambda: False, lambda *_: None, job.get("execution_context"))
    _path(directory, root, scene["image"], verify_hash=True)
    # Structural/hash checks apply to all inputs. Financial scope is checked for
    # the selected scene below, rather than charging the whole Story plan again.
    refs = references_for_scene(resolve_visual_references(config.model_copy(update={"generation_policy": "cache_only"}), ctx), block_id, config.character_lock)
    prompt = scene["visual_prompt"] + refs["prompt"]
    width, height = config.image_size()
    errors, unit, model = [], None, config.image_model
    if config.image_provider == "openai":
        from .openai_images import openai_image_estimate, image_allowance_scope_errors
        model = config.openai_image.model
        quote = openai_image_estimate(config.openai_image, reference_count=len(refs["paths"]), reference_sha256=[item["sha256"] for item in refs["identity"]], width=width, height=height)
        errors.extend(quote["errors"])
        errors.extend(image_allowance_scope_errors(config.openai_image, width=width, height=height, reference_count=len(refs["paths"]), reference_sha256=[item["sha256"] for item in refs["identity"]], prompt_characters=len(prompt)))
        unit = quote["estimated_usd"]
    elif config.image_provider == "fal":
        if refs["paths"]:
            model = "fal-ai/nano-banana-pro/edit"
        info = pricing_model(directory, model)
        if not info.get("pricing_verified"):
            errors.append("Текущий тариф модели изображений не подтверждён.")
        if model == "fal-ai/flux/schnell":
            if width * height > info["max_pixels"]:
                errors.append("Размер превышает предел FLUX Schnell.")
            unit = math.ceil(width * height / 1_000_000) * info["price"]["usd"] * 1.15
        elif model in {"fal-ai/nano-banana-pro", "fal-ai/nano-banana-pro/edit"}:
            unit = (info["price_4k_usd"] if max(width, height) > 2560 else info["price"]["usd"]) * 1.15
        else:
            errors.append("Для выбранной модели нет адаптера вариантов изображений.")
    elif config.image_provider == "local":
        from .local_images import local_image_preflight
        status = local_image_preflight(config.local_image, width=width, height=height, references=refs["paths"])
        errors.extend(status["errors"])
        unit, model = 0.0, "StableDiffusionPipeline/SD1.x"
    elif config.image_provider == "demo":
        unit = 0.0
        model = "local_procedural_demo"
    else:
        errors.append("Импортированные изображения можно выбрать напрямую. Для новых вариантов нужен генератор изображений.")
    if config.generation_policy == "cache_only":
        errors.append("В режиме только из кэша доступны сохранённые варианты; новая генерация выключена.")
    # Round each operation independently, exactly as the durable ledger does.
    total = _money(unit) * count / 1_000_000 if unit is not None else None
    if total is not None and total > config.max_video_budget_usd:
        errors.append("Резерв всей партии превышает бюджет выпуска.")
    public_quote = {"provider": config.image_provider, "model": model, "width": width, "height": height,
                    "count": count, "images_per_request": 1, "reference_count": len(refs["paths"]),
                    "request_allowance_usd": unit, "batch_allowance_usd": total, "job_budget_usd": config.max_video_budget_usd,
                    "errors": errors, "billing_confirmed_usd": None,
                    "allowance_scope": config.openai_image.allowance_scope.model_dump() if config.image_provider == "openai" and config.openai_image.allowance_scope else None}
    return config, ctx, refs, prompt, public_quote


def variants_report(directory, store, ident, block_id, count=2):
    if not isinstance(count, int) or not 1 <= count <= 4:
        raise ValueError("Выберите от одного до четырёх вариантов.")
    job, root, scene, identity = _scene(directory, store, ident, block_id)
    batches = _read_batches(directory, store, root, block_id)
    try:
        *_, quote = _prepare(directory, store, job, root, scene, block_id, count)
    except (OSError, ValueError, ProviderError) as exc:
        quote = {"errors": [redact(str(exc))], "batch_allowance_usd": None, "count": count}
    return {"job_id": ident, "block_id": block_id, "source_image_identity": identity, "quote": quote, "batches": batches}


def _register_asset(directory, store, output, manifest, index, metadata):
    digest = _digest(output)
    ident = "variant-" + _hash({"batch": manifest["batch_id"], "job": manifest["job_id"], "block": manifest["block_id"], "index": index})[:32]
    destination = contained_file(directory / "assets", ident + output.suffix, required=False)
    destination.parent.mkdir(parents=True, exist_ok=True)
    with Image.open(output) as image:
        image.verify()
    with Image.open(output) as image:
        size = image.size
    try:
        asset = store.asset(ident)
        if asset["hash"] != digest or not destination.is_file() or _digest(destination) != digest:
            raise Conflict("Существующий вариант изменился; файл сохранён без перезаписи.")
    except NotFound:
        if destination.exists() and _digest(destination) != digest:
            raise Conflict("Путь варианта занят другим содержимым; перезапись запрещена.")
        if not destination.exists():
            temporary = contained_file(directory / "assets", destination.name + ".part", required=False)
            shutil.copyfile(output, temporary)
            temporary.replace(destination)
        asset = store.add_asset({"id": ident, "name": f"{manifest['block_id']} · вариант {index + 1}{output.suffix}", "path": str(destination),
                                 "category": "image", "hash": digest,
                                 "metadata": {"type": "image", "width": size[0], "height": size[1], "variant_batch_id": manifest["batch_id"],
                                              "source_job_id": manifest["job_id"], "source_block_id": manifest["block_id"], "provider": metadata.get("provider"),
                                              "accounted_estimate_usd": metadata.get("accounted_estimate_usd"), "billing_confirmed_usd": None}})
    return asset


def assert_variants_settled(directory, job_id):
    """Read-only guard; callers hold the shared .story-config.lock for mutations."""
    root = Path(directory) / "jobs" / job_id
    for path in (root / "image-variants").glob("*/*/batch.json"):
        manifest = json.loads(contained_file(root, path.relative_to(root).as_posix()).read_text(encoding="utf-8"))
        if manifest.get("status") in {"generating", "outcome_unknown"}:
            raise Conflict("Партия изображений ещё выполняется или имеет неопределённый исход. Остановите её и восстановите сохранённые результаты перед изменением задания.")


def _with_job_lock(directory, store, ident, action):
    from filelock import FileLock, Timeout
    job = store.job(ident)
    root = Path(directory) / "jobs" / job["id"]
    root.mkdir(parents=True, exist_ok=True)
    lock = FileLock(str(contained_file(root, ".story-config.lock", required=False)))
    try:
        lock.acquire(timeout=0)
    except Timeout:
        raise Conflict("Задание или партия изображений сейчас изменяется. Дождитесь окончания операции; новый запрос генерации не отправлен.") from None
    try:
        return action()
    finally:
        lock.release()


def generate_variants(directory, store, ident, block_id, request):
    return _with_job_lock(directory, store, ident, lambda: _generate_variants_locked(directory, store, ident, block_id, request))


def _generate_variants_locked(directory, store, ident, block_id, request):
    from autotube.story import _artifact_lock
    request = VariantRequest.model_validate(request)
    job, root, scene, identity = _scene(directory, store, ident, block_id)
    if request.expected_image_identity != identity:
        raise Conflict("Сохранённое изображение сцены изменилось. Обновите карточку перед созданием вариантов.")
    folder = _batch_root(root, block_id)
    contained_file(root, f"image-variants/{_hash(block_id)}/.lock", required=False)
    folder.mkdir(parents=True, exist_ok=True)
    ctx = JobContext(directory, ident, store.asset, lambda: False, lambda *_: None, job.get("execution_context"))
    with _artifact_lock(folder / ".lock", ctx):
        batch_folder = folder / request.batch_id
        manifest_path = contained_file(folder, f"{request.batch_id}/batch.json", required=False)
        if manifest_path.exists():
            manifest = json.loads(contained_file(folder, f"{request.batch_id}/batch.json").read_text(encoding="utf-8"))
            if manifest["count"] != request.count or manifest["source_image_identity"] != identity:
                raise Conflict("ID партии уже связан с другими параметрами; сохранённые варианты не изменены.")
            # Pure replay: expired price, revoked permission or missing key do not
            # invalidate existing image assets. Incomplete work is not resubmitted.
            return _public_batch(directory, store, manifest)
        if job["status"] in {"paused", "pausing"}:
            raise Conflict("Новую партию нельзя запускать во время паузы редактирования. Сохранённые варианты доступны для выбора без генерации.")
        if any(batch["status"] in {"generating", "outcome_unknown"} for batch in _read_batches(directory, store, root, block_id)):
            raise Conflict("У предыдущей партии есть неопределённый исход. Сначала сверьте его с провайдером; повторный запрос не отправлен.")
        config, ctx, refs, prompt, quote = _prepare(directory, store, job, root, scene, block_id, request.count)
        if quote["errors"]:
            raise ProviderError(" ".join(quote["errors"]))
        paid = config.image_provider in {"fal", "openai"}
        if paid and not request.paid_approved:
            raise ProviderError("Подтвердите отдельный расход на всю партию вариантов.")
        key = get_key("openai", env_name=config.openai_image.key_env) if config.image_provider == "openai" else get_key("fal") if paid else None
        if paid and not key:
            raise ProviderError("Не подключён выбранный ключ генератора изображений.")
        manifest = {"job_id": ident, "batch_id": request.batch_id, "block_id": block_id, "count": request.count,
                    "source_image_identity": identity, "status": "generating", "quote": quote, "variants": [],
                    "recipe_hash": _hash({"prompt": prompt, "references": refs["identity"], "quote": quote})}
        batch_folder.mkdir(parents=True, exist_ok=True)
        marker = contained_file(batch_folder, "cancel-requested.json", required=False)
        ctx._cancel_check = marker.exists
        ctx.execution_context["local_batch_cancel_only"] = True
        ledger, hold = None, None
        if paid and not marker.exists():
            ledger = BudgetLedger(directory)
            hold_hash = "image-variants:" + _hash({"job": ident, "block": block_id, "batch": request.batch_id})
            manifest["budget_hold_request_hash"] = hold_hash
            # Persist recovery identity before reserving money: a hard process
            # exit must not strand a hold that no batch record can identify.
            atomic_json(manifest_path, manifest)
            try:
                hold, _ = ledger.reserve_batch(request_hash=hold_hash, job_id=ident,
                                     scene_id=block_id, stage="image_variants_hold", model=quote["model"],
                                     amount_usd=quote["batch_allowance_usd"], budget_usd=config.max_video_budget_usd,
                                     monthly_limit_usd=ctx.execution_context.get("workspace_monthly_limit_usd"),
                                     channel_id=getattr(ctx,"channel_id",None), channel_daily_limit_usd=getattr(ctx,"channel_daily_limit_usd",None),
                                     channel_monthly_limit_usd=getattr(ctx,"channel_monthly_limit_usd",None), channel_timezone=getattr(ctx,"channel_timezone","UTC"))
            except Exception as exc:
                manifest.update(status="failed", error=redact(str(exc))[:1500])
                atomic_json(manifest_path, manifest)
                raise
            ctx.execution_context["budget_batch_credit_hash"] = hold["request_hash"]
        try:
            atomic_json(manifest_path, manifest)
            ctx.check_cancel()
            for index in range(request.count):
                ctx.check_cancel()
                row = {"index": index, "status": "generating"}
                scene_id = f"variant-{block_id}-{request.batch_id}-{index + 1}"
                seed = int(_hash(scene_id)[:8], 16) % 2147483648
                if config.image_provider == "local":
                    from .local_images import local_image_request_identity, local_image_cache_key
                    local_identity = local_image_request_identity(config.local_image, prompt, width=quote["width"], height=quote["height"], seed=seed, references=refs["paths"])
                    # Commit the exact recovery recipe before the child can
                    # save its PNG, including the crash-before-batch-hash gap.
                    row["local_image_request"] = {"identity": local_identity, "cache_key": local_image_cache_key(local_identity)}
                manifest["variants"].append(row)
                atomic_json(manifest_path, manifest)
                extension = config.openai_image.output_format if config.image_provider == "openai" else "png"
                output = contained_file(batch_folder, f"variant-{index + 1}.{extension}", required=False)
                contained_file(batch_folder, output.name + ".part", required=False)
                if config.image_provider == "openai":
                    from .openai_images import generate_openai_image
                    metadata = generate_openai_image(config.openai_image, prompt, output, ctx, width=quote["width"], height=quote["height"], references=refs["paths"], budget_usd=config.max_video_budget_usd, paid_approved=True, scene_id=scene_id)
                elif config.image_provider == "fal":
                    client = ProviderClient(directory, ident, config.max_video_budget_usd, approved=True, ctx=ctx)
                    try:
                        metadata = client.generate_image(prompt, config.image_model, quote["width"], quote["height"], output, references=refs["paths"], scene_id=scene_id, seed=seed)
                    finally:
                        client.close()
                    metadata.update(provider="fal", accounted_estimate_usd=quote["request_allowance_usd"])
                elif config.image_provider == "local":
                    from .local_images import generate_local_image
                    metadata = generate_local_image(config.local_image, prompt, output, ctx, width=quote["width"], height=quote["height"], seed=seed, scene_id=scene_id, references=refs["paths"])
                else:
                    from autotube.illustrations import render_illustration
                    render_illustration(prompt, scene.get("narration", ""), output, config.image_size(), seed)
                    from .story_reference_profiles import apply_demo_palette
                    apply_demo_palette(output, scene.get("reference_palette", []))
                    metadata = {"provider": "local_procedural_demo", "accounted_estimate_usd": 0}
                row["output_sha256"] = _digest(output)
                atomic_json(manifest_path, manifest)
                asset = _register_asset(directory, store, output, manifest, index, metadata)
                row.update(status="ready", asset_id=asset["id"], sha256=asset["hash"], provider=metadata.get("provider"),
                           accounted_estimate_usd=metadata.get("accounted_estimate_usd"), billing_confirmed_usd=None)
                atomic_json(manifest_path, manifest)
            manifest["status"] = "ready"
        except Exception as exc:
            unresolved = isinstance(exc, UnknownOutcome)
            if ledger and hold:
                with ledger.connect() as db:
                    unresolved = unresolved or bool(db.execute("SELECT 1 FROM operations WHERE batch_credit_hash=? AND status IN ('submitting','outcome_unknown','submitted','running') LIMIT 1", (hold["request_hash"],)).fetchone())
            manifest["cancel_requested"] = marker.exists()
            manifest["status"] = "outcome_unknown" if unresolved else "cancelled" if isinstance(exc, Cancelled) else "partial" if any(row["status"] == "ready" for row in manifest["variants"]) else "failed"
            manifest["error"] = redact(str(exc))[:1500]
            if manifest["variants"] and manifest["variants"][-1]["status"] == "generating":
                manifest["variants"][-1].update(status="outcome_unknown" if unresolved else "cancelled" if isinstance(exc, Cancelled) else "failed", error=manifest["error"])
        finally:
            if ledger and hold:
                ledger.release_batch_credit(hold["request_hash"], job_id=ident, channel_id=getattr(ctx,"channel_id",None))
            atomic_json(manifest_path, manifest)
        return _public_batch(directory, store, manifest)


def cancel_variants(directory, store, ident, block_id, batch_id):
    """Request local cancellation without waiting on the generation lock or HTTP."""
    _batch_id(batch_id)
    _, root, _, _ = _scene(directory, store, ident, block_id)
    folder = _batch_root(root, block_id) / batch_id
    marker = contained_file(root, f"image-variants/{_hash(block_id)}/{batch_id}/cancel-requested.json", required=False)
    folder.mkdir(parents=True, exist_ok=True)
    atomic_json(marker, {"cancel_requested": True, "scope": "remaining local variant work; accepted provider operation may still be billable"})
    return {"batch_id": batch_id, "cancel_requested": True, "provider_cancel_sent": False,
            "message": "Оставшиеся варианты остановятся на ближайшей проверке. Уже принятый запрос может быть оплачен; его результат и резерв сохраняются."}


def recover_variants(directory, store, ident, block_id, batch_id):
    return _with_job_lock(directory, store, ident, lambda: _recover_variants_locked(directory, store, ident, block_id, batch_id))


def _recover_variants_locked(directory, store, ident, block_id, batch_id):
    """Recover only verified local images/cached OpenAI bytes; never enter adapters."""
    from filelock import FileLock, Timeout
    _batch_id(batch_id)
    job, root, _, _ = _scene(directory, store, ident, block_id)
    folder = _batch_root(root, block_id)
    path = contained_file(folder, f"{batch_id}/batch.json")
    lock = FileLock(str(contained_file(folder, ".lock", required=False)))
    try:
        lock.acquire(timeout=0)
    except Timeout:
        raise Conflict("Партия ещё выполняется. Отмена доступна отдельно; восстановление проверяет только остановленную партию.") from None
    try:
        manifest = json.loads(path.read_text(encoding="utf-8"))
        config = StoryConfig.model_validate(story_config(job))
        hold_hash = manifest.get("budget_hold_request_hash")
        ledger = BudgetLedger(directory) if hold_hash else None
        if ledger and not ledger.get(hold_hash):
            ledger = None
        pending = False
        for row in manifest.get("variants", []):
            if row["status"] == "ready":
                continue
            index = row["index"]
            scene_id = f"variant-{block_id}-{batch_id}-{index + 1}"
            operation = None
            if ledger:
                with ledger.connect() as db:
                    saved = db.execute("SELECT * FROM operations WHERE batch_credit_hash=? AND (scene_id=? OR stage=?)", (hold_hash, scene_id, "image:" + scene_id)).fetchone()
                operation = dict(saved) if saved else None
            frozen_local = manifest.get("quote", {}).get("provider") == "local"
            extension = "png" if frozen_local else config.openai_image.output_format if config.image_provider == "openai" else "png"
            output = contained_file(path.parent, f"variant-{index + 1}.{extension}", required=False)
            expected = (operation or {}).get("output_hash") or row.get("output_sha256")
            try:
                local_metadata = None
                if frozen_local and row.get("local_image_request") and (not expected or not output.is_file()):
                    from .local_images import recover_local_image, local_image_cache_key
                    saved = row["local_image_request"]
                    identity = saved.get("identity") if isinstance(saved, dict) else None
                    seed = int(_hash(scene_id)[:8], 16) % 2147483648
                    if (not isinstance(identity, dict) or saved.get("cache_key") != local_image_cache_key(identity)
                        or identity.get("seed") != seed or identity.get("width") != manifest["quote"]["width"]
                        or identity.get("height") != manifest["quote"]["height"]
                        or manifest.get("recipe_hash") != _hash({"prompt": identity.get("prompt"), "references": [], "quote": manifest["quote"]})):
                        raise ValueError("Сохранённый рецепт локального варианта не соответствует партии.")
                    # Runtime, key and mutable current image settings are not
                    # prerequisites for recovering this already-computed PNG.
                    output = contained_file(path.parent, f"variant-{index + 1}.png", required=False)
                    contained_file(path.parent, output.name + ".part", required=False)
                    recovery_ctx = JobContext(directory, ident, store.asset, lambda: False, lambda *_: None, job.get("execution_context"))
                    local_metadata = recover_local_image(identity, output, recovery_ctx, scene_id=scene_id, expected_sha256=expected)
                    expected = local_metadata["sha256"]
                    row["output_sha256"] = expected
                if not output.is_file() and operation and operation.get("output_path") and expected:
                    saved_path = Path(operation["output_path"]).absolute()
                    for allowed_root in (directory / "provider-cache", path.parent):
                        try:
                            relative = saved_path.relative_to(allowed_root.absolute())
                        except ValueError:
                            continue
                        saved_path = contained_file(allowed_root, relative.as_posix())
                        if _digest(saved_path) != expected:
                            raise ValueError("Сохранённое изображение не совпадает с хешем журнала; оно не перезаписано.")
                        temporary = contained_file(path.parent, output.name + ".part", required=False)
                        shutil.copyfile(saved_path, temporary)
                        temporary.replace(output)
                        break
                if not output.is_file() and operation and operation["provider"] == "openai" and operation.get("response_json"):
                    from .openai_images import decode_image_response
                    raw = decode_image_response(json.loads(operation["response_json"]), width=manifest["quote"]["width"], height=manifest["quote"]["height"], output_format=config.openai_image.output_format)
                    temporary = contained_file(path.parent, output.name + ".part", required=False)
                    temporary.write_bytes(raw)
                    temporary.replace(output)
                    expected = hashlib.sha256(raw).hexdigest()
                    ledger.update(operation["operation_id"], status="downloaded", output_path=str(output), output_hash=expected)
                if not expected or not output.is_file() or _digest(output) != expected:
                    raise ValueError("Нет изображения с подтверждённым хешем на диске. Внешняя загрузка или генерация не запускалась.")
                metadata = local_metadata or {"provider": (operation or {}).get("provider", "local_diffusers" if frozen_local or config.image_provider == "local" else "local_procedural_demo"), "accounted_estimate_usd": operation["reservation_micros"] / 1e6 if operation else 0}
                asset = _register_asset(directory, store, output, manifest, index, metadata)
                row.update(status="ready", asset_id=asset["id"], sha256=asset["hash"], provider=metadata["provider"], accounted_estimate_usd=metadata["accounted_estimate_usd"], billing_confirmed_usd=None)
                row.pop("error", None)
            except (ValueError, OSError, ProviderError, Conflict) as exc:
                row["error"] = redact(str(exc))[:1500]
                pending = pending or bool(operation and operation["status"] in {"submitting", "outcome_unknown", "submitted", "running"})
        if ledger:
            ledger.release_batch_credit(hold_hash, job_id=ident, channel_id=(job.get("execution_context") or {}).get("channel_id"))
        ready = sum(row["status"] == "ready" for row in manifest.get("variants", []))
        manifest["status"] = "ready" if ready == manifest["count"] else "outcome_unknown" if pending else "partial" if ready else "cancelled" if (path.parent / "cancel-requested.json").exists() else "failed"
        manifest["error"] = "Восстановлены только проверенные сохранённые данные. Новые запросы не отправлялись; недостающие варианты автоматически не создавались."
        atomic_json(path, manifest)
        return _public_batch(directory, store, manifest)
    finally:
        lock.release()


def register_story_variants(app, directory, store):
    @app.get("/api/story/jobs/{ident}/scenes/{block_id}/image-variants")
    def report(ident: str, block_id: str, count: int = 2):
        return variants_report(directory, store, ident, block_id, count)

    @app.post("/api/story/jobs/{ident}/scenes/{block_id}/image-variants")
    def generate(ident: str, block_id: str, payload: VariantRequest = Body(...)):
        return generate_variants(directory, store, ident, block_id, payload)

    @app.post("/api/story/jobs/{ident}/scenes/{block_id}/image-variants/{batch_id}/cancel")
    def cancel(ident: str, block_id: str, batch_id: str):
        return cancel_variants(directory, store, ident, block_id, batch_id)

    @app.post("/api/story/jobs/{ident}/scenes/{block_id}/image-variants/{batch_id}/recover")
    def recover(ident: str, block_id: str, batch_id: str):
        return recover_variants(directory, store, ident, block_id, batch_id)
