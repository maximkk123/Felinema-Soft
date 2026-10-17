"""Measured shot-length mapping and local montage, independent of voice/generation.

The source analysis remains immutable. Repeating its measured cut candidates is
an explicitly accepted editorial decision, not recovery of the source EDL.
"""
import math
import os
from pathlib import Path

from .runtime import atomic_json, ffmpeg
from .story_reference_analysis import digest, file_hash, read_analysis

VERSION = "reference-rhythm-repeat-v1"
MAX_SHOTS = 64


def measured_mapping(config, binding, profile, directory, *, require_acceptance=True):
    """Validate before any voice/image/API work; never parse prose as instructions."""
    execution = binding.execution
    if execution is None:
        return None
    if "rhythm" not in binding.fields:
        raise ValueError("Повтор ритма внутри блока требует выбранного свойства «Монтажный ритм».")
    if "transitions" in binding.fields:
        raise ValueError("Тип перехода исходника не измерен: перенос transitions unsupported. Снимите это свойство и явно выберите авторскую склейку или crossfade в плане ритма.")
    selected = next(row for row in profile["observations"] if row["field"] == "rhythm")
    if selected["provenance"] != "measured":
        raise ValueError("Исполняемый ритм требует неизменённого измеренного наблюдения; текст пользователя/VLM не является монтажной шкалой.")
    analysis = read_analysis(directory, profile["analysis_id"])
    if analysis.get("digest") != profile["analysis_digest"] or analysis.get("status") != "completed":
        raise ValueError("Измерения ритма не соответствуют утверждённой версии профиля.")
    if not analysis["coverage"]["scene_scan_complete"] or analysis["source"]["type"] != "video":
        raise ValueError("Повтор ритма требует полного измеренного прохода видеоинтервала.")
    lengths = analysis["measurements"]["shot_lengths_seconds"]
    if not lengths or len(lengths) > MAX_SHOTS or any(not math.isfinite(x) or x < 2/config.fps for x in lengths):
        raise ValueError("Измеренные планы слишком коротки либо их больше 64; выберите другой интервал явно.")
    if abs(sum(lengths) - (analysis["interval"][1] - analysis["interval"][0])) > 1e-5:
        raise ValueError("Сумма измеренных планов не совпадает с интервалом анализа.")
    known = [b.block_id for b in config.story_blocks] or [f"scene-{i+1:03d}" for i in range(config.generation_count)]
    scope = binding.block_ids or known
    if not set(scope) <= set(known):
        raise ValueError("Область ритма содержит неизвестный блок.")
    from .camera import effective_camera, camera_path
    animated = config.animation_indices()
    for index, ident in enumerate(known):
        block = config.story_blocks[index] if config.story_blocks else None
        if ident in scope and index not in animated and not (block and block.clip_asset_id):
            camera = effective_camera(config, ident, index)
            if camera.enabled and camera.preset != "auto":
                path = camera_path(camera,index)
                if path["zoom_start"] == path["zoom_end"] and path["center_start"] == path["center_end"]:
                    raise ValueError(f"{ident}: статичная камера повторяет одинаковый кадр; выберите движение или клип для видимых смен планов.")
    transition_frames = round(execution.transition_seconds*config.fps) if execution.transition == "crossfade" else 0
    if execution.transition == "crossfade" and transition_frames < 1:
        raise ValueError("Crossfade округляется до нуля кадров; увеличьте длительность или явно выберите прямую склейку.")
    if transition_frames and any(round(x*config.fps) <= transition_frames for x in lengths):
        raise ValueError("Crossfade длиннее измеренного плана: уменьшите переход явно.")
    mapping = {"version": VERSION, "analysis_digest": analysis["digest"], "profile_digest": profile["digest"],
               "block_ids": sorted(scope), "fps": config.fps, "shot_lengths_seconds": lengths,
               "mode": execution.mode, "transition": execution.transition,
               "transition_frames": transition_frames, "transition_requested_seconds": execution.transition_seconds if transition_frames else 0,
               "source_transition_classification": "unknown", "transition_origin": "explicit_user_choice",
               "visual_policy": "restart_existing_media_and_selected_camera_per_shot",
               "source_media_inserted": False, "voice_policy": "unchanged_complete_pcm"}
    mapping["digest"] = digest(mapping)
    if require_acceptance and execution.accepted_mapping_digest != mapping["digest"]:
        raise ValueError("Сначала просмотрите и явно примените план «Повтор ритма внутри блока»; профиль, область или частота кадров изменились.")
    return mapping


