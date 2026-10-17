"""Versioned subtitle gallery, durable personal presets and real libass previews."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
import sqlite3
import threading
import uuid

STYLE_VERSION = 2
STYLE_FIELDS = {"template_id", "template_version", "preset", "font", "font_asset", "size", "bold", "font_weight",
                "italic", "uppercase", "spacing", "color", "accent_color", "outline_color", "outline", "shadow",
                "background", "background_color", "background_opacity", "animation", "animation_speed",
                "animation_intensity", "glow", "position", "max_words", "max_lines", "margin", "margin_horizontal",
                "word_timing_fallback", "word_mode", "keywords", "show_speaker", "exit_animation", "line_spacing",
                "selection_mode", "allowed_families", "auto_keywords", "style_locks"}

_TEMPLATES = [
    ("clean", "Clean", "readable", "Спокойный текст с мягкой обводкой", {"size":42,"bold":False,"outline":2,"shadow":1,"animation":"none"}),
    ("bold_shorts", "Bold Shorts", "shorts", "Крупные фразы с акцентным цветом и быстрым появлением", {"size":64,"bold":True,"font_weight":900,"uppercase":True,"accent_color":"#FFE66D","outline":3,"animation":"pop","max_words":6,"max_lines":2}),
    ("karaoke", "Karaoke", "animated", "Подсветка речи при наличии словесных меток; иначе фразы", {"size":48,"bold":True,"accent_color":"#ABE0B7","color":"#FFFFFF","outline":2,"max_words":8,"word_mode":"karaoke"}),
    ("word_pop", "Word Pop", "animated", "Одно слово с коротким масштабированием; честный фразовый fallback", {"size":72,"bold":True,"font_weight":900,"animation":"pop","accent_color":"#EFAB92","outline":3,"max_words":1,"word_mode":"single"}),
    ("phrase_pop", "Phrase Pop", "shorts", "Короткие фразы появляются целиком", {"size":56,"bold":True,"animation":"pop","animation_intensity":.65,"max_words":7,"background":True,"background_opacity":.55}),
    ("cinematic", "Cinematic", "cinematic", "Тонкие кинематографические титры с плавным проявлением", {"size":38,"bold":False,"font_weight":400,"spacing":2,"color":"#F5EFE5","outline":1,"shadow":1,"animation":"fade","margin":75}),
    ("documentary", "Documentary", "readable", "Длинные спокойные реплики на аккуратной подложке", {"size":40,"bold":False,"background":True,"background_color":"#111821","background_opacity":.72,"outline":0,"shadow":0,"animation":"fade","max_words":14}),
    ("storybook", "Storybook", "story", "Тёплое оформление повествования с мягким контрастом", {"size":48,"font":"DejaVu Serif","bold":False,"color":"#FFF0D7","accent_color":"#E8AC91","outline_color":"#493930","outline":2,"shadow":2,"animation":"fade","max_words":10}),
    ("neon", "Neon", "shorts", "Цветная светящаяся обводка и контрастные буквы", {"size":52,"bold":True,"color":"#F6FFFE","outline_color":"#44D5D1","outline":2,"glow":4,"shadow":0,"animation":"pop","animation_intensity":.4}),
    ("box", "Box", "readable", "Текст на полупрозрачной плашке", {"size":44,"bold":True,"background":True,"background_color":"#172421","background_opacity":.8,"outline":0,"shadow":0,"animation":"fade"}),
    ("typewriter", "Typewriter", "animated", "Посимвольное появление; сложные письменности остаются цельными", {"size":46,"bold":False,"font":"DejaVu Sans Mono","animation":"letters","animation_speed":1,"outline":2,"max_words":10}),
    ("minimal_lower_third", "Minimal Lower Third", "cinematic", "Компактные подписи в нижней безопасной области", {"size":32,"bold":False,"font_weight":400,"color":"#EAF2EE","outline":1,"shadow":0,"background":True,"background_opacity":.5,"position":"bottom","margin":110,"max_words":12}),
    ("cinema_wide", "Cinema Wide", "cinematic", "Широкая спокойная кинотипографика с разрядкой", {"size":36,"bold":False,"spacing":4,"max_words":16,"max_lines":1,"animation":"fade","exit_animation":"fade","margin":90}),
    ("cinema_top", "Cinema Top", "cinematic", "Верхний кинотитр освобождает действие в нижней части кадра", {"size":36,"font":"DejaVu Serif","bold":False,"position":"top","margin":90,"italic":True,"animation":"fade","max_words":10}),
    ("word_highlight", "Word Highlight", "animated", "Текущая произнесённая лексема выделяется внутри фразы", {"size":52,"word_mode":"highlight","accent_color":"#FFE66D","max_words":6,"animation":"none"}),
    ("focus_word", "Focus Word", "animated", "Фраза остаётся видимой, активное слово получает фокус и обводку", {"size":58,"word_mode":"focus","color":"#A8B3BE","accent_color":"#FFFFFF","max_words":5,"outline":1}),
    ("keyword_marker", "Keyword Marker", "readable", "Закреплённые ключевые слова отмечены без изменения речи", {"size":46,"word_mode":"phrase","keywords":["история","story","historia"],"accent_color":"#FFD56B","animation":"fade"}),
    ("bounce_caption", "Bounce Caption", "shorts", "Упругое появление с перелётом и плавным возвращением масштаба", {"size":62,"bold":True,"animation":"bounce","animation_intensity":1.3,"max_words":5,"exit_animation":"shrink"}),
    ("reveal_phrase", "Phrase Reveal", "animated", "Фраза открывается маской слева направо, сохраняя позицию", {"size":50,"animation":"wipe","max_words":8,"max_lines":2}),
    ("slide_plate", "Slide Plate", "readable", "Плашка въезжает слева и выходит вправо", {"size":44,"background":True,"background_opacity":.8,"animation":"slide_left","exit_animation":"slide","max_words":9}),
    ("slide_right", "Slide Right", "readable", "Короткая строка входит справа в безопасную область", {"size":46,"animation":"slide_right","max_words":9,"max_lines":1,"exit_animation":"fade"}),
    ("dialogue", "Dialogue", "story", "Реплики с именем говорящего и спокойным появлением", {"size":42,"show_speaker":True,"animation":"fade","background":True,"background_opacity":.7,"max_words":12}),
    ("news_lower_third", "News Lower Third", "readable", "Документальная нижняя подпись поднимается на плашке", {"size":34,"position":"bottom","margin":110,"animation":"rise","background":True,"background_opacity":.85,"max_words":14,"max_lines":2,"show_speaker":True}),
    ("comic_burst", "Comic Burst", "shorts", "Комиксный акцент раскрывается по символам с ударным масштабом", {"size":68,"uppercase":True,"outline":4,"shadow":3,"animation":"burst","animation_speed":1.6,"max_words":4}),
    ("minimal_outline", "Minimal Outline", "cinematic", "Лёгкая контурная строка без движения и плашки", {"size":38,"bold":False,"outline":1,"shadow":0,"max_words":14,"max_lines":1,"animation":"none"}),
    ("giant_two_line", "Giant Two Line", "shorts", "Крупная двухстрочная композиция с ударным появлением", {"size":100,"font_weight":900,"uppercase":True,"max_words":6,"max_lines":2,"animation":"pop","outline":4,"position":"center"}),
    ("rise_caption", "Rise Caption", "animated", "Строка поднимается снизу с замедлением", {"size":50,"animation":"rise","max_words":8,"exit_animation":"fade"}),
    ("drop_caption", "Drop Caption", "animated", "Строка опускается сверху в фиксированный якорь", {"size":50,"animation":"drop","max_words":8,"exit_animation":"shrink"}),
    ("stretch_caption", "Stretch Caption", "shorts", "Горизонтальное раскрытие масштаба без деформации после входа", {"size":58,"animation":"stretch","max_words":6,"animation_intensity":1.4}),
    ("soft_focus", "Soft Focus", "cinematic", "Мягкое появление из расфокуса в чёткий текст", {"size":46,"animation":"blur_reveal","bold":False,"outline":1,"max_words":10,"exit_animation":"fade"}),
    ("tilt_caption", "Tilt Caption", "shorts", "Наклонный вход возвращается к ровной читаемой строке", {"size":60,"animation":"tilt","max_words":6,"outline":3}),
    ("pulse_accent", "Pulse Accent", "animated", "Один мягкий пульс акцента в начале реплики", {"size":56,"animation":"pulse","animation_intensity":.7,"max_words":7,"exit_animation":"fade"}),
]

# Families describe actual typography/timing behavior, independently of colors.
_FAMILIES = {
    "clean":"cinematic_typography", "cinematic":"cinematic_typography", "cinema_wide":"cinematic_typography", "cinema_top":"cinematic_typography",
    "bold_shorts":"large_accent", "giant_two_line":"two_line_composition", "karaoke":"karaoke", "word_pop":"single_word",
    "phrase_pop":"phrase_pop", "documentary":"documentary_lower_third", "storybook":"story_typography", "neon":"neon_glow",
    "box":"caption_plate", "typewriter":"typewriter", "minimal_lower_third":"documentary_lower_third",
    "word_highlight":"word_highlight", "focus_word":"focus_word", "keyword_marker":"keyword_highlight", "bounce_caption":"bounce_easing",
    "reveal_phrase":"phrase_reveal", "slide_plate":"sliding_plate", "slide_right":"sliding_line", "dialogue":"speaker_dialogue",
    "news_lower_third":"documentary_lower_third", "comic_burst":"comic_typewriter", "minimal_outline":"minimal_outline",
    "rise_caption":"rise", "drop_caption":"drop", "stretch_caption":"stretch", "soft_focus":"focus_reveal", "tilt_caption":"tilt", "pulse_accent":"pulse",
}

_PREVIEW_LIMIT = threading.BoundedSemaphore(2)


def builtin_templates() -> list[dict]:
    from .models import Subtitles
    result = []
    base = Subtitles().model_dump()
    for ident, name, category, description, overrides in _TEMPLATES:
        settings = {**base, "preset": ident, "template_id": ident, "template_version":STYLE_VERSION, **overrides}
        if overrides.get("animation")=="fade" and "exit_animation" not in overrides:
            settings["exit_animation"]="fade"
        result.append({"id":ident,"version":STYLE_VERSION,"name":name,"category":category,"description":description,
                       "renderer":"libass","behavior_family":_FAMILIES[ident],
                       "requires_word_timings":ident in {"karaoke","word_pop","word_highlight","focus_word"},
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
                    "requires_word_timings":json.loads(row["body"]).get("word_mode", "phrase") != "phrase",
                    "behavior_family":"custom","word_timing_fallback":"phrase"})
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


def render_style_preview(style, output_dir: Path, ctx, *, language="ru", animated=True, width=640, height=360, text=None, font_bundle=None):
    """Gallery uses known illustrative timestamps, not fabricated ASR evidence."""
    from .models import Cue, Word, Subtitles
    from .subtitles import write_subtitles
    from .runtime import ffmpeg, atomic_json
    output_dir.mkdir(parents=True,exist_ok=True)
    phrases = {"ru":"Каждая история начинается с первого шага.","en":"Every story begins with a first step.",
               "es":"Cada historia empieza con un primer paso.","zh":"每一个故事都从第一步开始。","ar":"كل حكاية تبدأ بخطوة أولى."}
    text = text or phrases.get(language, phrases["en"])
    words = text.split()
    timings = [Word(start=.25+index*2.3/len(words),end=.25+(index+1)*2.3/len(words),text=word) for index,word in enumerate(words)]
    cue = Cue(start=.25,end=2.7,text=text,words=timings,speaker="Александра" if language=="ru" else "Alex")
    config = style if isinstance(style,Subtitles) else Subtitles.model_validate(style)
    from .subtitle_fonts import prepare_imported_font
    font_bundle=font_bundle or prepare_imported_font(config,ctx)
    fonts_dir=font_bundle.directory if font_bundle else None
    write_subtitles([cue],config,output_dir,width,height,selection_context={"timing_source":"illustrative_not_ASR"},font_bundle=font_bundle,export_fonts=False)
    extension = "mp4" if animated else "png"
    path = output_dir / ("preview." + extension)
    from .paths import resource_root
    fonts=str(fonts_dir or resource_root()/"assets"/"fonts").replace("\\","/").replace(":","\\:").replace("'","\\'")
    # A moving geometric backdrop exposes actual animation/compositing phases.
    filters = "eq=saturation=0.2:brightness=-0.3,drawgrid=width=80:height=80:thickness=1:color=0x52645c@0.25,ass=captions.ass:fontsdir='"+fonts+"'"
    args = [ffmpeg(),"-nostdin","-v","error","-y","-f","lavfi","-i",f"testsrc2=s={width}x{height}:r=24:d=3","-vf",filters]
    if animated:
        args += ["-an","-c:v","libx264","-threads","1","-preset","veryfast","-pix_fmt","yuv420p","-movflags","+faststart"]
    else:
        args += ["-ss","1.4","-frames:v","1"]
    args += [str(path)]
    ctx.run(args,cwd=output_dir,timeout=120)
    atomic_json(output_dir/"preview.json",{"style":config.model_dump(),"sample_word_timing":True,"sample_speech":False,"timing_source":"illustrative_not_ASR","language":language,"width":width,"height":height})
    return path


def create_router(data_dir: Path):
    from fastapi import APIRouter, Body, HTTPException
    from fastapi.responses import FileResponse
    from .runtime import JobContext
    store = StyleStore(data_dir)
    from .store import Store
    asset_store=Store(data_dir)
    router = APIRouter(prefix="/api/subtitle-styles",tags=["subtitle-styles"])

    @router.post("/cues/validate")
    def validate_imported_cues(payload:dict=Body(...)):
        from .subtitle_import import CaptionImport, validate_caption_import
        try:
            return validate_caption_import(CaptionImport.model_validate(payload))
        except ValueError as exc:
            raise HTTPException(status_code=422,detail=str(exc)) from exc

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

    @router.post("/preview")
    def draft_preview(payload:dict=Body(...)):
        from .models import Subtitles
        from .timeline import dimensions
        if set(payload)-{"style","language","format","text","story_job_id"}:
            raise ValueError("Неизвестные параметры предпросмотра.")
        language=payload.get("language","ru");aspect=payload.get("format","16:9")
        text=payload.get("text")
        if language not in {"ru","en","es","zh","ar"} or aspect not in {"16:9","9:16","1:1"}:
            raise ValueError("Неподдерживаемый язык или формат предпросмотра.")
        if text is not None and (not isinstance(text,str) or not 1<=len(text)<=2000):
            raise ValueError("Текст образца: 1–2000 символов.")
        style=Subtitles.model_validate(payload.get("style",{}))
        from .story_font_lineage import preview_font
        import re
        job_id=payload.get('story_job_id')
        if job_id is not None and (not isinstance(job_id,str) or not re.fullmatch(r'[a-f0-9]{32}',job_id)):
            raise ValueError('Invalid Story preview job ID')
        ctx=JobContext(Path(data_dir),"subtitle-preview",asset_store.asset,lambda:False,lambda *_:None)
        font_bundle=preview_font(style,Path(data_dir),asset_store,job_id)
        identity=[style.model_dump(),language,aspect,text,STYLE_VERSION]
        if font_bundle:identity.append(font_bundle.identity)
        key=hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
        folder=Path(data_dir)/"style-previews"/key
        with _PREVIEW_LIMIT:
            if not (folder/"preview.mp4").is_file():
                ctx=JobContext(Path(data_dir),"subtitle-preview",asset_store.asset,lambda:False,lambda *_:None)
                width,height=dimensions(360,aspect)
                render_style_preview(style,folder,ctx,language=language,width=width,height=height,text=text,font_bundle=font_bundle)
        return {"video_url":"/api/subtitle-styles/previews/"+key+".mp4","timing_source":"illustrative_not_ASR","renderer":"libass"}

    @router.post("/resolve")
    def resolve(payload:dict=Body(...)):
        from .models import Subtitles, Cue
        from .subtitle_policy import select_subtitle_style
        from .timeline import dimensions
        if set(payload)-{"style","text","format","context"}:
            raise ValueError("Неизвестные параметры выбора субтитров")
        text=payload.get("text","");aspect=payload.get("format","16:9")
        if not isinstance(text,str) or len(text)>2000 or aspect not in {"16:9","9:16","1:1"}:
            raise ValueError("Нужен текст образца до 2000 символов и поддерживаемый формат")
        context=payload.get("context") or {}
        if not isinstance(context,dict) or len(json.dumps(context))>20000:
            raise ValueError("Контекст выбора субтитров слишком большой или некорректный")
        config=Subtitles.model_validate(payload.get("style",{}))
        cues=[Cue(start=.25,end=2.7,text=text)] if text.strip() else []
        resolved,decision=select_subtitle_style(config,cues,*dimensions(360,aspect),context|{"timing_source":"illustrative_not_ASR"})
        return {"style":resolved.model_dump(),"decision":decision,"scope":"preview_sample_only"}

    @router.get("/previews/{filename}")
    def preview_file(filename:str):
        import re
        if not re.fullmatch(r"[a-f0-9]{64}\.mp4",filename):
            raise HTTPException(404,"Предпросмотр не найден.")
        path=Path(data_dir)/"style-previews"/filename[:-4]/"preview.mp4"
        if not path.is_file():raise HTTPException(404,"Предпросмотр не найден.")
        return FileResponse(path,media_type="video/mp4")

    @router.get("/{ident}/preview")
    def preview(ident:str,language:str="ru",format:str="mp4"):
        if format not in {"mp4","png"} or language not in {"ru","en","es","zh","ar"}:
            raise ValueError("Выберите формат mp4/png и язык ru/en/es/zh/ar.")
        style = store.apply(ident)
        from .subtitle_fonts import prepare_imported_font
        ctx=JobContext(Path(data_dir),"subtitle-preview",asset_store.asset,lambda:False,lambda *_:None)
        font_bundle=prepare_imported_font(style,ctx)
        identity=[style.model_dump(),language,format]
        if font_bundle:identity.append(font_bundle.identity)
        key = hashlib.sha256(json.dumps(identity,sort_keys=True).encode()).hexdigest()
        folder = Path(data_dir)/"style-previews"/key
        path = folder/("preview."+format)
        with _PREVIEW_LIMIT:
            if not path.is_file():
                ctx = JobContext(Path(data_dir),"subtitle-preview",asset_store.asset,lambda:False,lambda *_:None)
                render_style_preview(style,folder,ctx,language=language,animated=format=="mp4")
        return FileResponse(path,media_type="video/mp4" if format=="mp4" else "image/png")

    return router
