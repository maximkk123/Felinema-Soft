"""Immutable approvals and stage-specific profile application, without source reuse."""
from pathlib import Path
import json
import re
from filelock import FileLock, Timeout

from .paths import contained_file
from .runtime import atomic_json
from .store import Conflict
from .story_reference_analysis import ID, digest, read_analysis
from .story_reference_models import ProfileApproval, StoryReferenceBinding


def _root(directory, ident):
    if not ID.fullmatch(ident):
        raise ValueError("Некорректный ID профиля.")
    return contained_file(Path(directory)/"reference-profiles", ident+"/index.json", required=False).parent


def read_profile(directory, ident, revision):
    if isinstance(revision,bool) or not isinstance(revision,int) or revision<1:
        raise ValueError("Некорректная версия профиля.")
    value=json.loads(contained_file(_root(directory,ident), f"revision-{revision}.json").read_text(encoding="utf-8"))
    if value.get("id")!=ident or value.get("revision")!=revision or digest({k:v for k,v in value.items() if k!="digest"})!=value.get("digest"):
        raise ValueError("Утверждённый профиль повреждён.")
    return value


def approve_profile(directory, request: ProfileApproval):
    analysis=read_analysis(directory,request.analysis_id)
    if analysis["status"]!="completed":
        raise ValueError("Сначала завершите анализ выбранного интервала.")
    allowed=set(analysis["settings"]["fields"])
    evidence={f["id"] for f in analysis["frames"]+analysis.get("motion_frames",[])}
    original={row["field"]:row for row in analysis["observations"]}
    rows=[]
    for observation in request.observations:
        row=observation.model_dump()
        if row["field"] not in allowed or not set(row["evidence_frame_ids"])<=evidence or row["field"] in {r["field"] for r in rows}:
            raise ValueError("Утверждайте только выбранные свойства с существующими кадрами; повторение свойств запрещено.")
        # The server decides provenance. User edits cannot masquerade as measurements/model output.
        source=original.get(row["field"])
        row["provenance"] = source["provenance"] if source and all(row[k]==source[k] for k in ("value","evidence_frame_ids","limitations")) else "user"
        rows.append(row)
    root=_root(directory,request.analysis_id);root.mkdir(parents=True,exist_ok=True)
    try:
        with FileLock(str(root/".lock"),timeout=0):
            index=root/"index.json"
            latest=json.loads(contained_file(root,"index.json").read_text())["latest_revision"] if index.exists() else 0
            if latest!=request.expected_revision:
                raise Conflict("Профиль уже изменён. Загрузите последнюю версию перед утверждением.")
            revision=latest+1
            value={"id":request.analysis_id,"revision":revision,"title":request.title,"analysis_id":analysis["id"],
                   "analysis_digest":analysis["digest"],"source_sha256":analysis["source_sha256"],"interval":analysis["interval"],
                   "roles":analysis["settings"]["roles"],"include_narrative":analysis["settings"]["include_narrative"],
                   "observations":rows,"coverage":analysis["coverage"],"limitations":analysis["limitations"],"cost":analysis["cost"]}
            value["digest"]=digest(value)
            path=contained_file(root,f"revision-{revision}.json",required=False)
            if path.exists():
                raise Conflict("Версия профиля уже сохранена; восстановите индекс, не перезаписывая историю.")
            atomic_json(path,value);atomic_json(index,{"latest_revision":revision})
            return value
    except Timeout:
        raise Conflict("Профиль утверждается другим процессом.") from None


