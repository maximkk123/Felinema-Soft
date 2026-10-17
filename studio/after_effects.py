"""Source-layer AE compositions and the compatible prepared-template handoff.

JSX construction is contract-tested. Adobe execution must be verified separately
on an installed compatible Windows machine; no Linux test implies live AE use.
"""
from __future__ import annotations

import hashlib
import json
import math
import os
import platform
import shutil
import threading
import uuid
from pathlib import Path
from fractions import Fraction

from fastapi import APIRouter,Body,HTTPException
from fastapi.responses import FileResponse
from pydantic import BaseModel,ConfigDict,Field

from .media import verify_video
from .paths import contained_file
from .runtime import JobContext,Cancelled,atomic_json,ffmpeg


_RUNS:dict[str,tuple[threading.Thread,threading.Event]]={}
_LOCK=threading.Lock()


class RendererSettings(BaseModel):
    model_config=ConfigDict(extra='forbid',allow_inf_nan=False)
    afterfx:str=''
    aerender:str=''
    template:str=''
    template_comp:str=Field(default='',max_length=200)
    placeholder_layer:str=Field(default='FELINEMA_EDIT',max_length=200)
    required_effects:list[str]=Field(default_factory=list,max_length=100)
    minimum_ae_version:str=Field(default='',max_length=30)
    allow_template_resize:bool=False
    timeout:float|None=Field(default=None,ge=1,le=86400)
    output_module:str=Field(default='',max_length=200)


def _regular(path:Path):
    return path.is_file() and not path.is_symlink() and not (hasattr(path,'is_junction') and path.is_junction())


def _configured_file(value,suffix=None,names=()):
    if not value:
        return None
    path=Path(value).expanduser()
    if not path.is_absolute() or not _regular(path):
        raise ValueError('Укажите существующий абсолютный путь к обычному файлу без символических ссылок.')
    for parent in path.parents:
        if parent.is_symlink() or (hasattr(parent,'is_junction') and parent.is_junction()):
            raise ValueError('Путь к Adobe/template не должен проходить через symlink/junction.')
    if suffix and path.suffix.lower()!=suffix:
        raise ValueError('Ожидается файл '+suffix)
    if names and path.name.lower() not in names:
        raise ValueError('Выбранный исполняемый файл не является '+', '.join(names))
    return path


def diagnose(settings:RendererSettings|dict|None=None):
    settings=settings if isinstance(settings,RendererSettings) else RendererSettings.model_validate(settings or {})
    errors=[]
    files={}
    for key,suffix,names in [('afterfx',None,('afterfx.exe','afterfx','after effects')),
                             ('aerender',None,('aerender.exe','aerender')),
                             ('template','.aep',())]:
        try:
            path=_configured_file(getattr(settings,key),suffix,names)
            files[key]={'configured':bool(path),'exists':bool(path)}
        except ValueError as exc:
            files[key]={'configured':bool(getattr(settings,key)),'exists':False}
            errors.append(key+': '+str(exc))
    supported=platform.system() in ('Windows','Darwin')
    if not supported:
        errors.append('After Effects не поддерживается на этой Linux-машине. JSX можно перенести на Windows/macOS с установленным Adobe.')
    return {'platform':platform.system(),'platform_supported':supported,'bridge_export_available':True,
            'render_available':supported and files['aerender']['exists'] and files['template']['exists'] and not errors,
            'automatic_template_available':platform.system()=='Windows' and all(item['exists'] for item in files.values()) and bool(settings.template_comp and settings.placeholder_layer) and not errors,
            'automatic_source_available':platform.system()=='Windows' and files['afterfx']['exists'] and files['aerender']['exists'] and not errors,
            'files':files,'errors':errors,'plugins_checked':False,'version_checked':False,
            'required_effects':settings.required_effects,'minimum_ae_version':settings.minimum_ae_version,
            'windows_execution_verified':False,
            'source_composition_support':source_capabilities(),
            'limitations':['Ручной экспорт JSX/шаблонный мост содержит готовый native-слой; source-режим без шаблона строит отдельные исходные слои, кривые времени и поддерживаемые свойства Adobe.',
                           'Автоматический мост требует Windows, точного имени композиции и AVLayer-placeholder; версия и matchName эффектов проверяются внутри Adobe перед подготовкой копии AEP.',
                           'В этой среде Adobe не установлен; исполнение JSX и совместимость сторонних plugins требуют проверки на Windows.']}


def _settings(renderer):
    value=renderer.model_dump() if hasattr(renderer,'model_dump') else dict(renderer)
    value.pop('engine',None)
    return RendererSettings.model_validate(value)


def preflight_configured(renderer):
    settings=_settings(renderer)
    report=diagnose(settings)
    available=report['automatic_template_available'] if settings.template else report['automatic_source_available']
    if not available:
        raise ValueError('Автоматический After Effects render требует Windows и установленных AfterFX/aerender; для AEP-шаблона также нужны композиция и placeholder-слой. '+ ' '.join(report['errors']))
    if settings.minimum_ae_version and not __import__('re').fullmatch(r'\d+(?:\.\d+){0,3}',settings.minimum_ae_version):
        raise ValueError('Минимальная версия Adobe должна быть числовой, например 24.0.')
    return report


def build_template_jsx(spec:dict):
    """Prepare only a copied project in a new, empty AfterFX instance.

    Literal data is escaped with JSON rather than interpolated into statements.
    This does not convert native effects into Adobe plugins or invent plugins.
    """
    literal=json.dumps(spec,ensure_ascii=True,allow_nan=False)
    return '''// Felinema automatic prepared-template bridge, Windows separate instance.
(function () {
    var spec = '''+literal+r''';
    var owned = false;
    function quote(value) {
        return '"' + String(value).replace(/\\/g, '\\\\').replace(/"/g, '\\"').replace(/\r/g, '\\r').replace(/\n/g, '\\n') + '"';
    }
    function status(ok, message) {
        var f = new File(spec.status);
        f.encoding = "UTF-8";
        if (!f.open("w")) { throw new Error("Cannot write bridge status"); }
        f.write('{"ok":' + (ok ? 'true' : 'false') + ',"message":' + quote(message) + ',"ae_version":' + quote(app.version) + '}');
        f.close();
    }
    function versionAtLeast(current, required) {
        var a = String(current).split('.'), b = String(required).split('.');
        for (var i = 0; i < b.length; i++) {
            var av = parseInt(a[i] || '0', 10), bv = parseInt(b[i], 10);
            if (av > bv) { return true; }
            if (av < bv) { return false; }
        }
        return true;
    }
    try {
        // Never close or overwrite an existing user project, even if -m failed.
        if (app.project && (app.project.numItems > 0 || app.project.file)) {
            throw new Error("Separate empty AfterFX instance required; existing project preserved");
        }
        owned = true;
        app.beginSuppressDialogs();
        if (spec.minimum_version && !versionAtLeast(app.version, spec.minimum_version)) {
            throw new Error("After Effects version below template requirement");
        }
        var installed = {};
        for (var e = 0; e < app.effects.length; e++) { installed[app.effects[e].matchName] = true; }
        for (var r = 0; r < spec.required_effects.length; r++) {
            if (!installed[spec.required_effects[r]]) { throw new Error("Missing effect matchName: " + spec.required_effects[r]); }
        }
        var project = app.open(new File(spec.template));
        if (!project) { throw new Error("Could not open template copy"); }
        var comp = null, count = 0;
        for (var i = 1; i <= project.numItems; i++) {
            var item = project.item(i);
            if (item instanceof CompItem && item.name === spec.comp) { comp = item; count++; }
            if (item instanceof FootageItem && item.footageMissing) { throw new Error("Missing template footage: " + item.name); }
        }
        if (count !== 1) { throw new Error("Template composition must have exactly one matching name"); }
        var layer = null; count = 0;
        for (var l = 1; l <= comp.numLayers; l++) {
            if (comp.layer(l).name === spec.placeholder) { layer = comp.layer(l); count++; }
        }
        if (count !== 1 || !(layer instanceof AVLayer) || !layer.source) {
            throw new Error("Exactly one AVLayer placeholder with source is required");
        }
        if (!spec.allow_resize && (comp.width !== spec.width || comp.height !== spec.height || Math.abs(comp.frameRate - spec.fps) > 0.01)) {
            throw new Error("Template resolution/FPS differs; explicit resize permission required");
        }
        if (spec.allow_resize) { comp.width = spec.width; comp.height = spec.height; comp.frameRate = spec.fps; }
        comp.duration = spec.duration;
        comp.workAreaStart = 0; comp.workAreaDuration = spec.duration;
        var footage = project.importFile(new ImportOptions(new File(spec.media)));
        layer.replaceSource(footage, false);
        layer.startTime = 0; layer.inPoint = 0; layer.outPoint = spec.duration;
        project.save(new File(spec.prepared));
        status(true, "Prepared copied project; effects and minimum version checked in Adobe");
    } catch (error) {
        status(false, String(error));
    } finally {
        if (owned) { app.endSuppressDialogs(false); app.quit(); }
    }
})();
'''


