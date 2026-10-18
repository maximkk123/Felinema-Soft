"""Mode-specific, read-only environment diagnostics; never installs or calls APIs."""
from __future__ import annotations

from .processes import run as run_process

import argparse
import importlib.metadata
import importlib.util
import json
import platform
import subprocess
import sys
import tempfile
from pathlib import Path

from .runtime import ffmpeg, ffprobe, redact


def diagnose(mode="export", *, model_path="", ltx_python="", ltx_model="", device="auto", smoke=False):
    checks=[]
    def record(name, ready, detail, required=True):
        checks.append({"name":name,"ready":bool(ready),"required":required,"detail":detail})
    record("python", (3,11)<=sys.version_info[:2]<(3,14), platform.python_version())
    for distribution, module in [("fastapi","fastapi"),("Pillow","PIL"),("numpy","numpy"),("scipy","scipy")]:
        installed=importlib.util.find_spec(module) is not None
        try: version=importlib.metadata.version(distribution)
        except importlib.metadata.PackageNotFoundError: version="не установлен"
        record(distribution,installed,version)
    executables={}
    for name,resolver in [("ffmpeg",ffmpeg),("ffprobe",ffprobe)]:
        try:
            path=resolver()
            result=run_process([path,"-version"],capture_output=True,text=True,timeout=15,check=False)
            record(name,result.returncode==0,result.stdout.splitlines()[0] if result.stdout else "Не удалось получить версию")
            if result.returncode==0: executables[name]=path
        except (OSError,RuntimeError,subprocess.TimeoutExpired) as exc:
            record(name,False,redact(str(exc)))
    if "ffmpeg" in executables:
        for option, expected in [("-filters",["subtitles","overlay","xfade"]),("-encoders",["libx264","aac"])]:
            result=run_process([executables['ffmpeg'],"-hide_banner",option],capture_output=True,text=True,timeout=15,check=False)
            names={line.split()[1] for line in result.stdout.splitlines() if len(line.split())>=2}
            for name in expected: record(name,result.returncode==0 and name in names,"FFmpeg "+option)
    if mode in {"desktop","story"}:
        from .paths import resource_root
        frontend=resource_root()/"frontend/dist/index.html"
        record("frontend",frontend.is_file(),"Сборка: cd frontend && npm ci && npm run build")
    if mode=="desktop":
        for distribution,module in [("pywebview","webview")]+([("PySide6","PySide6"),("qtpy","qtpy")] if sys.platform.startswith('linux') else []):
            record(distribution,importlib.util.find_spec(module) is not None,"Нужен desktop extra; Linux также требует дисплей и Qt/WebEngine библиотеки")
    if mode=="story":
        from .languages import espeak_executable
        voice=espeak_executable()
        record("espeak-ng",bool(voice),"Локальная озвучка; Windows также поддерживает SAPI, проверяйте выбранный голос отдельно")
    if mode=="asr":
        from .local_models import validate_model_path
        record("faster-whisper",importlib.util.find_spec('faster_whisper') is not None,"Установка: uv sync --frozen --extra asr")
        try:
            if not model_path: raise ValueError("Укажите --model-path к полностью загруженной модели; проверка ничего не скачивает")
            validate_model_path(Path(model_path))
            record("asr-weights",True,"Структура локальной модели проверена; инференс — отдельная проверка")
        except (ValueError,RuntimeError) as exc: record("asr-weights",False,redact(str(exc)))
    if mode=="ltx":
        from autotube.local_animation import local_status
        status=local_status(ltx_python,ltx_model,device=device)
        record("ltx",status.get('ready',False),status)
    if smoke:
        if len(executables)!=2:
            record("media-smoke",False,"Нужны исправные FFmpeg и ffprobe")
        else:
            with tempfile.TemporaryDirectory(prefix="felinema-media-") as folder:
                output=Path(folder)/"Проверка с пробелом.mp4"
                command=[executables['ffmpeg'],"-nostdin","-v","error","-y","-f","lavfi","-i","testsrc2=size=320x180:rate=24:duration=1",
                         "-f","lavfi","-i","sine=frequency=440:duration=1","-c:v","libx264","-threads","2","-pix_fmt","yuv420p","-c:a","aac","-shortest",str(output)]
                try:
                    rendered=run_process(command,capture_output=True,timeout=60,check=False)
                    probe=run_process([executables['ffprobe'],"-v","error","-show_streams","-of","json",str(output)],capture_output=True,timeout=15,check=False)
                    streams=json.loads(probe.stdout).get('streams',[]) if probe.returncode==0 else []
                    decoded=run_process([executables['ffmpeg'],"-v","error","-i",str(output),"-f","null","-"],capture_output=True,timeout=30,check=False)
                    ok=rendered.returncode==probe.returncode==decoded.returncode==0 and {s['codec_type'] for s in streams}>={'video','audio'}
                    record("media-smoke",ok,{"video_audio_decode":ok,"fixture":"синтетический технический тест H.264/AAC, не демонстрация художественного качества"})
                except (OSError,ValueError,subprocess.TimeoutExpired) as exc: record("media-smoke",False,type(exc).__name__)
    return {"mode":mode,"ready":all(c['ready'] for c in checks if c['required']),"checks":checks,
            "scope":"Локальные зависимости выбранного режима; не проверяет внешние API, лицензии Adobe, качество модели или публикацию"}


def main(argv=None):
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--mode',choices=['export','desktop','story','asr','ltx'],default='export')
    parser.add_argument('--model-path',default='')
    parser.add_argument('--ltx-python',default='')
    parser.add_argument('--ltx-model',default='')
    parser.add_argument('--device',choices=['auto','cpu','cuda'],default='auto')
    parser.add_argument('--smoke',action='store_true')
    args=parser.parse_args(argv)
    report=diagnose(args.mode,model_path=args.model_path,ltx_python=args.ltx_python,ltx_model=args.ltx_model,device=args.device,smoke=args.smoke)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    return 0 if report['ready'] else 1


if __name__=='__main__':
    raise SystemExit(main())
