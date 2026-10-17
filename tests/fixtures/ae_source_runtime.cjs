// Strict execution contract for generated JSX. No Adobe binaries/API are used.
const fs = require('node:fs');
const vm = require('node:vm');
const options = JSON.parse(process.argv[4] || '{}');
const trace = {kind: 'synthetic Adobe API contract fixture', adobe_executed: false,
  imports: [], comps: [], saved: [], quit: false, dialogs: []};
function finite(value) {
  if (Array.isArray(value)) return value.length > 0 && value.every(finite);
  return typeof value === 'number' && Number.isFinite(value);
}
function property(name, text = false) {
  return {name, matchName:options.wrongPropertyName===name?'unexpected control':name,
    propertyType:'PROPERTY',propertyValueType:text?'SHAPE_OR_TEXT':'OneD',hasMin:!text,hasMax:!text,minValue:0,maxValue:10000,
    value: text ? {} : null, keys: [], get numKeys() {return this.keys.length;},
    setValue(value) {
      if (!text && !finite(value)) throw Error('Non-numeric '+name);
      this.value=options.coerceProperty===name?(options.nonfiniteReadback?NaN:0):value;
      if(name==='ADBE Mask Shape'&&options.coerceShape) this.value={...value,vertices:[[0,0],...value.vertices.slice(1)]};
    },
    setValuesAtTimes(times, values) {
      if (!times.length || times.length !== values.length || !times.every(Number.isFinite) || !values.every(finite)) throw Error('Invalid keys '+name);
      if (times.some((time,i) => i && time <= times[i-1])) throw Error('Nonmonotonic keys '+name);
      this.keys=times.map((time,i) => ({time,value:values[i]}));
    },
    removeKey(k) {this.keys.splice(k-1,1);},
    setInterpolationTypeAtKey(k,a,b) {if (k<1 || k>this.numKeys || a!=='linear' || b!=='linear') throw Error('Invalid key interpolation');},
  };
}
const effectParameters = {'ADBE Gaussian Blur 2':['ADBE Gaussian Blur 2-0001'],
  'ADBE Glo2':['ADBE Glo2-0003','ADBE Glo2-0004']};
function layer(comp, kind, source, name) {
  const props = Object.fromEntries(['ADBE Anchor Point','ADBE Position','ADBE Scale','ADBE Opacity'].map(name => [name,property(name)]));
  const text = property('ADBE Text Document',true), remap = property('ADBE Time Remapping');
  remap.keys=[{time:0,value:0},{time:1,value:1}];
  const value={kind,name:name||source.name,source,props,text,remap,effects:[],masks:[],canSetTimeRemapEnabled:true,
    sourceRectAtTime(at,extents) {
      if(kind!=='text' || !Number.isFinite(at) || extents!==false) throw Error('Invalid source rect request');
      const lines=this.content.split('\n'), size=text.value.fontSize;
      const bounds={left:-Math.max(...lines.map(line=>line.length))*size*.55/2,top:-size*.8,
        width:options.oversizeText?100000:Math.max(...lines.map(line=>line.length))*size*.55,
        height:options.oversizeText?100000:lines.length*(text.value.leading||size*1.2)};
      this.measuredBounds=bounds;return bounds;
    },
    property(group) {
      if (group==='ADBE Transform Group') return {property(name) {if (!(name in props)) throw Error('Unknown transform '+name);return props[name];}};
      if (group==='ADBE Time Remapping') return remap;
      if (group==='ADBE Text Properties') return {property(name) {if(name!=='ADBE Text Document') throw Error('Unknown text property');return text;}};
      if (group==='ADBE Mask Parade') return {
        canAddProperty(name) {return name==='ADBE Mask Atom'&&!options.noMask;},
        addProperty(name) {
          if(name!=='ADBE Mask Atom'||options.noMask) throw Error('Unsupported mask');
          const controls=Object.fromEntries(['ADBE Mask Shape','ADBE Mask Feather','ADBE Mask Opacity','ADBE Mask Offset'].map(key=>[key,property(key,key==='ADBE Mask Shape')]));
          const mask={name,controls,property(key) {return options.missingMaskProperty===key?null:controls[key]||null;}};
          value.masks.push(mask);return mask;
        }};
      if (group==='ADBE Effect Parade') return {addProperty(name) {
        if (!(name in effectParameters)) throw Error('Unknown effect '+name);
        const effect={name,matchName:options.wrongEffectName===name?'unexpected effect':name,values:{},get numProperties() {return options.inventoryRows||effectParameters[name].length;},property(key) {
          if(typeof key==='number') {
            if(key>effectParameters[name].length&&options.inventoryRows) return property('Synthetic unselected control '+key);
            key=effectParameters[name][key-1];
          }
          if (!effectParameters[name].includes(key) || options.missingParameter===key) return null;
          if (!this.values[key]) this.values[key]=property(key);
          return this.values[key];
        }};value.effects.push(effect);return effect;
      }};
      throw Error('Unknown property group '+group);
    }};
  comp.records.unshift(value);return value;
}
function comp(name,width,height,pixelAspect,duration,fps) {
  const result={name,width,height,pixelAspect,duration,fps,records:[]};
  result.layers={add(source) {return layer(result,'footage',source);},
    addSolid(color,name,width,height,pixelAspect,duration) {const value=layer(result,'solid',{name,width,height,duration},name);value.color=color;return value;},
    addBoxText(size,text) {const value=layer(result,'text',{name:text},text);value.box=size;value.content=text;return value;},
    addText(text) {const value=layer(result,'text',{name:text},text);value.content=text;return value;}};
  trace.comps.push(result);return result;
}
function File(path) {this.path=String(path);this.buffer='';}
Object.defineProperty(File.prototype,'exists',{get() {return fs.existsSync(this.path);}});
File.prototype.open=function(mode) {if(mode!=='w') throw Error('Unexpected file mode');return true;};
File.prototype.write=function(data) {this.buffer+=data;};
File.prototype.close=function() {fs.writeFileSync(this.path,this.buffer);};
const project={numItems:options.occupied?1:0,file:options.occupied?'user-owned.aep':null,
  importFile(input) {if (!input.file.exists) throw Error('Missing actual fixture input');const value={name:input.file.path,path:input.file.path,footageMissing:false};trace.imports.push(value);return value;},
  items:{addComp:comp}, save(file) {trace.saved.push(file.path);}};
const app={project,version:'24.0 CONTRACT FIXTURE',
  effects:(options.effects || Object.keys(effectParameters)).map(matchName=>({matchName,displayName:'Synthetic '+matchName+'\t\u0001',category:'Contract fixture',version:'0 fixture'})),
  fonts:{allFonts:options.noFonts?[]:[[{postScriptName:'DejaVuSans',familyName:'DejaVu Sans',isSubstitute:false}]]},
  beginSuppressDialogs() {trace.dialogs.push('begin');},endSuppressDialogs() {trace.dialogs.push('end');},
  quit() {trace.quit=true;},newProject() {return project;}};
vm.runInNewContext(fs.readFileSync(process.argv[2],'utf8'),{app,File,ImportOptions:function(file){this.file=file;},
  KeyframeInterpolationType:{LINEAR:'linear'},ParagraphJustification:{CENTER_JUSTIFY:'center'},BlendingMode:{ADD:'add',NORMAL:'normal'},
  MaskMode:{ADD:'add'},Shape:function(){}}, {timeout:5000});
fs.writeFileSync(process.argv[3],JSON.stringify(trace,(key,value)=>key==='source'&&value&&value.records?{comp:value.name}:value,2));
