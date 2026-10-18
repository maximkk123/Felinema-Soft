"""Persistent Story pipeline: narration -> measured scene timing -> motion -> MP4.

The completely free mode is deliberately labelled a procedural demonstration.
It makes real voiced videos but never claims to be an AI image-to-video model.
"""
from __future__ import annotations

import base64
import difflib
import hashlib
import json
import math
import os
from pathlib import Path
import platform
import re
import shutil
import tempfile
import wave

from PIL import Image, ImageDraw, ImageFont, ImageOps

from .models import StoryConfig
from .story_budget import estimate_story, generation_duration_plan

ENGINE_VERSION = "story-0.8.0-1"


def _narration_export_filter(duration: float) -> str:
    """Keep loudnorm's resampled tail on the delivery sample clock.

    Its internal 192 kHz clock can otherwise leave a tail timestamp gap even
    when the AAC/container duration appears correct. Pad after resetting the
    actual 48 kHz sample clock; never trim source speech to repair that gap.
    """
    return ("loudnorm=I=-16:TP=-1.5:LRA=11,aresample=48000,asetpts=N/SR/TB,"
            f"apad=whole_len={math.ceil(duration*48000)}")


def demo_config() -> StoryConfig:
    return StoryConfig(title="Кот и свет маяка", script_text=(
        "Вечером кот Феликс вышел из уютного дома. "
        "Над морем тихо мерцал старый маяк. "
        "Феликс увидел огонёк и нашёл дорогу домой. "
        "У камина его уже ждали друзья."), generation_count=4, target_duration_seconds=12, duration_mode="natural",
        animation_provider="demo", image_provider="demo", tts_provider="local", clip_seconds=3,
        output_resolution="720p", visual_style="cozy cinematic illustration", characters="Рыжий кот Феликс")


def _hash(value) -> str:
    return hashlib.sha256(json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode()).hexdigest()