def source_capabilities():
    """Only executable mappings are advertised; all require live Adobe review."""
    return {'mode':'source_layers','live_adobe_verified':False,
            'implemented':['source import','per-span precomposition/crop','frame-sampled time remapping',
                           'fit/fill without stretch','cut/fade transitions','zoom keyframes','damped shake',
                           'Adobe transform motion blur','Gaussian blur','Glow','static subtitles',
                           'per-span DROP accents','ADD-white flash keys',
                           'feathered ellipse vignette',
                           'clean phrase caption fade/pop/rise; optional fade exit',
                           'final mixed audio import'],
            'effects':[{'match_name':'ADBE Gaussian Blur 2','parameters':['ADBE Gaussian Blur 2-0001'],
                        'units':['pixels'],'status':'contract_only; runtime checks matchName'},
                       {'match_name':'ADBE Glo2','parameters':['ADBE Glo2-0003','ADBE Glo2-0004'],
                        'units':['pixels','intensity'],'status':'contract_only; runtime checks matchName'}],
            'unsupported':['third-party plugin recipes','object segmentation/tracking','3D/particles',
                           'LUT/color grading','RGB split','grain','other kinetic subtitle presets/word effects',
                           'advertisements/overlays/brand layouts'],
            'recipe_limits':['DROP uses the existing measured-onset/BPM-grid markers; musical meaning is not inferred by this mapping.',
                             'Vignette is one feathered ellipse above source/flash layers and below captions; it differs from Native cosine-luminance vignette.',
                             'ADD-white flash differs from Native luma brightness; caption layout and compositing need live Adobe visual review.'],
            'recipes':[{'id':'feathered_ellipse_vignette_v1','target':'black solid above sources/flash, below captions; full composition duration',
                        'parameters':{'strength':'0..1 maps to 0..80 percent opacity','ellipse':'0.43 output width/height radii','feather':'0.16 short side, pixels'},
                        'match_names':['ADBE Mask Parade','ADBE Mask Atom','ADBE Mask Shape','ADBE Mask Feather','ADBE Mask Opacity','ADBE Mask Offset','ADBE Opacity'],
                        'dependency':'built-in Shape, MaskMode.ADD, inverted mask; no plugin','status':'contract_only; live Adobe unverified'},
                       {'id':'drop_span_effects_v1','target':'original source span','parameters':{'marker_time':'composition seconds','effect_tag':'accent | accent-flash','dynamic_accents':'boolean'},
                        'dependency':'existing measured timeline; no new analysis or plugin','status':'contract_only'},
                       {'id':'additive_white_decay_v1','target':'separate white solid; ADD blend','parameters':{'opacity_keys':'percent','times':'composition seconds','peak':'fixed 70 percent','decay':'fixed 30 per second'},
                        'dependency':'built-in layer Transform/Opacity and ADD blending','status':'contract_only; differs from Native luma brightness'},
                       {'id':'clean_phrase_transforms_v1','target':'point text with shared phrase breaks','parameters':{'entry':'none | fade | pop | rise','exit':'none | fade','speed':'multiplier','intensity':'multiplier','scale':'percent','offset':'pixels'},
                        'dependency':'installed Adobe font inventory; actual sourceRect safe-area check','status':'contract_only; no object masks/word animation'}],
            'audio':'Measured Native mix is imported as WAV; source video is rebuilt from original footage.'}


def validate_source_config(config):
    """Fail before rendering when a selected operation lacks an AE mapping."""
    from .models import ProjectConfig
    config=config if isinstance(config,ProjectConfig) else ProjectConfig.model_validate(config)
    missing=[];effects=config.effects
    if config.transition not in ('cut','fade'):missing.append('переход '+config.transition)
    for name in ('lut_id','rgb_split','grain'):
        if getattr(effects,name):missing.append(name)
    if effects.contrast!=1 or effects.saturation!=1 or effects.brightness:missing.append('цветокоррекция')
    if config.edits.face_tracking:missing.append('face tracking')
    if config.edits.subject_tracking:missing.append('геометрия наблюдаемого появления')
    if (effects.dynamic_accents or effects.flash) and not config.edits.drop.enabled:missing.append('акценты без DROP-маркеров')
    if config.banners.template!='one' or config.banners.ad.enabled:missing.append('баннер/рекламный layout')
    if config.overlays:missing.append('overlay')
    if config.hook.mode!='off':missing.append('hook layout')
    if config.subtitles.enabled:
        style=config.subtitles
        if style.font_asset:missing.append('импортированный шрифт: source AE требует установленный и проверенный Adobe font, локальный font bundle не является установкой')
        if style.animation not in ('none','fade','pop','rise') or style.exit_animation not in ('none','fade') or style.preset!='clean' or style.word_mode!='phrase':missing.append('кинетический стиль субтитров')
        if style.shadow or style.background or style.glow:missing.append('тень/фон/glow субтитров')
        if style.keywords or any(cue.accent for cue in style.cues):missing.append('выделение слов/фраз цветом')
    if config.mode=='faceless':missing.append('Faceless camera/scene transformations')
    if missing:raise ValueError('Source-режим AE не поддерживает выбранные операции: '+', '.join(missing)+'. Используйте совместимый AEP-шаблон или явно измените настройки; операции не будут пропущены молча.')
    return config


