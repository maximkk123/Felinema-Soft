"""Versioned subtitle gallery, durable personal presets and real libass previews."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import uuid

STYLE_VERSION = 1
STYLE_FIELDS = {"template_id", "template_version", "preset", "font", "font_asset", "size", "bold", "font_weight",
                "italic", "uppercase", "spacing", "color", "accent_color", "outline_color", "outline", "shadow",
                "background", "background_color", "background_opacity", "animation", "animation_speed",
                "animation_intensity", "glow", "position", "max_words", "max_lines", "margin", "margin_horizontal",
                "word_timing_fallback"}

_TEMPLATES = [
    ("clean", "Clean", "readable", "Спокойный текст с мягкой обводкой", {"size":42,"bold":False,"outline":2,"shadow":1,"animation":"none"}),
    ("bold_shorts", "Bold Shorts", "shorts", "Крупные фразы с акцентным цветом и быстрым появлением", {"size":64,"bold":True,"font_weight":900,"uppercase":True,"accent_color":"#FFE66D","outline":3,"animation":"pop","max_words":6,"max_lines":2}),
    ("karaoke", "Karaoke", "animated", "Подсветка речи при наличии словесных меток; иначе фразы", {"size":48,"bold":True,"accent_color":"#ABE0B7","color":"#FFFFFF","outline":2,"max_words":8}),
    ("word_pop", "Word Pop", "animated", "Одно слово с коротким масштабированием; честный фразовый fallback", {"size":72,"bold":True,"font_weight":900,"animation":"pop","accent_color":"#EFAB92","outline":3,"max_words":1}),
    ("phrase_pop", "Phrase Pop", "shorts", "Короткие фразы появляются целиком", {"size":56,"bold":True,"animation":"pop","animation_intensity":.65,"max_words":7,"background":True,"background_opacity":.55}),
    ("cinematic", "Cinematic", "cinematic", "Тонкие кинематографические титры с плавным проявлением", {"size":38,"bold":False,"font_weight":400,"spacing":2,"color":"#F5EFE5","outline":1,"shadow":1,"animation":"fade","margin":75}),
    ("documentary", "Documentary", "readable", "Длинные спокойные реплики на аккуратной подложке", {"size":40,"bold":False,"background":True,"background_color":"#111821","background_opacity":.72,"outline":0,"shadow":0,"animation":"fade","max_words":14}),
    ("storybook", "Storybook", "story", "Тёплое оформление повествования с мягким контрастом", {"size":48,"font":"DejaVu Serif","bold":False,"color":"#FFF0D7","accent_color":"#E8AC91","outline_color":"#493930","outline":2,"shadow":2,"animation":"fade","max_words":10}),
    ("neon", "Neon", "shorts", "Цветная светящаяся обводка и контрастные буквы", {"size":52,"bold":True,"color":"#F6FFFE","outline_color":"#44D5D1","outline":2,"glow":4,"shadow":0,"animation":"pop","animation_intensity":.4}),
    ("box", "Box", "readable", "Текст на полупрозрачной плашке", {"size":44,"bold":True,"background":True,"background_color":"#172421","background_opacity":.8,"outline":0,"shadow":0,"animation":"fade"}),
    ("typewriter", "Typewriter", "animated", "Посимвольное появление; сложные письменности остаются цельными", {"size":46,"bold":False,"font":"DejaVu Sans Mono","animation":"letters","animation_speed":1,"outline":2,"max_words":10}),
    ("minimal_lower_third", "Minimal Lower Third", "cinematic", "Компактные подписи в нижней безопасной области", {"size":32,"bold":False,"font_weight":400,"color":"#EAF2EE","outline":1,"shadow":0,"background":True,"background_opacity":.5,"position":"bottom","margin":110,"max_words":12}),
]

_PREVIEW_LIMIT = threading.BoundedSemaphore(2)


def builtin_templates() -> list[dict]:
    from .models import Subtitles
    result = []
    base = Subtitles().model_dump()
    for ident, name, category, description, overrides in _TEMPLATES:
        settings = {**base, "preset": ident, "template_id": ident, "template_version":STYLE_VERSION, **overrides}
        result.append({"id":ident,"version":STYLE_VERSION,"name":name,"category":category,"description":description,
                       "renderer":"libass","requires_word_timings":ident in {"karaoke","word_pop"},
                       "word_timing_fallback":"phrase","custom":False,
                       "style":{k:v for k,v in settings.items() if k in STYLE_FIELDS}})
    return result


class StyleStore:
    def __init__(self, data_dir: Path):
        self.root = Path(data_dir)
        self.root.mkdir(parents=True, exist_ok=True)
        self.path = self.root / "subtitle-styles.sqlite3"
        with self.connect() as db:
            db.executescript("CREATE TABLE IF NOT EXISTS presets(id TEXT PRIMARY KEY,name TEXT NOT NULL,body TEXT NOT NULL,version INTEGER NOT NULL); CREATE TABLE IF NOT EXISTS favorites(id TEXT PRIMARY KEY);")

    def connect(self):
        db = sqlite3.connect(self.path, timeout=15)
        db.row_factory = sqlite3.Row
        return db

    def catalog(self, query="", category="", favorites=False):
        values = builtin_templates()
        with self.connect() as db:
            liked = {row[0] for row in db.execute("SELECT id FROM favorites")}
            for row in db.execute("SELECT * FROM presets ORDER BY name"):
                values.append({"id":row["id"],"name":row["name"],"version":row["version"],"category":"custom",
                    "description":"Собственный стиль","renderer":"libass","custom":True,"style":json.loads(row["body"]),
                    "requires_word_timings":False,"word_timing_fallback":"phrase"})
        for item in values:
            item["favorite"] = item["id"] in liked
            item["preview_url"] = "/api/subtitle-styles/" + item["id"] + "/preview?format=mp4"
        return [item for item in values if (not query or query.casefold() in (item["name"]+" "+item["description"]).casefold())
                and (not category or item["category"] == category) and (not favorites or item["favorite"])]

    def get(self, ident):
        item = next((item for item in self.catalog() if item["id"] == ident), None)
        if item is None:
            raise ValueError("Неизвестный шаблон субтитров.")
        return item

    def apply(self, ident, current=None):
        from .models import Subtitles
        item = self.get(ident)
        return Subtitles.model_validate({**(current or {}), **item["style"], "template_id":item["id"],"template_version":item["version"]})

    def save(self, name, style, ident=None):
        from .models import Subtitles
        name = str(name).strip()
        if not name or len(name) > 100:
            raise ValueError("Введите название стиля до 100 символов.")
        parsed = Subtitles.model_validate(style)
        clean = {k:v for k,v in parsed.model_dump().items() if k in STYLE_FIELDS}
        if ident is not None and not ident.startswith("user-"):
            raise ValueError("Встроенный стиль можно сохранить только как собственную копию.")
        ident = ident or "user-" + uuid.uuid4().hex
        with self.connect() as db:
            previous = db.execute("SELECT version FROM presets WHERE id=?",(ident,)).fetchone()
            version = previous[0]+1 if previous else 1
            clean.update(template_id=ident,template_version=version)
            db.execute("INSERT INTO presets VALUES(?,?,?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,body=excluded.body,version=excluded.version",(ident,name,json.dumps(clean,ensure_ascii=False),version))
        return self.get(ident)

    def favorite(self, ident, enabled):
        self.get(ident)
        with self.connect() as db:
            if enabled:
                db.execute("INSERT OR IGNORE INTO favorites VALUES(?)",(ident,))
            else:
                db.execute("DELETE FROM favorites WHERE id=?",(ident,))
        return self.get(ident)


def render_style_preview(style, output_dir: Path, ctx, *, language="ru", animated=True, width=640, height=360):
    """Gallery uses known illustrative timestamps, not fabricated ASR evidence."""
    from .models import Cue, Word, Subtitles
    from .subtitles import write_subtitles
    from .runtime import ffmpeg, atomic_json
    output_dir.mkdir(parents=True,exist_ok=True)
    phrases = {"ru":"Каждая история начинается с первого шага.","en":"Every story begins with a first step.",
               "es":"Cada historia empieza con un primer paso.","zh":"每一个故事都从第一步开始。","ar":"كل حكاية تبدأ بخطوة أولى."}
    text = phrases.get(language, phrases["en"])
    words = text.split()
    timings = [Word(start=.25+index*2.3/len(words),end=.25+(index+1)*2.3/len(words),text=word) for index,word in enumerate(words)]
    cue = Cue(start=.25,end=2.7,text=text,words=timings)
    config = style if isinstance(style,Subtitles) else Subtitles.model_validate(style)
    write_subtitles([cue],config,output_dir,width,height)
    extension = "mp4" if animated else "png"
    path = output_dir / ("preview." + extension)
    from .paths import resource_root
    fonts=str(resource_root()/"assets"/"fonts").replace("\\","/").replace(":","\\:").replace("'","\\'")
    filters = "drawgrid=width=80:height=80:thickness=1:color=0x52645c@0.25,ass=captions.ass:fontsdir='"+fonts+"'"
    args = [ffmpeg(),"-nostdin","-v","error","-y","-f","lavfi","-i",f"color=c=0x14241f:s={width}x{height}:r=24:d=3","-vf",filters]
    if animated:
        args += ["-an","-c:v","libx264","-threads","1","-preset","veryfast","-pix_fmt","yuv420p","-movflags","+faststart"]
    else:
        args += ["-ss","1.4","-frames:v","1"]
    args += [str(path)]
    ctx.run(args,cwd=output_dir,timeout=120)
    atomic_json(output_dir/"preview.json",{"style":config.model_dump(),"sample_word_timing":True,"language":language,"width":width,"height":height})
    return path


def create_router(data_dir: Path):
    from fastapi import APIRouter, Body, HTTPException
    from fastapi.responses import FileResponse
    from .runtime import JobContext
    store = StyleStore(data_dir)
    router = APIRouter(prefix="/api/subtitle-styles",tags=["subtitle-styles"])

    @router.get("")
    def catalog(q: str="",category: str="",favorites: bool=False):
        return store.catalog(q,category,favorites)

    @router.post("/custom")
    def save(payload:dict=Body(...)):
        return store.save(payload.get("name",""),payload.get("style",{}),payload.get("id"))

    @router.put("/favorites")
    def favorite(payload:dict=Body(...)):
        if not isinstance(payload.get("favorite"),bool):
            raise ValueError("favorite должен быть boolean.")
        return store.favorite(payload.get("id"),payload["favorite"])

    @router.post("/apply")
    def apply(payload:dict=Body(...)):
        return store.apply(payload.get("template_id"),payload.get("current",{})).model_dump()

    @router.get("/{ident}/preview")
    def preview(ident:str,language:str="ru",format:str="mp4"):
        if format not in {"mp4","png"} or language not in {"ru","en","es","zh","ar"}:
            raise ValueError("Выберите формат mp4/png и язык ru/en/es/zh/ar.")
        style = store.apply(ident)
        key = hashlib.sha256(json.dumps([style.model_dump(),language,format],sort_keys=True).encode()).hexdigest()
        folder = Path(data_dir)/"style-previews"/key
        path = folder/("preview."+format)
        with _PREVIEW_LIMIT:
            if not path.is_file():
                ctx = JobContext(Path(data_dir),"subtitle-preview",lambda _:None,lambda:False,lambda *_:None)
                render_style_preview(style,folder,ctx,language=language,animated=format=="mp4")
        return FileResponse(path,media_type="video/mp4" if format=="mp4" else "image/png")

    return router