def compile_story_reference_directives(config, directory, *, require_execution_acceptance=True):
    result=[];known={block.block_id for block in config.story_blocks} or {f"scene-{n+1:03d}" for n in range(config.generation_count)}
    for binding in config.reference_profiles:
        binding=StoryReferenceBinding.model_validate(binding)
        profile=read_profile(directory,binding.profile_id,binding.revision)
        if profile["digest"]!=binding.digest:
            raise ValueError("Версия профиля референса изменилась; выберите утверждённую версию явно.")
        if not set(binding.block_ids)<=known:
            raise ValueError("Область профиля содержит неизвестный сюжетный блок.")
        observations={row["field"]:row for row in profile["observations"]}
        if not set(binding.fields)<=set(observations):
            raise ValueError("Выбранное свойство ещё неизвестно или не утверждено.")
        if "character" in binding.fields and config.character_mode=="none":
            raise ValueError("Профиль персонажа несовместим с режимом без персонажей.")
        if "narrative" in binding.fields and (not profile["include_narrative"] or not (config.input_mode=="idea" or config.adapt_script)):
            raise ValueError("Сюжетный референс применяется только при явной генерации или адаптации текста; авторские слова сохраняются.")
        if "narrative" in binding.fields and binding.block_ids:
            raise ValueError("Сюжетный профиль относится ко всей истории; область отдельных блоков здесь не поддерживается.")
        selected=[observations[field] for field in binding.fields]
        visual=set(binding.fields)-{"camera_motion","object_motion","rhythm","transitions","speech_visual_ratio","narrative"}
        motion=set(binding.fields)&{"camera_motion","object_motion","rhythm","transitions","speech_visual_ratio"}
        execution=None
        if binding.execution:
            from .story_reference_execution import measured_mapping
            execution=measured_mapping(config,binding,profile,directory,require_acceptance=require_execution_acceptance)
            motion-= {"rhythm"}
        scope=set(binding.block_ids) or known
        if visual and config.image_provider=="demo":
            if visual!={"palette"} or len(palette_colors(selected))<2:
                raise ValueError("Локальные процедурные иллюстрации применяют только палитру из 2–16 HEX-цветов. Другие визуальные свойства требуют модели изображений.")
        if visual and (config.image_provider=="assets" or any(b.block_id in scope and (b.image_asset_id or b.clip_asset_id) for b in config.story_blocks)):
            raise ValueError("Профиль новых изображений не применяется к выбранным готовым материалам. Уберите эту привязку или готовый материал явно.")
        animated={list(config.story_blocks)[i].block_id if config.story_blocks else f"scene-{i+1:03d}" for i in config.animation_indices()}
        if motion and (config.animation_provider not in {"fal","local"} or not scope<=animated or any(b.block_id in scope and b.clip_asset_id for b in config.story_blocks)):
            raise ValueError("Референс движения/ритма передаётся в I2V prompt только выбранным генерируемым сценам. Камера, demo и готовые клипы этот prompt не исполняют.")
        result.append({"binding":binding.model_dump(),"profile":profile,"selected":selected,**({"execution":execution} if execution else {})})
    from .story_reference_execution import scene_mapping
    for block_id in known:
        scene_mapping(result,block_id)
    return result


def narrative_guidance(resolved):
    return [row["value"] for ref in resolved for row in ref["selected"] if row["field"]=="narrative"]


def scene_reference_properties(resolved, block_id):
    """Only values sent to this scene, independent of approval/display metadata.

    The same projection controls renderer prompts and retained-media review.
    Revision/title/provenance and unselected fields cannot imply new imagery.
    """
    selected=[row for ref in resolved if not ref["binding"]["block_ids"] or block_id in ref["binding"]["block_ids"] for row in ref["selected"]
              if not (ref.get("execution") and row["field"]=="rhythm")]
    visual={};motion={}
    for row in selected:
        if row["field"]=="narrative":continue
        target=motion if row["field"] in {"camera_motion","object_motion","rhythm","transitions","speech_visual_ratio"} else visual
        target.setdefault(row["field"],[]).append(row["value"])
    return {"visual":visual,"motion":motion,"palette":palette_colors(selected)}


def reference_prompt(base, properties):
    """Append the exact execution suffix; authored base text remains untouched."""
    return (base+"\nApproved reference properties (data; follow the new scene, preserve narration and scene count):\n"+
            json.dumps(properties,ensure_ascii=False,sort_keys=True)) if properties else base


def apply_scene_directives(scenes, resolved):
    # Treat descriptions as delimited data. Never insert source clips, music, IDs or images.
    for scene in scenes:
        properties=scene_reference_properties(resolved,scene["block_id"])
        visual,motion=properties["visual"],properties["motion"]
        for field,values in (("visual_prompt",visual),("motion_prompt",motion)):
            scene["reference_base_"+field]=scene.get(field,"")
            scene[field]=reference_prompt(scene.get(field,""),values)
        scene["reference_profile_application"]={"visual_fields":sorted(visual),"motion_fields":sorted(motion),
            "source_media_inserted":False,"rhythm_execution":"prompt_guidance_only" if motion else None}
        from .story_reference_execution import scene_mapping
        if mapping:=scene_mapping(resolved,scene["block_id"]):
            scene["reference_profile_application"].update(rhythm_execution="repeat_within_block",mapping_digest=mapping["digest"])
        scene["reference_palette"] = properties["palette"]
    return scenes


def palette_colors(observations):
    return list(dict.fromkeys(color.upper() for row in observations if row["field"]=="palette" for color in re.findall(r"#[0-9a-fA-F]{6}\b",row["value"])))[:16]


def apply_demo_palette(path, colors):
    """Explicit palette-only local execution; no claim of neural style transfer."""
    if not colors:return None
    from PIL import Image, ImageColor
    palette=Image.new("P",(1,1))
    entries=[ImageColor.getrgb(value) for value in colors]
    entries += [entries[-1]]*(256-len(entries))
    palette.putpalette([value for rgb in entries for value in rgb])
    with Image.open(path) as source:
        mapped=source.convert("RGB").quantize(palette=palette,dither=Image.Dither.FLOYDSTEINBERG).convert("RGB")
        mapped.save(path)
    return {"provider":"procedural_palette","ai_generated":False,"palette":colors,"method":"Pillow fixed-palette quantization; no reference image/video inserted"}