def build_source_spec(timeline,ctx,*,audio_path,prepared_path,status_path):
    """Convert a validated common timeline into data for a trusted JSX recipe."""
    from .models import TimelineSpec
    from .timeline import dimensions,output_to_source
    from .ae_recipes import span_effects,flash_keys,caption_keys,vignette_mask
    timeline=TimelineSpec.model_validate(timeline)
    config=validate_source_config(timeline.config)
    if not timeline.spans or timeline.final_duration<=0:raise ValueError('Пустой исходный timeline для After Effects')
    if timeline.ad_duration or timeline.layers:raise ValueError('Неподдерживаемые дополнительные слои AE должны иметь явный adapter')
    if config.subtitles.enabled and any(cue.accent for cue in timeline.cues):
        raise ValueError('Source-режим AE пока не имеет adapter для цветового акцента исходной реплики')
    width,height=dimensions(config.resolution,config.format)
    sources={};layers=[]
    for marker in timeline.drop_plan:
        if not isinstance(marker.get('time'),(int,float)) or not math.isfinite(marker['time']) or not 0<=marker['time']<=timeline.final_duration:
            raise ValueError('DROP marker is outside the measured AE timeline')
        if marker.get('kind') not in ('measured_onset','bpm_grid'):
            raise ValueError('Unknown DROP marker provenance')
    for number,span in enumerate(timeline.spans):
        asset=ctx.asset(span.asset_id);path=Path(asset['path']).absolute();meta=asset['metadata']
        if not _regular(path):raise ValueError('Исходный материал AE должен быть обычным файлом')
        if not meta.get('width') or not meta.get('height'):raise ValueError('Исходник AE не содержит изображения')
        if not 0<=span.src_in<span.src_out or not 0<=span.out_in<span.out_out<=timeline.final_duration+.001:
            raise ValueError('Некорректные исходные/выходные интервалы Adobe')
        still=meta.get('type')=='image'
        if not still and span.src_out>float(meta.get('duration',0))+.065:raise ValueError('AE interval выходит за исходный файл')
        sources[span.asset_id]={'id':span.asset_id,'path':str(path),'width':int(meta['width']),
                               'height':int(meta['height']),'duration':meta.get('duration',0),
                               'still':still,'sha256':asset.get('hash'),
                               'size':path.stat().st_size,'mtime_ns':path.stat().st_mtime_ns}
        duration=span.out_out-span.out_in
        effective=span_effects(config.effects,span.effect)
        if span.effect and (not config.edits.drop.enabled or not any(marker['time']<=span.out_in<marker['time']+config.effects.accent_duration for marker in timeline.drop_plan)):
            raise ValueError('AE accent span has no matching measured timeline marker')
        times=[0.,duration]
        if span.speed_curve:
            times=[frame/timeline.fps for frame in range(math.ceil(duration*timeline.fps))]+[duration]
        values=[output_to_source(span,span.out_in+at) for at in times]
        fade_in=max(0,layers[-1]['end']-span.out_in) if layers else 0
        zoom_times=[];zoom_multipliers=[]
        if effective['zoom']:
            frames=max(2,round(duration*timeline.fps))
            zoom_times=[min(span.out_out,span.out_in+frame/timeline.fps) for frame in range(frames)]
            zoom_multipliers=[1+effective['zoom']*math.sin(math.pi*frame/(frames-1))**2 for frame in range(frames)]
        layers.append({'name':f'Felinema shot {number+1}','source_id':span.asset_id,
                       'start':span.out_in,'end':span.out_out,'duration':duration,
                       'crop':span.crop.model_dump(),'remap_times':times,'remap_values':values,
                       'fade_in':fade_in,'seed':number+1,
                       'effect_tag':span.effect,'effects':effective,
                       'flash_keys':flash_keys(span.out_in,span.out_out,timeline.fps) if effective['flash'] else None,
                       'zoom_times':zoom_times,'zoom_multipliers':zoom_multipliers})
    required=[]
    if any(layer['effects']['blur'] for layer in layers):required.append('ADBE Gaussian Blur 2')
    if any(layer['effects']['glow'] for layer in layers):required.append('ADBE Glo2')
    captions=[cue.model_dump() for cue in timeline.cues] if config.subtitles.enabled else []
    for cue in captions:cue['transform_keys']=caption_keys(cue,config.subtitles,width,height,timeline.fps)
    return {'schema':2,'mode':'source_layers','name':config.name,'width':width,'height':height,
            'fps':timeline.fps,'duration':timeline.final_duration,'sources':list(sources.values()),
            'layers':layers,'effects':config.effects.model_dump(),'drop_plan':timeline.drop_plan,'fit':config.fit,'captions':captions,
            'vignette':vignette_mask(config.effects.vignette,width,height,timeline.final_duration),
            'subtitle_style':config.subtitles.model_dump(exclude={'cues'}),'required_effects':required,
            'minimum_version':'24.0','audio':str(Path(audio_path).resolve()),
            'prepared':str(Path(prepared_path).resolve()),'status':str(Path(status_path).resolve()),
            'comp':'FELINEMA_RENDER','adobe_execution_verified':False}


