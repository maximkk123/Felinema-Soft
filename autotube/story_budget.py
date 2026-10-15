"""Pure estimates. Historical rates are never presented as verified billing."""
from __future__ import annotations
from decimal import Decimal, ROUND_CEILING
import math
import re
from .models import StoryConfig


def estimate_story(config: StoryConfig, *, data_dir=None, actual_seconds: float | None = None,
                   actual_characters: int | None = None, actual_scenes: int | None = None,
                   actual_scene_durations: list[float] | None = None, for_channel: bool = False) -> dict:
    D = lambda value: Decimal(str(value))
    scene_count = actual_scenes or min(config.generation_count, max(1, len(config.script_text) if re.search(r"[\u3400-\u9fff]",config.script_text) else len(config.script_text.split()))) if config.input_mode == "script" else config.generation_count
    if actual_scenes is not None:
        scene_count = actual_scenes
    characters = actual_characters if actual_characters is not None else len(config.script_text) if config.input_mode == "script" and not config.adapt_script else round(config.target_duration_seconds * config.speech_chars_per_second)
    duration = actual_seconds if actual_seconds is not None else characters / config.speech_chars_per_second
    if actual_seconds is None:
        if config.story_blocks:
            duration = sum(block.target_duration_seconds or len(block.text) / config.speech_chars_per_second for block in config.story_blocks)
        if config.duration_mode == "exact":
            duration = config.target_duration_seconds
        elif config.duration_mode == "range":
            duration = min(max(duration, config.duration_min_seconds), config.duration_max_seconds)
    imported_clip_indices={i for i,block in enumerate(config.story_blocks[:scene_count]) if block.clip_asset_id}
    imported_image_indices={i for i,block in enumerate(config.story_blocks[:scene_count]) if block.image_asset_id or block.clip_asset_id}
    if config.image_provider=='assets':imported_image_indices=set(range(scene_count))
    generated_image_indices=set(range(scene_count))-imported_image_indices
    generated_image_count=len(generated_image_indices)
    animated_indices = (config.animation_indices() & set(range(scene_count)))-imported_clip_indices
    animated_count = len(animated_indices)
    if config.animation_mode == "loop":
        animation_seconds = animated_count * config.clip_seconds
    elif actual_scene_durations is not None:
        animation_seconds = sum(math.ceil(value / config.clip_seconds) * config.clip_seconds for i, value in enumerate(actual_scene_durations) if i in animated_indices)
    else:
        # Every scene has its own last shot. Include conservative independent
        # rounding until measured speech durations replace this reserve.
        animation_seconds = (math.ceil(max(0, duration) * animated_count/max(1,scene_count) / config.clip_seconds) + max(0, animated_count - 1)) * config.clip_seconds
    if config.animation_provider == "fal":
        provider_fps = 15 if config.animation_resolution == "480p" else 30
        billed_clip_seconds = math.ceil(config.clip_seconds * provider_fps) / provider_fps
        animation_seconds = round(animation_seconds / config.clip_seconds) * billed_clip_seconds
    gemini_text = config.resolved_text_provider() == "gemini"
    openai_text = config.resolved_text_provider() == "openai"
    paid_text = config.resolved_text_provider() == "fal"
    text_calls = (1 + config.narration_part_count() if config.input_mode == "idea" else 1 if config.adapt_script else 0) if paid_text else 0
    planning_calls = math.ceil(scene_count / 12) if paid_text else 0
    paid_metadata = 1 if paid_text else 0
    channel_novelty = for_channel or bool(config.channel_id and config.episode_id)
    novelty_calls = 2 if paid_text and channel_novelty else 0
    image_width, image_height = config.image_size()
    megapixels = math.ceil(image_width * image_height / 1_000_000)
    unknown = []
    stages = []

    def model_price(model_id):
        from studio.providers import get_model
        from studio.cloud import pricing_model
        return pricing_model(data_dir, model_id) if data_dir is not None else get_model(model_id)

    def add(name, units, rate, unit, paid, model_id=None, high_resolution=False):
        paid=bool(paid and units)
        info = None
        verified = not paid
        if paid and model_id:
            try:
                info = model_price(model_id)
                verified = info["pricing_verified"]
                rate = info.get("price_4k_usd", rate) if high_resolution else info["price"]["usd"]
            except ValueError:
                verified = False
        cost = D(units) * D(rate) if paid and rate is not None else D(0)
        if paid and rate is None:
            verified = False
        if paid and not verified:
            unknown.append(name)
        stages.append({"stage": name, "units": units, "unit": unit, "estimated_usd": float(cost) if not paid or rate is not None else None,
                       "price_status": info["pricing_status"] if info else "historical_unverified" if paid else "local_no_api_charge",
                       "model": model_id if paid else None,
                       "source": info.get("source") if info else None})
        return cost

    llm_calls = text_calls + planning_calls + paid_metadata + novelty_calls
    llm_actual = add("script", text_calls, ".06", "request", text_calls > 0, config.text_model)
    llm_actual += add("storyboard", planning_calls, ".06", "request", planning_calls > 0, config.text_model)
    llm_actual += add("metadata", paid_metadata, ".06", "request", paid_metadata > 0, config.text_model)
    llm_actual += add("novelty", novelty_calls, ".06", "request", novelty_calls > 0, config.text_model)
    llm_total = max(D(config.llm_reserve_usd), llm_actual) if llm_calls else D(0)
    if llm_total > llm_actual:
        stages.append({"stage": "llm_minimum_reserve", "units":0, "unit":"reserve", "provider":"fal", "model":config.text_model, "estimated_usd": float(llm_total - llm_actual), "price_status": "application_reserve"})
    if gemini_text:
        from .gemini import gemini_estimate
        gemini_calls = {
            "script": 1 + config.narration_part_count() if config.input_mode == "idea" else 1 if config.adapt_script else 0,
            "storyboard": math.ceil(scene_count / 12), "metadata": 1,
            "novelty": 2 if channel_novelty else 0,
        }
        for stage in stages:
            if stage["stage"] in gemini_calls:
                calls = gemini_calls[stage["stage"]]
                quote = gemini_estimate(config.gemini, calls=calls, input_characters=max(characters * 2, 16000), paid_approved=config.paid_generation_approved)
                stage.update(units=calls, model=config.gemini.model, estimated_usd=quote["estimated_usd"] if calls else 0,
                             price_status=quote["price_status"], source=quote["source"], tier_checked_at=quote["project_tier_checked_at"],
                             model_price_checked_at=quote["checked_at"], credential_profile=config.gemini.profile_id,
                             provider="gemini", provider_quota_remaining=None)
                if calls and quote["errors"]:
                    unknown.append(stage["stage"])
    if openai_text:
        direct_calls = {
            "script": 1 + config.narration_part_count() if config.input_mode == "idea" else 1 if config.adapt_script else 0,
            "storyboard": math.ceil(scene_count / 12), "metadata": 1,
            "novelty": 2 if channel_novelty else 0,
        }
        for stage in stages:
            if stage["stage"] in direct_calls:
                calls = direct_calls[stage["stage"]]
                stage.update(units=calls, model=config.openai_text.model, estimated_usd=calls * config.openai_text.reservation_usd_per_call,
                             price_status="conservative_user_reservation", provider="openai", source="https://openai.com/api/pricing/",
                             confirmed_billing_usd=None)
                if calls and not config.openai_text.model:
                    unknown.append(stage["stage"])
    add("local_camera", scene_count, 0, "local_scene", False)
    from studio.visual_references import reference_counts_by_scene,visual_reference_preflight
    all_reference_counts=list(reference_counts_by_scene(config).values())[:scene_count]
    reference_counts=[count for i,count in enumerate(all_reference_counts) if i in generated_image_indices]
    thumbnail_generation=config.thumbnail and config.thumbnail_style.source=='generate'
    if (generated_image_count or thumbnail_generation) and visual_reference_preflight(config):unknown.append('visual_references_configuration')
    nano=config.image_model in {'fal-ai/nano-banana-pro','fal-ai/nano-banana-pro/edit'}
    referenced_scenes=sum(count>0 for count in reference_counts)
    image_rate = ".15" if "nano-banana" in config.image_model else ".003"
    if config.image_provider=='fal' and nano and referenced_scenes:
        base_count=generated_image_count-referenced_scenes
        if base_count:add('images',base_count,image_rate,'image',True,config.image_model,high_resolution=max(image_width,image_height)>2560)
        add('images_references' if base_count else 'images',referenced_scenes,image_rate,'image',True,'fal-ai/nano-banana-pro/edit',high_resolution=max(image_width,image_height)>2560)
    else:
        add("images", generated_image_count if nano else generated_image_count * megapixels,
            image_rate, "image" if nano else "rounded_megapixel", config.image_provider == "fal", config.image_model,
            high_resolution=nano and max(image_width,image_height)>2560)
    add("animation", animation_seconds, ".005" if config.animation_resolution == "480p" else ".01", "second", config.animation_provider == "fal", config.animation_model)
    if config.animation_provider == "fal" and config.animation_model.startswith('fal-ai/veo') and animated_count:
        from studio.veo import veo_preflight
        if veo_preflight(config):
            unknown.append('animation_configuration')
    tts_model = "fal-ai/inworld-tts" if config.tts_provider == "fal" else config.tts_model if config.tts_provider == "local" else f"{config.tts_provider}/{config.tts_model}"
    add("tts", D(characters) / 1000, ".01" if config.tts_provider == "fal" else None, "1000_characters", config.tts_provider != "local", tts_model)
    if config.hook.mode != "off" and config.hook.voice_provider == "api":
        hook_characters=len(config.hook.text) if config.hook.mode=="manual" else max(80,round(config.hook.duration*24))
        add("hook_tts", D(hook_characters)/1000, ".01" if config.tts_provider=="fal" else None, "1000_characters", True, tts_model)
    if config.hook.mode != "off" and config.hook.executor in {"api", "hybrid"}:
        add("hook", 1, config.hook.request_estimate or None, "request", True, config.hook.model)
    if config.thumbnail and config.thumbnail_style.source == "generate":
        thumbnail_model='fal-ai/nano-banana-pro/edit' if config.image_provider=='fal' and nano and all_reference_counts and all_reference_counts[0] else config.image_model
        add("thumbnail_image", 1 if nano else megapixels, image_rate, "image", True, thumbnail_model,
            high_resolution=nano and max(image_width,image_height)>2560)
    if config.image_provider == "openai":
        from studio.openai_images import openai_image_estimate
        identifiers = [block.block_id for block in config.story_blocks] or [f"scene-{i+1:03d}" for i in range(scene_count)]
        active_identifiers={ident for i,ident in enumerate(identifiers) if i in generated_image_indices}
        if thumbnail_generation and identifiers:active_identifiers.add(identifiers[0])
        reference_count = max((sum(not ref.block_ids or ident in ref.block_ids for ref in config.visual_references) for ident in active_identifiers), default=0)
        reference_hashes=[ref.sha256 for ref in config.visual_references if not ref.block_ids or active_identifiers.intersection(ref.block_ids)]
        for stage in stages:
            if stage["stage"] in {"images", "thumbnail_image"}:
                count = generated_image_count if stage["stage"] == "images" else 1
                if not count:
                    stage.update(units=0,unit='complete_image_request',estimated_usd=0,price_status='local_no_api_charge',model=None)
                    continue
                quote = openai_image_estimate(config.openai_image, count=count, paid_approved=config.paid_generation_approved,
                                              reference_count=reference_count, reference_sha256=reference_hashes, width=image_width, height=image_height)
                stage.update(units=count, unit="complete_image_request", provider="openai", model=config.openai_image.model,
                             estimated_usd=quote["estimated_usd"], price_status=quote["price_status"], source=quote["source"], checked_at=quote["checked_at"],
                             quality=config.openai_image.quality, allowance_scope=quote.get('allowance_scope'), billing_confirmed_usd=None)
                unknown = [name for name in unknown if name != stage["stage"]]
                if quote["errors"]:
                    unknown.append(stage["stage"])
    for name in ("alignment", "thumbnail", "render"):
        add(name, 1, 0, "local_operation", False)
    # Do not leak Decimal into API JSON.
    for stage in stages:
        if isinstance(stage.get("units"), Decimal):
            stage["units"] = float(stage["units"])
    subtotal = sum(D(stage["estimated_usd"] or 0) for stage in stages)
    reserve = (subtotal * D(max(.15,config.safety_margin))).quantize(D(".000001"), rounding=ROUND_CEILING)
    total = subtotal + reserve
    warnings = []
    if unknown:
        warnings.append("Тарифы из архива не сверены с текущим провайдером. Строгий бюджет блокирует платный запуск до проверки тарифов.")
    if config.animation_provider == "demo":
        warnings.append("Бесплатное процедурное демо: рисованные сцены и движение объектов; это не AI image-to-video.")
    if config.duration_mode == "natural" and abs(duration - config.target_duration_seconds) > config.target_duration_seconds * .2:
        warnings.append("Длина определяется вашим озвученным текстом; целевая длительность без адаптации не гарантируется.")
    if config.target_duration_seconds >= 1200 and config.generation_count < 20:
        warnings.append("Для длинной истории рекомендуется не менее 20 различных сцен.")
    from .gemini import project_limit_status
    return {"stages": stages, "subtotal": float(subtotal), "reserve": float(reserve), "total": float(total),
            "budget": config.max_video_budget_usd, "within_budget": not unknown and total <= D(config.max_video_budget_usd),
            "historical_within_budget": total <= D(config.max_video_budget_usd) and all(stage["estimated_usd"] is not None for stage in stages), "prices_verified": not unknown,
            "requires_keys": sorted(set((["fal"] if (paid_text and llm_calls) or (config.image_provider=="fal" and (generated_image_count or thumbnail_generation)) or (config.animation_provider=="fal" and animated_count) else []) + ([config.tts_provider] if config.tts_provider!="local" else []) + ([config.hook.provider] if config.hook.mode!="off" and config.hook.executor in {"api","hybrid"} else []))), "unknown_components": unknown, "warnings": warnings,
            "scene_count": scene_count, "animated_scene_count": animated_count, "image_count": generated_image_count, "generated_animation_seconds": animation_seconds,
            "imported_image_scene_count":len(imported_image_indices),"imported_clip_scene_count":len(imported_clip_indices),
            "estimated_duration_seconds": round(duration, 3), "target_duration_seconds": config.target_duration_seconds,
            "output_width": config.output_size()[0], "output_height": config.output_size()[1],
            "image_width": image_width, "image_height": image_height,
            "native_animation_resolution": config.animation_resolution, "billing_confirmed_usd": None,
            "local_api_cost_usd": 0, "currency": "USD", "text_provider": config.resolved_text_provider(),
            "text_credential_profile": config.gemini.profile_id if gemini_text else None,
            "text_requires_key": "gemini" if gemini_text else "openai" if openai_text else None,
            "text_project_limits": project_limit_status(config.gemini,data_dir) if gemini_text else None,
            "image_requires_key": "openai" if config.image_provider == "openai" and (generated_image_count or thumbnail_generation) else None}
