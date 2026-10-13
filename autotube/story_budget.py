"""Pure estimates. Historical rates are never presented as verified billing."""
from __future__ import annotations
from decimal import Decimal, ROUND_CEILING
import math
from .models import StoryConfig


def estimate_story(config: StoryConfig, *, data_dir=None, actual_seconds: float | None = None,
                   actual_characters: int | None = None, actual_scenes: int | None = None,
                   actual_scene_durations: list[float] | None = None) -> dict:
    D = lambda value: Decimal(str(value))
    scene_count = actual_scenes or min(config.generation_count, max(1, len(config.script_text.split()))) if config.input_mode == "script" else config.generation_count
    if actual_scenes is not None:
        scene_count = actual_scenes
    characters = actual_characters if actual_characters is not None else len(config.script_text) if config.input_mode == "script" and not config.adapt_script else round(config.target_duration_seconds * config.speech_chars_per_second)
    duration = actual_seconds if actual_seconds is not None else characters / config.speech_chars_per_second
    if config.duration_mode == "exact":
        duration = config.target_duration_seconds
    if config.animation_mode == "loop":
        animation_seconds = scene_count * config.clip_seconds
    elif actual_scene_durations is not None:
        animation_seconds = sum(math.ceil(value / config.clip_seconds) * config.clip_seconds for value in actual_scene_durations)
    else:
        # Every scene has its own last shot. Include conservative independent
        # rounding until measured speech durations replace this reserve.
        animation_seconds = (math.ceil(max(0, duration) / config.clip_seconds) + max(0, scene_count - 1)) * config.clip_seconds
    if config.animation_provider == "fal":
        provider_fps = 15 if config.animation_resolution == "480p" else 30
        billed_clip_seconds = math.ceil(config.clip_seconds * provider_fps) / provider_fps
        animation_seconds = round(animation_seconds / config.clip_seconds) * billed_clip_seconds
    text_calls = (1 + math.ceil(config.target_duration_seconds / 300)) if config.input_mode == "idea" or config.adapt_script else 0
    planning_calls = math.ceil(scene_count / 12) if config.animation_provider != "demo" else 0
    paid_metadata = 1 if config.animation_provider != "demo" else 0
    image_width, image_height = config.image_size()
    megapixels = math.ceil(image_width * image_height / 1_000_000)
    unknown = []
    stages = []

    def model_price(model_id):
        from studio.providers import get_model
        from studio.cloud import pricing_model
        return pricing_model(data_dir, model_id) if data_dir is not None else get_model(model_id)

    def add(name, units, rate, unit, paid, model_id=None, high_resolution=False):
        info = None
        verified = not paid
        if paid and model_id:
            try:
                info = model_price(model_id)
                verified = info["pricing_verified"]
                rate = info.get("price_4k_usd", rate) if high_resolution else info["price"]["usd"]
            except ValueError:
                verified = False
        cost = D(units) * D(rate) if paid else D(0)
        if paid and not verified:
            unknown.append(name)
        stages.append({"stage": name, "units": units, "unit": unit, "estimated_usd": float(cost),
                       "price_status": info["pricing_status"] if info else "historical_unverified" if paid else "local_no_api_charge",
                       "model": model_id if paid else None,
                       "source": info.get("source") if info else None})
        return cost

    llm_calls = text_calls + planning_calls + paid_metadata
    llm_actual = add("script", text_calls, ".06", "request", text_calls > 0, config.text_model)
    llm_actual += add("storyboard", planning_calls, ".06", "request", planning_calls > 0, config.text_model)
    llm_actual += add("metadata", paid_metadata, ".06", "request", paid_metadata > 0, config.text_model)
    llm_total = max(D(config.llm_reserve_usd), llm_actual) if llm_calls else D(0)
    if llm_total > llm_actual:
        stages.append({"stage": "llm_minimum_reserve", "estimated_usd": float(llm_total - llm_actual), "price_status": "application_reserve"})
    image_rate = ".15" if "nano-banana" in config.image_model else ".003"
    add("images", scene_count if "nano-banana" in config.image_model else scene_count * megapixels,
        image_rate, "image" if "nano-banana" in config.image_model else "rounded_megapixel", config.image_provider == "fal", config.image_model,
        high_resolution="nano-banana" in config.image_model and max(image_width,image_height)>2048)
    add("animation", animation_seconds, ".005" if config.animation_resolution == "480p" else ".01", "second", config.animation_provider == "fal", config.animation_model)
    add("tts", D(characters) / 1000, ".01", "1000_characters", config.tts_provider == "fal", "fal-ai/inworld-tts")
    for name in ("alignment", "thumbnail", "render"):
        add(name, 1, 0, "local_operation", False)
    # Do not leak Decimal into API JSON.
    for stage in stages:
        if isinstance(stage.get("units"), Decimal):
            stage["units"] = float(stage["units"])
    subtotal = sum(D(stage["estimated_usd"]) for stage in stages)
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
    return {"stages": stages, "subtotal": float(subtotal), "reserve": float(reserve), "total": float(total),
            "budget": config.max_video_budget_usd, "within_budget": not unknown and total <= D(config.max_video_budget_usd),
            "historical_within_budget": total <= D(config.max_video_budget_usd), "prices_verified": not unknown,
            "requires_keys": ["fal"] if any(stage["estimated_usd"] > 0 and stage.get("model") for stage in stages) else [], "unknown_components": unknown, "warnings": warnings,
            "scene_count": scene_count, "image_count": scene_count, "generated_animation_seconds": animation_seconds,
            "estimated_duration_seconds": round(duration, 3), "target_duration_seconds": config.target_duration_seconds,
            "output_width": config.output_size()[0], "output_height": config.output_size()[1],
            "image_width": image_width, "image_height": image_height,
            "native_animation_resolution": config.animation_resolution, "billing_confirmed_usd": None,
            "local_api_cost_usd": 0, "currency": "USD"}