def build_source_jsx(spec):
    """No source text can become an expression, path command or script fragment."""
    literal=json.dumps(spec,ensure_ascii=True,allow_nan=False)
    return '''// Felinema source-layer composition; trusted implementation, data-only input.
(function () {
    var spec = '''+literal+r''';
    var owned = false;
    var runtime={schema:"felinema-ae-property-readback-v1",installed_effects:[],applied_effects:[],applied_masks:[],inventory_limit:1024,inventory_truncated:false};
    var inventoryCount=0;
    function quote(v) {
        return '"' + String(v).replace(/\\/g,'\\\\').replace(/"/g,'\\"').replace(/[\u0000-\u001f\u2028\u2029]/g,function(ch) {
            var hex=ch.charCodeAt(0).toString(16);while(hex.length<4) { hex="0"+hex; }return "\\u"+hex;
        }) + '"';
    }
    function json(v) {
        if(v===null || typeof v==="undefined") { return "null"; }
        if(typeof v==="string") { return quote(v); }
        if(typeof v==="boolean") { return v?"true":"false"; }
        if(typeof v==="number") { if(!isFinite(v)) { throw new Error("Nonfinite runtime report"); }return String(v); }
        var parts=[],i,key;
        if(v instanceof Array) { for(i=0;i<v.length;i++) { parts.push(json(v[i])); }return "["+parts.join(",")+"]"; }
        for(key in v) { if(v.hasOwnProperty(key)) { parts.push(quote(key)+":"+json(v[key])); } }
        return "{"+parts.join(",")+"}";
    }
    function metadataValue(object,key,errors) {
        try { var value=object[key];return typeof value==="undefined"?null:String(value); }
        catch(error) { errors.push(key+": "+String(error));return null; }
    }
    function numericSnapshot(value) {
        if(value && typeof value!=="string" && typeof value.length==="number") {
            var output=[];for(var i=0;i<value.length;i++) { output.push(numericSnapshot(value[i])); }return output;
        }
        if(typeof value==="number" && isFinite(value)) { return value; }
        return String(value);
    }
    function propertyInventory(group,depth) {
        var result=[],count=group.numProperties||0;
        if(depth>4) { runtime.inventory_truncated=true;return result; }
        for(var i=1;i<=count;i++) {
            if(inventoryCount>=runtime.inventory_limit) { runtime.inventory_truncated=true;break; }
            inventoryCount++;
            try {
                var control=group.property(i),errors=[];
                var row={index:i,match_name:metadataValue(control,"matchName",errors),display_name:metadataValue(control,"name",errors),
                         property_type:metadataValue(control,"propertyType",errors),value_type:metadataValue(control,"propertyValueType",errors),errors:errors};
                try { if(control.hasMin) { row.minimum=numericSnapshot(control.minValue); }if(control.hasMax) { row.maximum=numericSnapshot(control.maxValue); } }
                catch(rangeError) { errors.push("range: "+String(rangeError)); }
                if(control.numProperties) { row.children=propertyInventory(control,depth+1); }
                result.push(row);
            } catch(error) { result.push({index:i,error:String(error)}); }
        }
        return result;
    }
    function numericEqual(actual,expected) {
        if(expected instanceof Array) {
            if(!actual || typeof actual.length!=="number" || actual.length!==expected.length) { return false; }
            for(var i=0;i<expected.length;i++) { if(!numericEqual(actual[i],expected[i])) { return false; } }return true;
        }
        return typeof actual==="number" && isFinite(actual) && Math.abs(actual-expected)<=.000001*Math.max(1,Math.abs(expected));
    }
    function setVerified(property,key,expected,records) {
        if(!property || property.matchName!==key) { throw new Error("Property matchName differs from requested control: "+key); }
        property.setValue(expected);
        var actual=property.value;
        records.push({match_name:key,value_type:String(property.propertyValueType),requested:expected,actual:numericSnapshot(actual),tolerance:"1e-6 * max(1, abs(requested))"});
        if(!numericEqual(actual,expected)) { throw new Error("Adobe property readback differs from requested value: "+key); }
    }
    function report(ok, message) {
        var f = new File(spec.status); f.encoding = "UTF-8";
        if (!f.open("w")) { throw new Error("Cannot write Adobe source status"); }
        f.write(json({ok:ok,message:message,ae_version:String(app.version),runtime_properties:runtime})); f.close();
    }
    function setEffect(layer, matchName, parameters) {
        var effect = layer.property("ADBE Effect Parade").addProperty(matchName);
        if (!effect) { throw new Error("Cannot apply effect: " + matchName); }
        var applied={layer:layer.name,match_name:effect.matchName,parameters:[],properties:[]};runtime.applied_effects.push(applied);
        if(effect.matchName!==matchName) { throw new Error("Effect matchName differs from requested effect: "+matchName); }
        for (var key in parameters) {
            if (!parameters.hasOwnProperty(key)) { continue; }
            var property = effect.property(key);
            if (!property) { throw new Error("Missing effect parameter matchName: " + key); }
            setVerified(property,key,parameters[key],applied.parameters);
        }
        applied.properties=propertyInventory(effect,0);
    }
    function numericKeys(property, times, values) {
        if (!property || times.length !== values.length || !times.length) { throw new Error("Invalid numeric recipe keys"); }
        property.setValuesAtTimes(times, values);
        for (var k=1;k<=property.numKeys;k++) { property.setInterpolationTypeAtKey(k,KeyframeInterpolationType.LINEAR,KeyframeInterpolationType.LINEAR); }
    }
    function versionAtLeast(current, required) {
        var a=String(current).split('.'), b=String(required).split('.');
        for(var v=0;v<b.length;v++) {
            var av=parseInt(a[v]||'0',10), bv=parseInt(b[v],10);
            if(av>bv) { return true; } if(av<bv) { return false; }
        }
        return true;
    }
    function resolveFont(name) {
        if (!app.fonts || !app.fonts.allFonts) { throw new Error("Source captions require the Adobe font inventory API"); }
        var groups=app.fonts.allFonts;
        for (var g=0;g<groups.length;g++) {
            for (var i=0;i<groups[g].length;i++) {
                var font=groups[g][i];
                if ((font.postScriptName===name || font.familyName===name) && !font.isSubstitute) { return font.postScriptName; }
            }
        }
        throw new Error("Missing caption font: "+name);
    }
    try {
        if (app.project && (app.project.numItems>0 || app.project.file)) { throw new Error("Separate empty AfterFX instance required; existing project preserved"); }
        owned=true; app.beginSuppressDialogs();
        if (!versionAtLeast(app.version,spec.minimum_version)) { throw new Error("Adobe version below source recipe minimum"); }
        var installed={};
        for (var e=0;e<app.effects.length;e++) {
            var effectInfo=app.effects[e],effectErrors=[];installed[effectInfo.matchName]=true;
            if(e<5000) { runtime.installed_effects.push({match_name:String(effectInfo.matchName),display_name:metadataValue(effectInfo,"displayName",effectErrors),
                category:metadataValue(effectInfo,"category",effectErrors),version:metadataValue(effectInfo,"version",effectErrors),errors:effectErrors}); }
            else { runtime.inventory_truncated=true; }
        }
        for (var r=0;r<spec.required_effects.length;r++) {
            if (!installed[spec.required_effects[r]]) { throw new Error("Missing effect matchName: "+spec.required_effects[r]); }
        }
        var project=app.project || app.newProject(), footage={}, sources={};
        for (var s=0;s<spec.sources.length;s++) {
            var source=spec.sources[s], file=new File(source.path);
            if (!file.exists) { throw new Error("Missing source: "+source.id); }
            footage["source:"+source.id]=project.importFile(new ImportOptions(file)); sources["source:"+source.id]=source;
            if (footage["source:"+source.id].footageMissing) { throw new Error("Missing imported source: "+source.id); }
        }
        var comp=project.items.addComp(spec.comp,spec.width,spec.height,1,spec.duration,spec.fps);
        comp.motionBlur=false; comp.shutterAngle=180;
        for (var n=0;n<spec.layers.length;n++) {
            var item=spec.layers[n], src=sources["source:"+item.source_id], crop=item.crop, effects=item.effects||spec.effects;
            var cw=Math.max(2,Math.round(src.width*crop.w)), ch=Math.max(2,Math.round(src.height*crop.h));
            var shot=project.items.addComp(item.name,cw,ch,1,item.duration,spec.fps);
            var video=shot.layers.add(footage["source:"+item.source_id]); video.audioEnabled=false;
            video.property("ADBE Transform Group").property("ADBE Anchor Point").setValue([src.width*crop.x+cw/2,src.height*crop.y+ch/2]);
            video.property("ADBE Transform Group").property("ADBE Position").setValue([cw/2,ch/2]);
            if (!src.still) {
                if (!video.canSetTimeRemapEnabled) { throw new Error("Time remap unsupported for source "+item.source_id); }
                video.timeRemapEnabled=true;
                var remap=video.property("ADBE Time Remapping");
                while(remap.numKeys) { remap.removeKey(remap.numKeys); }
                remap.setValuesAtTimes(item.remap_times,item.remap_values);
                for(var k=1;k<=remap.numKeys;k++) { remap.setInterpolationTypeAtKey(k,KeyframeInterpolationType.LINEAR,KeyframeInterpolationType.LINEAR); }
            }
            video.inPoint=0;video.outPoint=item.duration;
            var layer=comp.layers.add(shot); layer.startTime=item.start;layer.inPoint=item.start;layer.outPoint=item.end;
            layer.motionBlur=!!effects.motion_blur;
            if(layer.motionBlur) { comp.motionBlur=true; }
            var scale=(spec.fit==="fill"?Math.max(spec.width/cw,spec.height/ch):Math.min(spec.width/cw,spec.height/ch))*100;
            var transform=layer.property("ADBE Transform Group"), scaling=transform.property("ADBE Scale");
            scaling.setValue([scale,scale]);
            if(item.zoom_times.length) {
                var zoomValues=[];
                for(var z=0;z<item.zoom_multipliers.length;z++) { zoomValues.push([scale*item.zoom_multipliers[z],scale*item.zoom_multipliers[z]]); }
                scaling.setValuesAtTimes(item.zoom_times,zoomValues);
                for(var zk=1;zk<=scaling.numKeys;zk++) { scaling.setInterpolationTypeAtKey(zk,KeyframeInterpolationType.LINEAR,KeyframeInterpolationType.LINEAR); }
            }
            if(effects.shake) {
                var amount=effects.shake*spec.width*.012;
                transform.property("ADBE Position").expression="var t=Math.max(0,time-inPoint);var d=Math.max(.001,outPoint-inPoint);var a="+amount+"*Math.exp(-4*t/d);value+[Math.sin(t*47+"+item.seed+")*a,Math.sin(t*61+"+item.seed+")*a];";
            }
            if(item.fade_in>0) { transform.property("ADBE Opacity").setValuesAtTimes([item.start,item.start+item.fade_in],[0,100]); }
            if(effects.blur) { setEffect(layer,"ADBE Gaussian Blur 2",{"ADBE Gaussian Blur 2-0001":effects.blur}); }
            if(effects.glow) { setEffect(layer,"ADBE Glo2",{"ADBE Glo2-0003":12,"ADBE Glo2-0004":effects.glow}); }
            if(item.flash_keys) {
                var flash=comp.layers.addSolid([1,1,1],item.name+" DROP flash",spec.width,spec.height,1,item.duration);
                flash.startTime=item.start;flash.inPoint=item.start;flash.outPoint=item.end;
                flash.blendingMode=BlendingMode.ADD;
                numericKeys(flash.property("ADBE Transform Group").property("ADBE Opacity"),item.flash_keys.times,item.flash_keys.values);
            }
        }
        if(spec.vignette) {
            var v=spec.vignette;
            var shade=comp.layers.addSolid([0,0,0],"Felinema vignette",spec.width,spec.height,1,spec.duration);
            shade.startTime=v.start;shade.inPoint=v.start;shade.outPoint=v.end;shade.blendingMode=BlendingMode.NORMAL;
            var maskReport={layer:shade.name,parameters:[],shape:null};runtime.applied_masks.push(maskReport);
            setVerified(shade.property("ADBE Transform Group").property("ADBE Opacity"),"ADBE Opacity",v.opacity,maskReport.parameters);
            var masks=shade.property("ADBE Mask Parade");
            if(!masks || !masks.canAddProperty("ADBE Mask Atom")) { throw new Error("Cannot create vignette mask: ADBE Mask Atom"); }
            var mask=masks.addProperty("ADBE Mask Atom");
            if(!mask) { throw new Error("Cannot create vignette mask: ADBE Mask Atom"); }
            mask.maskMode=MaskMode.ADD;mask.inverted=v.inverted;mask.rotoBezier=false;
            var shape=new Shape();shape.vertices=v.vertices;shape.inTangents=v.in_tangents;shape.outTangents=v.out_tangents;shape.closed=v.closed;
            var maskValues={"ADBE Mask Shape":shape,"ADBE Mask Feather":v.feather,"ADBE Mask Opacity":v.mask_opacity,"ADBE Mask Offset":v.mask_offset};
            for(var maskName in maskValues) {
                if(!maskValues.hasOwnProperty(maskName)) { continue; }
                var maskControl=mask.property(maskName);
                if(!maskControl) { throw new Error("Missing vignette mask property matchName: "+maskName); }
                if(maskName==="ADBE Mask Shape") {
                    if(maskControl.matchName!==maskName) { throw new Error("Property matchName differs from requested control: "+maskName); }
                    maskControl.setValue(shape);
                    var readShape=maskControl.value;
                    maskReport.shape={vertices:numericSnapshot(readShape.vertices),in_tangents:numericSnapshot(readShape.inTangents),out_tangents:numericSnapshot(readShape.outTangents),closed:!!readShape.closed};
                    if(readShape.closed!==shape.closed || !numericEqual(readShape.vertices,shape.vertices) || !numericEqual(readShape.inTangents,shape.inTangents) || !numericEqual(readShape.outTangents,shape.outTangents)) {
                        throw new Error("Adobe mask shape readback differs from requested geometry");
                    }
                } else { setVerified(maskControl,maskName,maskValues[maskName],maskReport.parameters); }
            }
            if(mask.inverted!==v.inverted || mask.maskMode!==MaskMode.ADD || mask.rotoBezier!==false) { throw new Error("Adobe mask mode readback differs from requested recipe"); }
        }
        if(spec.captions.length) {
            var style=spec.subtitle_style, hex=style.color.substring(1), textScale=Math.min(spec.width,spec.height)/1080;
            var color=[parseInt(hex.substring(0,2),16)/255,parseInt(hex.substring(2,4),16)/255,parseInt(hex.substring(4,6),16)/255];
            for(var c=0;c<spec.captions.length;c++) {
                var cue=spec.captions[c], padding=Math.min(spec.width*.20,Math.max(spec.width*.035,style.margin_horizontal*textScale));
                // Point text preserves the shared renderer's explicit wrapped
                // lines without a paragraph box silently hiding overflow.
                var caption=comp.layers.addText(style.uppercase?cue.text.toUpperCase():cue.text);
                var textProperty=caption.property("ADBE Text Properties").property("ADBE Text Document"), document=textProperty.value;
                document.font=resolveFont(cue.font||style.font);document.fontSize=cue.font_size||Math.max(8,style.size*textScale);document.fillColor=color;document.applyFill=true;
                document.justification=ParagraphJustification.CENTER_JUSTIFY;document.fauxBold=!!style.bold&&style.font_weight>=600;document.fauxItalic=!!style.italic;
                document.autoLeading=false;document.leading=document.fontSize*style.line_spacing;
                document.tracking=style.spacing*textScale*1000/Math.max(1,document.fontSize);
                var outline=style.outline_color.substring(1);
                document.applyStroke=style.outline>0;document.strokeWidth=style.outline*textScale;
                document.strokeColor=[parseInt(outline.substring(0,2),16)/255,parseInt(outline.substring(2,4),16)/255,parseInt(outline.substring(4,6),16)/255];
                textProperty.setValue(document);
                var margin=Math.min(spec.height*.3,Math.max(spec.height*.05,style.margin*textScale));
                var bounds=caption.sourceRectAtTime(cue.start,false), minOffset=0,maxOffset=0;
                if(cue.transform_keys) {
                    for(var o=0;o<cue.transform_keys.position_offset.length;o++) {
                        minOffset=Math.min(minOffset,cue.transform_keys.position_offset[o][1]);
                        maxOffset=Math.max(maxOffset,cue.transform_keys.position_offset[o][1]);
                    }
                }
                var stroke=style.outline*textScale;
                if(bounds.width+2*stroke>spec.width-2*padding || bounds.height+2*stroke+maxOffset-minOffset>spec.height-2*margin) {
                    throw new Error("Caption exceeds Adobe safe area; adjust size/wrapping explicitly, no words were clipped");
                }
                var y=style.position==="top"?margin+stroke+bounds.height/2-minOffset:style.position==="center"?(spec.height-minOffset-maxOffset)/2:spec.height-margin-stroke-bounds.height/2-maxOffset;
                var captionTransform=caption.property("ADBE Transform Group");
                captionTransform.property("ADBE Anchor Point").setValue([bounds.left+bounds.width/2,bounds.top+bounds.height/2]);
                captionTransform.property("ADBE Position").setValue([spec.width/2,y]);
                if(cue.transform_keys) {
                    var keys=cue.transform_keys, positions=[];
                    for(var p=0;p<keys.times.length;p++) { positions.push([spec.width/2+keys.position_offset[p][0],y+keys.position_offset[p][1]]); }
                    numericKeys(captionTransform.property("ADBE Opacity"),keys.times,keys.opacity);
                    numericKeys(captionTransform.property("ADBE Scale"),keys.times,keys.scale);
                    numericKeys(captionTransform.property("ADBE Position"),keys.times,positions);
                }
                caption.inPoint=cue.start;caption.outPoint=cue.end;
            }
        }
        var audioFile=new File(spec.audio);
        if(!audioFile.exists) { throw new Error("Measured final audio is missing"); }
        var audio=comp.layers.add(project.importFile(new ImportOptions(audioFile)));
        audio.startTime=0;audio.inPoint=0;audio.outPoint=spec.duration;audio.audioEnabled=true;
        project.save(new File(spec.prepared));
        report(true,"Created source-layer composition with checked effects and measured timeline");
    } catch(error) { report(false,String(error)); }
    finally { if(owned) { app.endSuppressDialogs(false);app.quit(); } }
})();
'''


