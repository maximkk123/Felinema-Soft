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
from .story_budget import estimate_story

ENGINE_VERSION = "story-0.8.0-1"


def demo_config() -> StoryConfig:
    return StoryConfig(title="Кот и свет маяка", script_text=(
        "Вечером кот Феликс вышел из уютного дома. "
        "Над морем тихо мерцал старый маяк. "
        "Феликс увидел огонёк и нашёл дорогу домой. "
        "У камина его уже ждали друзья."), generation_count=4, target_duration_seconds=12,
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


def split_script(text: str, count: int) -> list[str]:
    """Prefer sentence boundaries while preserving the exact word sequence."""
    words = text.split()
    if len(words) < count and re.search(r'[\u3400-\u9fff\u3040-\u30ff]', text):
        # Script systems without whitespace retain their exact characters.
        units = list(text.strip())
        if len(units) < count: raise ValueError("Число сцен превышает число символов сценария.")
        return [''.join(units[round(i*len(units)/count):round((i+1)*len(units)/count)]) for i in range(count)]
    if not words:
        raise ValueError("Введите непустой сценарий.")
    if count > len(words):
        raise ValueError(f"Нельзя создать {count} сцен из {len(words)} слов: уменьшите число сцен.")
    result = []
    offset = 0
    for index in range(count - 1):
        remaining = count - index
        ideal = offset + (len(words) - offset) / remaining
        minimum, maximum = offset + 1, len(words) - remaining + 1
        window = max(2, (len(words) - offset) / remaining * .35)
        candidates = [p for p in range(max(minimum, math.floor(ideal-window)), min(maximum, math.ceil(ideal+window))+1)
                      if re.search(r'[.!?…][»”\"\)]?$', words[p-1])]
        if not candidates:
            candidates = [p for p in range(max(minimum, math.floor(ideal-window)), min(maximum, math.ceil(ideal+window))+1)
                          if re.search(r'[,;:][»”\"\)]?$', words[p-1])]
        boundary = min(candidates, key=lambda p: abs(p-ideal)) if candidates else max(minimum, min(maximum, round(ideal)))
        result.append(" ".join(words[offset:boundary]))
        offset = boundary
    result.append(" ".join(words[offset:]))
    assert " ".join(result).split() == words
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
    configured = os.environ.get("FELINEMA_ESPEAK")
    candidates = [configured, shutil.which("espeak-ng"), shutil.which("espeak"), "/workspace/.system/bin/espeak-ng",
                  str(Path(__file__).resolve().parents[1] / "desktop" / "bin" / "espeak-ng.exe")]
    return next((str(Path(p).resolve()) for p in candidates if p and Path(p).is_file()), None)


def preflight_story(config: StoryConfig, *, data_dir=None) -> dict:
    errors, warnings = [], []
    estimate = estimate_story(config, data_dir=data_dir)
    warnings.extend(estimate["warnings"])
    if config.input_mode == "script" and not config.script_text.strip():
        errors.append("Введите сценарий или загрузите бесплатный демо-сценарий.")
    if config.input_mode == "script" and not config.adapt_script and config.generation_count > (len(config.script_text) if re.search(r"[\u3400-\u9fff]",config.script_text) else len(config.script_text.split())):
        errors.append("Число сцен превышает число слов сценария.")
    if config.input_mode == "idea" and not config.idea.strip():
        errors.append("Введите идею истории.")
    if config.resolved_text_provider() == "local_rules" and (config.input_mode == "idea" or config.adapt_script):
        errors.append("Локальные правила сохраняют готовый сценарий. Для генерации или адаптации текста выберите установленную локальную LLM либо разрешённый AI API.")
    if config.image_provider == "assets" and len(config.image_asset_ids) != config.generation_count:
        errors.append("Для каждой сцены выберите отдельное изображение из медиатеки.")
    if config.tts_provider == "local" and not _voice_executable() and platform.system() not in {"Windows", "Darwin"}:
        errors.append("Не найден eSpeak NG для бесплатной озвучки. Установите системный пакет espeak-ng.")
    if config.animation_provider == "local" and config.animation_indices():
        from .local_animation import local_status
        status = local_status(config.local_python, config.local_model_dir, device=config.local_device)
        errors.extend(status.get("errors", []))
    if estimate["requires_keys"]:
        from studio.providers import get_key
        for provider in estimate["requires_keys"]:
            if not get_key(provider):
                errors.append("Подключите " + provider + " в разделе API и подключения.")
        if not config.paid_generation_approved:
            errors.append("Платная генерация не разрешена в настройках этого проекта.")
        if not estimate["prices_verified"]:
            errors.append("Текущие тарифы AI не подтверждены: платный запуск в строгом бюджете заблокирован.")
    if estimate["total"] > min(2,config.max_video_budget_usd):
        errors.append(f"Оценка ${estimate['total']:.4f} превышает лимит ${min(2,config.max_video_budget_usd):.2f}.")
    if config.animation_resolution=="160p":
        warnings.append("160p — низкое нативное разрешение для CPU-проверки LTX. Экспорт 1080p/4K увеличивает размер, но не восстанавливает исходную детализацию.")
    if config.animation_provider == "fal" and config.animation_resolution not in {"480p", "720p"}:
        errors.append("Настроенный LongCat-адаптер поддерживает нативную анимацию 480p или 720p. Экспорт 4K доступен отдельно.")
    if config.animation_provider == "fal" and config.image_provider != "fal":
        errors.append("Облачная анимация требует изображения fal с подтверждённым CDN-адресом; загрузка локальной картинки не настроена.")
    if config.image_provider == "fal" and config.image_model == "fal-ai/flux/schnell" and math.prod(config.image_size()) > 2097152:
        errors.append("FLUX Schnell ограничен 2 мегапикселями исходного изображения; экспорт 4K выбирается отдельно.")
    if config.tts_provider == "local" and _voice_executable():
        from studio.languages import validate_voice
        try:
            # Discovery uses the same executable as synthesis.
            os.environ.setdefault("FELINEMA_ESPEAK", _voice_executable())
            validate_voice("local", "espeak-ng", config.language, config.voice)
        except ValueError as exc: errors.append(str(exc))
    if config.resolved_text_provider() == "local_model":
        from studio.cloud import local_llm_status
        status = local_llm_status(config.local_text_endpoint, config.local_text_model)
        if not status.get("ready"): errors.append("Локальная языковая модель не готова: " + str(status.get("errors") or status.get("error") or status))
    if config.hook.mode != "off" and config.hook.format=="montage":
        errors.append("Story montage-хук требует временных видеоисточников: выберите текстовый/голосовой хук или используйте редактор.")
    if config.hook.mode != "off" and config.hook.format=="voice_scene" and config.hook.voice_provider=="none":
        errors.append("Для голосового хука выберите локальный голос или разрешённый API.")
    if config.hook.mode != "off" and config.hook.voice_provider=="api" and config.tts_provider=="local":
        errors.append("Для API-голоса хука выберите платный TTS-провайдер Story; его цена включается в общий лимит.")
    if config.thumbnail and config.thumbnail_style.source == "generate" and config.image_provider != "fal":
        errors.append("Генерация отдельной обложки требует выбранного image API; выберите готовую сцену для бесплатной обложки.")
    return {"ok": not errors, "errors": errors, "warnings": warnings, "estimate": estimate}


def _cache_manifest(directory: Path, filenames: list[str], data: dict):
    from studio.runtime import atomic_json
    atomic_json(directory / "manifest.json", {**data, "files": {name: _file_hash(directory / name) for name in filenames}})


def _cached(directory: Path, filenames: list[str]) -> dict | None:
    try:
        manifest = _read_json(directory / "manifest.json")
        if all((directory / name).is_file() and _file_hash(directory / name) == manifest["files"].get(name) for name in filenames):
            return manifest
    except (OSError, ValueError, KeyError):
        pass
    return None


def _local_speech(text: str, output: Path, config: StoryConfig, ctx):
    from studio.runtime import ffmpeg
    source = output.with_suffix(".txt")
    source.write_text(text, encoding="utf-8")
    executable = _voice_executable()
    if executable:
        from studio.languages import validate_voice
        os.environ.setdefault("FELINEMA_ESPEAK", executable)
        voice = validate_voice("local", "espeak-ng", config.language, config.voice)["voice"]
        # Windows eSpeak 1.52 truncates -f arguments at 199 characters. Keep
        # filenames short while retaining the caller's real cache directory.
        ctx.run([executable, "-v", voice, "-s", str(config.speech_speed), "-w", output.name, "-f", source.name],
                cwd=output.parent.resolve(), timeout=90)
    elif platform.system() == "Windows":
        powershell = shutil.which("powershell.exe")
        if not powershell:
            raise RuntimeError("Для бесплатного системного голоса нужен Windows PowerShell.")
        quote = lambda value: "'" + str(value).replace("'", "''") + "'"
        script = ("$ErrorActionPreference='Stop'; Add-Type -AssemblyName System.Speech; "
                  "$s=New-Object System.Speech.Synthesis.SpeechSynthesizer; try { "
                  "$v=@($s.GetInstalledVoices() | Where-Object { $_.Enabled -and $_.VoiceInfo.Culture.TwoLetterISOLanguageName -eq " + quote(config.language) + " }); "
                  "if($v.Count -eq 0){throw 'Requested SAPI voice is not installed'}; "
                  "$s.SelectVoice($v[0].VoiceInfo.Name); $s.Rate=" + str(round((config.speech_speed-160)/20)) + "; "
                  "$s.SetOutputToWaveFile(" + quote(output) + "); $s.Speak([System.IO.File]::ReadAllText(" + quote(source) + ",[System.Text.Encoding]::UTF8)) "
                  "} finally {$s.Dispose()}")
        encoded = base64.b64encode(script.encode("utf-16-le")).decode("ascii")
        ctx.run([powershell, "-NoProfile", "-NonInteractive", "-EncodedCommand", encoded], timeout=120)
    elif platform.system() == "Darwin":
        available = ctx.run(["say", "-v", "?"], timeout=20).stdout.decode("utf-8", "replace")
        matches = [line.split()[0] for line in available.splitlines() if re.search(r"\s"+config.language+r"_", line)]
        if not matches:
            raise RuntimeError("Установите системный голос для языка " + config.language)
        aiff = output.with_suffix(".aiff")
        ctx.run(["say", "-v", matches[0], "-r", str(config.speech_speed), "-f", str(source), "-o", str(aiff)], timeout=120)
        ctx.run([ffmpeg(), "-v", "error", "-y", "-i", str(aiff), "-c:a", "pcm_s16le", str(output)], timeout=120)
    else:
        raise RuntimeError("Бесплатный локальный голос не найден; платный fallback отключён.")


def _voice(text: str, config: StoryConfig, directory: Path, ctx, client=None) -> dict:
    from studio.runtime import atomic_json, ffmpeg
    directory.mkdir(parents=True, exist_ok=True)
    existing = _cached(directory, ["voice.wav", "cues.json"])
    if existing:
        return {**existing, "cached": True, "path": directory / "voice.wav", "cues": _read_json(directory / "cues.json")}
    phrases = _phrases(text, 70 if config.orientation == "portrait" else 86)
    cues, pcm_parts, offset = [], [], 0
    for index, phrase in enumerate(phrases):
        ctx.check_cancel()
        raw = directory / f"phrase-{index:03d}.wav"
        converted = directory / f"phrase-{index:03d}-48k.wav"
        if config.tts_provider == "local":
            _local_speech(phrase, raw, config, ctx)
        else:
            synthesis = client.synthesize_voice(phrase, config.voice, raw, provider=config.tts_provider, model=config.tts_model, language=config.language, scene_id=directory.name)
        ctx.run([ffmpeg(), "-nostdin", "-v", "error", "-y", "-i", str(raw), "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(converted)], timeout=120)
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
                "provider": "system_voice" if config.tts_provider == "local" else config.tts_provider, "voice": config.voice}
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
    def generate_text(self,prompt,model,*,stage="script",scene_id=None,json_mode=True):
        from studio.cloud import semantic_json
        from studio.runtime import atomic_json
        key=_hash({"prompt":prompt,"model":self.config.local_text_model,"endpoint":self.config.local_text_endpoint,"stage":stage,"json_mode":json_mode})
        cached=Path(self.ctx.data_dir)/"cache"/"story"/"local-text"/(key+".json")
        if cached.is_file(): return _read_json(cached)["text"]
        request=prompt if json_mode else prompt+' Return JSON {"text": "complete requested narration"}.'
        result=semantic_json(request,executor="local_model",model=self.config.local_text_model,local_endpoint=self.config.local_text_endpoint,ctx=self.ctx,stage=stage,timeout_seconds=900)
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
    instructions = (f"Write the complete spoken scene, not a synopsis. Aim for {target_characters} characters"
                    + (f" and at least {target_words} words" if target_words else "")
                    + f", in approximately {paragraphs} developed paragraphs with 3-5 natural sentences each. "
                    "Show concrete actions, sensory details, decisions and relevant dialogue that advance the current plot. "
                    "Do not repeat sentences, pad with filler, summarize later parts or resolve the whole story early. "
                    "Keep names, event order and continuity. Return only the narration, without headings or notes.")
    local = config.resolved_text_provider() == "local_model"
    attempts = 3 if local else 1
    previous = ""
    for attempt in range(attempts):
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
    if (config.input_mode == "idea" or config.adapt_script) and not .9 <= actual_seconds / config.target_duration_seconds <= 1.2:
        raise ValueError(f"Сгенерированная озвучка длится {actual_seconds:.1f} с при цели {config.target_duration_seconds:.1f} с "
                         "(допуск 90–120%). Сценарий и голос сохранены. Изображения ещё не создавались; "
                         "измените текст, модель или целевую длительность. Повторы и тишина для заполнения не добавлены.")


def _prepare_script(config: StoryConfig, output_dir: Path, ctx, client) -> tuple[str, list[dict]]:
    from studio.runtime import atomic_json
    original = config.script_text
    style = config.visual_style + (". Style profile: " + json.dumps(config.style_profile,ensure_ascii=False) if config.style_profile else "")
    characters = "" if config.character_mode == "none" else config.characters + (" Recurring character bible: " + json.dumps(config.recurring_characters,ensure_ascii=False) if config.character_mode == "recurring" else "")
    narration = " ".join(original.split())
    if config.input_mode == "idea":
        count = config.narration_part_count()
        outline = _llm_json(client.generate_text(f"Return JSON {{title:string,parts:[{{heading:string,plot:string}}]}} with exactly {count} parts. Complete story with ending. Language={config.language}. Idea={config.idea}. Characters={characters}. Character policy={config.character_mode}. Episode identity={config.episode_id or config.seed}. For auto/new_per_story create a fresh coherent cast for this standalone plot; for recurring preserve the supplied character bible. No factual research. Loop visuals require repeatable environments.", config.text_model, stage="outline"))
        if not isinstance(outline.get("parts"), list) or len(outline["parts"]) != count:
            raise ValueError("Модель вернула неполный план истории.")
        atomic_json(output_dir / "outline.json", outline)
        texts = []
        for index, part in enumerate(outline["parts"]):
            ctx.check_cancel()
            if not isinstance(part, dict) or not str(part.get("plot", "")).strip():
                raise ValueError("В плане истории отсутствует текст части.")
            prompt = f"Write only narration for part {index+1}/{count}. Use fluent natural {config.language}. Complete outline (context only)={json.dumps(outline, ensure_ascii=False)}. Cover ONLY this current part={part}. Previous ending={''.join(texts)[-1200:]}. Characters={characters}. Character policy={config.character_mode}. " + ("This is the last part: complete the ending." if index+1 == count else "This is NOT the last part: leave later events for their own parts.")
            text = _generate_narration(config, client, prompt, target_seconds=config.target_duration_seconds/count,
                                       stage="script", scene_id=f"part-{index+1:03d}", output_dir=output_dir, ctx=ctx)
            texts.append(text)
            atomic_json(output_dir / f"narration-{index+1:03d}.json", {"text": text, "source": "generated"})
        narration = " ".join(" ".join(texts).split())
    elif config.adapt_script:
        narration = _generate_narration(config, client, f"Adapt the provided story in {config.language}. Preserve named characters, relationships, event order, meaning and ending. Original:\n{original}",
                                        target_seconds=config.target_duration_seconds, stage="adaptation", scene_id="adaptation", output_dir=output_dir, ctx=ctx)
    if not narration or len(narration) > 60000:
        raise ValueError("Сценарий должен содержать от 1 до 60000 символов.")
    chunks = split_script(narration, config.generation_count)
    scenes = [{"id": f"scene-{index+1:03d}", "narration": text, "heading": f"Сцена {index+1}",
               "visual_prompt": f"{style}. {characters}. {text}",
               "motion_prompt": "Subtle breathing, soft wind in the environment, gently moving light. Stable framing; repeatable cyclic motion, no irreversible actions."}
              for index, text in enumerate(chunks)]
    if config.resolved_text_provider() != "local_rules":
        for start in range(0, len(scenes), 12):
            batch = scenes[start:start+12]
            prompt = "Return JSON {scenes:[{id,heading,visual_prompt,motion_prompt}]}. Keep EXACT ids and order. Headings in " + config.language + "; visual and motion prompts in English. One static composition per scene; character and environment movement, repeatable action, no written text in images. Style=" + style + ". Characters=" + characters + ". Narration=" + json.dumps(batch, ensure_ascii=False)
            storyboard = _llm_json(client.generate_text(prompt, config.text_model, stage="storyboard", scene_id=f"batch-{start}")).get("scenes")
            if not isinstance(storyboard, list) or [v.get("id") for v in storyboard if isinstance(v, dict)] != [v["id"] for v in batch]:
                raise ValueError("Раскадровка изменила идентификаторы или количество сцен.")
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


def write_captions(cues: list[dict], directory: Path, config: StoryConfig, stem="captions"):
    from studio.models import Subtitles, Cue
    from studio.subtitles import write_subtitles
    style=config.subtitle_style or Subtitles(enabled=config.subtitles,size=config.subtitle_font_size,color=config.subtitle_color,position=config.subtitle_position)
    folder=directory if stem=="captions" else directory/"subtitle-scenes"/stem
    write_subtitles([Cue.model_validate(cue) for cue in cues],style,folder,*config.output_size())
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
    from studio.runtime import ffmpeg
    from studio.media import probe
    duration = probe(clip)["duration"]
    fade = min(.25, duration / 5)
    graph = (f"[0:v]fps=30,split=3[a][b][c];[a]trim=start={fade}:end={duration-fade},setpts=PTS-STARTPTS,fps=30[mid];"
             f"[b]trim=start={duration-fade},setpts=PTS-STARTPTS,fps=30[tail];[c]trim=end={fade},setpts=PTS-STARTPTS,fps=30[head];"
             f"[tail][head]xfade=transition=fade:duration={fade}:offset=0[seam];[mid][seam]concat=n=2:v=1:a=0,format=yuv420p[v]")
    temporary = output.with_name(output.stem + ".partial.mp4")
    ctx.run([ffmpeg(), "-nostdin", "-v", "error", "-y", "-filter_complex_threads", "1", "-i", str(clip),
             "-filter_complex", graph, "-map", "[v]", "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-threads", "2", str(temporary)], timeout=600)
    os.replace(temporary, output)


def run_story(config: StoryConfig, output_dir: Path, ctx) -> dict:
    try:
        return _run_story_impl(config, output_dir, ctx)
    finally:
        client = getattr(ctx, "_story_provider_client", None)
        if client is not None:
            client.close()
            delattr(ctx, "_story_provider_client")


def _run_story_impl(config: StoryConfig, output_dir: Path, ctx) -> dict:
    from studio.runtime import atomic_json, ffmpeg
    from studio.media import probe, verify_video
    from .illustrations import render_illustration
    from .local_animation import procedural_animation, generate_local_animation

    output_dir = Path(output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    ctx.check_cancel()
    custom_font_dir=None
    if config.subtitle_style and config.subtitle_style.font_asset:
        from studio.paths import resource_root
        fontasset=ctx.asset(config.subtitle_style.font_asset)
        if fontasset.get("metadata",{}).get("type")!="font": raise ValueError("Материал шрифта не является проверенным TTF/OTF.")
        sourcefont=Path(fontasset["path"])
        custom_font_dir=Path(ctx.data_dir)/"cache"/"story-fonts"/_file_hash(sourcefont)
        if not custom_font_dir.is_dir():
            shutil.copytree(resource_root()/"assets"/"fonts",custom_font_dir,dirs_exist_ok=True)
            shutil.copy2(sourcefont,custom_font_dir/("user-font"+sourcefont.suffix))
        config=config.model_copy(deep=True)
        config.subtitle_style.font=fontasset["metadata"].get("family",config.subtitle_style.font)
    preflight = preflight_story(config, data_dir=ctx.data_dir)
    atomic_json(output_dir / "estimate.json", preflight["estimate"])
    if not preflight["ok"]:
        raise ValueError(" ".join(preflight["errors"]))
    atomic_json(output_dir / "production.json", config.model_dump())
    cache = Path(ctx.data_dir) / "cache" / "story"
    cache.mkdir(parents=True, exist_ok=True)
    client = None
    if preflight["estimate"]["requires_keys"]:
        from studio.providers import ProviderClient
        client = ProviderClient(Path(ctx.data_dir), ctx.job_id, min(2,config.max_video_budget_usd), approved=config.paid_generation_approved, ctx=ctx)
        ctx._story_provider_client = client
    ctx.progress(.02, "script", "Подготовка сценария без изменения исходных слов")
    text_client = _LocalTextClient(config,ctx) if config.resolved_text_provider()=="local_model" else client
    narration, scenes = _prepare_script(config, output_dir, ctx, text_client)
    originality=None
    if config.channel_id and config.episode_id:
        from .courses import reserve_story_plot
        originality=reserve_story_plot(ctx.data_dir,config.episode_id,config.channel_id,config.title,narration,ctx=ctx,config=config)
        atomic_json(output_dir/"originality.json",originality)
    voices, audio_hits, image_hits, motion_hits = [], 0, 0, 0
    for index, scene in enumerate(scenes):
        ctx.check_cancel()
        key = _hash({"v": ENGINE_VERSION, "text": scene["narration"], "voice": config.voice,
                     "tts": config.tts_provider, "tts_model":config.tts_model, "speed": config.speech_speed, "language": config.language})
        audio = _voice(scene["narration"], config, cache / "voice" / key, ctx, client)
        audio_hits += int(audio["cached"])
        voices.append(audio)
        ctx.progress(.04 + .20 * (index+1) / len(scenes), "voice", f"Озвучено сцен: {index+1}/{len(scenes)}")
    raw_duration = sum(audio["duration"] for audio in voices)
    _validate_generated_duration(config, raw_duration)
    speed_ratio = raw_duration / config.target_duration_seconds if config.duration_mode == "exact" else 1
    if not .8 <= speed_ratio <= 1.2:
        raise ValueError(f"Голос длится {raw_duration:.1f} с, цель {config.target_duration_seconds:.1f} с. Допустимая коррекция темпа 0.8–1.2; измените текст, длительность или включите адаптацию. Голос сохранён в кэше.")
    if config.duration_mode == "exact":
        desired_total_samples = round(config.target_duration_seconds * 48000)
        desired_cursor = 0
        raw_cursor = 0.0
        for index, audio in enumerate(voices):
            ctx.check_cancel()
            adjusted = output_dir / f"voice-{index+1:03d}.wav"
            raw_cursor += audio["duration"]
            desired_end = desired_total_samples if index == len(voices)-1 else round(raw_cursor / raw_duration * desired_total_samples)
            desired_samples = desired_end - desired_cursor
            desired_cursor = desired_end
            desired_seconds = desired_samples / 48000
            # atempo processes blocks and does not promise an exact sample count.
            # Calibrate its actual output before allowing only a tiny final pad.
            ratio = speed_ratio
            for attempt in range(4):
                ctx.run([ffmpeg(), "-nostdin", "-v", "error", "-y", "-i", str(audio["path"]), "-af", f"atempo={ratio:.12f}",
                         "-ar", "48000", "-ac", "1", "-c:a", "pcm_s16le", str(adjusted)], timeout=600)
                with wave.open(str(adjusted), "rb") as wav:
                    actual_samples = wav.getnframes()
                difference = actual_samples - desired_samples
                if abs(difference) <= max(1, round(48000 / config.fps)):
                    break
                ratio *= actual_samples / desired_samples
            if abs(difference) > max(1, round(48000 / config.fps)):
                raise ValueError("Не удалось выровнять голос с кадровой точностью. Озвучка сохранена; выберите естественную длительность.")
            final_audio = adjusted.with_name(adjusted.stem + "-exact.wav")
            ctx.run([ffmpeg(), "-nostdin", "-v", "error", "-y", "-i", str(adjusted),
                     "-af", f"apad,atrim=end_sample={desired_samples}", "-c:a", "pcm_s16le", str(final_audio)], timeout=600)
            os.replace(final_audio, adjusted)
            timing_scale = desired_seconds / audio["duration"]
            audio["cues"] = [{**cue, "start": cue["start"]*timing_scale, "end": cue["end"]*timing_scale, "words":[{**w,"start":w["start"]*timing_scale,"end":w["end"]*timing_scale} for w in cue.get("words",[])]} for cue in audio["cues"]]
            audio.update(path=adjusted, duration=desired_seconds)
    _concat_wav([audio["path"] for audio in voices], output_dir / "narration.wav")
    total_duration = sum(audio["duration"] for audio in voices)
    actual_estimate = estimate_story(config, data_dir=ctx.data_dir, actual_seconds=total_duration, actual_characters=len(narration), actual_scenes=len(scenes),
                                     actual_scene_durations=[audio["duration"] for audio in voices])
    atomic_json(output_dir / "story_budget.json", {**actual_estimate, "reserved_usd": 0 if not client else None,
                "confirmed_spent_usd": 0 if not client else None, "note": "API cost zero for procedural demo. Historical estimates are not a reconciled bill."})
    if actual_estimate["total"] > min(2,config.max_video_budget_usd):
        raise ValueError("После измерения голоса оценка превышает бюджет. Озвучка сохранена.")
    cues, offset, plan_scenes = [], 0.0, []
    for scene, audio in zip(scenes, voices):
        cues.extend([{**cue, "start": cue["start"]+offset, "end": cue["end"]+offset, "words":[{**w,"start":w["start"]+offset,"end":w["end"]+offset} for w in cue.get("words",[])]} for cue in audio["cues"]])
        plan_scenes.append({**scene, "start": offset, "end": offset+audio["duration"], "duration": audio["duration"]})
        offset += audio["duration"]
    if config.subtitle_cues is not None:
        cues = config.subtitle_cues
    validate_cues(cues, narration, total_duration)
    write_captions(cues, output_dir, config)
    atomic_json(output_dir / "subtitle_cues.json", {"text_source": "narration_script", "timing_source": "manual" if config.subtitle_cues is not None else "measured_phrase_audio",
                "word_alignment": all(bool(cue.get("words")) for cue in cues), "cues": cues})
    hook_manifest=None;hook_voice=None
    if config.hook.mode!="off":
        from studio.hooks import generate_hook_events
        evidence=[{"id":scene["id"],"text":scene["narration"],"start":scene["start"],"end":scene["end"],"scene_id":scene["id"],"source":"script","is_spoiler":i==len(plan_scenes)-1} for i,scene in enumerate(plan_scenes)]
        hook_manifest=generate_hook_events(config.hook,evidence,ctx)
        if config.hook.voice_provider!="none" and hook_manifest["selected"]["text"]:
            voice_config=config.model_copy(deep=True)
            if config.hook.voice_provider=="local": voice_config.tts_provider="local";voice_config.voice=config.hook.voice_id or config.language
            elif config.hook.voice_id: voice_config.voice=config.hook.voice_id
            hook_key=_hash({"hook_text":hook_manifest["selected"]["text"],"provider":voice_config.tts_provider,"voice":voice_config.voice,"model":voice_config.tts_model,"speed":voice_config.speech_speed})
            hook_voice=_voice(hook_manifest["selected"]["text"],voice_config,cache/"hook-voice"/hook_key,ctx,client)
            if hook_voice["duration"]>config.hook.duration+.05:
                raise ValueError(f"Голос хука длится {hook_voice['duration']:.1f} с, больше выбранных {config.hook.duration:g} с. Увеличьте длительность хука; текст не обрезается.")
        atomic_json(output_dir/"hook.json",hook_manifest)
    width, height = config.output_size()
    from studio.paths import resource_root
    fonts_dir=str(custom_font_dir or resource_root()/"assets"/"fonts").replace("\\","/").replace(":","\\:").replace("'","\\'")
    brand_path=None
    if config.branding.enabled:
        from studio.branding import render_brand_overlay
        brand_path=output_dir/"brand-overlay.png"
        render_brand_overlay((width,height),config.branding,brand_path)
    native_width, native_height = config.native_size()
    target_frames = round((config.target_duration_seconds if config.duration_mode == "exact" else total_duration) * config.fps)
    rendered, image_paths, provenance = [], [], []
    local_identity=None
    if config.animation_provider=="local":
        directory=Path(config.local_model_dir)
        local_identity=_hash([(str(path.relative_to(directory)),path.stat().st_size,path.stat().st_mtime_ns) for path in sorted(directory.rglob("*.safetensors"))])
    previous_frame = 0
    for index, (scene, audio, timed) in enumerate(zip(scenes, voices, plan_scenes)):
        ctx.check_cancel()
        scene_id = scene["id"]
        image_params = {"v": ENGINE_VERSION, "provider": config.image_provider, "model": config.image_model,
                        "prompt": scene["visual_prompt"], "seed": config.seed+index, "size": config.image_size()}
        asset_path = None
        if config.image_provider == "assets":
            asset = ctx.asset(config.image_asset_ids[index])
            asset_path = Path(asset["path"])
            image_params["asset_hash"] = _file_hash(asset_path)
        image_dir = cache / "image" / _hash(image_params)
        image_dir.mkdir(parents=True, exist_ok=True)
        image_path = image_dir / "image.png"
        image_cached = _cached(image_dir, ["image.png"])
        image_hits += int(bool(image_cached))
        if not image_cached:
            temporary = image_dir / "image.partial.png"
            if config.image_provider == "demo":
                render_illustration(scene["visual_prompt"], scene["narration"], temporary, config.image_size(), config.seed+index)
            elif config.image_provider == "assets":
                with Image.open(asset_path) as supplied:
                    supplied.convert("RGB").save(temporary)
            else:
                client.generate_image(scene["visual_prompt"], config.image_model, *config.image_size(), temporary, seed=config.seed+index, scene_id=scene_id)
            with Image.open(temporary) as checked:
                checked.verify()
            ctx.check_cancel()
            os.replace(temporary, image_path)
            _cache_manifest(image_dir, ["image.png"], image_params)
        image_paths.append(image_path)
        ctx.progress(.25 + .50 * index/len(scenes), "images", f"Сцена {index+1}/{len(scenes)}: изображение готово")
        scene_provider = config.animation_provider if index in config.animation_indices() else "camera"
        shot_width,shot_height = config.image_size() if scene_provider=="camera" else (native_width,native_height)
        shot_count = 1 if config.animation_mode == "loop" else math.ceil(audio["duration"] / config.clip_seconds)
        clips = []
        for shot in range(shot_count):
            ctx.check_cancel()
            motion_params = {"v": ENGINE_VERSION, "image": _file_hash(image_path), "prompt": scene["motion_prompt"],
                             "provider": scene_provider, "model": config.animation_model, "device":config.local_device, "local_model_identity":local_identity,
                             "resolution": f"{shot_width}x{shot_height}" if scene_provider=="camera" else config.animation_resolution, "size": (shot_width,shot_height),
                             "seconds": config.clip_seconds, "seed": config.seed+index*1000+shot}
            motion_dir = cache / "motion" / _hash(motion_params)
            motion_dir.mkdir(parents=True, exist_ok=True)
            motion_path = motion_dir / "motion.mp4"
            motion_cached = _cached(motion_dir, ["motion.mp4"])
            motion_hits += int(bool(motion_cached))
            if not motion_cached:
                if scene_provider == "camera":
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
                metadata = probe(motion_path)
                if metadata.get("width", 0) < 1 or metadata["duration"] < config.clip_seconds - .1:
                    raise ValueError("Анимация не покрывает запрошенную длительность. Статичные кадры не подставляются.")
                _cache_manifest(motion_dir, ["motion.mp4"], {**motion_params, "actual_provider": actual_provider})
            else:
                actual_provider = motion_cached["actual_provider"]
            if config.animation_mode == "loop":
                # The procedural trajectories are already periodic. AI clips get
                # an explicit short end-to-start crossfade, always forward.
                if scene_provider in {"local", "fal"}:
                    cycle_path = motion_dir / "motion_cycle.mp4"
                    if not cycle_path.is_file():
                        _cycle(motion_path, cycle_path, ctx)
                    clips.append(cycle_path)
                else:
                    clips.append(motion_path)
            else:
                clips.append(motion_path)
            provenance.append({"scene_id": scene_id, "shot": shot, "image_key": image_dir.name, "motion_key": motion_dir.name,
                               "seed": motion_params["seed"], "actual_provider": actual_provider, "cached": bool(motion_cached)})
        end_frame = target_frames if index == len(scenes)-1 else round(timed["end"] / total_duration * target_frames)
        frames = max(1, end_frame - previous_frame)
        segment_start = previous_frame / config.fps
        segment_end = (previous_frame + frames) / config.fps
        previous_frame += frames
        scene_cues = [{**cue, "start": max(0, cue["start"]-segment_start), "end": min(segment_end-segment_start, cue["end"]-segment_start), "words":[{**w,"start":max(0,w["start"]-segment_start),"end":min(segment_end-segment_start,w["end"]-segment_start)} for w in cue.get("words",[]) if w["end"]>segment_start and w["start"]<segment_end]}
                      for cue in cues if cue["end"] > segment_start and cue["start"] < segment_end]
        write_captions(scene_cues, output_dir, config, stem=scene_id)
        source_args = ["-stream_loop", "-1", "-i", str(clips[0])]
        if config.animation_mode == "continuous":
            listing = output_dir / f"{scene_id}-shots.ffconcat"
            _write_concat(listing, clips)
            source_args = ["-f", "concat", "-safe", "0", "-i", str(listing)]
        segment = output_dir / f"{scene_id}.mp4"
        temporary = output_dir / f"{scene_id}.partial.mp4"
        filters = _fit_filter(width, height, config.fit) + f",fps={config.fps}"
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
        timed.update(render_start=segment_start, render_end=segment_end, image_cache_key=image_dir.name)
    listing = output_dir / "scenes.ffconcat"
    _write_concat(listing, rendered)
    ctx.progress(.83, "export", "Сборка MP4 и единой звуковой дорожки")
    temporary = output_dir / "output.partial.mp4"
    final_duration = target_frames / config.fps
    ctx.run([ffmpeg(), "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
             "-i", str(output_dir / "narration.wav"), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "aac",
             "-b:a", "192k", "-ar", "48000", "-af", "loudnorm=I=-16:TP=-1.5:LRA=11,apad", "-t", str(final_duration),
             "-movflags", "+faststart", str(temporary)], timeout=7200)
    if hook_manifest:
        # The narration remains complete. Extend adds an explicit prefix and
        # shifts all exported caption/chapter timestamps by the same duration.
        selected_text=hook_manifest["selected"]["text"]
        if config.hook.duration_mode=="extend":
            from studio.subtitles import write_subtitles
            from studio.models import Cue,Subtitles
            prefix_frames=round(config.hook.duration*config.fps);shift=prefix_frames/config.fps
            folder=output_dir/"hook-prefix";folder.mkdir(exist_ok=True)
            write_subtitles([Cue(start=0,end=shift,text=selected_text)] if selected_text else [],Subtitles(position="center",size=70,background=True,animation="pop"),folder,width,height)
            audioargs=["-i",str(hook_voice["path"])] if hook_voice else ["-f","lavfi","-i","anullsrc=r=48000:cl=mono"]
            prefix=folder/"prefix.mp4"
            ctx.run([ffmpeg(),"-nostdin","-v","error","-y","-loop","1","-framerate",str(config.fps),"-i",str(image_paths[0]),*audioargs,"-vf",_fit_filter(width,height,config.fit)+f",ass=captions.ass:fontsdir='{fonts_dir}'","-frames:v",str(prefix_frames),"-af","apad","-t",str(shift),"-c:v","libx264","-preset","veryfast","-crf","20","-pix_fmt","yuv420p","-threads","2","-c:a","aac","-ar","48000","-ac","1",str(prefix)],cwd=folder,timeout=7200)
            concat=folder/"extend.ffconcat";_write_concat(concat,[prefix,temporary]);extended=output_dir/"hook-extended.mp4"
            ctx.run([ffmpeg(),"-nostdin","-v","error","-y","-f","concat","-safe","0","-i",str(concat),"-c","copy","-movflags","+faststart",str(extended)],timeout=7200)
            os.replace(extended,temporary);final_duration+=shift
            for scene in plan_scenes:
                for k in ("start","end","render_start","render_end"): scene[k]+=shift
            cues=[{**cue,"start":cue["start"]+shift,"end":cue["end"]+shift,"words":[{**word,"start":word["start"]+shift,"end":word["end"]+shift} for word in cue.get("words",[])]} for cue in cues]
            if selected_text: cues.insert(0,{"start":0,"end":shift,"text":selected_text})
            write_captions(cues,output_dir,config)
            atomic_json(output_dir/"subtitle_cues.json",{"text_source":"narration_script_plus_explicit_hook","timing_source":"measured_phrase_audio","cues":cues})
            hook_manifest["time_map"]={"prefix_seconds":shift,"content_to_final":"t + prefix_seconds","reversible":True}
        elif hook_voice:
            mixed=output_dir/"hook-voice-mixed.mp4"
            graph=f"[0:a]volume='{config.hook.source_volume}':enable='between(t,0,{config.hook.duration})'[base];[base][1:a]amix=inputs=2:duration=first:normalize=0[a]"
            ctx.run([ffmpeg(),"-nostdin","-v","error","-y","-i",str(temporary),"-i",str(hook_voice["path"]),"-filter_complex",graph,"-map","0:v","-map","[a]","-c:v","copy","-c:a","aac","-movflags","+faststart",str(mixed)],timeout=7200)
            os.replace(mixed,temporary)
        atomic_json(output_dir/"hook.json",hook_manifest)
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
            source=output_dir/"thumbnail-source.png"
            client.generate_image(config.thumbnail_style.generation_prompt or config.visual_style+". "+config.title,config.image_model,*config.image_size(),source,seed=config.seed,scene_id="thumbnail")
        thumbmeta=render_thumbnail(source,output_dir/"thumbnail.jpg",config.thumbnail_style,title=config.title,orientation=config.orientation)
        thumbmeta.update(source=config.thumbnail_style.source, image_generation_paid=config.thumbnail_style.source=="generate", api_cost_usd=None if config.thumbnail_style.source=="generate" else 0, composition_api_cost_usd=0)
        atomic_json(output_dir/"thumbnail.json",thumbmeta)
    metadata = {"title": config.title, "description": narration[:4500], "tags": ["история", "Felinema"],
                "chapters": [{"start": round(s["render_start"], 3), "title": s["heading"]} for s in plan_scenes],
                "contains_synthetic_media": True, "format": "short" if config.orientation != "landscape" and final_duration <=180 else "long",
                "published": False}
    if text_client and config.resolved_text_provider() != "local_rules":
        written = _llm_json(text_client.generate_text(
            "Return JSON {title:string,description:string,tags:[string]} grounded ONLY in the provided narrated story. "
            "Do not add facts or events. Do not call it verified news. Language=" + config.language + ". Story=" + narration,
            config.text_model, stage="metadata"))
        if any(not isinstance(written.get(key), str) or not written[key].strip() for key in ("title", "description")):
            raise ValueError("Модель вернула неполные метаданные.")
        if not isinstance(written.get("tags"), list) or any(not isinstance(tag, str) for tag in written["tags"]):
            raise ValueError("Модель вернула некорректные теги.")
        metadata.update(title=written["title"][:100], description=written["description"][:4500], tags=written["tags"][:20])
    atomic_json(output_dir / "metadata.json", metadata)
    plan = {"mode": config.mode, "original_script": config.script_text, "narration_script": narration, "scenes": plan_scenes,
            "target_duration_seconds": config.target_duration_seconds, "measured_narration_seconds": raw_duration,
            "duration": final_duration, "output": {"width": width, "height": height, "fps": config.fps, "codec": "h264", "fit": config.fit},
            "native_animation_resolution": config.animation_resolution, "animation_provider": config.animation_provider,
            "unique_ai_animation_seconds": sum(config.clip_seconds for p in provenance if p["actual_provider"].get("ai_generated") or p["actual_provider"].get("provider")=="fal"), "unique_animation_seconds":len(provenance)*config.clip_seconds, "coverage_mode": config.animation_mode,
            "caption_timing": "manual" if config.subtitle_cues else "provider_word_alignment" if all(bool(cue.get("words")) for cue in cues) else "measured_phrase_audio", "is_ai_i2v": config.animation_provider in {"fal","local"} and bool(config.animation_indices()), "animated_scene_count":len(config.animation_indices()),
            "originality":originality, "hook":hook_manifest, "branding":config.branding.model_dump(), "cache_hits": {"audio": audio_hits, "images": image_hits, "motion": motion_hits}}
    atomic_json(output_dir / "plan.json", plan)
    atomic_json(output_dir / "timeline.json", plan)
    atomic_json(output_dir / "provenance.json", {"engine": ENGINE_VERSION, "scenes": provenance, "paid_calls": False if not client else "see durable provider journal"})
    atomic_json(output_dir / "verification.json", {**verification, "width": actual["width"], "height": actual["height"],
                "duration": actual["duration"], "has_audio": actual["has_audio"], "caption_words_match": True,
                "caption_timing": plan["caption_timing"], "windows_tested": False})
    ctx.progress(1, "done", "Видео готово и проверено")
    files = [p.name for p in output_dir.iterdir() if p.is_file() and ".partial." not in p.name and p.suffix in {".json", ".mp4", ".wav", ".jpg", ".srt", ".ass", ".diff"}]
    return {"files": sorted(files), "output": "output.mp4", "outputs": [{"filename": "output.mp4", **actual}],
            "plan": plan, "warnings": preflight["warnings"], "estimate": actual_estimate, "cache_hits": plan["cache_hits"],
            "duration": final_duration, "demo": config.animation_provider == "demo", "paid_api_calls": 0 if not client else None}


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
