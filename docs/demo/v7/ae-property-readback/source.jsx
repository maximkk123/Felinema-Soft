// Felinema source-layer composition; trusted implementation, data-only input.
(function () {
    var spec = {"schema": 2, "mode": "source_layers", "name": "\u041d\u043e\u0432\u044b\u0439 \u043f\u0440\u043e\u0435\u043a\u0442", "width": 640, "height": 360, "fps": 24, "duration": 2.0, "sources": [{"id": "video", "path": "/workspace/felinema-next-branding/docs/demo/v7/ae-vignette/source.mp4", "width": 320, "height": 180, "duration": 2.0, "still": false, "sha256": "896f6638f906a635d586cc662fbef0d5fd1b3e271d3c357df817b3cc30263288", "size": 77126, "mtime_ns": 1792276915676943121}], "layers": [{"name": "Felinema shot 1", "source_id": "video", "start": 0.0, "end": 0.5, "duration": 0.5, "crop": {"x": 0, "y": 0, "w": 1, "h": 1}, "remap_times": [0.0, 0.5], "remap_values": [0.0, 0.5], "fade_in": 0, "seed": 1, "effect_tag": "", "effects": {"speed_ramp": "none", "dynamic_accents": true, "accent_duration": 0.28, "motion_blur": false, "lut_id": null, "zoom": 0, "shake": 0, "blur": 0, "glow": 0, "rgb_split": 0, "vignette": 0.6, "grain": 0.0, "flash": false, "contrast": 1.0, "saturation": 1.0, "brightness": 0.0}, "flash_keys": null, "zoom_times": [], "zoom_multipliers": []}, {"name": "Felinema shot 2", "source_id": "video", "start": 0.5, "end": 0.7916666666666666, "duration": 0.29166666666666663, "crop": {"x": 0, "y": 0, "w": 1, "h": 1}, "remap_times": [0.0, 0.29166666666666663], "remap_values": [0.5, 0.7916666666666666], "fade_in": 0, "seed": 2, "effect_tag": "accent-flash", "effects": {"speed_ramp": "none", "dynamic_accents": true, "accent_duration": 0.28, "motion_blur": true, "lut_id": null, "zoom": 0.12, "shake": 0.3, "blur": 2.0, "glow": 0.4, "rgb_split": 0.0, "vignette": 0.6, "grain": 0.0, "flash": true, "contrast": 1.0, "saturation": 1.0, "brightness": 0.0}, "flash_keys": {"times": [0.5, 0.5416666666666666, 0.5833333333333334, 0.625, 0.6666666666666666, 0.7083333333333334, 0.75, 0.7916666666666666], "values": [70.0, 20.05533578021333, 5.74594990367291, 1.6462422099206375, 0.47165628993598313, 0.13513178953593952, 0.038715905910348354, 0.011092292758102607], "unit": "percent", "blend": "ADD", "recipe": "additive_white_decay_v1"}, "zoom_times": [0.5, 0.5416666666666666, 0.5833333333333334, 0.625, 0.6666666666666666, 0.7083333333333334, 0.75], "zoom_multipliers": [1.0, 1.03, 1.09, 1.12, 1.09, 1.03, 1.0]}, {"name": "Felinema shot 3", "source_id": "video", "start": 0.7916666666666666, "end": 1.0, "duration": 0.20833333333333337, "crop": {"x": 0, "y": 0, "w": 1, "h": 1}, "remap_times": [0.0, 0.20833333333333337], "remap_values": [0.7916666666666666, 1.0], "fade_in": 0, "seed": 3, "effect_tag": "", "effects": {"speed_ramp": "none", "dynamic_accents": true, "accent_duration": 0.28, "motion_blur": false, "lut_id": null, "zoom": 0, "shake": 0, "blur": 0, "glow": 0, "rgb_split": 0, "vignette": 0.6, "grain": 0.0, "flash": false, "contrast": 1.0, "saturation": 1.0, "brightness": 0.0}, "flash_keys": null, "zoom_times": [], "zoom_multipliers": []}, {"name": "Felinema shot 4", "source_id": "video", "start": 1.0, "end": 1.2916666666666667, "duration": 0.29166666666666674, "crop": {"x": 0, "y": 0, "w": 1, "h": 1}, "remap_times": [0.0, 0.29166666666666674], "remap_values": [1.0, 1.2916666666666667], "fade_in": 0, "seed": 4, "effect_tag": "accent", "effects": {"speed_ramp": "none", "dynamic_accents": true, "accent_duration": 0.28, "motion_blur": true, "lut_id": null, "zoom": 0.12, "shake": 0.3, "blur": 2.0, "glow": 0.4, "rgb_split": 0.0, "vignette": 0.6, "grain": 0.0, "flash": false, "contrast": 1.0, "saturation": 1.0, "brightness": 0.0}, "flash_keys": null, "zoom_times": [1.0, 1.0416666666666667, 1.0833333333333333, 1.125, 1.1666666666666667, 1.2083333333333333, 1.25], "zoom_multipliers": [1.0, 1.03, 1.09, 1.12, 1.09, 1.03, 1.0]}, {"name": "Felinema shot 5", "source_id": "video", "start": 1.2916666666666667, "end": 1.5, "duration": 0.20833333333333326, "crop": {"x": 0, "y": 0, "w": 1, "h": 1}, "remap_times": [0.0, 0.20833333333333326], "remap_values": [1.2916666666666667, 1.5], "fade_in": 0, "seed": 5, "effect_tag": "", "effects": {"speed_ramp": "none", "dynamic_accents": true, "accent_duration": 0.28, "motion_blur": false, "lut_id": null, "zoom": 0, "shake": 0, "blur": 0, "glow": 0, "rgb_split": 0, "vignette": 0.6, "grain": 0.0, "flash": false, "contrast": 1.0, "saturation": 1.0, "brightness": 0.0}, "flash_keys": null, "zoom_times": [], "zoom_multipliers": []}, {"name": "Felinema shot 6", "source_id": "video", "start": 1.5, "end": 1.7916666666666667, "duration": 0.29166666666666674, "crop": {"x": 0, "y": 0, "w": 1, "h": 1}, "remap_times": [0.0, 0.29166666666666674], "remap_values": [1.5, 1.7916666666666667], "fade_in": 0, "seed": 6, "effect_tag": "accent-flash", "effects": {"speed_ramp": "none", "dynamic_accents": true, "accent_duration": 0.28, "motion_blur": true, "lut_id": null, "zoom": 0.12, "shake": 0.3, "blur": 2.0, "glow": 0.4, "rgb_split": 0.0, "vignette": 0.6, "grain": 0.0, "flash": true, "contrast": 1.0, "saturation": 1.0, "brightness": 0.0}, "flash_keys": {"times": [1.5, 1.5416666666666667, 1.5833333333333333, 1.625, 1.6666666666666667, 1.7083333333333333, 1.75, 1.7916666666666667], "values": [70.0, 20.055335780213262, 5.745949903672929, 1.6462422099206375, 0.47165628993598185, 0.1351317895359399, 0.038715905910348354, 0.011092292758102567], "unit": "percent", "blend": "ADD", "recipe": "additive_white_decay_v1"}, "zoom_times": [1.5, 1.5416666666666667, 1.5833333333333333, 1.625, 1.6666666666666667, 1.7083333333333333, 1.75], "zoom_multipliers": [1.0, 1.03, 1.09, 1.12, 1.09, 1.03, 1.0]}, {"name": "Felinema shot 7", "source_id": "video", "start": 1.7916666666666667, "end": 2.0, "duration": 0.20833333333333326, "crop": {"x": 0, "y": 0, "w": 1, "h": 1}, "remap_times": [0.0, 0.20833333333333326], "remap_values": [1.7916666666666667, 2.0], "fade_in": 0, "seed": 7, "effect_tag": "", "effects": {"speed_ramp": "none", "dynamic_accents": true, "accent_duration": 0.28, "motion_blur": false, "lut_id": null, "zoom": 0, "shake": 0, "blur": 0, "glow": 0, "rgb_split": 0, "vignette": 0.6, "grain": 0.0, "flash": false, "contrast": 1.0, "saturation": 1.0, "brightness": 0.0}, "flash_keys": null, "zoom_times": [], "zoom_multipliers": []}], "effects": {"speed_ramp": "none", "dynamic_accents": true, "accent_duration": 0.28, "motion_blur": true, "lut_id": null, "zoom": 0.12, "shake": 0.3, "blur": 2.0, "glow": 0.4, "rgb_split": 0.0, "vignette": 0.6, "grain": 0.0, "flash": true, "contrast": 1.0, "saturation": 1.0, "brightness": 0.0}, "drop_plan": [{"time": 0.5, "kind": "bpm_grid", "grid_time": 0.5, "error_seconds": 0.0, "flash_allowed": true}, {"time": 1.0, "kind": "bpm_grid", "grid_time": 1.0, "error_seconds": 0.0, "flash_allowed": false}, {"time": 1.5, "kind": "bpm_grid", "grid_time": 1.5, "error_seconds": 0.0, "flash_allowed": true}], "fit": "fill", "captions": [{"start": 0.1, "end": 0.4, "text": "\u041a\u0430\u0432\u044b\u0447\u043a\u0438 \"; app.quit(); // \u2014 \u0434\u0430\u043d\u043d\u044b\u0435", "words": [], "accent": false, "speaker": "", "transform_keys": {"times": [0.1, 0.125, 0.16666666666666666, 0.19, 0.20833333333333334, 0.25, 0.2916666666666667, 0.325, 0.3333333333333333, 0.375, 0.4], "opacity": [0, 27.777777777777775, 74.07407407407406, 100, 100, 100, 100, 100, 88.88888888888896, 33.333333333333364, 0], "scale": [[100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100]], "position_offset": [[0, 18.0], [0, 13.000000000000002], [0, 4.66666666666667], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0]], "entry": "rise", "exit": "fade", "units": {"opacity": "percent", "scale": "percent", "position_offset": "pixels"}, "recipe": "clean_phrase_transforms_v1"}}, {"start": 0.8, "end": 1.8, "text": "\u0412\u0442\u043e\u0440\u0430\u044f \u0440\u0435\u043f\u043b\u0438\u043a\u0430", "words": [], "accent": false, "speaker": "", "transform_keys": {"times": [0.8, 0.8333333333333334, 0.875, 0.89, 0.9166666666666666, 0.9583333333333334, 1.0, 1.0416666666666667, 1.0833333333333333, 1.125, 1.1666666666666667, 1.2083333333333333, 1.25, 1.2916666666666667, 1.3333333333333333, 1.375, 1.4166666666666667, 1.4583333333333333, 1.5, 1.5416666666666667, 1.5833333333333333, 1.625, 1.6666666666666667, 1.7083333333333333, 1.725, 1.75, 1.7916666666666667, 1.8], "opacity": [0, 37.03703703703703, 83.33333333333329, 99.99999999999997, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 100, 99.99999999999994, 66.66666666666673, 11.111111111111072, 0], "scale": [[100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100], [100, 100]], "position_offset": [[0, 18.0], [0, 11.333333333333336], [0, 3.0000000000000093], [0, 5.995204332975845e-15], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0], [0, 0.0]], "entry": "rise", "exit": "fade", "units": {"opacity": "percent", "scale": "percent", "position_offset": "pixels"}, "recipe": "clean_phrase_transforms_v1"}}], "vignette": {"recipe": "feathered_ellipse_vignette_v1", "strength": 0.6, "start": 0, "end": 2.0, "opacity": 48.0, "blend": "NORMAL", "vertices": [[320.0, 25.19999999999999], [595.2, 180.0], [320.0, 334.8], [44.80000000000001, 180.0]], "in_tangents": [[-151.98876315343438, 0], [0, -85.49367927380685], [151.98876315343438, 0], [0, 85.49367927380685]], "out_tangents": [[151.98876315343438, 0], [0, 85.49367927380685], [-151.98876315343438, 0], [0, -85.49367927380685]], "closed": true, "inverted": true, "feather": [57.6, 57.6], "mask_opacity": 100, "mask_offset": 0, "order": "above_source_and_flash_below_captions", "units": {"geometry": "output pixels", "opacity": "percent", "time": "composition seconds"}, "difference_from_native": "inverted feathered ellipse; not cosine-luminance vignette"}, "subtitle_style": {"enabled": true, "export": false, "source": "manual", "cue_timing": "timeline", "cue_asset_id": null, "asset_id": null, "language": "auto", "provider": "local", "model_path": null, "cloud_model": null, "audio_channel": "mix", "approved": false, "budget_usd": 0.0, "estimate_usd": 0.0, "template_id": "clean", "template_version": 1, "selection_mode": "pinned", "allowed_families": [], "auto_keywords": false, "style_locks": [], "preset": "clean", "word_mode": "phrase", "keywords": [], "show_speaker": false, "exit_animation": "fade", "font": "DejaVu Sans", "font_asset": null, "size": 42, "bold": true, "italic": false, "uppercase": false, "spacing": 0.0, "line_spacing": 1.15, "color": "#ffffff", "accent_color": "#e9b19b", "outline_color": "#151716", "outline": 2.0, "shadow": 0.0, "background": false, "background_color": "#151716", "background_opacity": 0.6, "max_lines": 2, "margin_horizontal": 55, "animation_speed": 2.0, "animation_intensity": 1.5, "glow": 0.0, "word_timing_fallback": "phrase", "font_weight": 700, "animation": "rise", "position": "bottom", "max_words": 10, "margin": 55}, "required_effects": ["ADBE Gaussian Blur 2", "ADBE Glo2"], "minimum_version": "24.0", "audio": "/workspace/felinema-next-branding/docs/demo/v7/ae-vignette/mix.wav", "prepared": "/workspace/felinema-next-branding/docs/demo/v7/ae-property-readback/not-an-actual-project.aep", "status": "/workspace/felinema-next-branding/docs/demo/v7/ae-property-readback/fixture-prepared-status.json", "comp": "FELINEMA_RENDER", "adobe_execution_verified": false};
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