def render_source_configured(settings,native_video,timeline,output_dir,ctx):
    """Create an AEP from actual source layers, then render its final composition."""
    work=Path(output_dir)/'after-effects';work.mkdir(parents=True,exist_ok=True)
    attempt=uuid.uuid4().hex[:12]
    spec=build_source_spec(timeline,ctx,audio_path=work/'mix.wav',prepared_path=work/f'sources-{attempt}.aep',status_path=work/f'prepare-status-{attempt}.json')
    if settings.minimum_ae_version:
        requested=tuple(map(int,settings.minimum_ae_version.split('.')))
        if requested>(24,0):spec['minimum_version']=settings.minimum_ae_version
    spec['required_effects']=list(dict.fromkeys(spec['required_effects']+settings.required_effects))
    if spec['captions']:
        # Reuse real final phrase pagination/font selection from the shared
        # subtitle renderer rather than inventing a second timing algorithm.
        from .models import Cue,Subtitles
        from .subtitles import write_subtitles
        caption_dir=work/'source-captions'
        write_subtitles([Cue.model_validate({key:value for key,value in cue.items() if key!='transform_keys'}) for cue in spec['captions']],Subtitles.model_validate(spec['subtitle_style']),caption_dir,spec['width'],spec['height'])
        caption_report=json.loads((caption_dir/'captions.json').read_text(encoding='utf-8'))
        # Automatic template selection and font fitting are actual renderer
        # outputs. Validate the resolved style before Adobe; never silently
        # replace a selected unsupported preset with the simple source recipe.
        resolved=Subtitles.model_validate(caption_report['style'])
        timeline_value=timeline.model_dump() if hasattr(timeline,'model_dump') else timeline
        validate_source_config({**timeline_value['config'],'subtitles':resolved.model_dump()})
        from .ae_recipes import caption_keys
        spec['subtitle_style']=resolved.model_dump(exclude={'cues'})
        spec['captions']=[{**cue,'transform_keys':caption_keys(cue,resolved,spec['width'],spec['height'],spec['fps'])} for cue in caption_report['renderer_cues']]
        spec['caption_warnings']=caption_report['warnings']
    verify_video(Path(native_video),ctx=ctx)
    ctx.run([ffmpeg(),'-y','-hide_banner','-loglevel','error','-i',str(native_video),'-vn','-c:a','pcm_s16le','-ar','48000',spec['audio']])
    script=work/'Felinema-sources.jsx';script.write_text(build_source_jsx(spec),encoding='utf-8')
    atomic_json(work/'source-spec.json',spec)
    ctx.progress(0,'ae_prepare','Сборка исходных слоёв, precompose и time remap в отдельном After Effects')
    result=ctx.run([settings.afterfx,'-m','-r',str(script.resolve())],timeout=settings.timeout or 900)
    (work/'afterfx.log').write_bytes(result.stdout+result.stderr)
    status=Path(spec['status'])
    if not status.exists():raise ValueError('AfterFX не подтвердил создание исходной композиции')
    report=json.loads(status.read_text(encoding='utf-8-sig'))
    if report.get('ok') is not True or not Path(spec['prepared']).is_file():raise ValueError('Adobe source composition: '+str(report.get('message','AEP отсутствует'))[:1500])
    if not isinstance(report.get('runtime_properties'),dict) or report['runtime_properties'].get('schema')!='felinema-ae-property-readback-v1':
        raise ValueError('Adobe source composition не вернул ожидаемую проверку свойств; рендер не запущен.')
    intermediate=work/f'adobe-source-{attempt}.partial.mov'
    command=[settings.aerender,'-project',spec['prepared'],'-comp',spec['comp'],'-output',str(intermediate.resolve())]
    if settings.output_module:command+=['-OMtemplate',settings.output_module]
    ctx.progress(0,'ae_render','Рендер исходной композиции Adobe')
    result=ctx.run(command,timeout=settings.timeout or 3600)
    (work/'aerender.log').write_bytes(result.stdout+result.stderr)
    verify_video(intermediate,ctx=ctx)
    partial=work/'output.partial.mp4';output=work/'output.mp4'
    ctx.run([ffmpeg(),'-y','-hide_banner','-loglevel','error','-i',str(intermediate),'-c:v','libx264','-preset','veryfast','-crf','17','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart',str(partial)])
    verification=verify_video(partial,ctx=ctx)
    if verification['width']!=spec['width'] or verification['height']!=spec['height'] or abs(float(Fraction(str(verification.get('fps') or 0)))-spec['fps'])>.01:
        raise ValueError('Adobe source output изменил размер/FPS')
    if abs(verification['duration']-spec['duration'])>max(.065,1/spec['fps']+.025) or not verification.get('has_audio'):
        raise ValueError('Adobe source output потерял согласованную длительность/аудио')
    for source in spec['sources']:
        path=Path(source['path'])
        if path.stat().st_size!=source['size'] or path.stat().st_mtime_ns!=source['mtime_ns']:
            raise ValueError('Исходник изменился во время Adobe render; результат не подтверждён')
    ctx.check_cancel();os.replace(partial,output)
    verification.update(engine='after_effects_source_layers',adobe_execution_verified=True,source_layers=len(spec['layers']),property_readback_verified=True,human_artistic_review=False)
    atomic_json(work/'verification.json',verification)
    return {'output':str(output),'files':[str(f) for f in work.iterdir() if f.is_file()],
            'verification':verification,'adobe_execution_verified':True,'effects_checked':spec['required_effects'],
            'ae_version':report.get('ae_version'),'runtime_properties':report['runtime_properties'],'composition_mode':'source_layers','capabilities':source_capabilities()}