def block_shot_plan(mapping, block_id, frames):
    """Quantize cumulative boundaries, preserving every target frame and word."""
    if isinstance(frames, bool) or not isinstance(frames, int) or frames < 1:
        raise ValueError("Длина блока должна быть положительным целым числом кадров.")
    if mapping["transition"] == "crossfade" and mapping["transition_frames"] < 1:
        raise ValueError("Crossfade должен занимать хотя бы один кадр; нулевой переход не заменяется склейкой.")
    lengths = mapping["shot_lengths_seconds"]
    fps = mapping["fps"]
    shots = []; start = 0; accumulated = 0.0
    while start < frames:
        i = len(shots); source_index = i % len(lengths)
        accumulated += lengths[source_index]
        measured_end = round(accumulated*fps)
        end = min(frames, measured_end)
        if end <= start:
            raise ValueError("Квантование ритма создало пустой план; выберите более длинные планы.")
        if i >= MAX_SHOTS:
            raise ValueError(f"{block_id}: больше {MAX_SHOTS} планов внутри блока; сократите область или выберите другой ритм.")
        transition = mapping["transition_frames"] if start else 0
        if transition >= end-start or (shots and transition >= shots[-1]["frames"]):
            raise ValueError(f"{block_id}: переход не помещается в последний/соседний план; уменьшите его явно. Озвучка не обрезается.")
        shots.append({"index": i, "source_length_index": source_index, "cycle": i//len(lengths),
                      "start_frame": start, "end_frame": end, "frames": end-start,
                      "measured_seconds": lengths[source_index], "actual_seconds": (end-start)/fps,
                      "quantization_seconds": measured_end/fps-accumulated,
                      "last_shortened": end < measured_end, "transition_in_frames": transition})
        start = end
    for i, shot in enumerate(shots):
        # Outgoing handles overlap the next shot. They never subtract its time.
        shot["outgoing_handle_frames"] = mapping["transition_frames"] if i+1 < len(shots) else 0
    result = {"version": VERSION, "mapping_digest": mapping["digest"], "block_id": block_id,
              "fps": fps, "total_frames": frames, "duration_seconds": frames/fps,
              "transition": mapping["transition"], "shots": shots,
              "diff": {"original_blocks": 1, "result_blocks": 1, "visual_shots": len(shots),
                       "additional_cycle_shots": max(0, len(shots)-len(lengths)),
                       "completed_cycles": len(shots)//len(lengths),
                       "last_shortened": shots[-1]["last_shortened"],
                       "quantization_seconds": [s["quantization_seconds"] for s in shots],
                       "speech_changes": [], "block_timing_changes": [],
                       "visual_handle_frames": sum(s["outgoing_handle_frames"] for s in shots)}}
    result["digest"] = digest(result)
    return result


def scene_mapping(resolved, block_id):
    found = [ref["execution"] for ref in resolved if ref.get("execution") and block_id in ref["execution"]["block_ids"]]
    if len(found) > 1:
        raise ValueError(f"{block_id}: конфликт нескольких исполняемых профилей ритма; выберите один явно.")
    return found[0] if found else None