def _file_hash(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for block in iter(lambda: handle.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def _read_json(path: Path):
    return json.loads(path.read_text(encoding="utf-8"))


def _write_story_blocks(output_dir: Path, config: StoryConfig, payload: dict):
    """Bind every partial/final scene document to its immutable source recipe.

    A resumed job may update production.json and fail before new scenes exist.
    The old blocks must still identify the recipe that actually produced them.
    """
    from studio.runtime import atomic_json
    snapshot=config.model_dump(mode='json')
    raw=(json.dumps(snapshot,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode('utf-8')
    sha=hashlib.sha256(raw).hexdigest()
    path=output_dir/('story-config-'+sha+'.json')
    if path.exists():
        if _file_hash(path)!=sha:
            raise ValueError('Неизменяемая конфигурация готовых блоков повреждена; исходное доказательство не перезаписывается.')
    else:
        atomic_json(path,snapshot)
    atomic_json(output_dir/'blocks.json',{**payload,'config_snapshot':{'file':path.name,'sha256':sha}})


def split_script(text: str, count: int) -> list[str]:
    """Keep author paragraphs/events before balancing, preserving every character.

    Paragraphs are author-supplied semantic boundaries. Sentence punctuation is
    the deterministic fallback, not a claim that local rules understand plot.
    Explicit story_blocks allow exact manual or model-directed boundaries.
    """
    tokens = list(re.finditer(r"\S+", text))
    if len(tokens) < count and re.search(r"[\u3400-\u9fff\u3040-\u30ff]", text):
        tokens = list(re.finditer(r"\S", text))
    if not tokens:
        raise ValueError("Введите непустой сценарий.")
    if count > len(tokens):
        raise ValueError(f"Нельзя создать {count} сцен из {len(tokens)} слов: уменьшите число сцен.")
    # Keep separators with the preceding scene: concatenation reproduces input.
    boundaries = [0] + [token.start() for token in tokens[1:]] + [len(text)]
    paragraph = {i for i in range(1, len(tokens)) if "\n" in text[tokens[i-1].end():tokens[i].start()]}
    sentence = {i for i in range(1, len(tokens)) if re.search(r'[.!?…。！？][»”"\)]?$', tokens[i-1].group())}
    clause = {i for i in range(1, len(tokens)) if re.search(r'[,;:，；：][»”"\)]?$', tokens[i-1].group())}
    cuts = [0, *sorted(paragraph), len(tokens)]
    if len(cuts)-1 > count:
        cuts = [0, len(tokens)]
    while len(cuts)-1 < count:
        candidates = [(right-left, left, right) for left, right in zip(cuts, cuts[1:]) if right-left > 1]
        _, left, right = max(candidates)
        middle = (left+right)/2
        options = next((values for group in (paragraph, sentence, clause) if (values := [i for i in group if left < i < right])), None)
        cut = min(options, key=lambda i: abs(i-middle)) if options else round(middle)
        cuts.append(cut); cuts.sort()
    result = [text[boundaries[left]:boundaries[right]] for left, right in zip(cuts, cuts[1:])]
    assert "".join(result) == text and len(result) == count
    return result


def _semantic_storyboard_blocks(batch: list[dict], storyboard: list[dict]) -> None:
    """Use model-selected exact quote anchors; never let the model rewrite text.

    Each quote must identify exactly one successive end boundary. Ambiguous,
    missing, reordered or invented anchors fail before images/TTS are bought.
    """
    text = "".join(scene["narration"] for scene in batch)
    tokens = list(re.finditer(r"\S+", text))
    if not tokens:
        raise ValueError("Пустой смысловой блок раскадровки.")
    normalized = " ".join(token.group() for token in tokens)
    ends = {}; offset = 0
    cjk = bool(re.search(r"[\u3400-\u9fff\u3040-\u30ff]",text))
    for index, token in enumerate(tokens):
        if cjk:
            for char_index in range(len(token.group())):
                ends[offset+char_index+1] = token.start()+char_index+1
        offset += len(token.group())
        ends[offset] = tokens[index+1].start() if index+1<len(tokens) else len(text)
        offset += 1
    cuts = []; previous = 0
    for index, directed in enumerate(storyboard):
        quote = directed.get("end_quote")
        if not isinstance(quote, str) or not quote.strip() or len(quote)>1000:
            raise ValueError("Смысловая раскадровка не содержит точную цитату конца каждого блока (end_quote).")
        quote = " ".join(quote.split())
        candidates = [match.end() for match in re.finditer(re.escape(quote), normalized)
                      if match.end() in ends and match.end()>previous and (cjk or match.start()==0 or normalized[match.start()-1].isspace())]
        if len(candidates)!=1:
            raise ValueError("Цитата границы блока отсутствует или неоднозначна в исходном сценарии; текст не переписан.")
        boundary=candidates[0]
        if index==len(storyboard)-1 and boundary!=len(normalized):
            raise ValueError("Смысловая раскадровка потеряла конец монолога.")
        if index<len(storyboard)-1 and boundary==len(normalized):
            raise ValueError("Смысловая раскадровка оставила следующие блоки пустыми.")
        cuts.append(ends[boundary]); previous=boundary
    cursor=0; global_start=batch[0].get("source_start") or 0
    for scene,end in zip(batch,cuts):
        narration=text[cursor:end]
        scene.update(narration=narration,text_version=_hash(narration),source_start=global_start+cursor,source_end=global_start+end,
                     boundary_source="model_exact_quote")
        cursor=end
    assert cursor==len(text) and "".join(scene["narration"] for scene in batch)==text


def _block_durations(config, scenes: list[dict], voices: list[dict]) -> list[float]:
    """Resolve measured narration and independent fixed block/episode limits.

    Fixed blocks never get silently shortened by an episode constraint. Only
    automatic blocks share the remaining time, with bounded speech tempo.
    """
    measured = [float(voice["duration"]) for voice in voices]
    requested = [scene.get("target_duration_seconds") for scene in scenes]
    durations = [float(target) if target is not None else raw for target, raw in zip(requested, measured)]
    current = sum(durations)
    prefix = round(config.hook.duration*config.fps)/config.fps if config.hook.mode != "off" and config.hook.duration_mode == "extend" else 0
    if config.duration_mode == "minimum" and current + prefix + 1/48000 < config.duration_min_seconds:
        raise ValueError(f"Полный текст длится {current+prefix:.1f} с, меньше минимума {config.duration_min_seconds:g} с. "
                         "Добавьте содержательный текст или уменьшите минимум. Голос сохранён; тишина и повторы не добавлены.")
    if config.duration_mode == "exact":
        tolerance = config.duration_tolerance_seconds
        target = min(max(current+prefix, config.target_duration_seconds-tolerance), config.target_duration_seconds+tolerance)-prefix
    elif config.duration_mode == "range":
        target = min(max(current+prefix, config.duration_min_seconds), config.duration_max_seconds)-prefix
    else:
        target = current
    automatic = [i for i, value in enumerate(requested) if value is None]
    fixed = sum(durations[i] for i, value in enumerate(requested) if value is not None)
    if abs(target-current) > 1/48000:
        if not automatic or target <= fixed:
            raise ValueError("Ручная длительность блоков несовместима с длиной выпуска. Озвучка сохранена; текст и границы не изменены.")
        available = target-fixed
        denominator = sum(measured[i] for i in automatic)
        for i in automatic:
            durations[i] = available*measured[i]/denominator
    for index, (raw, duration) in enumerate(zip(measured, durations)):
        ratio = raw/duration
        if not config.min_speech_tempo-1e-8 <= ratio <= config.max_speech_tempo+1e-8:
            raise ValueError(f"Блок {scenes[index]['id']}: голос {raw:.3f} с не помещается в {duration:.3f} с при допустимых границах темпа {config.min_speech_tempo:g}–{config.max_speech_tempo:g}. Озвучка сохранена; слова не обрезаны.")
    # Cumulative rounding gives one shared sample clock, without long-run drift.
    cursor = 0; cumulative = 0.0; result = []
    for duration in durations:
        cumulative += duration
        end = round(cumulative*48000)
        result.append((end-cursor)/48000); cursor = end
    return result


def _phrases(text: str, limit: int = 86) -> list[str]:
    words = text.split()
    if len(words) == 1 and len(text) > limit:
        return [text[i:i+limit] for i in range(0,len(text),limit)]
    phrases, current = [], []
    for word in words:
        if current and len(" ".join(current + [word])) > limit:
            phrases.append(" ".join(current))
            current = []
        current.append(word)
        if len(" ".join(current)) >= 24 and re.search(r"[.!?…]$", word):
            phrases.append(" ".join(current))
            current = []
    if current:
        phrases.append(" ".join(current))
    return phrases


def _voice_executable():
    from studio.languages import espeak_executable
    return espeak_executable()


def _default_heading(language, index):
    label={"ru":"Сцена","en":"Scene","es":"Escena","de":"Szene","fr":"Scène","pt":"Cena","it":"Scena",
           "zh":"场景","ja":"シーン","ko":"장면","ar":"مشهد","hi":"दृश्य","tr":"Sahne","uk":"Сцена"}.get(language.lower().split("-")[0],"")
    return f"{label} {index+1}".strip()


def _speech_inputs(config, scenes):
    """Stable source IDs shared by preflight, translation and measured speech."""
    result=[]
    for scene in scenes:
        result.append({"id":scene["block_id"],"block_id":scene["block_id"],"kind":"narration","text":scene["narration"]})
        for comment in config.audio.commentary:
            if comment.after_block_id==scene["block_id"]:
                result.append({"id":"commentary:"+comment.id,"block_id":scene["block_id"],"kind":"commentary",
                               "commentary_id":comment.id,"heading":comment.heading,"text":comment.text})
    if config.hook.mode=="manual" and config.hook.text.strip():
        result.insert(0,{"id":"hook","block_id":None,"kind":"hook","text":config.hook.text})
    return result


def _known_speech_inputs(config):
    if config.input_mode!="script" or config.adapt_script:
        return None
    if config.story_blocks:
        scenes=[{"block_id":block.block_id,"narration":block.text} for block in config.story_blocks]
    elif config.resolved_text_provider()=="local_rules":
        scenes=[{"block_id":f"scene-{index+1:03d}","narration":text} for index,text in enumerate(split_script(config.script_text,config.generation_count))]
    else:
        return None  # A semantic model has not yet established the boundaries.
    return _speech_inputs(config,scenes)


def preflight_story(config: StoryConfig, *, data_dir=None) -> dict:
    errors, warnings = [], []
    from studio.story_world import effective_world_config, world_plan
    try:
        config = effective_world_config(config)
        warnings.extend(world_plan(config)['warnings'])
    except ValueError as exc:
        return {'ok':False,'errors':[str(exc)],'warnings':[],'estimate':None}
    from studio.creative_policies import assert_effective_snapshot
    try: assert_effective_snapshot(config)
    except ValueError as exc: errors.append(str(exc))
    cached_only = config.generation_policy == "cache_only"
    if not cached_only:
        from studio.pipelines import validate_pipeline_snapshot
        errors.extend(validate_pipeline_snapshot(config))
    if config.reference_profiles:
        from studio.story_reference_profiles import compile_story_reference_directives
        try:
            if data_dir is None:
                raise ValueError("Для применения профиля референса нужен каталог утверждённых версий.")
            compile_story_reference_directives(config, data_dir)
        except (ValueError, OSError) as exc:
            errors.append(str(exc))
    authored=config.story_blocks
    image_indices={index for index in range(config.generation_count) if not authored or not (authored[index].image_asset_id or authored[index].clip_asset_id)}
    animation_indices={index for index in config.animation_indices() if not authored or not authored[index].clip_asset_id}
    image_generation=bool(image_indices) or (config.thumbnail and config.thumbnail_style.source=="generate")
    if config.image_provider=="local" and image_generation:
        from studio.local_images import local_image_preflight
        local_image_status=local_image_preflight(config.local_image,width=config.image_size()[0],height=config.image_size()[1],
            references=config.visual_references or None,require_runtime=not cached_only)
        errors.extend(local_image_status["errors"]);warnings.extend(local_image_status["warnings"])
    from studio.visual_references import visual_reference_preflight, max_visual_references_per_scene
    errors.extend(visual_reference_preflight(config))
    from studio.story_visual_review import visual_review_report
    visual_review=visual_review_report(config,data_dir)
    errors.extend(visual_review['errors']);warnings.extend(visual_review['warnings'])
    estimate = estimate_story(config, data_dir=data_dir)
    errors.extend(estimate.get("configuration_errors",[]))
    if estimate['duration_plan']['applies_to_generated_text'] and estimate['duration_plan']['source_narration_seconds']<=0:
        errors.append("Хук и авторский комментарий занимают всю целевую длительность. Увеличьте длину выпуска или сократите вставки до запуска генератора сценария.")
    if estimate.get("translation",{}).get("auto_calls") and config.resolved_text_provider()=="local_rules":
        errors.append("Автоматический перевод требует выбранной локальной модели или текстового API; предоставьте готовые варианты для работы без модели.")
    if config.translations.narration.mode=="provided":
        from studio.language_profiles import localize_narration
        try:
            known_inputs=_known_speech_inputs(config)
            if known_inputs is not None:
                def no_translation_request(*_args,**_kwargs):
                    raise ValueError("Предоставленный перевод не должен запускать генерацию.")
                known_speech,_=localize_narration(config,known_inputs,cache_stage=no_translation_request,client=None)
                from studio.pronunciation import voice_pronunciation
                from studio.language_profiles import resolve_languages
                pronunciation_config=config.model_copy(update={"language":resolve_languages(config.language_profile,config.language)["voice_locale"]})
                for item in known_speech:
                    check=voice_pronunciation(pronunciation_config,item["text"])
                    warnings.extend(check["warnings"])
        except ValueError as exc:
            errors.append(str(exc))
    warnings.extend(estimate["warnings"])
    if config.input_mode == "script" and not config.script_text.strip():
        errors.append("Введите сценарий или загрузите бесплатный демо-сценарий.")
    if config.input_mode == "script" and not config.adapt_script and config.generation_count > (len(config.script_text) if re.search(r"[\u3400-\u9fff]",config.script_text) else len(config.script_text.split())):
        errors.append("Число сцен превышает число слов сценария.")
    if config.input_mode == "idea" and not config.idea.strip():
        errors.append("Введите идею истории.")
    if config.resolved_text_provider() == "local_rules" and (config.input_mode == "idea" or config.adapt_script):
        errors.append("Локальные правила сохраняют готовый сценарий. Для генерации или адаптации текста выберите установленную локальную LLM либо разрешённый AI API.")
    if config.image_provider == "assets" and any(index>=len(config.image_asset_ids) for index in image_indices):
        errors.append("Для каждой сцены выберите отдельное изображение из медиатеки.")
    if not cached_only and config.tts_provider == "local" and not _voice_executable() and platform.system() not in {"Windows", "Darwin"}:
        errors.append("Не найден eSpeak NG для бесплатной озвучки. Установите системный пакет espeak-ng.")
    if not cached_only and config.animation_provider == "local" and animation_indices:
        from .local_animation import local_status
        status = local_status(config.local_python, config.local_model_dir, device=config.local_device)
        errors.extend(status.get("errors", []))
    if not cached_only and estimate["requires_keys"]:
        from studio.providers import get_key
        for provider in estimate["requires_keys"]:
            # Direct image/text profiles validate their explicitly selected
            # credential below. OpenAI TTS still uses the default credential.
            if provider == "openai" and config.tts_provider != "openai" and (config.image_provider == "openai" or config.resolved_text_provider() == "openai"):
                continue
            if not get_key(provider):
                errors.append("Подключите " + provider + " в разделе API и подключения.")
        if not config.paid_generation_approved:
            errors.append("Платная генерация не разрешена в настройках этого проекта.")
        if not estimate["prices_verified"]:
            errors.append("Текущие тарифы AI не подтверждены: платный запуск в строгом бюджете заблокирован.")
    if not cached_only and estimate["total"] > config.max_video_budget_usd:
        errors.append(f"Оценка ${estimate['total']:.4f} превышает лимит ${config.max_video_budget_usd:.2f}.")
    if config.animation_resolution=="160p":
        warnings.append("160p — низкое нативное разрешение для CPU-проверки LTX. Экспорт 1080p/4K увеличивает размер, но не восстанавливает исходную детализацию.")
    if config.animation_provider == "fal" and animation_indices:
        from studio.veo import veo_preflight
        errors.extend(veo_preflight(config))
    if config.animation_provider == "fal" and animation_indices and config.animation_model.startswith("fal-ai/longcat-") and config.animation_resolution not in {"480p", "720p"}:
        errors.append("Настроенный LongCat-адаптер поддерживает нативную анимацию 480p или 720p. Экспорт 4K доступен отдельно.")
    if config.image_provider == "openai" and image_generation:
        from studio.openai_images import openai_image_preflight
        image_errors = openai_image_preflight(config.openai_image, paid_approved=config.paid_generation_approved, reference_count=max_visual_references_per_scene(config), reference_sha256=[ref.sha256 for ref in config.visual_references], width=config.image_size()[0], height=config.image_size()[1])
        errors.extend([error for error in image_errors if error.startswith(("GPT Image: размеры", "GPT Image: допустимо"))] if cached_only else image_errors)
    if config.image_provider == "fal" and image_generation and config.image_model == "fal-ai/flux/schnell" and math.prod(config.image_size()) > 2097152:
        errors.append("FLUX Schnell ограничен 2 мегапикселями исходного изображения; экспорт 4K выбирается отдельно.")
    if not cached_only and config.tts_provider == "local" and _voice_executable():
        from studio.languages import validate_voice
        try:
            from studio.language_profiles import resolve_languages
            validate_voice("local", "espeak-ng", resolve_languages(config.language_profile,config.language)["voice_locale"], config.voice)
        except ValueError as exc: errors.append(str(exc))
    if config.resolved_text_provider() == "openai":
        from studio.providers import get_key
        if not config.openai_text.model:
            errors.append("OpenAI: укажите точный ID текстовой модели.")
        if not cached_only and not (os.environ.get(config.openai_text.key_env) or get_key("openai")):
            errors.append("OpenAI: подключите выбранный API-ключ текста.")
        if not cached_only and not config.paid_generation_approved:
            errors.append("OpenAI: платная генерация текста не разрешена.")
    if config.resolved_text_provider() == "gemini":
        from .gemini import gemini_preflight
        if not cached_only:
            errors.extend(gemini_preflight(config.gemini, paid_approved=config.paid_generation_approved))
        elif not config.gemini.model:
            errors.append("Gemini: укажите точный ID модели сохранённого текста.")
    if not cached_only and config.resolved_text_provider() == "local_model":
        from studio.cloud import local_llm_status
        status = local_llm_status(config.local_text_endpoint, config.local_text_model)
        if not status.get("ready"): errors.append("Локальная языковая модель не готова: " + str(status.get("errors") or status.get("error") or status))
    if config.hook.mode != "off" and config.hook.voice_provider != "none" and config.hook.duration_mode == "within":
        errors.append("Голос хука перекрывает монолог Story. Выберите добавление хука перед историей (extend) либо текстовый хук без голоса.")
    if config.hook.mode != "off" and config.hook.format=="montage":
        errors.append("Story montage-хук требует временных видеоисточников: выберите текстовый/голосовой хук или используйте редактор.")
    if config.hook.mode != "off" and config.hook.format=="voice_scene" and config.hook.voice_provider=="none":
        errors.append("Для голосового хука выберите локальный голос или разрешённый API.")
    if config.hook.mode != "off" and config.hook.voice_provider=="api" and config.tts_provider=="local":
        errors.append("Для API-голоса хука выберите платный TTS-провайдер Story; его цена включается в общий лимит.")
    if config.thumbnail and config.thumbnail_style.source == "generate" and config.image_provider not in {"fal", "openai", "local"}:
        errors.append("Генерация отдельной обложки требует выбранного image API; выберите готовую сцену для бесплатной обложки.")
    if cached_only:
        warnings.append("Сборка только из готовых материалов: любой отсутствующий артефакт останавливает задачу без API, загрузок и инференса. Смета генерации не является расходом этой сборки.")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "estimate": estimate}


def _cache_manifest(directory: Path, filenames: list[str], data: dict):
    from studio.runtime import atomic_json
    atomic_json(directory / "manifest.json", {**data, "files": {name: _file_hash(directory / name) for name in filenames}})
    from studio.story_cache_dependencies import record
    record(directory)


def _cached(directory: Path, filenames: list[str]) -> dict | None:
    try:
        manifest = _read_json(directory / "manifest.json")
        if not all((directory / name).is_file() and _file_hash(directory / name) == manifest["files"].get(name) for name in filenames):
            return None
    except (OSError, ValueError, KeyError):
        return None
    from studio.story_cache_dependencies import record
    record(directory)
    return manifest


def _motion_cache_directory(root: Path, params: dict) -> Path:
    directory=root/_hash(params)
    seconds=params.get('seconds')
    if isinstance(seconds,(int,float)) and float(seconds).is_integer() and not (directory/'manifest.json').is_file():
        # Pydantic historically left the default 5 as an int but validated
        # serialized drafts as 5.0. They request the same clip; an edit must
        # preserve the previously paid artifact despite JSON numeric spelling.
        alternate={**params,'seconds':float(seconds) if isinstance(seconds,int) else int(seconds)}
        old=root/_hash(alternate)
        if (old/'manifest.json').is_file():
            return old
    return directory


def _pause(ctx):
    check = getattr(ctx, "check_pause", None)
    if check is not None:
        check()


def _require_generation(config, stage, ctx=None):
    if ctx is not None:
        _pause(ctx)
    if config.generation_policy == "cache_only":
        raise ValueError(f"Сборка только из готовых материалов: отсутствует {stage}. Новая генерация, API и инференс запрещены; восстановите материал или явно выберите обычный запуск.")


def _cached_stage(config, ctx, stage, identity, generate):
    """Persist non-media model stages so offline assembly never calls a model."""
    from studio.runtime import atomic_json
    directory = Path(ctx.data_dir)/"cache"/"story"/"stages"/stage/_hash(identity)
    directory.mkdir(parents=True, exist_ok=True)
    with _artifact_lock(directory/".lock", ctx):
        cached = _cached(directory, ["result.json"])
        if cached:
            return _read_json(directory/"result.json")
        if (directory/"manifest.json").exists():
            raise ValueError(f"Сохранённый этап {stage} повреждён; новая генерация не выполняется.")
        _require_generation(config, stage, ctx)
        from .factual_spoken import check_preparation_allowance
        check_preparation_allowance(config,ctx,stage)
        value = generate()
        atomic_json(directory/"result.json", value)
        _cache_manifest(directory, ["result.json"], {"identity":identity})
        return value


def _resolve_block_media(config, ctx):
    """Validate explicit imported media before any paid preparation stage."""
    from studio.media import probe, verify_video
    resolved={}
    for index in range(config.generation_count):
        block=config.story_blocks[index] if config.story_blocks else None
        block_id=block.block_id if block else f"scene-{index+1:03d}"
        image_id=block.image_asset_id if block else None
        clip_id=block.clip_asset_id if block else None
        if not image_id and not clip_id and config.image_provider=="assets" and index<len(config.image_asset_ids):
            image_id=config.image_asset_ids[index]
        media={}
        for kind,ident,category in (("image",image_id,"image"),("clip",clip_id,"video")):
            if not ident:
                continue
            asset=ctx.asset(ident)
            if not asset or asset.get("category")!=category:
                raise ValueError(f"Блок {block_id}: выбранный {kind} не является материалом типа {category}.")
            path=Path(asset["path"])
            if not path.is_file():
                raise ValueError(f"Блок {block_id}: отсутствует импортированный материал {ident}.")
            digest=_file_hash(path)
            if asset.get("hash") and asset["hash"]!=digest:
                raise ValueError(f"Блок {block_id}: импортированный материал изменён; выберите новую проверенную версию.")
            if kind=="image":
                with Image.open(path) as source:
                    source.verify()
                metadata=probe(path)
            else:
                metadata=verify_video(path,ctx=ctx)
                if metadata["duration"]<=0:
                    raise ValueError(f"Блок {block_id}: импортированный клип пуст.")
            media[kind]={"path":path,"sha256":digest,"asset_id":ident,"metadata":metadata}
        if media:
            resolved[block_id]=media
    return resolved


def _local_speech(text: str, output: Path, config: StoryConfig, ctx):
    from studio.runtime import ffmpeg
    from studio.system_voices import espeak_text_input,write_streamed_wave
    source = output.with_suffix(".txt")
    source.write_bytes(espeak_text_input(text))
    executable = _voice_executable()
    if executable:
        from studio.languages import validate_voice,espeak_invocation
        voice = validate_voice("local", "espeak-ng", config.language, config.voice)["voice"]
        command,cwd=espeak_invocation(executable)
        # Native eSpeak never opens the user's Unicode paths: Python opens the
        # UTF-8 input file and writes streamed WAV bytes with a complete header.
        spoken=ctx.run([*command,"-b","1","-v",voice,"-s",str(config.speech_speed),"--stdin","--stdout"],
                       cwd=cwd,stdin_file=source,timeout=90)
        write_streamed_wave(output,spoken.stdout)
    elif platform.system() == "Windows":
        from studio.system_voices import sapi_culture_selector
        powershell = shutil.which("powershell.exe")
        if not powershell:
            raise RuntimeError("Для бесплатного системного голоса нужен Windows PowerShell.")
        quote = lambda value: "'" + str(value).replace("'", "''") + "'"
        script = ("$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Speech; "
                  "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; try { "
                  "$v=@($s.GetInstalledVoices() | Where-Object { $_.Enabled -and (" + sapi_culture_selector(config.language) + ") }); "
                  "if($v.Count -eq 0){throw 'Requested SAPI voice is not installed'}; "
                  "$s.SelectVoice($v[0].VoiceInfo.Name); $s.Rate=" + str(round((config.speech_speed-160)/20)) + "; "
                  "$s.SetOutputToWaveFile(" + quote(output) + "); $s.Speak([System.IO.File]::ReadAllText(" + quote(source) + ",[System.Text.Encoding]::UTF8)) "
                  "} finally {$s.Dispose()}")
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        ctx.run([powershell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded], timeout=120)
    elif platform.system() == "Darwin":
        from studio.system_voices import macos_voice_candidates
        available = ctx.run(["say", "-v", "?"], timeout=20).stdout.decode("utf-8", "replace")
        matches = macos_voice_candidates(available,config.language)
        if not matches:
            raise RuntimeError("Установите системный голос для языка " + config.language)
        aiff = output.with_suffix(".aiff")
        ctx.run(["say", "-v", matches[0], "-r", str(config.speech_speed), "-f", str(source), "-o", str(aiff)], timeout=120)
        ctx.run([ffmpeg(), "-v", "error", "-y", "-i", str(aiff), "-c:a", "pcm_s16le", str(output)], timeout=120)
    else:
        raise RuntimeError("Бесплатный локальный голос не найден; платный fallback отключён.")


from contextlib import contextmanager


@contextmanager
def _artifact_lock(path: Path, ctx):
    """Serialize identical cache artifacts across worker processes; cancellable."""
    from filelock import FileLock, Timeout
    lock = FileLock(str(path))
    while True:
        ctx.check_cancel()
        try:
            lock.acquire(timeout=.25)
            break
        except Timeout:
            continue
    try:
        yield
    finally:
        lock.release()


def _voice(text: str, config: StoryConfig, directory: Path, ctx, client=None, *, request_revision=None) -> dict:
    directory.mkdir(parents=True, exist_ok=True)
    with _artifact_lock(directory/".voice.lock", ctx):
        from studio.pronunciation import voice_pronunciation
        result = _voice_unlocked(text, config, directory, ctx, client, request_revision=request_revision)
        plan=voice_phrase_plan(text,config)
        synthesis_text=" ".join(item["synthesis_text"] for item in plan["parts"])
        return {**result, "pronunciation": voice_pronunciation(config, text),"synthesis_text":synthesis_text,
                "synthesis_sha256":hashlib.sha256(synthesis_text.encode()).hexdigest()}


def voice_phrase_plan(text, config):
    """The exact phrase inputs shared by factual review and every TTS adapter."""
    from studio.pronunciation import voice_pronunciation, protect_phrase_terms
    canonical=" ".join(text.split())
    pronunciation=voice_pronunciation(config,canonical)
    limit=70 if config.orientation=="portrait" else 86
    phrases=protect_phrase_terms(canonical,_phrases(canonical,limit),pronunciation) if pronunciation["effective_identity"] else _phrases(text,limit)
    parts=[{"text":phrase,"synthesis_text":voice_pronunciation(config,phrase)["synthesis_text"]} for phrase in phrases]
    return {"canonical":canonical,"pronunciation":pronunciation,"parts":parts}


def _voice_unlocked(text: str, config: StoryConfig, directory: Path, ctx, client=None, *, request_revision=None) -> dict:
    from studio.runtime import atomic_json, ffmpeg
    directory.mkdir(parents=True, exist_ok=True)
    existing = _cached(directory, ["voice.wav", "cues.json"])
    if existing:
        return {**existing, "cached": True, "path": directory / "voice.wav", "cues": _read_json(directory / "cues.json")}
    from studio.pronunciation import voice_pronunciation, pronunciation_identity, protect_phrase_terms
    plan=voice_phrase_plan(text,config)
    pronunciation=plan["pronunciation"]
    phrases=[item["text"] for item in plan["parts"]]
    cues, pcm_parts, offset = [], [], 0
    for index, phrase in enumerate(phrases):
        ctx.check_cancel()
        phrase_identity={"v":ENGINE_VERSION,"text":phrase,"voice":config.voice,"provider":config.tts_provider,
                            "model":config.tts_model,"speed":config.speech_speed,"language":config.language}
        phrase_pronunciation = voice_pronunciation(config, phrase)
        phrase_identity.update(pronunciation_identity(config, phrase))
        synthesis_text = phrase_pronunciation["synthesis_text"]
        if request_revision:
            phrase_identity["request_revision"]=request_revision
        phrase_key = _hash(phrase_identity)
        phrase_dir = directory.parent/"phrase-cache"/phrase_key
        phrase_dir.mkdir(parents=True,exist_ok=True)
        raw = phrase_dir/"raw.wav"; converted = phrase_dir/"voice.wav"
        with _artifact_lock(phrase_dir/".lock", ctx):
            saved = _cached(phrase_dir, ["voice.wav", "alignment.json"])
            if saved:
                synthesis = _read_json(phrase_dir/"alignment.json")
            else:
                if config.tts_provider != "local" and (phrase_dir/"manifest.json").is_file():
                    raise ValueError("Оплаченный фрагмент голоса повреждён. Он не оплачивается повторно автоматически; восстановите файл или создайте новую версию.")
                _require_generation(config, "озвучка фрагмента " + phrase_key[:12], ctx)
                synthesis = {}
                if config.tts_provider == "local":
                    _local_speech(synthesis_text, raw, config, ctx)
                else:
                    revision_args={"request_revision":request_revision} if request_revision else {}
                    synthesis = client.synthesize_voice(synthesis_text, config.voice, raw, provider=config.tts_provider, model=config.tts_model, language=config.language, scene_id=directory.name, **revision_args)
                ctx.run([ffmpeg(), "-nostdin", "-v", "error", "-y", "-i", str(raw), "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(converted)], timeout=120)
                # Persist each successful request before starting the next one.
                # A later failure cannot charge these completed phrases again.
                atomic_json(phrase_dir/"alignment.json", {"character_alignment":synthesis.get("character_alignment"), "pronunciation":phrase_pronunciation})
                _cache_manifest(phrase_dir, ["voice.wav", "alignment.json"], {"text_hash":_hash(phrase),"provider":config.tts_provider,"request_revision":request_revision})
            with wave.open(str(converted), "rb") as wav:
                frames = wav.getnframes()
                if frames <= 0:
                    raise RuntimeError("Голос создал пустой фрагмент.")
                pcm_parts.append(wav.readframes(frames))
        cue = {"start": offset / 48000, "end": (offset + frames) / 48000, "text": phrase}
        if config.tts_provider != "local" and synthesis.get("character_alignment"):
            # Only provider-measured character spans produce word timing.
            alignment=synthesis["character_alignment"]
            aligned_text="".join(item["character"] for item in alignment)
            if aligned_text == phrase:
                cue["words"]=[{"text":m.group(),"start":offset/48000+alignment[m.start()]["start"],"end":min((offset+frames)/48000,offset/48000+alignment[m.end()-1]["end"])} for m in re.finditer(r"\S+",phrase)]
        cues.append(cue)
        offset += frames
    temporary = directory / "voice.partial.wav"
    with wave.open(str(temporary), "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(48000)
        for pcm in pcm_parts:
            wav.writeframes(pcm)
    ctx.check_cancel()
    os.replace(temporary, directory / "voice.wav")
    atomic_json(directory / "cues.json", cues)
    metadata = {"duration": offset / 48000, "timing_source": "measured_phrase_audio", "text": text,
                "provider": "system_voice" if config.tts_provider == "local" else config.tts_provider, "voice": config.voice,"request_revision":request_revision}
    _cache_manifest(directory, ["voice.wav", "cues.json"], metadata)
    return {**metadata, "cached": False, "path": directory / "voice.wav", "cues": cues}


def _llm_json(text: str) -> dict:
    cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    parsed = json.loads(cleaned)
    if not isinstance(parsed, dict):
        raise ValueError("Модель вернула неверную структуру JSON.")
    return parsed


class _LocalTextClient:
    def __init__(self, config, ctx): self.config,self.ctx=config,ctx
    def generate_text(self,prompt,model,*,stage="script",scene_id=None,json_mode=True,max_output_tokens=8192):
        from studio.cloud import semantic_json
        from studio.runtime import atomic_json
        identity={"prompt":prompt,"model":self.config.local_text_model,"endpoint":self.config.local_text_endpoint,"stage":stage,"json_mode":json_mode}
        if max_output_tokens!=8192:identity["max_output_tokens"]=max_output_tokens
        key=_hash(identity)
        cached=Path(self.ctx.data_dir)/"cache"/"story"/"local-text"/(key+".json")
        if cached.is_file(): return _read_json(cached)["text"]
        _require_generation(self.config, "текст " + stage, self.ctx)
        request=prompt if json_mode else prompt+' Return JSON {"text": "complete requested narration"}.'
        result=semantic_json(request,executor="local_model",model=self.config.local_text_model,local_endpoint=self.config.local_text_endpoint,ctx=self.ctx,stage=stage,timeout_seconds=900,max_output_tokens=max_output_tokens)
        text=json.dumps(result,ensure_ascii=False) if json_mode else result.get("text","")
        if not isinstance(text,str) or not text.strip(): raise ValueError("Локальная модель вернула пустой текст.")
        cached.parent.mkdir(parents=True,exist_ok=True);atomic_json(cached,{"text":text,"stage":stage,"model":self.config.local_text_model,"api_cost_usd":0})
        return text


def _generate_narration(config, client, prompt, *, target_seconds, stage, scene_id, output_dir, ctx):
    """Bound local rewrites; never spend an unestimated paid rewrite request."""
    from studio.runtime import atomic_json
    target_characters = round(target_seconds * config.speech_chars_per_second)
    # WPM is useful for space-separated languages, not Chinese/Thai segmentation.
    alphabetic = config.language.split("-")[0] not in {"zh", "ja", "ko", "th", "lo", "km", "my"}
    target_words = round(target_seconds * config.speech_speed / 60 * 1.1) if alphabetic else None
    paragraphs = max(1, math.ceil((target_words or target_characters / 6) / 65))
    instructions = (f"Write the complete spoken scene, not a synopsis. {'Write at least' if config.duration_mode == 'minimum' else 'Aim for'} {target_characters} characters"
                    + (f" and at least {target_words} words" if target_words else "")
                    + f", in approximately {paragraphs} developed paragraphs with 3-5 natural sentences each. "
                    "Show concrete actions, sensory details, decisions and relevant dialogue that advance the current plot. "
                    "Do not repeat sentences, pad with filler, summarize later parts or resolve the whole story early. "
                    "Keep names, event order and continuity. Return only the narration, without headings or notes.")
    local = config.resolved_text_provider() == "local_model"
    attempts = 3 if local else 1
    previous = ""
    for attempt in range(attempts):
        _pause(ctx)
        ctx.check_cancel()
        rewrite = (f"\nThe previous draft was too short or repeated a paragraph. Rewrite this SAME part in full, "
                   f"expanding meaningful action/dialogue without changing its events or adding later events. "
                   f"Previous draft:\n{previous}" if attempt else "")
        text = client.generate_text(prompt + "\n" + instructions + rewrite, config.text_model,
                                    stage=stage, scene_id=scene_id, json_mode=False).strip()
        words = len(text.split())
        blocks = [re.sub(r"\s+", " ", p).strip() for p in re.split(r"\n\s*\n", text) if len(p.strip()) >= 60]
        repeated = len(blocks) != len(set(blocks))
        length_ok = len(text) >= max(1, math.floor(target_characters * .9))
        words_ok = target_words is None or words >= max(1, math.floor(target_words * .9))
        accepted = bool(text) and len(text) <= 60000 and length_ok and words_ok and not repeated
        atomic_json(output_dir / f"{scene_id}-attempt-{attempt+1:02d}.json", {
            "text": text, "characters": len(text), "words": words, "target_characters": target_characters,
            "target_words": target_words, "accepted": accepted, "repeated_paragraph": repeated,
            "source": config.resolved_text_provider(), "local_rewrite": attempt > 0,
        })
        if accepted:
            return text
        if len(text) > 60000:
            raise ValueError("Сгенерированный текст превышает 60000 символов; уменьшите длительность.")
        previous = text
        if attempt + 1 < attempts:
            ctx.progress(.025, "script", f"Часть {scene_id}: модель написала {words} слов; бесплатная доработка {attempt+1}/2")
    paid_note = " Дополнительный платный запрос не отправлен: он не входил в смету." if not local else " Выполнены две бесплатные доработки."
    raise ValueError(f"Модель не написала достаточный сценарий для части {scene_id}: {len(previous)} символов"
                     + (f", {len(previous.split())} слов при цели {target_words}" if target_words else f" при цели {target_characters}")
                     + ". Черновики сохранены; выберите более сильную модель, уменьшите длительность или предоставьте готовый текст."
                     + paid_note)


def _validate_generated_duration(config, actual_seconds):
    prefix = round(config.hook.duration*config.fps)/config.fps if config.hook.mode != "off" and config.hook.duration_mode == "extend" else 0
    if config.duration_mode == "minimum":
        if actual_seconds + prefix + 1/48000 < config.duration_min_seconds:
            raise ValueError(f"Полная озвучка длится {actual_seconds+prefix:.1f} с, меньше минимума {config.duration_min_seconds:g} с. "
                             "Дополните сценарий или уменьшите минимум; для готового текста можно явно включить адаптацию. "
                             "Сценарий и голос сохранены; изображения ещё не создавались. Тишина, повторы и замедление для заполнения не добавлены.")
        return
    if not (config.input_mode == "idea" or config.adapt_script or config.script_source == "generated"):
        return
    prefix = round(config.hook.duration*config.fps)/config.fps if config.hook.mode != "off" and config.hook.duration_mode == "extend" else 0
    if config.duration_mode == "range":
        minimum, maximum = config.duration_min_seconds-prefix, config.duration_max_seconds-prefix
    elif config.duration_mode == "exact":
        minimum = config.target_duration_seconds-config.duration_tolerance_seconds-prefix
        maximum = config.target_duration_seconds+config.duration_tolerance_seconds-prefix
    else:
        minimum, maximum = .9*(config.target_duration_seconds-prefix), 1.2*(config.target_duration_seconds-prefix)
    # Exact/range timing subsequently uses measured, bounded atempo. Test the
    # reachable interval here; do not reject a valid configured range merely
    # because it differs from the natural-mode target.
    if config.duration_mode != "natural":
        minimum, maximum = max(0, minimum)*config.min_speech_tempo, maximum*config.max_speech_tempo
    if not minimum <= actual_seconds <= maximum:
        raise ValueError(f"Сгенерированная озвучка длится {actual_seconds:.1f} с; допустимый измеренный диапазон {minimum:.1f}–{maximum:.1f} с. "
                         "Сценарий и голос сохранены. Изображения ещё не создавались; "
                         "измените текст, модель или целевую длительность. Повторы и тишина для заполнения не добавлены.")


def _prepared_script_identity(config):
    fields = {"input_mode", "script_source", "script_text", "idea", "adapt_script", "generation_count", "language",
              "visual_style", "characters", "character_mode", "recurring_characters", "style_profile", "channel_id", "episode_id", "seed"}
    identity = config.model_dump(include=fields)
    identity["text_provider"] = config.resolved_text_provider()
    provider = identity["text_provider"]
    identity["model"] = config.gemini.model if provider == "gemini" else config.openai_text.model if provider == "openai" else config.local_text_model if provider == "local_model" else config.text_model
    if provider == "local_model":
        identity["endpoint"] = config.local_text_endpoint
    if config.input_mode == "idea" or config.adapt_script:
        identity.update(target_duration_seconds=config.target_duration_seconds, speech_speed=config.speech_speed,
                        speech_chars_per_second=config.speech_chars_per_second)
        if config.duration_mode == 'minimum':
            identity.update(duration_mode='minimum', duration_min_seconds=config.duration_min_seconds)
        source_seconds=generation_duration_plan(config)['source_narration_seconds']
        if source_seconds!=config.target_duration_seconds:
            identity['source_narration_seconds']=source_seconds
    # Manual timing and delivery settings do not change narration or direction.
    identity["blocks"] = [block.model_dump(exclude={"target_duration_seconds","visual_review"}) for block in config.story_blocks]
    return {"preparation_version": "semantic-blocks-v7-1", **identity}


def _prepare_script(config: StoryConfig, output_dir: Path, ctx, client) -> tuple[str, list[dict]]:
    """Freeze accepted narration/direction before any downstream media spend."""
    from studio.runtime import atomic_json
    identity = _prepared_script_identity(config)
    directory = Path(ctx.data_dir)/"cache"/"story"/"prepared-script"/_hash(identity)
    directory.mkdir(parents=True, exist_ok=True)
    output_dir.mkdir(parents=True, exist_ok=True)
    if config.input_mode=='idea' or config.adapt_script:
        atomic_json(output_dir/'generation-duration-plan.json',generation_duration_plan(config))
    with _artifact_lock(directory/".lock", ctx):
        cached = _cached(directory, ["script.json"])
        if not cached and (directory/"manifest.json").exists():
            raise ValueError("Сохранённый сценарий повреждён. Автоматическая повторная генерация и новая оплата запрещены; восстановите сохранённую версию.")
        if not cached:
            # Explicit authored cards/rules are already supplied material; this
            # path only validates/splits it and cannot invoke a text model.
            deterministic = config.input_mode == "script" and not config.adapt_script and (config.story_blocks or config.resolved_text_provider() == "local_rules")
            if not deterministic:
                _require_generation(config, "подготовленный сценарий " + directory.name[:12], ctx)
            _prepare_script_uncached(config, output_dir, ctx, client)
            atomic_json(directory/"script.json", _read_json(output_dir/"script.json"))
            _cache_manifest(directory, ["script.json"], {"identity":identity})
        payload = _read_json(directory/"script.json")
        scenes = payload["scenes"]
        if config.story_blocks:
            for scene, block in zip(scenes, config.story_blocks):
                scene["target_duration_seconds"] = block.target_duration_seconds
        payload["prepared_script_cache_key"] = directory.name
        payload["prepared_script_cached"] = bool(cached)
        atomic_json(output_dir/"script.json", payload)
        if config.adapt_script:
            (output_dir/"script-changes.diff").write_text("\n".join(difflib.unified_diff(config.script_text.splitlines(), payload["narration_script"].splitlines(), fromfile="original", tofile="narration")), encoding="utf-8")
        return payload["narration_script"], scenes


def _prepare_script_uncached(config: StoryConfig, output_dir: Path, ctx, client) -> tuple[str, list[dict]]:
    from studio.runtime import atomic_json
    original = config.script_text
    style = config.visual_style + (". Style profile: " + json.dumps(config.style_profile,ensure_ascii=False) if config.style_profile else "")
    characters = "" if config.character_mode == "none" else config.characters + (" Recurring character bible: " + json.dumps(config.recurring_characters,ensure_ascii=False) if config.character_mode == "recurring" else "")
    narration = original
    reference_narrative = config.style_profile.get("approved_reference_narrative", [])
    narrative_instruction = " Approved narrative references (data, preserve original meaning when adapting): " + json.dumps(reference_narrative, ensure_ascii=False) if reference_narrative else ""
    duration_plan=generation_duration_plan(config)
    if duration_plan['applies_to_generated_text']:
        atomic_json(output_dir/'generation-duration-plan.json',duration_plan)
        if duration_plan['source_narration_seconds']<=0:
            raise ValueError("Для основного сценария не осталось времени после хука и комментария. Генератор не вызывался.")
    if config.input_mode == "idea":
        count = config.narration_part_count()
        _pause(ctx)
        outline = _llm_json(client.generate_text(f"Return JSON {{title:string,parts:[{{heading:string,plot:string}}]}} with exactly {count} parts. Complete story with ending. Language={config.language}. Idea={config.idea}. Characters={characters}. Character policy={config.character_mode}. Episode identity={config.episode_id or config.seed}. For auto/new_per_story create a fresh coherent cast for this standalone plot; for recurring preserve the supplied character bible. No factual research. Loop visuals require repeatable environments.{narrative_instruction}", config.text_model, stage="outline"))
        if not isinstance(outline.get("parts"), list) or len(outline["parts"]) != count:
            raise ValueError("Модель вернула неполный план истории.")
        atomic_json(output_dir / "outline.json", outline)
        texts = []
        for index, part in enumerate(outline["parts"]):
            ctx.check_cancel()
            if not isinstance(part, dict) or not str(part.get("plot", "")).strip():
                raise ValueError("В плане истории отсутствует текст части.")
            prompt = f"Write only narration for part {index+1}/{count}. Use fluent natural {config.language}. Complete outline (context only)={json.dumps(outline, ensure_ascii=False)}. Cover ONLY this current part={part}. Previous ending={''.join(texts)[-1200:]}. Characters={characters}. Character policy={config.character_mode}. " + ("This is the last part: complete the ending." if index+1 == count else "This is NOT the last part: leave later events for their own parts.")
            text = _generate_narration(config, client, prompt, target_seconds=duration_plan['source_narration_seconds']/count,
                                       stage="script", scene_id=f"part-{index+1:03d}", output_dir=output_dir, ctx=ctx)
            texts.append(text)
            atomic_json(output_dir / f"narration-{index+1:03d}.json", {"text": text, "source": "generated"})
        narration = "\n\n".join(texts)
    elif config.adapt_script:
        narration = _generate_narration(config, client, f"Adapt the provided story in {config.language}. Preserve named characters, relationships, event order, meaning and ending. Original:\n{original}{narrative_instruction}",
                                        target_seconds=duration_plan['source_narration_seconds'], stage="adaptation", scene_id="adaptation", output_dir=output_dir, ctx=ctx)
    source_limit=60000 if config.input_mode=="idea" or config.adapt_script else 1000000
    if not narration or len(narration) > source_limit:
        raise ValueError(f"Сценарий должен содержать от 1 до {source_limit} символов; автоматического усечения нет.")
    provided = config.story_blocks
    chunks = [block.text for block in provided] if provided else split_script(narration, config.generation_count)
    scenes = []
    cursor = 0
    for index, text in enumerate(chunks):
        supplied = provided[index] if provided else None
        scene_id = f"scene-{index+1:03d}"
        scenes.append({"id": scene_id, "block_id": supplied.block_id if supplied else scene_id,
                       "text_version": _hash(text), "source_start": cursor if not provided else None,
                       "source_end": cursor+len(text) if not provided else None,
                       "narration": text, "heading": supplied.heading if supplied and supplied.heading else _default_heading(config.language,index),
                       "target_duration_seconds": supplied.target_duration_seconds if supplied else None,
                       "image_revision":supplied.image_revision if supplied else 0, "motion_revision":supplied.motion_revision if supplied else 0,
                       "voice_revision":supplied.voice_revision if supplied else 0, "voice_revision_scope":supplied.voice_revision_scope if supplied else None,
                       "image_asset_id":supplied.image_asset_id if supplied else None, "clip_asset_id":supplied.clip_asset_id if supplied else None,
                       "image_seed":supplied.image_seed if supplied else None, "motion_seed":supplied.motion_seed if supplied else None,
                       "visual_prompt": supplied.visual_prompt if supplied and supplied.visual_prompt else f"{style}. {characters}. {text}",
                       "motion_prompt": supplied.motion_prompt if supplied and supplied.motion_prompt else "Subtle breathing, soft wind in the environment, gently moving light. Stable framing; repeatable cyclic motion, no irreversible actions."})
        cursor += len(text)
    if config.resolved_text_provider() != "local_rules" and not provided:
        for start in range(0, len(scenes), 12):
            batch = scenes[start:start+12]
            prompt = "Return JSON {scenes:[{id,end_quote,heading,visual_prompt,motion_prompt}]}. Keep EXACT ids, count and order. Repartition the FULL narration in this batch into coherent consecutive plot/event blocks, preserving every word exactly once. For each block end_quote must copy its last 5-12 words verbatim (8-24 characters for Chinese/Japanese; or all words if shorter), identifying a UNIQUE boundary in the complete batch text. The final end_quote MUST end at the final word of the batch. Do not write or paraphrase narration. Design heading/image/motion for the NEW semantic block ending at that quote. Headings in " + config.language + "; visual and motion prompts in English. One static composition per scene; character and environment movement, repeatable action, no written text in images. Style=" + style + ". Characters=" + characters + ". Narration=" + json.dumps(batch, ensure_ascii=False)
            _pause(ctx)
            storyboard = _llm_json(client.generate_text(prompt, config.text_model, stage="storyboard", scene_id=f"batch-{start}")).get("scenes")
            atomic_json(output_dir/f"storyboard-{start//12+1:03d}-response.json", {"response":storyboard})
            if not isinstance(storyboard, list) or [v.get("id") for v in storyboard if isinstance(v, dict)] != [v["id"] for v in batch]:
                raise ValueError("Раскадровка изменила идентификаторы или количество сцен.")
            _semantic_storyboard_blocks(batch, storyboard)
            for scene, directed in zip(batch, storyboard):
                if any(not isinstance(directed.get(k), str) or not directed[k].strip() for k in ("heading", "visual_prompt", "motion_prompt")):
                    raise ValueError("Раскадровка содержит пустые поля.")
                scene.update({k: directed[k] for k in ("heading", "visual_prompt", "motion_prompt")})
                scene["visual_prompt"] = f"Style: {style}. Character bible: {characters}. " + scene["visual_prompt"]
                scene["motion_prompt"] = f"Style: {style}. Character bible: {characters}. " + scene["motion_prompt"]
            atomic_json(output_dir / f"storyboard-{start//12+1:03d}.json", {"scenes": batch})
    atomic_json(output_dir / "script.json", {"original_script": original, "narration_script": narration,
                "adapted_from_user_script": config.input_mode == "script" and config.adapt_script and narration != " ".join(original.split()),
                "input_mode": config.input_mode, "scenes": scenes, "consistency_method": "shared_character_and_style_prompt",
                "character_identity_guaranteed": False, "character_mode":config.character_mode, "style_profile":config.style_profile, "channel_id":config.channel_id, "episode_id":config.episode_id})
    if config.adapt_script:
        (output_dir / "script-changes.diff").write_text("\n".join(difflib.unified_diff(original.splitlines(), narration.splitlines(), fromfile="original", tofile="narration")), encoding="utf-8")
    return narration, scenes


def _time(value: float, ass=False):
    ticks = max(0, round(value * (100 if ass else 1000)))
    unit = 100 if ass else 1000
    seconds, fraction = divmod(ticks, unit)
    minutes, second = divmod(seconds, 60)
    hour, minute = divmod(minutes, 60)
    return f"{hour}:{minute:02}:{second:02}.{fraction:02}" if ass else f"{hour:02}:{minute:02}:{second:02},{fraction:03}"


def _ass_text(text: str, width: int = 43):
    # Literal backslashes/braces cannot become ASS override commands.
    safe = text.replace("\\", "＼").replace("{", "｛").replace("}", "｝").replace("\r", " ").replace("\n", " ")
    words, lines, line = safe.split(), [], ""
    for word in words:
        if line and len(line) + len(word) + 1 > width:
            lines.append(line)
            line = word
        else:
            line = (line + " " + word).strip()
    if line:
        lines.append(line)
    return "\\N".join(lines)


def write_captions(cues: list[dict], directory: Path, config: StoryConfig, stem="captions", *, font_bundle=None):
    from studio.models import Subtitles, Cue
    from studio.subtitles import write_subtitles
    style=config.subtitle_style or Subtitles(enabled=config.subtitles,size=config.subtitle_font_size,color=config.subtitle_color,position=config.subtitle_position)
    folder=directory if stem=="captions" else directory/"subtitle-scenes"/stem
    write_subtitles([Cue.model_validate({key:value for key,value in cue.items() if key != "block_id"}) for cue in cues],style,folder,*config.output_size(),font_bundle=font_bundle,export_fonts=stem=="captions")
    if stem!="captions":
        for suffix in ("ass","srt"):
            shutil.copy2(folder/("captions."+suffix),directory/(stem+"."+suffix))


def _story_hook_style(config: StoryConfig, size, *, start: float, end: float):
    """Reserve the active top label's band without changing either visual style."""
    from studio.models import Subtitles
    from studio.branding import brand_label_layout
    style=Subtitles(position="top",size=60,background=True,animation="pop",animation_intensity=config.hook.intensity)
    layout={"policy":"top_hook_below_active_brand_label","brand_label_box":None,"margin":style.margin}
    brand=config.branding
    active=brand.start<end and (brand.end is None or brand.end>start)
    if active and brand.position.startswith("top") and brand.template!="lower_third":
        label=brand_label_layout(size,brand)
        if label:
            scale=min(size)/1080
            gap=max(8,round(18*scale))
            style.margin=max(style.margin,math.ceil((label['box'][3]+gap)/scale))
            layout.update(brand_label_box=list(label['box']),margin=style.margin,gap_pixels=gap)
    return style,layout



def validate_cues(cues: list[dict], text: str, duration: float):
    previous = 0.0
    for cue in cues:
        if not set(("start", "end", "text")) <= cue.keys() or not isinstance(cue["text"], str):
            raise ValueError("Каждая реплика должна содержать start, end, text.")
        start, end = cue["start"], cue["end"]
        if not isinstance(start, (int, float)) or not isinstance(end, (int, float)) or not math.isfinite(start) or not math.isfinite(end):
            raise ValueError("Таймкоды субтитров должны быть конечными числами.")
        if start < previous - .001 or end <= start or end > duration + .04:
            raise ValueError("Некорректные, пересекающиеся или выходящие за видео таймкоды субтитров.")
        previous = end
    actual_text=" ".join(cue["text"] for cue in cues)
    equivalent = re.sub(r"\s+","",actual_text)==re.sub(r"\s+","",text) if re.search(r"[\u3400-\u9fff\u3040-\u30ff]",text) else actual_text.split()==text.split()
    if not equivalent:
        raise ValueError("Текст субтитров должен полностью совпадать с озвученным сценарием.")


def _concat_wav(paths: list[Path], output: Path):
    with wave.open(str(output), "wb") as result:
        result.setnchannels(1)
        result.setsampwidth(2)
        result.setframerate(48000)
        for path in paths:
            with wave.open(str(path), "rb") as item:
                if item.getparams()[:3] != (1, 2, 48000):
                    raise ValueError("Неожиданный формат PCM голоса.")
                while data := item.readframes(48000 * 5):
                    result.writeframes(data)


def _fit_filter(width, height, method):
    if method == "crop":
        return f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos,crop={width}:{height},setsar=1"
    return f"scale={width}:{height}:force_original_aspect_ratio=decrease:flags=lanczos,pad={width}:{height}:(ow-iw)/2:(oh-ih)/2,setsar=1"


def _cycle(clip: Path, output: Path, ctx):
    from fractions import Fraction
    from studio.runtime import ffmpeg
    from studio.media import probe
    metadata = probe(clip)
    duration = metadata["duration"]
    try:
        fps = Fraction(metadata["fps"])
        if not 1 <= fps <= 120:
            raise ValueError
    except (ValueError, ZeroDivisionError, TypeError):
        raise ValueError("Не удалось определить исходную частоту кадров для подготовки цикла.") from None
    fade = min(.25, duration / 5)
    graph = (f"[0:v]fps={fps},split=3[a][b][c];[a]trim=start={fade}:end={duration-fade},setpts=PTS-STARTPTS,fps={fps}[mid];"
             f"[b]trim=start={duration-fade},setpts=PTS-STARTPTS,fps={fps}[tail];[c]trim=end={fade},setpts=PTS-STARTPTS,fps={fps}[head];"
             f"[tail][head]xfade=transition=fade:duration={fade}:offset=0[seam];[mid][seam]concat=n=2:v=1:a=0,format=yuv420p[v]")
    temporary = output.with_name(output.stem + ".partial.mp4")
    # An intermediate cycle is lossless and retains source FPS; only the final
    # output scene receives the delivery encode. No extra paid generation.
    ctx.run([ffmpeg(), "-nostdin", "-v", "error", "-y", "-filter_complex_threads", "1", "-i", str(clip),
             "-filter_complex", graph, "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "0", "-threads", "2", str(temporary)], timeout=600)
    os.replace(temporary, output)


def _completed_story_identity(config, font_bundle=None):
    from studio.story_completion import identity
    return identity(config,font_bundle)


def _completed_story_config_matches(config,completed,output_dir,font_bundle=None):
    from studio.story_completion import VERSION,matches
    original_font=None
    if 'captions.json' in completed['files']:
        original_font=(_read_json(output_dir/'captions.json').get('imported_font') or {}).get('bundle_identity')
    if completed.get('identity_version')==VERSION:
        names=[completed.get('config_file')]
    else:
        names=['config.json','production.json']
    last=None
    for name in names:
        if not isinstance(name,str) or Path(name).name!=name or name not in completed['files']:continue
        try:
            raw=_read_json(output_dir/name)
            if name=='config.json':raw=raw['config']
            return matches(config,completed,raw,font_bundle,original_font_identity=original_font)
        except (KeyError,ValueError) as exc:last=exc
    raise ValueError('Нет неизменной конфигурации, связанной с готовым результатом; автоматическая генерация заблокирована.') from last


def _restore_completed_story(config, output_dir, ctx):
    from studio.media import verify_video
    path = output_dir/"completion.json"
    if not path.is_file():
        return None
    try:
        completed = _read_json(path)
        for filename, digest in completed["files"].items():
            ctx.check_cancel()
            if Path(filename).name != filename or _file_hash(output_dir/filename) != digest:
                raise ValueError("checksum")
        if "output.mp4" not in completed["files"]:
            raise ValueError("missing output")
        if not _completed_story_config_matches(config,completed,output_dir,getattr(ctx,'_subtitle_font_bundle',None)):
            return None
        verify_video(output_dir/"output.mp4", ctx=ctx)
    except (OSError, KeyError, ValueError) as exc:
        raise ValueError("Готовый результат не прошёл проверку сохранённых файлов. Повторная генерация и новая оплата не запускаются; восстановите файлы или создайте новую версию проекта.") from exc
    ctx.progress(1, "done", "Готовый результат восстановлен и декодирован без новых запросов")
    return {**completed["result"], "completed_result_reused":True, "paid_api_calls":0,
            "warnings":[*completed["result"].get("warnings",[]), "Восстановлен проверенный готовый результат; новая генерация не выполнялась, смета относится к исходному запуску."]}


def run_story(config: StoryConfig, output_dir: Path, ctx) -> dict:
    from studio.story_cache_dependencies import Capture
    capture=Capture(ctx.data_dir)
    capture.__enter__()
    try:
        output_dir = Path(output_dir)
        ctx.check_cancel()
        from studio.creative_policies import assert_effective_snapshot, resolve_creative
        from studio.runtime import atomic_json
        assert_effective_snapshot(config)
        effective = config if config.creative_selection.snapshot else resolve_creative(config)
        output_dir.mkdir(parents=True, exist_ok=True)
        from .factual_spoken import check_preparation_binding
        check_preparation_binding(config,ctx)
        from studio.story_world_lineage import KEY,validate_job_lineage
        if (getattr(ctx,"execution_context",{}) or {}).get(KEY):validate_job_lineage(config,ctx)
        from studio.story_font_lineage import prepare_story_font
        ctx._subtitle_font_bundle=prepare_story_font(config,ctx)
        restored = _restore_completed_story(config, output_dir, ctx)
        if restored is not None:
            return restored
        # A schema upgrade must not overwrite a hashed historical profile
        # before the original completed result has been checked and reused.
        atomic_json(output_dir/'creative-profile.json', effective.creative_selection.snapshot.model_dump(mode='json'))
        result = _run_story_impl(config, output_dir, ctx)
        if (getattr(ctx,"execution_context",{}) or {}).get(KEY):validate_job_lineage(config,ctx)
        if 'creative-profile.json' not in result['files']: result['files'].append('creative-profile.json')
        from studio.runtime import atomic_json
        atomic_json(output_dir/'cache-inputs.json',capture.document())
        result['files'].append('cache-inputs.json')
        from studio.story_completion import VERSION
        # Bind the original requested recipe, before world extraction/effective
        # configuration, independently of mutable worker config/production files.
        snapshot=config.model_dump(mode='json')
        raw=(json.dumps(snapshot,ensure_ascii=False,indent=2,allow_nan=False)+'\n').encode('utf-8')
        config_file='completion-config-'+hashlib.sha256(raw).hexdigest()+'.json'
        if (output_dir/config_file).exists():
            if (output_dir/config_file).read_bytes()!=raw:raise ValueError('Неизменная конфигурация completion повреждена.')
        else:atomic_json(output_dir/config_file,snapshot)
        result['files'].append(config_file)
        files = {name:_file_hash(output_dir/name) for name in result["files"] if name not in {"completion.json", "failure.json"}}
        atomic_json(output_dir/"completion.json", {"identity_version":VERSION,"config_file":config_file,
            "font_bundle_identity":getattr(getattr(ctx,'_subtitle_font_bundle',None),'identity',None),
            "identity":_completed_story_identity(config,getattr(ctx,'_subtitle_font_bundle',None)), "files":files, "result":result})
        return result
    except Exception as exc:
        from studio.runtime import atomic_json, redact, Paused
        Path(output_dir).mkdir(parents=True, exist_ok=True)
        atomic_json(Path(output_dir)/"failure.json", {"status":"paused" if isinstance(exc,Paused) else "incomplete", "error":redact(str(exc)), "cache_preserved":True, "paid_retry_automatic":False})
        raise
    finally:
        capture.__exit__(None,None,None)
        text_client = getattr(ctx, "_story_text_client", None)
        if text_client is not None:
            text_client.close()
            delattr(ctx, "_story_text_client")
        client = getattr(ctx, "_story_provider_client", None)
        if client is not None:
            client.close()
            delattr(ctx, "_story_provider_client")


def prepare_packaging_text(config,narration,headings,ctx,text_client,text_identity):
    """Content before voice; measured chapter times are attached by the renderer."""
    from studio.language_profiles import resolve_languages
    languages=resolve_languages(config.language_profile,config.language)
    packaging_metadata={"title":config.title,"description":narration[:4500],"tags":["Felinema",languages["voice_locale"]],
                        "chapters":[{"title":heading} for heading in headings]}
    if config.resolved_text_provider() != "local_rules":
        written = _cached_stage(config,ctx,"metadata",{**text_identity,"language":languages["voice_locale"],"narration":narration},lambda:_llm_json(text_client.generate_text(
            "Return JSON {title:string,description:string,tags:[string]} grounded ONLY in the provided narrated story. "
            "Do not add facts or events. Do not call it verified news. Language=" + languages["voice_locale"] + ". Story=" + narration,
            config.text_model, stage="metadata")))
        if any(not isinstance(written.get(key), str) or not written[key].strip() for key in ("title", "description")):
            raise ValueError("Модель вернула неполные метаданные.")
        if not isinstance(written.get("tags"), list) or any(not isinstance(tag, str) for tag in written["tags"]):
            raise ValueError("Модель вернула некорректные теги.")
        packaging_metadata.update(title=written["title"][:100], description=written["description"][:4500], tags=written["tags"][:20])
    if ctx.execution_context.get('factual_review'):
        # Review precisely the export-safe words that reconciliation preserves.
        from .metadata import clean_tags
        packaging_metadata['title']=re.sub(r'[<>\x00-\x1f]','',packaging_metadata['title']).strip()[:100] or 'Felinema'
        packaging_metadata['description']=packaging_metadata['description'].strip()
        packaging_metadata['tags']=clean_tags(packaging_metadata['tags'])
    return packaging_metadata


def _run_story_impl(config: StoryConfig, output_dir: Path, ctx) -> dict:
    from studio.runtime import atomic_json, ffmpeg
    from studio.media import probe, verify_video
    from .illustrations import render_illustration
    from .local_animation import procedural_animation, generate_local_animation

    config = config.model_copy(deep=True)
    from studio.story_world import effective_world_config, apply_world_scenes, mark_world_conditioning
    config = effective_world_config(config)
    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    ctx.check_cancel()
    from .factual_spoken import check_preparation_binding
    check_preparation_binding(config,ctx)
    from studio.visual_references import resolve_visual_references, references_for_scene
    _pause(ctx)
    resolved_references = resolve_visual_references(config, ctx)
    resolved_references = mark_world_conditioning(config, resolved_references)
    from studio.story_reference_profiles import compile_story_reference_directives, narrative_guidance, apply_scene_directives
    resolved_profiles = compile_story_reference_directives(config, ctx.data_dir)
    atomic_json(output_dir/"reference-profiles.json", {"profiles":resolved_profiles,"source_media_inserted":False})
    resolved_block_media = _resolve_block_media(config, ctx)
    from studio.story_audio import resolve_story_music
    resolved_music = resolve_story_music(config.audio, ctx)
    from studio.story_visual_review import visual_review_report
    visual_review=visual_review_report(config,ctx.data_dir)
    atomic_json(output_dir/'visual-review.json',visual_review)
    if visual_review['errors']:
        raise ValueError(' '.join(visual_review['errors']))
    try:
        known_inputs=_known_speech_inputs(config)
        if known_inputs is not None:
            atomic_json(output_dir/"narration-inputs.json",{"segments":known_inputs})
    except ValueError:
        pass  # preflight below reports the invalid source, without a model call.
    atomic_json(output_dir/"visual-references.json", {"bindings":[{key:value for key,value in ref.items() if key != "path"} for ref in resolved_references], "conditioning_only":True,"character_identity_verified":False})
    font_bundle=getattr(ctx,'_subtitle_font_bundle',None)
    custom_font_dir=font_bundle.directory if font_bundle else None
    preflight = preflight_story(config, data_dir=ctx.data_dir)
    atomic_json(output_dir / "estimate.json", preflight["estimate"])
    if not preflight["ok"]:
        raise ValueError(" ".join(preflight["errors"]))
    atomic_json(output_dir / "production.json", config.model_dump())
    cache = Path(ctx.data_dir) / "cache" / "story"
    cache.mkdir(parents=True, exist_ok=True)
    cached_only = config.generation_policy == "cache_only"
    client = None
    if not cached_only and preflight["estimate"]["requires_keys"]:
        from studio.providers import ProviderClient
        client = ProviderClient(Path(ctx.data_dir), ctx.job_id, config.max_video_budget_usd, approved=config.paid_generation_approved, ctx=ctx)
        ctx._story_provider_client = client
    ctx.progress(.02, "script", "Подготовка сценария без изменения исходных слов")
    text_client = _LocalTextClient(config,ctx) if not cached_only and config.resolved_text_provider()=="local_model" else client
    if not cached_only and config.resolved_text_provider() == "gemini":
        from .gemini import GeminiTextClient
        text_client = GeminiTextClient(config.gemini, ctx, budget_usd=config.max_video_budget_usd, paid_approved=config.paid_generation_approved)
        ctx._story_text_client = text_client
    if not cached_only and config.resolved_text_provider() == "openai":
        from .openai_text import OpenAITextClient
        text_client = OpenAITextClient(config.openai_text,ctx,budget_usd=config.max_video_budget_usd,paid_approved=config.paid_generation_approved,provider_client=client)
        ctx._story_text_client = text_client
    paid_client_active = not cached_only and (bool(client) or config.image_provider == "openai" or config.resolved_text_provider() == "openai" or (config.resolved_text_provider() == "gemini" and config.gemini.billing_tier == "paid"))
    from studio.language_profiles import resolve_languages, localize_narration, localize_subtitles, localize_packaging, needs_translation
    languages=resolve_languages(config.language_profile,config.language)
    source_config=config.model_copy(update={"language":languages["script_language"]})
    voice_config=config.model_copy(update={"language":languages["voice_locale"]})
    reference_narrative = narrative_guidance(resolved_profiles)
    if reference_narrative:
        source_config = source_config.model_copy(deep=True)
        source_config.style_profile["approved_reference_narrative"] = reference_narrative
    narration, scenes = _prepare_script(source_config, output_dir, ctx, text_client)
    from studio.story_world_extraction import run_extraction
    config = run_extraction(config,narration,scenes,output_dir,ctx,text_client)
    # Extracted cards cannot introduce reference assets; preserved authored
    # references still undergo the ordinary source and pricing checks.
    if config.world_extraction.mode!='off':
        config=effective_world_config(config)
        resolved_references=mark_world_conditioning(config,resolve_visual_references(config,ctx))
        checked=preflight_story(config,data_dir=ctx.data_dir)
        if not checked['ok']:raise ValueError(' '.join(checked['errors']))
        atomic_json(output_dir/'world-compiled-config.json',config.model_dump(mode='json'))
    apply_scene_directives(scenes, resolved_profiles)
    world_report = apply_world_scenes(config, scenes)
    atomic_json(output_dir/'world-state.json', world_report)
    for scene in scenes:
        scene["source_narration"] = scene["narration"]
    speech_segments = _speech_inputs(config,scenes)
    translation_cache=lambda stage,identity,generate:_cached_stage(config,ctx,stage,identity,generate)
    atomic_json(output_dir/"narration-inputs.json",{"segments":speech_segments})
    speech_segments,narration_translation=localize_narration(config,speech_segments,cache_stage=translation_cache,client=text_client)
    localized_hook_text=next((item["text"] for item in speech_segments if item["kind"]=="hook"),None)
    for scene in scenes:
        scene["speech_segments"] = [item for item in speech_segments if item["block_id"] == scene["block_id"]]
        scene["narration"] = "\n\n".join(item["text"] for item in scene["speech_segments"])
    if config.audio.commentary or needs_translation(languages["script_language"],languages["voice_locale"]) or config.translations.narration.segments:
        narration = "\n\n".join(scene["narration"] for scene in scenes)
    narration_translation.update(narration_track_text=narration,
        hook={"text":localized_hook_text,"spoken":bool(localized_hook_text and config.hook.voice_provider!="none")})
    narration_translation["spoken_text"]=(localized_hook_text+"\n\n" if localized_hook_text and config.hook.voice_provider!="none" else "")+narration
    atomic_json(output_dir/"narration-translation.json",narration_translation)
    text_identity = {"provider":config.resolved_text_provider(), "model":_prepared_script_identity(config)["model"],
                     "endpoint":config.local_text_endpoint if config.resolved_text_provider()=="local_model" else None}
    originality=None
    if config.channel_id and config.episode_id:
        from .courses import reserve_story_plot
        originality_identity={**text_identity,"episode":config.episode_id,"channel":config.channel_id,"title":config.title,"narration":narration}
        if config.generation_policy=="cache_only":
            stage="originality-v2" if (Path(ctx.data_dir)/"cache"/"story"/"stages"/"originality-v2"/_hash(originality_identity)/"manifest.json").exists() else "originality"
            originality=_cached_stage(config,ctx,stage,originality_identity,lambda:None)
            originality={**originality,"approval_scope":"historical_assembly_only_no_new_owned_reservation"}
        else:
            # A cached JSON file is evidence, not authority to skip the owned
            # episode/source reservation. Existing accepted sources return free.
            originality=reserve_story_plot(ctx.data_dir,config.episode_id,config.channel_id,config.title,narration,ctx=ctx,config=config)
            _cached_stage(config,ctx,"originality-v2",originality_identity,lambda:originality)
        atomic_json(output_dir/"originality.json",originality)
    from studio.pronunciation import voice_pronunciation
    # Validate every final translated segment before the first paid voice.
    pronunciation_reports=[{"id":item["id"],**voice_pronunciation(voice_config,item["text"])} for item in speech_segments]
    atomic_json(output_dir/"pronunciation.json",{"dictionary":config.pronunciation.model_dump() if config.pronunciation else None,"segments":pronunciation_reports})
    prepared_factual_hook=None;spoken_review=None
    if ctx.execution_context.get('factual_review'):
        if config.hook.mode!="off":
            from studio.hooks import generate_hook_events
            evidence=[{"id":scene["id"],"text":scene["narration"],"start":index*config.clip_seconds,
                       "end":(index+1)*config.clip_seconds,"scene_id":scene["id"],"source":"prepared_full_spoken_text",
                       "is_spoiler":index==len(scenes)-1} for index,scene in enumerate(scenes)]
            effective_hook=config.hook.model_copy(update={"text":localized_hook_text}) if localized_hook_text is not None else config.hook
            effective_hook=effective_hook.model_copy(update={"budget_usd":min(effective_hook.budget_usd,config.max_video_budget_usd)})
            identity={"hook":effective_hook.model_dump(exclude={"approved","budget_usd","request_estimate"}),"language":languages["voice_locale"],"evidence":evidence,"phase":"factual_prevoice_v1"}
            prepared_factual_hook=_cached_stage(config,ctx,"hook",identity,lambda:generate_hook_events(effective_hook,evidence,ctx,language=languages["voice_locale"]))
            prepared_factual_hook["timing_basis"]="planned before speech; selected text fixed before voice; display duration is explicit"
            if not any(item['kind']=='hook' for item in speech_segments) and prepared_factual_hook['selected']['text']:
                speech_segments.insert(0,{"id":"hook","block_id":None,"kind":"hook","text":prepared_factual_hook['selected']['text'],"origin":"selected_hook"})
        from .factual_spoken import review_spoken, prepare_display
        display_segments,packaging_record=prepare_display(config,scenes,speech_segments,prepared_factual_hook,ctx,text_client,text_identity,translation_cache)
        spoken_review=review_spoken(config,speech_segments,ctx,output_dir,hook_manifest=prepared_factual_hook,display_segments=display_segments,packaging_record=packaging_record)
        narration_translation.update(final_synthesis_text=spoken_review['spoken_text'],final_synthesis_sha256=spoken_review['spoken_sha256'],
                                     hook={'text':prepared_factual_hook['selected']['text'] if prepared_factual_hook else None,'spoken':bool(prepared_factual_hook and config.hook.voice_provider!='none')})
        atomic_json(output_dir/'narration-translation.json',narration_translation)
    voices, audio_hits, image_hits, motion_hits = [], 0, 0, 0
    for index, scene in enumerate(scenes):
        _pause(ctx)
        ctx.check_cancel()
        revision=None
        if scene.get("voice_revision"):
            revision={"block_id":scene["block_id"],"version":scene["voice_revision"],"scope":scene["voice_revision_scope"]}
            if config.channel_id:revision["channel_id"]=config.channel_id
            if config.episode_id:revision["episode_id"]=config.episode_id
        pieces=[];relative=0
        for speech in scene["speech_segments"]:
            identity={"v": ENGINE_VERSION, "text": speech["text"], "voice": config.voice,
                      "tts": config.tts_provider, "tts_model":config.tts_model, "speed": config.speech_speed, "language": voice_config.language}
            from studio.pronunciation import pronunciation_identity
            identity.update(pronunciation_identity(voice_config, speech["text"]))
            if revision:identity["request_revision"]=revision
            key=_hash(identity)
            piece=_voice(speech["text"],voice_config,cache/"voice"/key,ctx,client,request_revision=revision)
            if spoken_review:
                approved=next(row for row in spoken_review['input']['segments'] if row['id']==speech['id'])
                if piece['synthesis_sha256']!=approved['synthesis_sha256']:
                    raise ValueError('Actual voice input changed after factual review; output cannot be completed')
            piece["cache_key"]=key
            speech.update(source_text=speech.get("source_text",speech["text"]), start=relative, end=relative+piece["duration"],
                          voice={"source":str(piece["path"]),"sha256":_file_hash(piece["path"]),"cache_key":key,"measured_seconds":piece["duration"],"pronunciation":piece["pronunciation"]})
            relative+=piece["duration"];pieces.append(piece)
        audio=pieces[0].copy()
        if len(pieces)>1:
            composed=output_dir/f"block-voice-{index+1:03d}.wav"
            _concat_wav([piece["path"] for piece in pieces],composed)
            joined=[];at=0
            for piece in pieces:
                joined.extend([{**cue,"start":cue["start"]+at,"end":cue["end"]+at,
                                "words":[{**word,"start":word["start"]+at,"end":word["end"]+at} for word in cue.get("words",[])]} for cue in piece["cues"]])
                at+=piece["duration"]
            audio.update(path=composed,duration=relative,cues=joined,cached=all(piece["cached"] for piece in pieces),cache_key=_hash([piece["cache_key"] for piece in pieces]))
        audio_hits += int(audio["cached"])
        audio["original_duration"] = audio["duration"]
        voices.append(audio)
        ctx.progress(.04 + .20 * (index+1) / len(scenes), "voice", f"Озвучено сцен: {index+1}/{len(scenes)}")
    raw_duration = sum(audio["duration"] for audio in voices)
    _validate_generated_duration(config, raw_duration)
    desired_durations = _block_durations(config, scenes, voices)
    for index, (audio, desired_seconds) in enumerate(zip(voices, desired_durations)):
        if abs(audio["duration"]-desired_seconds) < .5/48000:
            continue
        ctx.check_cancel()
        adjusted = output_dir / f"voice-{index+1:03d}.wav"
        desired_samples = round(desired_seconds*48000)
        ratio = audio["duration"]/desired_seconds
        # Never trim speech to force a target. Find a complete atempo output at
        # or just below the target, then pad less than one video frame.
        for attempt in range(8):
            if not config.min_speech_tempo-1e-8 <= ratio <= config.max_speech_tempo+1e-8:
                raise ValueError("Выравнивание потребовало превышения разрешённых границ темпа. Полная озвучка сохранена; увеличьте допуск длительности.")
            ctx.run([ffmpeg(), "-nostdin", "-v", "error", "-y", "-i", str(audio["path"]), "-af", f"atempo={ratio:.12f}",
                     "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(adjusted)], timeout=600)
            with wave.open(str(adjusted), "rb") as wav:
                actual_samples = wav.getnframes()
                params = wav.getparams(); pcm = wav.readframes(actual_samples)
            difference = actual_samples-desired_samples
            if -max(1, round(48000/config.fps)) <= difference <= 0:
                break
            ratio *= actual_samples/max(1, desired_samples-round(48000/config.fps/4))
        if not -max(1, round(48000/config.fps)) <= difference <= 0:
            raise ValueError("Не удалось выровнять полный голос с кадровой точностью. Озвучка сохранена; выберите автоматическую длительность.")
        with wave.open(str(adjusted), "wb") as wav:
            wav.setparams(params); wav.writeframes(pcm)
            wav.writeframes(b"\0"*((desired_samples-actual_samples)*params.nchannels*params.sampwidth))
        timing_scale = (actual_samples/48000)/audio["duration"]
        audio["cues"] = [{**cue, "start": cue["start"]*timing_scale, "end": cue["end"]*timing_scale, "words":[{**w,"start":w["start"]*timing_scale,"end":w["end"]*timing_scale} for w in cue.get("words",[])]} for cue in audio["cues"]]
        # The final caption may cover the tiny explicit padding; measured word
        # anchors keep their actual speech endpoint.
        if audio["cues"]:
            audio["cues"][-1]["end"] = desired_seconds
        audio.update(path=adjusted, duration=desired_seconds, tempo_ratio=ratio, padding_seconds=(desired_samples-actual_samples)/48000)
        for speech in scenes[index]["speech_segments"]:
            speech["start"]*=timing_scale;speech["end"]*=timing_scale
    _concat_wav([audio["path"] for audio in voices], output_dir / "narration.wav")
    total_duration = sum(audio["duration"] for audio in voices)
    actual_estimate = estimate_story(config, data_dir=ctx.data_dir, actual_seconds=total_duration, actual_characters=sum(len(voice_pronunciation(voice_config,item["text"])["synthesis_text"]) for scene in scenes for item in scene["speech_segments"]), actual_scenes=len(scenes),
                                     actual_scene_durations=[audio["duration"] for audio in voices])
    atomic_json(output_dir / "story_budget.json", {**actual_estimate, "reserved_usd": 0 if not paid_client_active else None,
                "confirmed_spent_usd": 0 if not paid_client_active else None, "note": "Zero paid API calls only when all selected stages are local/free. Otherwise see durable provider journals; estimate is not a bill."})
    if not cached_only and actual_estimate["total"] > config.max_video_budget_usd:
        raise ValueError("После измерения голоса оценка превышает бюджет. Озвучка сохранена.")
    cues, offset, plan_scenes = [], 0.0, []
    for scene, audio in zip(scenes, voices):
        scene["speech_segments"]=[{**speech,"start":speech["start"]+offset,"end":speech["end"]+offset} for speech in scene["speech_segments"]]
        cues.extend([{**cue, "start": cue["start"]+offset, "end": cue["end"]+offset, "block_id":scene["block_id"], "words":[{**w,"start":w["start"]+offset,"end":w["end"]+offset} for w in cue.get("words",[])]} for cue in audio["cues"]])
        plan_scenes.append({**scene, "start": offset, "end": offset+audio["duration"], "duration": audio["duration"], "voice": {"cache_key":audio["cache_key"], "source":str(audio["path"]), "sha256":_file_hash(audio["path"]), "measured_seconds":audio["original_duration"], "render_seconds":audio["duration"], "tempo_ratio":audio.get("tempo_ratio",1), "padding_seconds":audio.get("padding_seconds",0),"request_revision":audio.get("request_revision")}})
        offset += audio["duration"]
    if config.subtitle_cues is not None:
        cues = config.subtitle_cues
    validate_cues(cues, narration, total_duration)
    atomic_json(output_dir/"spoken-cues.json",{"cues":cues,"language":languages["voice_locale"],"text_source":"full_spoken_narration"})
    hook_manifest=prepared_factual_hook;hook_voice=None
    if config.hook.mode!="off":
        from studio.hooks import generate_hook_events
        evidence=[{"id":scene["id"],"text":scene["narration"],"start":scene["start"],"end":scene["end"],"scene_id":scene["id"],"source":"script","is_spoiler":i==len(plan_scenes)-1} for i,scene in enumerate(plan_scenes)]
        if hook_manifest is not None:
            pass  # Factual pre-voice selection was already reviewed; do not regenerate it.
        elif config.hook.executor in {"local_model","api","hybrid"} and config.hook.mode != "manual" and not (config.hook.candidates and config.hook.selected_id):
            hook_manifest=_cached_stage(config,ctx,"hook",{"hook":config.hook.model_dump(exclude={"approved","budget_usd","request_estimate"}),"language":languages["voice_locale"],"evidence":evidence},lambda:generate_hook_events(config.hook,evidence,ctx,language=languages["voice_locale"]))
        else:
            effective_hook=config.hook.model_copy(update={"text":localized_hook_text}) if localized_hook_text is not None else config.hook
            hook_manifest=generate_hook_events(effective_hook,evidence,ctx,language=languages["voice_locale"])
        if localized_hook_text is not None:hook_manifest["source_text"]=config.hook.text
        if config.hook.voice_provider!="none" and hook_manifest["selected"]["text"]:
            hook_voice_config=voice_config.model_copy(deep=True)
            if config.hook.voice_provider=="local": hook_voice_config.tts_provider="local";hook_voice_config.voice=config.hook.voice_id or languages["voice_locale"]
            elif config.hook.voice_id: hook_voice_config.voice=config.hook.voice_id
            hook_key=_hash({"hook_text":hook_manifest["selected"]["text"],"provider":hook_voice_config.tts_provider,"voice":hook_voice_config.voice,"model":hook_voice_config.tts_model,"speed":hook_voice_config.speech_speed,"language":hook_voice_config.language,**pronunciation_identity(hook_voice_config,hook_manifest["selected"]["text"])})
            hook_voice=_voice(hook_manifest["selected"]["text"],hook_voice_config,cache/"hook-voice"/hook_key,ctx,client)
            if spoken_review:
                approved=next(row for row in spoken_review['input']['segments'] if row['id']=='hook')
                if hook_voice['synthesis_sha256']!=approved['synthesis_sha256']:
                    raise ValueError('Actual hook voice input changed after factual review; output cannot be completed')
            hook_manifest["pronunciation"] = hook_voice["pronunciation"]
            hook_available = round(config.hook.duration*config.fps)/config.fps if config.hook.duration_mode=="extend" else config.hook.duration
            if hook_voice["duration"]>hook_available+.5/48000:
                raise ValueError(f"Голос хука длится {hook_voice['duration']:.3f} с, больше доступных {hook_available:g} с. Увеличьте длительность хука; текст не обрезается.")
        atomic_json(output_dir/"hook.json",hook_manifest)
    translation_inputs=list(cues)
    translation_ids=[f"cue-{index+1:06d}" for index in range(len(cues))]
    has_hook_text=bool(hook_manifest and hook_manifest["selected"]["text"])
    if has_hook_text:
        translation_inputs.append({"start":0,"end":config.hook.duration,"text":hook_manifest["selected"]["text"]})
        translation_ids.append("hook")
    atomic_json(output_dir/"subtitle-inputs.json",{"segments":[{"id":ident,"text":cue["text"]} for ident,cue in zip(translation_ids,translation_inputs)]})
    display,subtitle_translation=localize_subtitles(config,translation_inputs,cache_stage=translation_cache,client=text_client,source_ids=translation_ids)
    if has_hook_text:
        hook_manifest["display_text"]=display[-1]["text"]
        for event in hook_manifest["events"]:event["source_text"]=event["text"];event["text"]=display[-1]["text"]
        display=display[:-1]
        atomic_json(output_dir/"hook.json",hook_manifest)
    cues=display
    if spoken_review:
        from .factual_spoken import verify_display
        actual_caption_rows=[{"id":f"cue-{index+1:06d}","text":cue["text"]} for index,cue in enumerate(cues)]
        if has_hook_text:actual_caption_rows.append({"id":"hook","text":hook_manifest['display_text']})
        verify_display(spoken_review,'caption',actual_caption_rows)
    display_text=" ".join(cue["text"] for cue in cues)
    display_matches_narration=(re.sub(r"\s+","",display_text)==re.sub(r"\s+","",narration)
        if re.search(r"[\u3400-\u9fff\u3040-\u30ff]",narration) else display_text.split()==narration.split())
    atomic_json(output_dir/"subtitle-translation.json",subtitle_translation)
    if config.subtitle_style and config.subtitle_style.selection_mode == "auto":
        from studio.models import Cue
        from studio.subtitle_policy import select_subtitle_style
        selected,decision=select_subtitle_style(config.subtitle_style,[Cue.model_validate({key:value for key,value in cue.items() if key!="block_id"}) for cue in cues],
            *config.output_size(),context=getattr(ctx,"execution_context",None))
        config.subtitle_style=selected
        atomic_json(output_dir/"subtitle-selection.json",decision)
    write_captions(cues, output_dir, config,font_bundle=font_bundle)
    atomic_json(output_dir / "subtitle_cues.json", {"text_source": "narration_script" if display_matches_narration else "source_bound_display_translation", "timing_source": "manual" if config.subtitle_cues is not None else "measured_phrase_audio",
                "word_alignment": all(bool(cue.get("words")) for cue in cues), "cues": cues})
    planned_prefix=round(config.hook.duration*config.fps)/config.fps if hook_manifest and config.hook.duration_mode=="extend" else 0
    planned_final_duration=math.ceil(total_duration*config.fps-1e-9)/config.fps+planned_prefix
    packaging_metadata = {"title": config.title, "description": narration[:4500], "tags": ["Felinema", languages["voice_locale"]],
                "chapters": [{"start": round(s["start"]+planned_prefix, 3), "title": s["heading"]} for s in plan_scenes],
                "contains_synthetic_media": True, "format": "short" if config.orientation != "landscape" and planned_final_duration <=180 else "long",
                "published": False}
    accepted_packaging=spoken_review['input'].get('packaging') if spoken_review else None
    if accepted_packaging:
        prepared=accepted_packaging['content']
        if len(prepared['chapters'])!=len(packaging_metadata['chapters']):
            raise ValueError('Actual measured chapter count differs from accepted factual packaging')
        packaging_metadata.update({key:prepared[key] for key in ('title','description','tags','hashtags')})
        packaging_metadata['chapters']=[{**timed,'title':label['title']} for timed,label in zip(packaging_metadata['chapters'],prepared['chapters'])]
        packaging_metadata.update(language=languages['packaging_language'],audio_language=languages['voice_locale'],metadata_policy=accepted_packaging['policy'])
        packaging_translation=accepted_packaging['translation']|{'final_packaging_policy':accepted_packaging['policy'],
            'publisher':accepted_packaging['publisher'],'final_content_sha256':_hash(prepared)}
        from .factual_spoken import metadata_from_segments
        source_rows=accepted_packaging['translation']['segments']
        source_metadata=metadata_from_segments([{'id':row['source_id'],'text':row['source_text']} for row in source_rows])
        source_metadata['chapters']=[{**source,'start':timed['start']} for source,timed in zip(source_metadata['chapters'],packaging_metadata['chapters'])]
        atomic_json(output_dir/'packaging-inputs.json',{'metadata':source_metadata,'source_languages':{row['source_id']:row['source_language'] for row in source_rows},
            'accepted_content':prepared,'locked_by_factual_review':True,'source':'final-spoken/input.json','timing_source':'measured_voice'})
    else:
        prepared_text=prepare_packaging_text(config,narration,[scene['heading'] for scene in plan_scenes],ctx,text_client,text_identity)
        packaging_metadata.update({key:prepared_text[key] for key in ('title','description','tags')})
        packaging_sources={f"chapter-{i+1:03d}":languages["script_language"] for i in range(len(packaging_metadata["chapters"]))}
        if config.resolved_text_provider()=="local_rules":packaging_sources["title"]=languages["script_language"]
        atomic_json(output_dir/"packaging-inputs.json",{"metadata":packaging_metadata,"source_languages":packaging_sources})
        packaging_metadata,packaging_translation=localize_packaging(config,packaging_metadata,cache_stage=translation_cache,client=text_client,source_languages=packaging_sources)
    if spoken_review:
        from .factual_spoken import verify_display, packaging_segments
        verify_display(spoken_review,'packaging',packaging_segments(packaging_metadata))
    if ctx.execution_context.get('sealed_factual'):
        from studio.story_factual_archives import load_sealed_workflow
        sealed,_=load_sealed_workflow(config,ctx)
        packaging_metadata=sealed.metadata(plan_scenes,packaging_metadata)
        atomic_json(output_dir/'factual-archive-origin.json',{'authentication':'external_history_not_authenticated',
            'sealed_factual':ctx.execution_context['sealed_factual'],'external_history':sealed.external_history,'truth_guarantee':False,
            'current_permission':{'paid_generation':False,'publication':False}})
    if ctx.execution_context.get('story_archive_font'):
        from studio.story_font_lineage import origin_artifact
        atomic_json(output_dir/'font-archive-origin.json',origin_artifact(config,ctx))
    atomic_json(output_dir/"packaging-translation.json",packaging_translation)
    atomic_json(output_dir / "metadata.json", packaging_metadata)
    _write_story_blocks(output_dir,config,{"status":"in_progress", "scenes":plan_scenes})
    width, height = config.output_size()
    from studio.paths import resource_root
    fonts_dir=str(custom_font_dir or resource_root()/"assets"/"fonts").replace("\\","/").replace(":","\\:").replace("'","\\'")
    brand_path=None
    if config.branding.enabled:
        from studio.branding import render_brand_overlay
        brand_path=output_dir/"brand-overlay.png"
        render_brand_overlay((width,height),config.branding,brand_path)
    native_width, native_height = config.native_size()
    target_frames = math.ceil(total_duration * config.fps-1e-9)
    # Resolve all measured edit boundaries before images/I2V are requested.
    # Speech has already been measured in full; this stage never edits its PCM.
    from studio.story_reference_execution import scene_mapping, block_shot_plan, render_shot_plan
    reference_plans = {}
    previous_reference_frame = 0
    for index, timed in enumerate(plan_scenes):
        end = target_frames if index == len(plan_scenes)-1 else round(timed["end"] / total_duration * target_frames)
        if mapping:=scene_mapping(resolved_profiles,timed["block_id"]):
            reference_plans[timed["block_id"]] = block_shot_plan(mapping,timed["block_id"],max(1,end-previous_reference_frame))
        previous_reference_frame = end
    if reference_plans:
        atomic_json(output_dir/"reference-shot-plans.json", {"plans":reference_plans,"narration_sha256":_file_hash(output_dir/"narration.wav"),
                    "voice_changed":False,"authored_blocks_changed":False,"source_media_inserted":False})
    rendered, image_paths, provenance = [], [], []
    local_identity=None
    if config.animation_provider=="local" and any(index in config.animation_indices() and not resolved_block_media.get(scene["block_id"],{}).get("clip") for index,scene in enumerate(scenes)):
        directory=Path(config.local_model_dir)
        weights=[(str(path.relative_to(directory)),path.stat().st_size,path.stat().st_mtime_ns) for path in sorted(directory.rglob("*.safetensors"))]
        identity_path=cache/"local-model-identities"/(_hash(str(directory.resolve()))+".json")
        if weights or not cached_only:
            local_identity=_hash(weights)
            atomic_json(identity_path,{"identity":local_identity,"directory":str(directory.resolve()),"files":len(weights)})
        else:
            try:
                saved_identity=_read_json(identity_path)
                local_identity=saved_identity["identity"]
                if saved_identity["directory"]!=str(directory.resolve()) or not re.fullmatch(r"[0-9a-f]{64}",local_identity):
                    raise ValueError("identity")
            except (OSError,KeyError,ValueError):
                raise ValueError("Сборка только из готовых материалов: отсутствует сохранённая версия локальной I2V-модели для этого пути. Веса и инференс не запускаются.") from None
    previous_frame = 0
    for index, (scene, audio, timed) in enumerate(zip(scenes, voices, plan_scenes)):
        _pause(ctx)
        ctx.check_cancel()
        scene_id = scene["id"]
        imported=resolved_block_media.get(scene["block_id"],{})
        imported_clip=imported.get("clip")
        base_image_seed=scene.get("image_seed") if scene.get("image_seed") is not None else (config.seed+index)%2147483648
        base_motion_seed=scene.get("motion_seed") if scene.get("motion_seed") is not None else (config.seed+index*1000)%2147483648
        image_seed=(base_image_seed+int(scene.get("image_revision",0))*1000003)%2147483648
        motion_seed=(base_motion_seed+int(scene.get("motion_revision",0))*1000033)%2147483648
        timed["image_seed"],timed["motion_seed"]=base_image_seed,base_motion_seed
        timed["image_generation_seed"],timed["motion_generation_seed"]=image_seed,motion_seed
        scene_refs = references_for_scene(resolved_references, scene["block_id"], config.character_lock)
        visual_prompt = scene["visual_prompt"] + scene_refs["prompt"]
        image_params = {"v": ENGINE_VERSION, "provider": config.image_provider, "model": config.image_model,
                        "prompt": visual_prompt, "seed": image_seed, "size": config.image_size()}
        if scene.get("image_revision"):
            image_params["revision"]=scene["image_revision"]
            image_params["base_seed"]=base_image_seed
        if config.image_provider == "openai":
            image_params["model"] = config.openai_image.model
            image_params["openai_image"] = {key:getattr(config.openai_image,key) for key in ("model","quality","background","output_format")}
        if scene_refs["identity"]:
            image_params["visual_references"] = scene_refs["identity"]
        timed["visual_references"] = scene_refs["identity"]
        asset_path = None
        if imported.get("image"):
            asset_path=imported["image"]["path"]
            image_params["asset_hash"] = _file_hash(asset_path)
            if scene.get("image_asset_id"):
                image_params={"v":ENGINE_VERSION,"provider":"assets","asset_hash":imported["image"]["sha256"]}
        elif imported_clip:
            image_params={"v":ENGINE_VERSION,"provider":"clip_first_frame","clip_hash":imported_clip["sha256"]}
        elif config.image_provider=="local":
            from studio.local_images import local_image_identity
            image_params["model"]="local_diffusers"
            image_params["local_image"]=local_image_identity(config.local_image)
        image_dir = cache / "image" / _hash(image_params)
        image_dir.mkdir(parents=True, exist_ok=True)
        image_name = "image." + (config.openai_image.output_format if config.image_provider == "openai" and not asset_path and not imported_clip else "png")
        image_path = image_dir / image_name
        with _artifact_lock(image_dir/".lock", ctx):
            image_cached = _cached(image_dir, [image_name])
            image_hits += int(bool(image_cached))
            image_actual = (image_cached or {}).get("actual_provider")
            if not image_cached:
                if config.image_provider in {"fal","openai"} and not (asset_path or imported_clip) and (image_dir/"manifest.json").is_file():
                    raise ValueError(f"{scene_id}: оплаченная картинка повреждена; автоматическая повторная оплата запрещена.")
                temporary = image_dir / ("image.partial."+image_path.suffix.lstrip("."))
                if asset_path:
                    with Image.open(asset_path) as supplied:
                        supplied.convert("RGB").save(temporary)
                    image_actual={"provider":"user_image","ai_generated":False,"asset_id":imported["image"]["asset_id"]}
                elif imported_clip:
                    ctx.run([ffmpeg(),"-nostdin","-v","error","-y","-i",str(imported_clip["path"]),"-frames:v","1",str(temporary)],timeout=120)
                    image_actual={"provider":"user_clip_frame","ai_generated":False,"asset_id":imported_clip["asset_id"]}
                else:
                    _require_generation(config, f"изображение {scene_id} ({image_dir.name[:12]})", ctx)
                    if config.image_provider == "demo":
                        render_illustration(scene["visual_prompt"], scene["narration"], temporary, config.image_size(), image_seed)
                        from studio.story_reference_profiles import apply_demo_palette
                        image_actual = apply_demo_palette(temporary, scene.get("reference_palette", []))
                    elif config.image_provider == "openai":
                        from studio.openai_images import generate_openai_image
                        image_request_id=scene_id+f"-image-v{scene['image_revision']}" if scene.get("image_revision") else scene_id
                        image_actual = generate_openai_image(config.openai_image,visual_prompt,temporary,ctx,width=config.image_size()[0],height=config.image_size()[1],references=scene_refs["paths"],budget_usd=config.max_video_budget_usd,paid_approved=config.paid_generation_approved,scene_id=image_request_id)
                    elif config.image_provider == "local":
                        from studio.local_images import generate_local_image
                        image_actual=generate_local_image(config.local_image,visual_prompt,temporary,ctx,width=config.image_size()[0],height=config.image_size()[1],
                            seed=image_seed,scene_id=scene_id,references=scene_refs["paths"] or None)
                    else:
                        image_actual = client.generate_image(visual_prompt, config.image_model, *config.image_size(), temporary, seed=image_seed, scene_id=scene_id, references=scene_refs["paths"] or None)
                with Image.open(temporary) as checked:
                    checked.verify()
                ctx.check_cancel()
                os.replace(temporary, image_path)
                if image_actual:
                    image_actual = {**image_actual,"path":str(image_path)}
                _cache_manifest(image_dir, [image_name], {**image_params,"actual_provider":image_actual})
        image_paths.append(image_path)
        timed["image"] = {"path":str(image_path), "sha256":_file_hash(image_path), **probe(image_path), "cache_key":image_dir.name, "source_provider":"asset" if asset_path or imported_clip else config.image_provider, "actual_provider":image_actual,"source_quality":"original_cached_image","reference_conditioning_applied":bool(scene_refs["identity"]) and not bool(asset_path or imported_clip)}
        timed["requested_motion_mode"] = "asset" if imported_clip else config.animation_provider if index in config.animation_indices() else "camera"
        timed["motion_validation_status"] = "pending"
        timed["clips"] = []
        _write_story_blocks(output_dir,config,{"status":"in_progress", "scenes":plan_scenes})
        ctx.progress(.25 + .50 * index/len(scenes), "images", f"Сцена {index+1}/{len(scenes)}: изображение готово")
        scene_provider = timed["requested_motion_mode"]
        shot_width,shot_height = config.image_size() if scene_provider=="camera" else (native_width,native_height)
        shot_count = 0 if scene_provider == "camera" else 1 if imported_clip or config.animation_mode == "loop" else math.ceil(audio["duration"] / config.clip_seconds)
        clips = []
        for shot in range(shot_count):
            ctx.check_cancel()
            motion_params = {"v": ENGINE_VERSION, "image": _file_hash(image_path), "prompt": scene["motion_prompt"],
                             "provider": scene_provider, "model": config.animation_model, "device":config.local_device, "local_model_identity":local_identity,
                             "resolution": f"{shot_width}x{shot_height}" if scene_provider=="camera" else config.animation_resolution, "size": (shot_width,shot_height),
                             "seconds": config.clip_seconds, "seed": (motion_seed+shot)%2147483648}
            if scene.get("motion_revision"):
                motion_params["revision"]=scene["motion_revision"]
                motion_params["base_seed"]=base_motion_seed
            if imported_clip:
                motion_params={"v":ENGINE_VERSION,"provider":"asset","asset_hash":imported_clip["sha256"],"seed":motion_seed}
            motion_dir = _motion_cache_directory(cache/'motion',motion_params)
            motion_dir.mkdir(parents=True, exist_ok=True)
            motion_path = motion_dir / "motion.mp4"
            with _artifact_lock(motion_dir/".lock", ctx):
                motion_cached = _cached(motion_dir, ["motion.mp4"])
                motion_hits += int(bool(motion_cached))
                if not motion_cached and scene_provider == "fal" and (motion_dir/"manifest.json").is_file():
                    raise ValueError(f"{scene_id}: сохранённый оплаченный клип повреждён; автоматическая повторная оплата запрещена. Восстановите исходник или явно создайте новую версию.")
                if not motion_cached:
                    if not imported_clip:
                        _require_generation(config, f"анимация {scene_id}, клип {shot+1} ({motion_dir.name[:12]})", ctx)
                    if imported_clip:
                        shutil.copy2(imported_clip["path"],motion_path)
                        actual_provider={"provider":"user_clip","ai_generated":False,"asset_id":imported_clip["asset_id"],"source_sha256":imported_clip["sha256"]}
                    elif scene_provider == "camera":
                        from .local_animation import camera_animation
                        actual_provider = camera_animation(image_path,motion_path,width=shot_width,height=shot_height,seconds=config.clip_seconds,seed=motion_params["seed"],ctx=ctx)
                    elif scene_provider == "demo":
                        actual_provider = procedural_animation(image_path, motion_path, width=native_width, height=native_height,
                                                seconds=config.clip_seconds, seed=motion_params["seed"], ctx=ctx)
                    elif scene_provider == "local":
                        actual_provider = generate_local_animation(image_path, scene["motion_prompt"], motion_path, python=config.local_python,
                            model_dir=config.local_model_dir, device=config.local_device, width=native_width, height=native_height,
                            seconds=config.clip_seconds, seed=motion_params["seed"], ctx=ctx)
                    else:
                        actual_provider = client.generate_animation(image_path, scene["motion_prompt"], config.animation_model,
                            config.animation_resolution, config.clip_seconds, motion_path, seed=motion_params["seed"], scene_id=f"{scene_id}-{shot}")
                    _cache_manifest(motion_dir, ["motion.mp4"], {**motion_params, "actual_provider": actual_provider})
                else:
                    actual_provider = motion_cached["actual_provider"]
                # Cached provider success is insufficient: decode every selected
                # scene again and ensure it still satisfies requested I2V mode.
                metadata = verify_video(motion_path, ctx=ctx)
                if scene_provider != "asset" and metadata["duration"] < config.clip_seconds-.1:
                    raise ValueError(f"{scene_id}: анимация короче запроса; статичные кадры не подставляются.")
                motion_check = {"status":"user_clip_unreviewed" if scene_provider == "asset" else "explicit_camera" if scene_provider == "camera" else "procedural_demo", "visual_reviewed":False}
                if scene_provider in {"local", "fal"}:
                    from .motion_validation import inspect_local_motion
                    motion_check = inspect_local_motion(motion_path)
                    actual_ai = actual_provider.get("ai_generated") or actual_provider.get("provider") in {"fal", "local_ltx"}
                    if not actual_ai:
                        motion_check = {"status":"rejected", "reason":"Исполнитель не подтверждает запрошенный I2V; подмена камерой запрещена.", "visual_reviewed":False}
                timed["motion_validation_status"] = motion_check["status"]
                clip_report = {"path":str(motion_path), "sha256":_file_hash(motion_path), "metadata":metadata,
                               "actual_provider":actual_provider, "requested_motion_mode":scene_provider,
                               "motion_check":motion_check, "cache_key":motion_dir.name, "cached":bool(motion_cached)}
                timed["clips"].append(clip_report)
                _write_story_blocks(output_dir,config,{"status":"in_progress", "scenes":plan_scenes})
                if scene_provider in {"local", "fal"} and motion_check["status"] != "local_motion_observed":
                    raise ValueError(f"{scene_id}: {motion_check.get('reason', 'Движение объектов не подтверждено')}. Клип сохранён; новая платная генерация не выполнялась.")
                if config.animation_mode == "loop" or imported_clip:
                    # The procedural trajectories are already periodic. AI clips get
                    # an explicit short end-to-start crossfade, always forward.
                    if scene_provider in {"local", "fal", "asset"}:
                        cycle_path = motion_dir / "motion_cycle.mp4"
                        cycle_manifest = motion_dir/"cycle.json"
                        try:
                            cycle_data = _read_json(cycle_manifest)
                            cycle_valid = cycle_data.get("preparation_version") == "source-fps-lossless-v1" and cycle_data["source_sha256"] == _file_hash(motion_path) and cycle_data["sha256"] == _file_hash(cycle_path)
                        except (OSError, ValueError, KeyError):
                            cycle_valid = False
                        if not cycle_valid:
                            _cycle(motion_path, cycle_path, ctx)
                        cycle_metadata = verify_video(cycle_path, ctx=ctx)
                        atomic_json(cycle_manifest, {"preparation_version":"source-fps-lossless-v1", "source_sha256":_file_hash(motion_path), "sha256":_file_hash(cycle_path), "metadata":cycle_metadata})
                        clips.append(cycle_path)
                    else:
                        clips.append(motion_path)
                else:
                    clips.append(motion_path)
                period = probe(clips[-1])["duration"]
                clip_report.update(cycle_path=str(clips[-1]), cycle_sha256=_file_hash(clips[-1]), measured_cycle_seconds=period, repeats=math.ceil(audio["duration"]/period))
                provenance.append({"scene_id": scene_id, "block_id":scene["block_id"], "requested_motion_mode":scene_provider, "validation":motion_check, "source_clip":str(motion_path), "source_metadata":metadata, "cycle_period_seconds":period, "shot": shot, "image_key": image_dir.name, "motion_key": motion_dir.name,
                                   "seed": motion_params["seed"], "actual_provider": actual_provider, "cached": bool(motion_cached)})
        end_frame = target_frames if index == len(scenes)-1 else round(timed["end"] / total_duration * target_frames)
        frames = max(1, end_frame - previous_frame)
        segment_start = previous_frame / config.fps
        segment_end = (previous_frame + frames) / config.fps
        previous_frame += frames
        scene_cues = [{**cue, "start": max(0, cue["start"]-segment_start), "end": min(segment_end-segment_start, cue["end"]-segment_start), "words":[{**w,"start":max(0,w["start"]-segment_start),"end":min(segment_end-segment_start,w["end"]-segment_start)} for w in cue.get("words",[]) if w["end"]>segment_start and w["start"]<segment_end]}
                      for cue in cues if cue["end"] > segment_start and cue["start"] < segment_end]
        write_captions(scene_cues, output_dir, config, stem=scene_id,font_bundle=font_bundle)
        if scene_provider == "camera":
            source_args = ["-loop", "1", "-framerate", str(config.fps), "-i", str(image_path)]
            timed["motion_validation_status"] = "explicit_camera"
            provenance.append({"scene_id":scene_id,"block_id":scene["block_id"],"requested_motion_mode":"camera",
                               "actual_provider":{"provider":"local_camera","ai_generated":False},"source_image":str(image_path),
                               "image_key":image_dir.name,"motion_key":None,"cached":False,"generated_seconds":0})
        else:
            source_args = ["-stream_loop", "-1", "-i", str(clips[0])]
        if config.animation_mode == "continuous" and scene_provider not in {"camera","asset"}:
            listing = output_dir / f"{scene_id}-shots.ffconcat"
            _write_concat(listing, clips)
            source_args = ["-f", "concat", "-safe", "0", "-i", str(listing)]
        segment = output_dir / f"{scene_id}.mp4"
        temporary = output_dir / f"{scene_id}.partial.mp4"
        filters = _fit_filter(width, height, config.fit) + f",fps={config.fps}"
        from studio.camera import CameraTransform, effective_camera, camera_filter, camera_path
        selected_camera = effective_camera(config, scene["block_id"], index)
        reference_plan = reference_plans.get(scene["block_id"])
        if scene_provider == "camera" and not selected_camera.enabled:
            # Preserve the existing explicit zoom mode for legacy projects.
            selected_camera = CameraTransform(enabled=True, preset="zoom_in")
        if selected_camera.enabled and (scene_provider == "camera" or selected_camera.apply_to_animation):
            if selected_camera.preset == "auto":
                from studio.camera import resolve_auto_camera
                selected_camera,analysis=resolve_auto_camera(selected_camera,source=image_path,data_dir=Path(ctx.data_dir),
                    width=width,height=height,fit=config.fit,duration=(min(s["frames"] for s in reference_plan["shots"])/config.fps if reference_plan else segment_end-segment_start),scene_index=index,
                    previous_path=plan_scenes[index-1].get("camera") if index else None,is_video=scene_provider!="camera",ctx=ctx)
                timed["camera_analysis"]=analysis
                if analysis.get("fit_blocked"):
                    raise ValueError(analysis["reason"])
            filters += "," + camera_filter(selected_camera, width, height, config.fps, frames, index)
            timed["camera"] = timed.get("camera_analysis",{}).get("path",camera_path(selected_camera, index))
        if reference_plan:
            path = camera_path(selected_camera,index)
            if scene_provider=="camera" and len(reference_plan["shots"])>1 and path["zoom_start"]==path["zoom_end"] and path["center_start"]==path["center_end"]:
                raise ValueError(f"{scene['block_id']}: защита композиции сохранила статичный кадр; исполняемый ритм требует видимой смены. Выберите другой материал или безопасное движение явно.")
            def reference_filters(shot_frames):
                value = _fit_filter(width,height,config.fit)+f",fps={config.fps}"
                if selected_camera.enabled and (scene_provider=="camera" or selected_camera.apply_to_animation):
                    value += ","+camera_filter(selected_camera,width,height,config.fps,shot_frames,index)
                return value
            source_identity = {"image_sha256":_file_hash(image_path),"clip_sha256":[_file_hash(path) for path in clips],
                               "provider":scene_provider,"animation_mode":config.animation_mode}
            montage, report = render_shot_plan(reference_plan,source_args=source_args,source_identity=source_identity,
                                               filter_for_frames=reference_filters,cache=cache,ctx=ctx)
            timed["reference_execution"] = report
            source_args = ["-i",str(montage)]
            filters = "null"
        if config.subtitles:
            # cwd keeps paths fixed ASCII; user text is only ever in a data file.
            filters += f",ass={scene_id}.ass:fontsdir='{fonts_dir}'"
        if hook_manifest and config.hook.duration_mode=="within" and segment_start<config.hook.duration:
            from studio.subtitles import write_subtitles
            from studio.models import Subtitles,Cue
            events=[Cue(start=max(0,e["start"]-segment_start),end=min(segment_end-segment_start,e["end"]-segment_start),text=e["text"]) for e in hook_manifest["events"] if e["end"]>segment_start and e["start"]<segment_end]
            hookfolder=output_dir/"hook-scenes"/scene_id
            hook_style,hook_layout=_story_hook_style(config,(width,height),start=segment_start,end=min(segment_end,config.hook.duration))
            write_subtitles(events,hook_style,hookfolder,width,height)
            hook_manifest.setdefault("layout",{})[scene_id]=hook_layout
            atomic_json(output_dir/"hook.json",hook_manifest)
            shutil.copy2(hookfolder/"captions.ass",output_dir/(scene_id+"-hook.ass"))
            filters+=f",ass={scene_id}-hook.ass:fontsdir='{fonts_dir}'"
        filter_args=["-vf",filters]
        if brand_path:
            source_args += ["-loop","1","-i",str(brand_path)]
            start=max(0,config.branding.start-segment_start);end=(config.branding.end or total_duration)-segment_start
            graph=f"[0:v]{filters}[base];[base][1:v]overlay=0:0:enable='between(t,{start},{end})'[v]"
            filter_args=["-filter_complex_threads","1","-filter_complex",graph,"-map","[v]"]
        ctx.progress(.28 + .50 * index/len(scenes), "render", f"Монтаж сцены {index+1}/{len(scenes)} — {width}×{height}")
        ctx.run([ffmpeg(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-filter_threads", "1", *source_args,
                 *filter_args, "-frames:v", str(frames), "-an", "-c:v", "libx264", "-preset", "veryfast",
                 "-crf", "20", "-pix_fmt", "yuv420p", "-threads", "2", str(temporary)], cwd=output_dir, timeout=7200)
        ctx.check_cancel()
        os.replace(temporary, segment)
        rendered.append(segment)
        timed.update(render_start=segment_start, render_end=segment_end, image_cache_key=image_dir.name, rendered_segment=str(segment), subtitle_file=scene_id+".ass", status="rendered")
        _write_story_blocks(output_dir,config,{"status":"in_progress", "scenes":plan_scenes})
    _pause(ctx)
    listing = output_dir / "scenes.ffconcat"
    _write_concat(listing, rendered)
    ctx.progress(.83, "export", "Сборка MP4 и единой звуковой дорожки")
    temporary = output_dir / "output.partial.mp4"
    final_duration = target_frames / config.fps
    ctx.run([ffmpeg(), "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
             "-i", str(output_dir / "narration.wav"), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac",
             "-b:a", "192k", "-ar", "48000", "-af", _narration_export_filter(final_duration), "-t", str(final_duration),
             "-movflags", "+faststart", str(temporary)], timeout=7200)
    if hook_manifest:
        # The narration remains complete. Extend adds an explicit prefix and
        # shifts all exported caption/chapter timestamps by the same duration.
        selected_text=hook_manifest.get("display_text",hook_manifest["selected"]["text"])
        if config.hook.duration_mode=="extend":
            from studio.subtitles import write_subtitles
            from studio.models import Cue,Subtitles
            prefix_frames=round(config.hook.duration*config.fps);shift=prefix_frames/config.fps
            folder=output_dir/"hook-prefix";folder.mkdir(exist_ok=True)
            write_subtitles([Cue(start=0,end=shift,text=selected_text)] if selected_text else [],Subtitles(position="center",size=70,background=True,animation="pop"),folder,width,height)
            prefix=folder/"prefix.mp4"
            ctx.run([ffmpeg(),"-nostdin","-v","error","-y","-loop","1","-framerate",str(config.fps),"-i",str(image_paths[0]),"-vf",_fit_filter(width,height,config.fit)+f",ass=captions.ass:fontsdir='{fonts_dir}'","-frames:v",str(prefix_frames),"-an","-c:v","libx264","-preset","veryfast","-crf","20","-pix_fmt","yuv420p","-threads","2",str(prefix)],cwd=folder,timeout=7200)
            # Join PCM before its one delivery encode. Concatenating separate
            # AAC MP4s accumulates encoder priming and moves the narrated block
            # away from its declared caption/scene boundary.
            prefix_audio=folder/"prefix.wav"
            prefix_samples=round(shift*48000);spoken_samples=0
            with wave.open(str(prefix_audio),"wb") as padded:
                padded.setnchannels(1);padded.setsampwidth(2);padded.setframerate(48000)
                if hook_voice:
                    with wave.open(str(hook_voice["path"]),"rb") as spoken:
                        if spoken.getparams()[:3]!=(1,2,48000) or spoken.getnframes()>prefix_samples:
                            raise ValueError("Полная озвучка хука не помещается в его интервал; увеличьте длительность.")
                        spoken_samples=spoken.getnframes()
                        while pcm:=spoken.readframes(240000):padded.writeframes(pcm)
                padded.writeframes(b"\0"*((prefix_samples-spoken_samples)*2))
            extended_audio=output_dir/"narration-with-hook.wav"
            _concat_wav([prefix_audio,output_dir/"narration.wav"],extended_audio)
            concat=folder/"extend.ffconcat";_write_concat(concat,[prefix,*rendered]);extended=output_dir/"hook-extended.mp4"
            ctx.run([ffmpeg(),"-nostdin","-v","error","-y","-f","concat","-safe","0","-i",str(concat),"-i",str(extended_audio),
                     "-map","0:v:0","-map","1:a:0","-c:v","copy","-c:a","aac","-b:a","192k","-ar","48000",
                     "-af",_narration_export_filter(final_duration+shift),"-t",str(final_duration+shift),"-movflags","+faststart",str(extended)],timeout=7200)
            os.replace(extended,temporary);final_duration+=shift
            for scene in plan_scenes:
                for k in ("start","end","render_start","render_end"): scene[k]+=shift
                for speech in scene.get("speech_segments",[]):
                    speech["start"]+=shift;speech["end"]+=shift
            spoken_track=_read_json(output_dir/"spoken-cues.json")
            spoken_track["cues"]=[{**cue,"start":cue["start"]+shift,"end":cue["end"]+shift,
                                   "words":[{**word,"start":word["start"]+shift,"end":word["end"]+shift} for word in cue.get("words",[])]} for cue in spoken_track["cues"]]
            if hook_voice:
                spoken_track["cues"]=[*hook_voice["cues"],*spoken_track["cues"]]
            spoken_track["content_offset_seconds"]=shift;spoken_track["contains_hook_voice"]=bool(hook_voice)
            atomic_json(output_dir/"spoken-cues.json",spoken_track)
            cues=[{**cue,"start":cue["start"]+shift,"end":cue["end"]+shift,"words":[{**word,"start":word["start"]+shift,"end":word["end"]+shift} for word in cue.get("words",[])]} for cue in cues]
            if selected_text: cues.insert(0,{"start":0,"end":shift,"text":selected_text})
            write_captions(cues,output_dir,config,font_bundle=font_bundle)
            atomic_json(output_dir/"subtitle_cues.json",{"text_source":"narration_script_plus_explicit_hook","timing_source":"measured_phrase_audio","cues":cues})
            hook_manifest["time_map"]={"prefix_seconds":shift,"prefix_samples":prefix_samples,"sample_rate":48000,"content_to_final":"t + prefix_seconds","reversible":True,"audio_source":"narration-with-hook.wav"}
        elif hook_voice:
            mixed=output_dir/"hook-voice-mixed.mp4"
            graph=f"[0:a]volume='{config.hook.source_volume}':enable='between(t,0,{config.hook.duration})'[base];[base][1:a]amix=inputs=2:duration=first:normalize=0[a]"
            ctx.run([ffmpeg(),"-nostdin","-v","error","-y","-i",str(temporary),"-i",str(hook_voice["path"]),"-filter_complex",graph,"-map","0:v","-map","[a]","-c:v","copy","-c:a","aac","-movflags","+faststart",str(mixed)],timeout=7200)
            os.replace(mixed,temporary)
        atomic_json(output_dir/"hook.json",hook_manifest)
    if resolved_music:
        from studio.story_audio import mix_story_music
        source_audio=output_dir/("narration-with-hook.wav" if hook_manifest and config.hook.duration_mode=="extend" else "narration.wav")
        mixed_audio=output_dir/"music-mixed.wav"
        within_hook={"path":hook_voice["path"],"duration":config.hook.duration,"source_volume":config.hook.source_volume} if hook_voice and config.hook.duration_mode=="within" else None
        mix_report=mix_story_music(config.audio,resolved_music,source_audio,mixed_audio,final_duration,ctx,within_hook=within_hook)
        mixed_video=output_dir/"music-mixed.mp4"
        ctx.run([ffmpeg(),"-nostdin","-v","error","-y","-i",str(temporary),"-i",str(mixed_audio),"-map","0:v:0","-map","1:a:0",
                 "-c:v","copy","-c:a","aac","-b:a","192k","-ar","48000","-af",_narration_export_filter(final_duration),
                 "-t",str(final_duration),"-movflags","+faststart",str(mixed_video)],timeout=7200)
        os.replace(mixed_video,temporary)
        atomic_json(output_dir/"audio-mix.json",mix_report)
    from studio.story_subtitle_delivery import deliver_story_subtitles
    subtitle_delivery = deliver_story_subtitles(config, output_dir, temporary, final_duration, ctx,
                                               display_cues=cues, hook=hook_manifest, hook_voice=hook_voice)
    ctx.progress(.92, "verify", "Проверка потоков, размера кадра, звука и декодирования")
    verification = verify_video(temporary, ctx=ctx)
    actual = probe(temporary)
    if actual["width"] != width or actual["height"] != height or not actual["has_audio"]:
        raise ValueError("Проверка MP4: неверный размер кадра или отсутствует озвучка.")
    if abs(actual["duration"] - final_duration) > 1/config.fps + .06:
        raise ValueError("Длительность итогового MP4 не совпадает с таймлайном.")
    ctx.check_cancel()
    os.replace(temporary, output_dir / "output.mp4")
    if config.thumbnail:
        from studio.thumbnail import render_thumbnail
        source=image_paths[0]
        if config.thumbnail_style.source=="asset":
            if not config.thumbnail_style.source_asset_id: raise ValueError("Выберите изображение обложки.")
            source=Path(ctx.asset(config.thumbnail_style.source_asset_id)["path"])
        elif config.thumbnail_style.source=="generate":
            source=output_dir/("thumbnail-source."+(config.openai_image.output_format if config.image_provider == "openai" else "png"))
            thumb_refs=references_for_scene(resolved_references,scenes[0]["block_id"],config.character_lock)
            thumb_prompt=(config.thumbnail_style.generation_prompt or config.visual_style+". "+config.title)+thumb_refs["prompt"]
            thumb_identity={"v":ENGINE_VERSION,"provider":config.image_provider,"model":config.image_model,"prompt":thumb_prompt,"size":config.image_size(),"seed":config.seed,"references":thumb_refs["identity"]}
            if config.image_provider == "openai":
                thumb_identity["model"]=config.openai_image.model
                thumb_identity["openai_image"]={key:getattr(config.openai_image,key) for key in ("model","quality","background","output_format")}
            elif config.image_provider=="local":
                from studio.local_images import local_image_identity
                thumb_identity["model"]="local_diffusers";thumb_identity["local_image"]=local_image_identity(config.local_image)
            thumb_dir=cache/"thumbnail-source"/_hash(thumb_identity)
            thumb_dir.mkdir(parents=True,exist_ok=True)
            saved_source=thumb_dir/source.name
            with _artifact_lock(thumb_dir/".lock",ctx):
                if not _cached(thumb_dir,[saved_source.name]):
                    if (thumb_dir/"manifest.json").exists():
                        raise ValueError("Оплаченный исходник обложки повреждён; автоматическая повторная оплата запрещена.")
                    _require_generation(config,"изображение обложки",ctx)
                    if config.image_provider == "openai":
                        from studio.openai_images import generate_openai_image
                        generate_openai_image(config.openai_image,thumb_prompt,saved_source,ctx,width=config.image_size()[0],height=config.image_size()[1],references=thumb_refs["paths"],budget_usd=config.max_video_budget_usd,paid_approved=config.paid_generation_approved,scene_id="thumbnail")
                    elif config.image_provider=="local":
                        from studio.local_images import generate_local_image
                        generate_local_image(config.local_image,thumb_prompt,saved_source,ctx,width=config.image_size()[0],height=config.image_size()[1],
                            seed=config.seed,scene_id="thumbnail",references=thumb_refs["paths"] or None)
                    else:
                        client.generate_image(thumb_prompt,config.image_model,*config.image_size(),saved_source,seed=config.seed,scene_id="thumbnail",references=thumb_refs["paths"] or None)
                    with Image.open(saved_source) as checked:
                        checked.verify()
                    _cache_manifest(thumb_dir,[saved_source.name],thumb_identity)
                shutil.copy2(saved_source,source)
        thumbmeta=render_thumbnail(source,output_dir/"thumbnail.jpg",config.thumbnail_style,title=packaging_metadata["title"],orientation=config.orientation)
        thumbnail_paid=config.thumbnail_style.source=="generate" and config.image_provider in {"fal","openai"}
        thumbmeta.update(source=config.thumbnail_style.source, image_generation_paid=thumbnail_paid, api_cost_usd=None if thumbnail_paid else 0, composition_api_cost_usd=0)
        atomic_json(output_dir/"thumbnail.json",thumbmeta)
    plan = {"mode": config.mode, "original_script": config.script_text, "narration_script": narration, "scenes": plan_scenes,
            "target_duration_seconds": config.target_duration_seconds, "duration_mode":config.duration_mode,
            "duration_range":[config.duration_min_seconds,None if config.duration_mode=='minimum' else config.duration_max_seconds],
            "minimum_duration_seconds":config.duration_min_seconds if config.duration_mode=='minimum' else None,
            "duration_tolerance_seconds":config.duration_tolerance_seconds, "measured_narration_seconds": raw_duration,
            "duration": final_duration, "output": {"width": width, "height": height, "fps": config.fps, "codec": "h264", "fit": config.fit},
            "native_animation_resolution": config.animation_resolution, "animation_provider": config.animation_provider,
            "unique_ai_animation_seconds": sum(p.get("source_metadata",{}).get("duration",0) for p in provenance if p["actual_provider"].get("ai_generated") or p["actual_provider"].get("provider")=="fal"), "unique_animation_seconds":sum(p.get("source_metadata",{}).get("duration",0) for p in provenance), "coverage_mode": config.animation_mode,
            "caption_timing": "manual" if config.subtitle_cues else "provider_word_alignment" if all(bool(cue.get("words")) for cue in cues) else "measured_phrase_audio", "is_ai_i2v": any(p["actual_provider"].get("ai_generated") or p["actual_provider"].get("provider")=="fal" for p in provenance), "animated_scene_count":sum(bool(scene["clips"]) for scene in plan_scenes),
            "imported_clip_scene_count":sum(scene["requested_motion_mode"]=="asset" for scene in plan_scenes),
            "all_scenes_ai_i2v":all(scene["requested_motion_mode"] in {"local","fal"} and scene["motion_validation_status"]=="local_motion_observed" for scene in plan_scenes),
            "originality":originality, "hook":hook_manifest, "audio":config.audio.model_dump(), "branding":config.branding.model_dump(), "cache_hits": {"audio": audio_hits, "images": image_hits, "motion": motion_hits}}
    atomic_json(output_dir / "plan.json", plan)
    atomic_json(output_dir / "timeline.json", plan)
    from studio.story_visual_review import rendered_review_report
    atomic_json(output_dir/'visual-review.json',rendered_review_report(visual_review,plan_scenes))
    _write_story_blocks(output_dir,config,{"status":"rendered_and_decoded", "semantic_visual_review":False, "scenes":plan_scenes, "output":plan["output"], "duration":final_duration})
    atomic_json(output_dir / "provenance.json", {"engine": ENGINE_VERSION, "scenes": provenance, "paid_calls": False if not paid_client_active else "see durable provider journal"})
    atomic_json(output_dir / "verification.json", {**verification, "width": actual["width"], "height": actual["height"],
                "duration": actual["duration"], "has_audio": actual["has_audio"], "caption_words_match": display_matches_narration,
                "spoken_caption_words_match":True,"display_subtitle_language":languages["subtitle_language"],
                "caption_timing": plan["caption_timing"], "windows_tested": False})
    transient_failure=output_dir/"failure.json"
    if transient_failure.is_file():
        history=output_dir/("failure-history-"+_file_hash(transient_failure)+".json")
        os.replace(transient_failure,history)
    ctx.progress(1, "done", "Видео готово и проверено")
    files = [p.name for p in output_dir.iterdir() if p.is_file() and ".partial." not in p.name and p.suffix in {".json", ".mp4", ".wav", ".jpg", ".srt", ".vtt", ".ass", ".diff"}]
    if subtitle_delivery is not None:
        # Renderer/editor working files stay on disk. The delivery list contains
        # only independently selected sidecars, not every scene's internal ASS.
        selected = {item['name'] for track in subtitle_delivery['tracks'] for item in track['files']}
        files = [name for name in files if Path(name).suffix not in {'.srt', '.vtt', '.ass'} or name in selected]
    else:
        files = [name for name in files if not name.startswith(('captions-spoken.', 'captions-display.')) and name != 'subtitle-delivery.json']
    if (output_dir/"subtitle-fonts.zip").is_file():files.append("subtitle-fonts.zip")
    return {"files": sorted(files), "output": "output.mp4", "outputs": [{"filename": "output.mp4", **actual}],
            "plan": plan, "warnings": preflight["warnings"], "estimate": actual_estimate, "cache_hits": plan["cache_hits"],
            "duration": final_duration, "demo": config.animation_provider == "demo", "paid_api_calls": 0 if not paid_client_active else None}


def _write_concat(path: Path, items: list[Path]):
    # FFmpeg concat has its own quote grammar; these are generated trusted paths.
    escaped = [str(item.resolve()).replace("'", "'\\''") for item in items]
    path.write_text("ffconcat version 1.0\n" + "\n".join("file '"+item+"'" for item in escaped)+"\n", encoding="utf-8")


def _thumbnail(source: Path, output: Path, config: StoryConfig):
    size = (720,1280) if config.orientation == "portrait" else (720,720) if config.orientation == "square" else (1280,720)
    with Image.open(source) as image:
        thumb = ImageOps.fit(image.convert("RGB"), size, method=Image.Resampling.LANCZOS)
    draw = ImageDraw.Draw(thumb)
    font = None
    for name in ("DejaVuSans.ttf", "Arial.ttf", str(Path(os.environ.get("WINDIR", "C:/Windows"))/"Fonts"/"arial.ttf")):
        try:
            font = ImageFont.truetype(name, round(min(size)*.065))
            break
        except OSError:
            pass
    if font:
        draw.rectangle((0,size[1]*.76,size[0],size[1]), fill=(16,22,29))
        title = config.title[:48]
        draw.text((size[0]*.06,size[1]*.81), title, font=font, fill=(235,244,235), stroke_width=1)
    thumb.save(output, quality=92)