def render_configured(renderer,native_video,timeline,output_dir,ctx):
    """Replace a configured template layer, then actually invoke aerender.

    Only artifacts under output_dir are written. Linux is rejected before any
    subprocess. The source template/native film are copied and hash-verified.
    """
    settings=_settings(renderer);preflight_configured(settings)
    if not settings.template:
        return render_source_configured(settings,native_video,timeline,output_dir,ctx)
    native_video=Path(native_video);metadata=verify_video(native_video,ctx=ctx)
    work=Path(output_dir)/'after-effects';work.mkdir(parents=True,exist_ok=True)
    attempt=uuid.uuid4().hex[:12]
    template=Path(settings.template);original_hash=_digest(template);native_hash=_digest(native_video)
    copied=work/'template-copy.aep';media=work/'native.mp4'
    shutil.copyfile(template,copied);shutil.copyfile(native_video,media)
    if _digest(copied)!=original_hash or _digest(media)!=native_hash:raise ValueError('Копия Adobe/media не прошла SHA256.')
    try:
        fps=float(Fraction(str(metadata.get('fps') or (timeline.get('fps',24) if isinstance(timeline,dict) else 24))))
    except (ValueError,ZeroDivisionError):
        raise ValueError('FFprobe не вернул корректную частоту кадров для Adobe.') from None
    spec={'template':str(copied.resolve()),'media':str(media.resolve()),'prepared':str((work/'prepared.aep').resolve()),
          'status':str((work/f'prepare-status-{attempt}.json').resolve()),'comp':settings.template_comp,'placeholder':settings.placeholder_layer,
          'width':int(metadata['width']),'height':int(metadata['height']),'fps':float(fps),'duration':float(metadata['duration']),
          'minimum_version':settings.minimum_ae_version,'required_effects':settings.required_effects,'allow_resize':settings.allow_template_resize}
    script=work/'Felinema-prepare.jsx';script.write_text(build_template_jsx(spec),encoding='utf-8')
    atomic_json(work/'template-spec.json',spec)
    ctx.progress(0,'ae_prepare','Подготовка копии AEP в отдельном экземпляре After Effects')
    result=ctx.run([settings.afterfx,'-m','-r',str(script.resolve())],timeout=settings.timeout or 900)
    (work/'afterfx.log').write_bytes(result.stdout+result.stderr)
    status=Path(spec['status'])
    if not status.is_file():raise ValueError('AfterFX не записал результат подготовки; Adobe project не объявлен готовым.')
    report=json.loads(status.read_text(encoding='utf-8-sig'))
    if report.get('ok') is not True or not (work/'prepared.aep').is_file():
        raise ValueError('Adobe отклонил шаблон: '+str(report.get('message','подготовленный AEP отсутствует'))[:1500])
    ctx.progress(0,'ae_render','Рендер подготовленной композиции через aerender')
    intermediate=work/f'adobe-{attempt}.partial.mov'
    command=[settings.aerender,'-project',str((work/'prepared.aep').resolve()),'-comp',settings.template_comp,'-output',str(intermediate.resolve())]
    if settings.output_module:command+=['-OMtemplate',settings.output_module]
    result=ctx.run(command,timeout=settings.timeout or 3600)
    (work/'aerender.log').write_bytes(result.stdout+result.stderr)
    verify_video(intermediate,ctx=ctx)
    temporary=work/'output.partial.mp4';output=work/'output.mp4'
    ctx.run([ffmpeg(),'-y','-hide_banner','-loglevel','error','-i',str(intermediate),'-c:v','libx264','-preset','veryfast','-crf','17',
             '-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart',str(temporary)])
    verification=verify_video(temporary,ctx=ctx)
    if int(verification['width'])!=int(metadata['width']) or int(verification['height'])!=int(metadata['height']) or abs(float(verification['duration'])-float(metadata['duration']))>max(.3,2/float(fps)) or abs(float(Fraction(str(verification.get('fps') or 0)))-fps)>.01:
        raise ValueError('Финальный Adobe render изменил согласованные размеры, FPS или длительность.')
    if metadata.get('has_audio') and not verification.get('has_audio'):raise ValueError('Adobe output module потерял аудиодорожку; выберите шаблон с Audio Output.')
    if _digest(template)!=original_hash or _digest(native_video)!=native_hash:raise ValueError('Исходный шаблон/media изменился во время render; результат требует проверки.')
    ctx.check_cancel();os.replace(temporary,output)
    atomic_json(work/'verification.json',verification)
    return {'output':str(output),'files':[str(file) for file in work.iterdir() if file.is_file()],
            'verification':verification,'adobe_execution_verified':True,'effects_checked':settings.required_effects,
            'source_template_preserved':True,'ae_version':report.get('ae_version')}


