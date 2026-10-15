"""Local animation: transparent procedural demo and isolated, opt-in LTX I2V."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys

from PIL import Image, ImageDraw, ImageFilter

LTX_ID = "Lightricks/LTX-Video-0.9.5"
LTX_REVISION = "e58e28c39631af4d1468ee57a853764e11c1d37e"


def procedural_animation(image: Path, output: Path, *, width: int, height: int,
                         seconds: float, seed: int, ctx) -> dict:
    """Animate actual independent cloud and light objects, without an AI claim."""
    from studio.runtime import ffmpeg
    output.parent.mkdir(parents=True, exist_ok=True)
    cloud_path, light_path = output.parent / "cloud.png", output.parent / "light.png"
    cloud = Image.new("RGBA", (max(60, width // 5), max(30, height // 8)))
    draw = ImageDraw.Draw(cloud)
    w, h = cloud.size
    for x, y, r in ((.18, .65, .18), (.38, .4, .27), (.6, .53, .25), (.8, .67, .16)):
        draw.ellipse((int((x-r)*w), int((y-r)*h), int((x+r)*w), int((y+r)*h)), fill=(230, 236, 246, 64))
    cloud.filter(ImageFilter.GaussianBlur(max(1, h//15))).save(cloud_path)
    light = Image.new("RGBA", (max(12, width//40), max(12, width//40)))
    painter = ImageDraw.Draw(light)
    s = light.width
    painter.ellipse((2, 2, s-2, s-2), fill=(255, 218, 130, 150))
    light.filter(ImageFilter.GaussianBlur(max(1, s//6))).save(light_path)
    phase = seed % 11 / 11
    period = f"2*PI*t/{seconds:.8f}"
    graph = (
        f"[0:v]scale={width}:{height}:flags=lanczos,setsar=1[bg];"
        f"[bg][1:v]overlay=x='W*0.3+W*0.05*sin({period}+{phase})':y='H*0.16+H*0.015*cos({period})':shortest=1[c];"
        f"[c][2:v]overlay=x='W*0.7+W*0.08*sin({period}+{phase})':y='H*0.56+H*0.08*cos({period}+{phase})':shortest=1,format=yuv420p[v]"
    )
    temporary = output.with_name(output.stem + ".partial.mp4")
    command = [ffmpeg(), "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-filter_complex_threads", "1"]
    for path in (image, cloud_path, light_path):
        command.extend(["-loop", "1", "-framerate", "15", "-i", str(path)])
    command.extend(["-filter_complex", graph, "-map", "[v]", "-an", "-t", str(seconds), "-r", "15",
                    "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-threads", "2", str(temporary)])
    ctx.run(command, timeout=600)
    ctx.check_cancel()
    os.replace(temporary, output)
    return {"provider": "local_procedural_demo", "model": "pillow-cloud-and-light-v1", "ai_generated": False,
            "motion": "independently moving clouds and glowing objects", "native_width": width, "native_height": height}


def camera_animation(image: Path, output: Path, *, width: int, height: int, seconds: float, seed: int, ctx) -> dict:
    """Explicit camera motion for Faceless/static scenes; never AI I2V."""
    from studio.runtime import ffmpeg
    output.parent.mkdir(parents=True,exist_ok=True)
    frames=max(1,round(seconds*24))
    zoom=f"1.04+0.025*sin(on/{frames}*2*PI)"
    vf=f"scale={width*2}:{height*2}:force_original_aspect_ratio=increase,crop={width*2}:{height*2},zoompan=z='{zoom}':x='iw/2-iw/zoom/2':y='ih/2-ih/zoom/2':d={frames}:s={width}x{height}:fps=24,format=yuv420p"
    temporary=output.with_name(output.stem+'.partial.mp4')
    ctx.run([ffmpeg(),'-nostdin','-v','error','-y','-i',str(image),'-vf',vf,'-frames:v',str(frames),'-an','-c:v','libx264','-preset','veryfast','-threads','2',str(temporary)],timeout=600)
    ctx.check_cancel();os.replace(temporary,output)
    return {'provider':'local_camera','model':'periodic-camera-v1','ai_generated':False,'motion':'explicit camera zoom','native_width':width,'native_height':height}


def local_status(python: str = "", model_dir: str = "", *, device: str = "auto") -> dict:
    if not python or not model_dir:
        return {"ready": False, "errors": ["Укажите отдельный Python LTX и каталог заранее загруженной модели."],
                "model": LTX_ID, "revision": LTX_REVISION, "downloads_automatic": False}
    executable = Path(python)
    directory = Path(model_dir)
    if not executable.is_file() or not directory.is_dir():
        return {"ready": False, "errors": ["Не найден Python или каталог локальной модели."], "downloads_automatic": False}
    try:
        result = subprocess.run([str(executable), str(Path(__file__).resolve()), "--probe", str(directory), device],
                                capture_output=True, timeout=35, check=False,
                                env=_offline_env(), creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        data = json.loads(result.stdout.decode("utf-8").strip().splitlines()[-1])
        return data
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {"ready": False, "errors": ["Не удалось проверить изолированную среду LTX (torch, diffusers, CUDA и веса)."], "downloads_automatic": False}


def _offline_env():
    values = {k: v for k, v in os.environ.items() if not any(part in k.upper() for part in ("KEY", "TOKEN", "SECRET", "PASSWORD"))}
    values.update(HF_HUB_OFFLINE="1", TRANSFORMERS_OFFLINE="1", HF_HUB_DISABLE_TELEMETRY="1", DO_NOT_TRACK="1")
    return values


def generate_local_animation(image: Path, prompt: str, output: Path, *, python: str,
                             model_dir: str, width: int, device: str = "auto", height: int, seconds: float,
                             seed: int, ctx) -> dict:
    from studio.runtime import atomic_json
    status = local_status(python, model_dir, device=device)
    if not status["ready"]:
        raise RuntimeError("LTX: " + "; ".join(status["errors"]))
    request = output.parent / "ltx-request.json"
    atomic_json(request, {"image": str(image), "prompt": prompt, "output": str(output), "model_dir": model_dir,
                          "width": width, "height": height, "seconds": seconds, "seed": seed, "device":device})
    from studio.local_compute import run_local_compute
    run_local_compute(ctx, [python, str(Path(__file__).resolve()), "--generate", str(request)], stage="local_ltx", timeout=3600)
    return {"provider": "local_ltx", "model": LTX_ID, "revision": LTX_REVISION, "ai_generated": True, "device":status["device"], "native_width":width//32*32, "native_height":height//32*32, "steps":30, "weight_sources":status.get("weight_sources",[]), "text_encoder_variant":status.get("text_encoder_variant","local_snapshot")}


def _probe_worker(directory: Path, device: str = "auto") -> dict:
    import torch
    from diffusers import LTXImageToVideoPipeline
    errors=[];warnings=[];gpu=None
    available=torch.cuda.is_available()
    selected="cuda" if device=="auto" and available else "cpu" if device=="auto" else device
    if selected=="cuda":
        if not available: errors.append("CUDA не обнаружена. Для экспериментального медленного запуска выберите CPU.")
        else:
            props=torch.cuda.get_device_properties(0)
            gpu={"name":props.name,"vram_gb":round(props.total_memory/1024**3,2)}
            if props.total_memory<8*1024**3: errors.append("CUDA backend требует минимум 8 ГБ VRAM с offload.")
            if not torch.cuda.is_bf16_supported(): errors.append("CUDA GPU не поддерживает bfloat16.")
    else:
        warnings.append("CPU LTX — экспериментальный медленный режим: реальные веса и инференс, без облачной подмены; длительность зависит от RAM и процессора.")
    required=[directory/"model_index.json", directory/"tokenizer"/"tokenizer_config.json", directory/"tokenizer"/"spiece.model", directory/"scheduler"/"scheduler_config.json"]
    for component in ("text_encoder","transformer","vae"):
        required.append(directory/component/"config.json")
        folder=directory/component
        indexes=list(folder.glob("*.safetensors.index.json"))
        if indexes:
            for index in indexes:
                required.extend(folder/name for name in set(json.loads(index.read_text(encoding='utf-8'))["weight_map"].values()))
        elif not any(folder.glob("*.safetensors")):
            errors.append("Нет весов компонента "+component)
    absent=[str(path.relative_to(directory)) for path in required if not path.is_file()]
    if absent: errors.append("Неполный Diffusers snapshot: "+", ".join(absent))
    sources=[]
    manifest=directory/"conversion-manifest.json"
    if manifest.is_file():
        try: sources=sorted({item["source_repo"] for item in json.loads(manifest.read_text(encoding='utf-8')) if isinstance(item,dict) and item.get("source_repo")})
        except (ValueError,TypeError): warnings.append("Не удалось прочитать provenance локальных весов.")
    variant="community_fp8_T5_dequantized_to_bf16" if "comfyanonymous/flux_text_encoders" in sources else "local_snapshot"
    return {"ready":not errors,"errors":errors,"warnings":warnings,"weight_sources":sources,"text_encoder_variant":variant,"gpu":gpu,"device":selected,"torch":torch.__version__,"model":LTX_ID,"revision":LTX_REVISION,"downloads_automatic":False,"weight_size_gb":round(sum(p.stat().st_size for p in directory.rglob("*.safetensors"))/1024**3,2),"disk_free_gb":round(shutil.disk_usage(directory).free/1024**3,1)}


def _generate_worker(request):
    import torch
    from diffusers import LTXImageToVideoPipeline
    from diffusers.utils import export_to_video
    directory = Path(request["model_dir"])
    status = _probe_worker(directory, request.get("device","auto"))
    if not status["ready"]:
        raise RuntimeError("; ".join(status["errors"]))
    pipeline = LTXImageToVideoPipeline.from_pretrained(str(directory), torch_dtype=torch.bfloat16, local_files_only=True)
    if status["device"]=="cuda": pipeline.enable_model_cpu_offload()
    else:
        torch.set_num_threads(min(4,os.cpu_count() or 1))
        pipeline.to("cpu")
    pipeline.vae.enable_tiling()
    width, height = (int(request[k]) // 32 * 32 for k in ("width", "height"))
    frames = ((int(request["seconds"] * 24) + 7) // 8) * 8 + 1
    with Image.open(request["image"]) as image:
        result = pipeline(image=image.convert("RGB"), prompt=request["prompt"], width=width, height=height,
                          num_frames=frames, frame_rate=24, num_inference_steps=request.get("steps",30), max_sequence_length=request.get("max_sequence_length",128), generator=torch.Generator("cpu").manual_seed(request["seed"])).frames[0]
    output = Path(request["output"])
    temporary = output.with_name(output.stem + ".partial.mp4")
    export_to_video(result, str(temporary), fps=24)
    os.replace(temporary, output)


if __name__ == "__main__":
    clean = _offline_env()
    os.environ.clear()
    os.environ.update(clean)
    try:
        if sys.argv[1] == "--probe":
            print(json.dumps(_probe_worker(Path(sys.argv[2]),sys.argv[3] if len(sys.argv)>3 else "auto")))
        elif sys.argv[1] == "--generate":
            _generate_worker(json.loads(Path(sys.argv[2]).read_text(encoding="utf-8")))
        else:
            raise ValueError("Unknown operation")
    except Exception as exc:
        print(json.dumps({"ready": False, "errors": [f"{type(exc).__name__}: {str(exc)[:300]}"]}))
        sys.exit(1)