def render_shot_plan(plan, *, source_args, source_identity, filter_for_frames, cache, ctx):
    """Local visual assembly only. Input audio is explicitly discarded."""
    from autotube.story import _artifact_lock, _cached, _cache_manifest, _write_concat
    from .media import verify_video
    filters = [filter_for_frames(shot["frames"] + shot["outgoing_handle_frames"]) for shot in plan["shots"]]
    identity = {"version": VERSION, "plan": plan["digest"], "source": source_identity, "filters": filters}
    directory = Path(cache)/"reference-montage"/digest(identity)
    directory.mkdir(parents=True, exist_ok=True)
    output = directory/"montage.mp4"
    with _artifact_lock(directory/".lock", ctx):
        cached = _cached(directory, ["montage.mp4"])
        if not cached:
            shots = []
            for shot, filters in zip(plan["shots"], filters):
                ctx.check_cancel()
                path = directory/f"shot-{shot['index']:03d}.mp4"
                ctx.run([ffmpeg(), "-nostdin", "-v", "error", "-y", "-filter_threads", "1", *source_args,
                         "-vf", filters, "-frames:v", str(shot["frames"]+shot["outgoing_handle_frames"]),
                         "-an", "-c:v", "libx264", "-preset", "veryfast", "-crf", "0", "-pix_fmt", "yuv420p", "-threads", "2", str(path)], timeout=7200)
                metadata = verify_video(path, ctx=ctx)
                if abs(metadata["duration"]-(shot["frames"]+shot["outgoing_handle_frames"])/plan["fps"]) > .51/plan["fps"]:
                    raise ValueError("Недостаточно visual handles для полного перехода; блок и голос не сокращаются.")
                shots.append(path)
            temporary = directory/"montage.partial.mp4"
            if plan["transition"] == "cut" or len(shots) == 1:
                listing = directory/"shots.ffconcat"; _write_concat(listing, shots)
                ctx.run([ffmpeg(), "-nostdin", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", str(listing),
                         "-an", "-c:v", "copy", str(temporary)], timeout=7200)
            else:
                # At most two decoder inputs, including a 64-shot 4K scene.
                # Each boundary consumes an outgoing visual handle and the
                # first incoming frames; steady portions fill the exact clock.
                pieces = []
                encode = ["-an","-c:v","libx264","-preset","veryfast","-crf","0","-pix_fmt","yuv420p","-threads","2"]
                for i, shot in enumerate(plan["shots"]):
                    incoming = shot["transition_in_frames"]
                    if incoming:
                        prior = plan["shots"][i-1]
                        normalize = f"setpts=PTS-STARTPTS,fps={plan['fps']},settb=AVTB"
                        graph = (f"[0:v]trim=start_frame={prior['frames']}:end_frame={prior['frames']+incoming},{normalize}[a];"
                                 f"[1:v]trim=end_frame={incoming},{normalize}[b];"
                                 f"[a][b]xfade=transition=fade:duration={incoming/plan['fps']:.12f}:offset=0,fps={plan['fps']}[v]")
                        blend = directory/f"blend-{i:03d}.mp4"
                        ctx.run([ffmpeg(),"-nostdin","-v","error","-y","-filter_complex_threads","1",
                                 "-i",str(shots[i-1]),"-i",str(shots[i]),"-filter_complex",graph,"-map","[v]",
                                 "-frames:v",str(incoming),*encode,str(blend)],timeout=7200)
                        pieces.append(blend)
                    steady = directory/f"steady-{i:03d}.mp4"
                    ctx.run([ffmpeg(),"-nostdin","-v","error","-y","-filter_threads","1","-i",str(shots[i]),
                             "-vf",f"trim=start_frame={incoming}:end_frame={shot['frames']},setpts=PTS-STARTPTS,fps={plan['fps']}",
                             "-frames:v",str(shot["frames"]-incoming),*encode,str(steady)],timeout=7200)
                    pieces.append(steady)
                listing = directory/"pieces.ffconcat"; _write_concat(listing,pieces)
                ctx.run([ffmpeg(),"-nostdin","-v","error","-y","-f","concat","-safe","0","-i",str(listing),
                         "-an","-c:v","copy",str(temporary)],timeout=7200)
            metadata = verify_video(temporary, ctx=ctx)
            if abs(metadata["duration"]-plan["duration_seconds"]) > .51/plan["fps"]:
                raise ValueError("Монтаж ритма изменил длительность; результат не применяется.")
            os.replace(temporary, output)
            _cache_manifest(directory, ["montage.mp4"], identity)
            for path in shots: path.unlink()
            for path in directory.glob("blend-*.mp4"): path.unlink()
            for path in directory.glob("steady-*.mp4"): path.unlink()
        metadata = verify_video(output, ctx=ctx)
    return output, {"cache_key": directory.name, "cached": bool(cached), "sha256": file_hash(output),
                    "metadata": metadata, "plan": plan, "source_media_inserted": False,
                    "new_generation_calls": 0, "source_audio_used": False}


def preview_execution(config, directory):
    from .story_reference_profiles import compile_story_reference_directives
    resolved = compile_story_reference_directives(config, directory, require_execution_acceptance=False)
    mappings = [{**ref["execution"],"binding_index":i} for i,ref in enumerate(resolved) if ref.get("execution")]
    blocks = {b.block_id:b for b in config.story_blocks}
    previews = []; conflicts = []
    for mapping in mappings:
        for ident in mapping["block_ids"]:
            block = blocks.get(ident)
            seconds = (block.target_duration_seconds or len(block.text)/config.speech_chars_per_second) if block else config.target_duration_seconds/config.generation_count
            try:
                previews.append({"estimated":True,"timing_source":"text_length_or_requested_duration_not_measured_voice",
                                 **block_shot_plan(mapping,ident,max(1,round(seconds*config.fps)))})
            except ValueError as exc:
                conflicts.append({"block_id":ident,"estimated":True,"message":str(exc)})
    return {"mappings": mappings, "timing": "measured_full_voice_determines_final_frames",
            "estimated_plans":previews,
            "preserved": ["authored_blocks", "full_narration", "block_duration", "voice_cache", "image_cache", "motion_cache"],
            "changes": ["Повтор ритма внутри блока", "Перезапуск выбранной камеры/готового клипа в каждом плане",
                        "Квантование границ по FPS; последний план может стать короче",
                        "Crossfade использует дополнительные visual handles без сокращения звуковой дорожки"],
            "unsupported": ["Автоматическое распознавание переходов", "Восстановление EDL", "Копирование художественной композиции"],
            "conflicts": conflicts}


def register_reference_execution_api(app, directory):
    from autotube.models import StoryConfig

    @app.post("/api/story/references/execution-preview")
    def preview(body: StoryConfig):
        return preview_execution(body, directory)