def build_jsx(*,name:str,width:int,height:int,fps:float,duration:float):
    if not (isinstance(width,int) and isinstance(height,int) and 2<=width<=8192 and 2<=height<=8192):
        raise ValueError('Некорректный размер композиции.')
    if not all(math.isfinite(x) for x in (fps,duration)) or not (1<=fps<=120 and 0<duration<=86400):
        raise ValueError('Некорректные FPS или длительность композиции.')
    # JSON escapes quotes, slashes, controls and non-ASCII; no interpolation of
    # a user-supplied path into executable ExtendScript source.
    spec=json.dumps({'name':name[:200],'width':width,'height':height,'fps':fps,'duration':duration},ensure_ascii=True,allow_nan=False)
    return '''// Felinema: portable handoff of a verified native render.
// Run via After Effects > File > Scripts > Run Script File.
// Existing project and original media are preserved; save the project yourself.
(function () {
    var spec = '''+spec+''';
    var home = new File($.fileName).parent;
    var media = new File(home.fsName + "/native.mp4");
    if (!media.exists) { throw new Error("native.mp4 missing beside the JSX"); }
    app.beginUndoGroup("Felinema import");
    try {
        if (!app.project) { app.newProject(); }
        var folder = app.project.items.addFolder("Felinema - " + spec.name);
        var footage = app.project.importFile(new ImportOptions(media));
        footage.parentFolder = folder;
        var comp = app.project.items.addComp(spec.name, spec.width, spec.height, 1, spec.duration, spec.fps);
        comp.parentFolder = folder;
        var layer = comp.layers.add(footage);
        layer.name = "FELINEMA_EDIT";
        layer.startTime = 0;
        layer.inPoint = 0;
        layer.outPoint = spec.duration;
        comp.openInViewer();
    } finally {
        app.endUndoGroup();
    }
})();
'''


def _digest(path):
    value=hashlib.sha256()
    with Path(path).open('rb') as stream:
        for block in iter(lambda:stream.read(1024*1024),b''):
            value.update(block)
    return value.hexdigest()


def export_bridge(directory:Path,store,job_id:str):
    job=store.job(job_id)
    if job['status']!='completed' or not (job.get('result') or {}).get('output'):
        raise ValueError('Для After Effects нужен завершённый и проверенный native MP4, а не plan-job.')
    output=job['result']['output']
    job_root=Path(directory)/'jobs'/job_id
    source=contained_file(job_root,output)
    metadata=verify_video(source)
    target=Path(directory)/'after-effects'/job_id
    target.mkdir(parents=True,exist_ok=True)
    rendered=target/'native.mp4'
    # Copy into the bridge; never move/delete/rewrite original media or native output.
    temp=target/('native.'+uuid.uuid4().hex+'.partial')
    try:
        shutil.copyfile(source,temp)
        if _digest(temp)!=_digest(source):
            raise ValueError('Не совпала контрольная сумма копии native-ролика.')
        os.replace(temp,rendered)
    finally:
        temp.unlink(missing_ok=True)
    fps=(job.get('config') or {}).get('fps',24)
    name=(job.get('config') or {}).get('name') or (job.get('config') or {}).get('title') or 'Felinema'
    jsx=build_jsx(name=name,width=int(metadata['width']),height=int(metadata['height']),fps=float(fps),duration=float(metadata['duration']))
    (target/'Felinema-import.jsx').write_text(jsx,encoding='utf-8')
    timeline=contained_file(job_root,'timeline.json')
    shutil.copyfile(timeline,target/'timeline.json')
    manifest={'job_id':job_id,'native_sha256':_digest(rendered),'media':metadata,'handoff':'flattened_native_layer',
              'sources_preserved':True,'ae_execution_verified':False,
              'files':['Felinema-import.jsx','native.mp4','timeline.json','bridge.json'],
              'instructions':'Скопируйте весь каталог на Windows/macOS, откройте JSX через File → Scripts → Run Script File. Сохраните AEP вручную перед запуском aerender.'}
    atomic_json(target/'bridge.json',manifest)
    return {**manifest,'downloads':{name:f'/api/after-effects/{job_id}/files/{name}' for name in manifest['files']}}


def _state(directory,run_id):
    file=contained_file(Path(directory)/'after-effects-runs',run_id+'/status.json')
    state=json.loads(file.read_text(encoding='utf-8'))
    key=str(file.parent)
    if state['status'] in ('queued','running') and (key not in _RUNS or not _RUNS[key][0].is_alive()):
        state.update(status='interrupted',stage='interrupted',error='Процесс приложения завершился во время Adobe-render; файл не объявлен готовым.')
        atomic_json(file,state)
    return state


