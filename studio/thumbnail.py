"""Eight local thumbnail composition families with Unicode-safe typography."""
from __future__ import annotations
import hashlib,json,sqlite3,uuid
from pathlib import Path
from typing import Literal
from PIL import Image,ImageDraw,ImageOps,ImageFilter,ImageEnhance
from pydantic import BaseModel,ConfigDict,Field
from .branding import gradient,_rgb
from .subtitles import measure_font,fallback_font,_wrap


class ThumbnailConfig(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    template_id:str=Field('cinematic',max_length=100)
    template_version:int=Field(1,ge=1)
    title:str=Field('',max_length=180)
    subtitle:str=Field('',max_length=200)
    channel_name:str=Field('',max_length=100)
    font:str=Field('DejaVu Sans',max_length=100)
    title_size:int=Field(72,ge=24,le=180)
    text_color:str=Field('#FFFFFF',pattern=r'^#[0-9a-fA-F]{6}$')
    accent_color:str=Field('#EAB092',pattern=r'^#[0-9a-fA-F]{6}$')
    background_color:str=Field('#14241F',pattern=r'^#[0-9a-fA-F]{6}$')
    text_position:Literal['auto','left','right','bottom','center']='auto'
    image_focus:float=Field(.5,ge=0,le=1)
    source:Literal['scene','asset','generate']='scene'
    source_asset_id:str|None=None
    generation_prompt:str=Field('',max_length=3000)
    opacity:float=Field(.85,ge=.2,le=1)


_FAMILIES=[
    ('cinematic','Кинематографическое','cinematic','Контрастный кадр, широкие поля, заголовок внизу',{'text_position':'bottom','title_size':72}),
    ('character_title','Персонаж и заголовок','story','Изображение справа, крупный текст слева',{'text_position':'left','title_size':86}),
    ('split','Split composition','shorts','Две части кадра, разделитель и заголовок',{ 'text_position':'center','accent_color':'#EEB684'}),
    ('mystery','Мистическое','story','Тёмный кадр, виньетка и интригующий крупный заголовок',{'text_position':'bottom','accent_color':'#B6A1DD'}),
    ('documentary','Документальное','readable','Полоса выпуска, фотография и спокойный текст',{'text_position':'bottom','accent_color':'#F1CA65','title_size':66}),
    ('minimal','Минималистичное','readable','Свободное поле и аккуратно выделенный предмет',{'text_position':'left','background_color':'#E8EAE1','text_color':'#182620','title_size':60}),
    ('storybook','Иллюстрированная история','story','Рамка книжной страницы и тёплая подпись',{'text_position':'bottom','background_color':'#F2DFC0','text_color':'#41302A','font':'DejaVu Serif'}),
    ('technology','Технологический разбор','technical','Сетка, предметный кадр и техническая типографика',{'text_position':'left','background_color':'#10212D','accent_color':'#63D8DE','font':'DejaVu Sans Mono','title_size':62}),
]


def templates():
    base=ThumbnailConfig().model_dump()
    return [{'id':i,'name':name,'category':cat,'version':1,'description':description,'custom':False,
             'config':{**base,**values,'template_id':i},'preview_url':f'/api/thumbnail-templates/{i}/preview'}
            for i,name,cat,description,values in _FAMILIES]


def title_candidates(script:str,count=3):
    """Extract real phrases; do not invent a sensational outcome."""
    import re
    phrases=[p.strip(' \n\t—-') for p in re.split(r'(?<=[.!?。！？])\s*',script) if p.strip()]
    result=[]
    for phrase in phrases:
        if phrase not in result:
            result.append(phrase[:90])
        if len(result)>=count: break
    return result


def render_thumbnail(source:Path|None,output:Path,config:ThumbnailConfig,*,title='',orientation='landscape'):
    width,height=(720,1280) if orientation=='portrait' else (1080,1080) if orientation=='square' else (1280,720)
    size=(width,height);image=gradient(size,config.background_color,'#152731')
    if source is not None:
        with Image.open(source) as opened:
            photo=ImageOps.fit(opened.convert('RGB'),size,method=Image.Resampling.LANCZOS,centering=(config.image_focus,.5))
    else:
        photo=gradient(size,'#527B70','#172B32')
        d=ImageDraw.Draw(photo)
        d.ellipse((width*.53,height*.12,width*.94,height*.84),fill='#E4B394')
        d.polygon([(width*.12,height*.83),(width*.45,height*.18),(width*.74,height*.83)],fill='#264F54')
    family=config.template_id if not config.template_id.startswith('user-') else getattr(config,'base_family','cinematic')
    draw=ImageDraw.Draw(image)
    if family=='character_title':
        photo=ImageOps.fit(photo,(round(width*.58),height),centering=(.65,.5))
        image.paste(photo,(round(width*.42),0));box=(width*.06,height*.18,width*.49,height*.78)
        draw=ImageDraw.Draw(image);draw.rectangle((width*.025,height*.1,width*.04,height*.9),fill=config.accent_color)
    elif family=='split':
        image.paste(ImageOps.fit(photo,(width//2,height)),(0,0))
        right=ImageEnhance.Color(ImageOps.mirror(ImageOps.fit(photo,(width-width//2,height)))).enhance(.2)
        image.paste(right,(width//2,0));draw=ImageDraw.Draw(image)
        draw.rectangle((width*.493,0,width*.507,height),fill=config.accent_color)
        draw.rectangle((width*.06,height*.35,width*.94,height*.73),fill=config.background_color)
        box=(width*.1,height*.39,width*.9,height*.68)
    elif family=='minimal':
        photo=ImageOps.fit(photo,(round(width*.43),round(height*.73)))
        image.paste(photo,(round(width*.53),round(height*.13)));box=(width*.06,height*.18,width*.48,height*.79)
    elif family=='storybook':
        image=Image.new('RGB',size,config.background_color)
        framed=ImageOps.fit(photo,(round(width*.88),round(height*.62)))
        image.paste(framed,(round(width*.06),round(height*.055)));draw=ImageDraw.Draw(image)
        draw.rectangle((width*.04,height*.035,width*.96,height*.965),outline=config.accent_color,width=max(3,round(width*.003)))
        box=(width*.1,height*.72,width*.9,height*.92)
    elif family=='technology':
        image.paste(ImageOps.fit(photo,(round(width*.47),round(height*.72))),(round(width*.5),round(height*.14)))
        draw=ImageDraw.Draw(image)
        for x in range(0,width,60): draw.line((x,0,x,height),fill='#2C424A')
        for y in range(0,height,60): draw.line((0,y,width,y),fill='#2C424A')
        image.paste(ImageOps.fit(photo,(round(width*.44),round(height*.65))),(round(width*.53),round(height*.175)))
        draw=ImageDraw.Draw(image);box=(width*.06,height*.21,width*.48,height*.78)
    else:
        image=photo.copy()
        if family=='mystery':
            image=ImageEnhance.Brightness(image).enhance(.5)
            image=ImageEnhance.Color(image).enhance(.35)
        overlay=Image.new('RGBA',size);d=ImageDraw.Draw(overlay)
        if family=='documentary':
            d.rectangle((0,0,width,height*.085),fill=(*_rgb(config.accent_color),255))
            d.rectangle((0,height*.64,width,height),fill=(*_rgb(config.background_color),round(config.opacity*255)))
            box=(width*.06,height*.69,width*.94,height*.9)
        else:
            d.rectangle((0,height*.64,width,height),fill=(*_rgb(config.background_color),round(config.opacity*255)))
            if family=='cinematic':
                d.rectangle((0,0,width,height*.055),fill=(0,0,0,255))
                d.rectangle((0,height*.945,width,height),fill=(0,0,0,255))
            box=(width*.065,height*.69,width*.935,height*.9)
        image=Image.alpha_composite(image.convert('RGBA'),overlay).convert('RGB');draw=ImageDraw.Draw(image)
    if config.text_position != 'auto':
        box={'left':(width*.06,height*.22,width*.49,height*.78),'right':(width*.51,height*.22,width*.94,height*.78),'bottom':(width*.065,height*.67,width*.935,height*.91),'center':(width*.13,height*.25,width*.87,height*.75)}[config.text_position]
        backing=Image.new('RGBA',size);ImageDraw.Draw(backing).rectangle(box,fill=(*_rgb(config.background_color),round(config.opacity*255)))
        image=Image.alpha_composite(image.convert('RGBA'),backing).convert('RGB');draw=ImageDraw.Draw(image)
    actual_title=(config.title or title or 'История').strip()
    family_name=fallback_font(actual_title,config.font)
    point=max(18,round(config.title_size*min(size)/720))
    while True:
        font=measure_font(family_name,point)
        lines=_wrap(actual_title,font,box[2]-box[0])
        line_height=round(point*1.25)
        if (len(lines)*line_height<=box[3]-box[1] and len(lines)<=4) or point<=18: break
        point-=1
    for index,line in enumerate(lines):
        draw.text((box[0],box[1]+index*line_height),line,font=font,fill=config.text_color,stroke_width=0)
    if config.subtitle:
        subtitlefont=measure_font(fallback_font(config.subtitle,config.font),max(16,round(min(size)*.033)))
        sublines=_wrap(config.subtitle,subtitlefont,width*.86)
        for i,line in enumerate(sublines[:2]):
            draw.text((width*.07,height*.89+i*subtitlefont.size*1.1),line,font=subtitlefont,fill=config.accent_color)
    if config.channel_name:
        small=measure_font(fallback_font(config.channel_name,config.font),max(18,round(min(size)*.03)))
        draw.text((width*.06,height*.1),config.channel_name,font=small,fill=config.accent_color)
    output.parent.mkdir(parents=True,exist_ok=True)
    image.save(output,format='JPEG',quality=90,optimize=True)
    while output.stat().st_size>2*1024*1024:
        image.save(output,format='JPEG',quality=75,optimize=True)
        break
    return {'path':str(output),'width':width,'height':height,'format':'JPEG','bytes':output.stat().st_size,
            'template':config.model_dump(),'title':actual_title,'text_lines':lines,'font':family_name,
            'provider':'local_pillow','api_cost_usd':0,'youtube_upload_verified':False}


class ThumbnailStore:
    def __init__(self,directory):
        self.root=Path(directory);self.root.mkdir(parents=True,exist_ok=True);self.path=self.root/'thumbnail-presets.sqlite3'
        with sqlite3.connect(self.path) as db: db.execute('CREATE TABLE IF NOT EXISTS presets(id TEXT PRIMARY KEY,name TEXT NOT NULL,config TEXT NOT NULL)')
    def catalog(self):
        items=templates()
        with sqlite3.connect(self.path) as db:
            for ident,name,raw in db.execute('SELECT id,name,config FROM presets ORDER BY name'):
                items.append({'id':ident,'name':name,'category':'custom','version':1,'description':'Собственная обложка','custom':True,
                              'config':json.loads(raw),'preview_url':f'/api/thumbnail-templates/{ident}/preview'})
        return items
    def get(self,ident):
        value=next((v for v in self.catalog() if v['id']==ident),None)
        if value is None: raise ValueError('Неизвестный шаблон обложки.')
        return value
    def save(self,name,config):
        if not isinstance(name,str) or not name.strip() or len(name)>100: raise ValueError('Введите имя шаблона до100символов.')
        value=ThumbnailConfig.model_validate(config);ident='user-'+uuid.uuid4().hex
        # Keep the real composition family in config. The library ID is separate.
        with sqlite3.connect(self.path) as db: db.execute('INSERT INTO presets VALUES(?,?,?)',(ident,name,json.dumps(value.model_dump(),ensure_ascii=False)))
        return self.get(ident)


def create_router(data_dir:Path,asset_lookup=None):
    from fastapi import APIRouter,Body
    from fastapi.responses import FileResponse
    from .runtime import atomic_json
    from .branding import BrandingConfig,render_brand_kit
    store=ThumbnailStore(data_dir);router=APIRouter(prefix='/api/thumbnail-templates',tags=['thumbnail-templates'])
    @router.get('')
    def catalog(): return store.catalog()
    @router.post('/custom')
    def custom(payload:dict=Body(...)): return store.save(payload.get('name'),payload.get('config',{}))
    @router.post('/apply')
    def apply(payload:dict=Body(...)):
        return ThumbnailConfig.model_validate({**payload.get('current',{}),**store.get(payload.get('template_id'))['config']}).model_dump()
    @router.post('/title-candidates')
    def titles(payload:dict=Body(...)):
        return {'candidates':title_candidates(str(payload.get('script',''))[:60000],min(10,max(1,int(payload.get('count',3))))),'provider':'local_extract','api_cost_usd':0}
    @router.get('/{ident}/preview')
    def preview(ident:str,title:str='История одного путешествия',orientation:str='landscape'):
        if orientation not in {'landscape','portrait','square'}: raise ValueError('Неизвестная ориентация.')
        config=ThumbnailConfig.model_validate(store.get(ident)['config'])
        key=hashlib.sha256(json.dumps([config.model_dump(),title[:180],orientation],sort_keys=True).encode()).hexdigest()
        path=Path(data_dir)/'thumbnail-previews'/key/'preview.jpg'
        if not path.is_file(): render_thumbnail(None,path,config,title=title[:180],orientation=orientation)
        return FileResponse(path,media_type='image/jpeg')
    @router.post('/render')
    def render(payload:dict=Body(...)):
        config=ThumbnailConfig.model_validate(payload.get('config',{}));source=None
        if config.source=='generate': raise ValueError('Отдельная AI-обложка запускается через Story с проверкой ключа и полного бюджета; preview не вызывает API.')
        ident=payload.get('asset_id')
        if ident:
            if asset_lookup is None: raise ValueError('Медиатека недоступна.')
            source=Path(asset_lookup(ident)['path'])
        key=uuid.uuid4().hex;folder=Path(data_dir)/'thumbnail-previews'/key
        result=render_thumbnail(source,folder/'preview.jpg',config,title=str(payload.get('title',''))[:180],orientation=payload.get('orientation','landscape'))
        atomic_json(folder/'metadata.json',result)
        return {**result,'url':f'/api/thumbnail-templates/files/{key}/preview.jpg'}
    @router.get('/files/{ident}/{filename}')
    def file(ident:str,filename:str):
        if not __import__('re').fullmatch(r'[0-9a-f]{32}',ident) or filename not in {'preview.jpg','avatar.png','avatar-circle.png','banner.png','banner.jpg','banner-no-text.png','banner-safe-area.png','preview-tv.jpg','preview-desktop.jpg','preview-mobile.jpg','thumbnail-example.jpg','video-background.jpg','subtitle-example.png','hook-example.jpg','branding.json'}: raise ValueError('Неверный файл.')
        return FileResponse(Path(data_dir)/'thumbnail-previews'/ident/filename)
    @router.get('/brand-concepts')
    def brand_concepts():
        from .brand_kits import CONCEPTS,ART_VERSION,BrandArtConfig,concept_defaults,render_concept_preview
        from filelock import FileLock
        values=[]
        for concept in CONCEPTS:
            key=hashlib.sha256((ART_VERSION+':catalog-preview-v1:'+concept['id']).encode()).hexdigest()[:32]
            folder=Path(data_dir)/'thumbnail-previews'/key;folder.parent.mkdir(parents=True,exist_ok=True)
            with FileLock(str(folder)+'.lock'):
                if not (folder/'thumbnail-example.jpg').is_file():
                    render_concept_preview(folder/'thumbnail-example.jpg',BrandingConfig(channel_name=concept['name'],tagline=concept['mood'],**concept_defaults(concept['id'])),BrandArtConfig(concept=concept['id']))
            values.append({**concept,'defaults':concept_defaults(concept['id']),'preview_url':f'/api/thumbnail-templates/files/{key}/thumbnail-example.jpg'})
        return {'concepts':values,'api_cost_usd':0}
    @router.post('/brand-kit')
    def brand(payload:dict=Body(...)):
        return create_brand_kit(data_dir,payload)
    return router


def create_brand_kit(data_dir:Path,payload:dict):
    from .branding import BrandingConfig,render_brand_kit
    from filelock import FileLock
    from .store import Store,new_id
    import shutil
    from .brand_kits import BrandArtConfig,ART_VERSION,resolve_art_sources
    config=BrandingConfig.model_validate(payload.get('config',payload))
    art=BrandArtConfig.model_validate(payload.get('art',{}))
    paths,identities=resolve_art_sources(data_dir,art)
    key=hashlib.sha256(json.dumps([ART_VERSION,config.model_dump(),art.model_dump(),identities],sort_keys=True).encode()).hexdigest()[:32]
    folder=Path(data_dir)/'thumbnail-previews'/key
    folder.parent.mkdir(parents=True,exist_ok=True)
    with FileLock(str(folder)+'.lock'):
        metadata=folder/'branding.json'
        valid=metadata.is_file()
        if valid:
            try:
                result=json.loads(metadata.read_text())
                for name,digest in result['sha256'].items():
                    if hashlib.sha256((folder/name).read_bytes()).hexdigest()!=digest:raise ValueError('Cached brand export changed')
                    with Image.open(folder/name) as image:image.verify()
            except (OSError,ValueError):valid=False
        if not valid:result=render_brand_kit(folder,config,art,**paths,source_identity=identities)
        library=Store(data_dir);assets={}
        # Register durable originals, never the safe-area guide. Content
        # identities prevent duplicate assets on button retry/restart.
        for kind in ('avatar','banner'):
            source=folder/(kind+'.png');digest=hashlib.sha256(source.read_bytes()).hexdigest()
            existing=next((a for a in library.assets() if a['hash']==digest and Path(a['path']).is_file() and hashlib.sha256(Path(a['path']).read_bytes()).hexdigest()==digest),None)
            if existing is None:
                ident=new_id();target=Path(data_dir)/'assets'/(ident+'.png')
                shutil.copyfile(source,target)
                with Image.open(target) as image:width,height=image.size
                try:
                    existing=library.add_asset({'id':ident,'name':f'{config.channel_name or "Felinema"} {kind}.png','path':str(target),'category':'image','hash':digest,'metadata':{'type':'image','width':width,'height':height,'bytes':target.stat().st_size,'role':'brand_'+kind,'provider':'local_pillow'}})
                except BaseException:
                    target.unlink(missing_ok=True);raise
            assets[kind+'_asset_id']=existing['id']
        result['assets']=assets
    result['kit_id']=key
    result['urls']={name:f'/api/thumbnail-templates/files/{key}/{name}' for name in result['files']}
    return result