def start_render(directory:Path,store,job_id:str,settings:RendererSettings,*,approved=False,template_prepared=False,automatic=False):
    if approved is not True or (not automatic and template_prepared is not True):
        raise ValueError('Подтвердите запуск установленного Adobe и что AEP уже подготовлен с экспортированным native.mp4.')
    report=diagnose(settings)
    if not report['render_available']:
        raise ValueError(' '.join(report['errors']) or 'Укажите aerender и подготовленный AEP-шаблон.')
    if automatic:
        preflight_configured(settings)
    elif settings.required_effects or settings.minimum_ae_version:
        raise ValueError('Автоматическая проверка требований к Adobe-плагинам/версии не реализована; выполните диагностику в Adobe перед рендером.')
    job=store.job(job_id)
    if job['status']!='completed':
        raise ValueError('Исходный native-job ещё не завершён.')
    run_id=uuid.uuid4().hex
    root=Path(directory)/'after-effects-runs'/run_id
    root.mkdir(parents=True)
    state={'run_id':run_id,'job_id':job_id,'status':'queued','stage':'queued','progress':None,
           'output':None,'error':None,'events':[],'adobe_execution_verified':False}
    atomic_json(root/'status.json',state)
    stop=threading.Event()
    def work():
        def progress(value,stage,message=''):
            state.update(stage=stage)
            if message:
                state['events']=(state['events']+[{'stage':stage,'message':message}])[-200:]
            atomic_json(root/'status.json',state)
        ctx=JobContext(Path(directory),run_id,store.asset,stop.is_set,progress)
        try:
            state.update(status='running',stage='adobe_render')
            atomic_json(root/'status.json',state)
            if automatic:
                export_bridge(directory,store,job_id)
                bridge=Path(directory)/'after-effects'/job_id
                report=render_configured(settings,bridge/'native.mp4',json.loads((bridge/'timeline.json').read_text(encoding='utf-8')),root,ctx)
                shutil.copyfile(report['output'],root/'output.mp4')
                atomic_json(root/'verification.json',report['verification'])
                state.update(status='completed',stage='completed',progress=1,output='output.mp4',adobe_execution_verified=True,
                             output_url=f'/api/after-effects/automatic/{job_id}/{run_id}/output.mp4')
                return
            intermediate=root/'adobe.partial.mov'
            command=[settings.aerender,'-project',settings.template,'-output',str(intermediate)]
            if settings.template_comp:
                command+=['-comp',settings.template_comp]
            if settings.output_module:
                command+=['-OMtemplate',settings.output_module]
            result=ctx.run(command,timeout=settings.timeout)
            (root/'aerender.log').write_bytes(result.stdout+result.stderr)
            if not intermediate.is_file():
                raise ValueError('aerender завершился без выходного видео.')
            verify_video(intermediate,ctx=ctx)
            partial=root/'output.partial.mp4'
            ctx.progress(0,'encode','Перекодирование результата Adobe в MP4')
            ctx.run([ffmpeg(),'-y','-hide_banner','-loglevel','error','-i',str(intermediate),'-c:v','libx264','-preset','veryfast',
                     '-crf','17','-pix_fmt','yuv420p','-c:a','aac','-b:a','192k','-movflags','+faststart',str(partial)])
            verification=verify_video(partial,ctx=ctx)
            ctx.check_cancel()
            os.replace(partial,root/'output.mp4')
            atomic_json(root/'verification.json',verification)
            state.update(status='completed',stage='completed',progress=1,output='output.mp4',adobe_execution_verified=True,
                         output_url=f'/api/after-effects/automatic/{job_id}/{run_id}/output.mp4')
        except Cancelled:
            state.update(status='cancelled',stage='cancelled',error='Adobe-render отменён; исходники сохранены.')
        except Exception as exc:
            from .runtime import redact
            state.update(status='failed',stage='failed',error=redact(str(exc))[:2000])
        finally:
            atomic_json(root/'status.json',state)
    with _LOCK:
        if any(thread.is_alive() and key.startswith(str(Path(directory)/'after-effects-runs')) for key,(thread,event) in _RUNS.items()):
            shutil.rmtree(root)
            raise ValueError('Для этого хранилища Adobe-render уже выполняется.')
        thread=threading.Thread(target=work,name='felinema-aerender-'+run_id,daemon=True)
        _RUNS[str(root)]=(thread,stop)
        thread.start()
    return state


def create_router(directory:Path,store):
    router=APIRouter(prefix='/api/after-effects')
    @router.get('/status')
    def status():
        return diagnose(store.setting('after_effects',{}))

    @router.post('/diagnose')
    def diagnostic(payload:dict=Body(default={})):
        settings=RendererSettings.model_validate(payload.get('settings',payload))
        return diagnose(settings)

    @router.post('/export')
    def export(payload:dict=Body(...)):
        if not isinstance(payload.get('job_id'),str):
            raise ValueError('Укажите job_id завершённого native-видео.')
        return export_bridge(directory,store,payload['job_id'])

    @router.get('/{job_id}/files/{filename}')
    def download(job_id:str,filename:str):
        store.job(job_id)
        if filename not in {'Felinema-import.jsx','native.mp4','timeline.json','bridge.json'}:
            raise HTTPException(404,'Артефакт моста не найден.')
        return FileResponse(contained_file(Path(directory)/'after-effects'/job_id,filename),filename=filename)

    @router.post('/render')
    def render(payload:dict=Body(...)):
        settings=RendererSettings.model_validate(payload.get('settings',{}))
        return start_render(directory,store,payload.get('job_id',''),settings,approved=payload.get('approved') is True,template_prepared=payload.get('template_prepared') is True)

    @router.get('/render/{run_id}')
    def render_status(run_id:str):
        return _state(directory,run_id)

    @router.post('/automatic')
    def automatic(payload:dict=Body(...)):
        settings=RendererSettings.model_validate(payload.get('settings',{}))
        return start_render(directory,store,payload.get('job_id',''),settings,approved=payload.get('approved') is True,automatic=True)

    @router.get('/automatic/{job_id}')
    def automatic_status(job_id:str):
        store.job(job_id)
        root=Path(directory)/'after-effects-runs'
        runs=[]
        if root.is_dir():
            for item in root.iterdir():
                if item.is_dir() and not item.is_symlink() and (item/'status.json').is_file():
                    value=_state(directory,item.name)
                    if value['job_id']==job_id:
                        runs.append(value)
        return {'job_id':job_id,'runs':runs,'automatic_template_preparation':'configured_windows_template_only','adobe_runtime_verified':any(x.get('adobe_execution_verified') for x in runs)}

    @router.post('/automatic/{job_id}/cancel')
    def cancel(job_id:str):
        store.job(job_id)
        result=[]
        for key,(thread,event) in list(_RUNS.items()):
            if key.startswith(str(Path(directory)/'after-effects-runs')) and thread.is_alive():
                state=json.loads((Path(key)/'status.json').read_text(encoding='utf-8'))
                if state['job_id']==job_id:
                    event.set();result.append(state['run_id'])
        return {'cancel_requested':result,'original_files_preserved':True}

    @router.get('/automatic/{job_id}/{run_id}/{filename}')
    def automatic_download(job_id:str,run_id:str,filename:str):
        store.job(job_id)
        state=_state(directory,run_id)
        if state['job_id']!=job_id or filename not in {'output.mp4','verification.json','aerender.log','status.json'}:
            raise HTTPException(404,'Артефакт не найден.')
        if filename=='output.mp4' and state['status']!='completed':
            raise HTTPException(409,'Результат Adobe ещё не прошёл проверку.')
        return FileResponse(contained_file(Path(directory)/'after-effects-runs',run_id+'/'+filename),filename=filename)
    return router
