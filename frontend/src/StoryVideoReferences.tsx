import { useEffect, useState } from "react";
import { api, post } from "./api";
import type { Asset, Config } from "./api";
import { Field, NumberField, Section, Select, Toggle } from "./StudioTools";
import { StoryReferenceArchives } from './StoryReferenceArchives';
import { StoryReferenceExecution } from "./StoryReferenceExecution";

const roles: Record<string, string> = {style:"Стиль",character:"Персонаж",location:"Место",object:"Объект",composition:"Композиция",motion:"Движение",rhythm:"Монтажный ритм"};
const fields: Record<string,string> = {palette:"Палитра",lighting:"Свет / яркость",texture:"Фактура",rendering_technique:"Техника изображения",genre:"Жанр",character:"Образ персонажа",location:"Место / окружение",object:"Объект / предмет",composition:"Композиция",shot_types:"Крупность планов",camera_motion:"Движение камеры",object_motion:"Движение объектов",rhythm:"Монтажный ритм",transitions:"Типы переходов",speech_visual_ratio:"Доля речи",narrative:"Сюжет"};
const byRole: Record<string,string[]> = {style:["palette","lighting","texture","rendering_technique","genre"],character:["character"],location:["location"],object:["object"],composition:["composition","shot_types"],motion:["camera_motion","object_motion"],rhythm:["rhythm","transitions","speech_visual_ratio"]};

export function StoryVideoReferences({value,assets,onChange}:{value:Config;assets:Asset[];onChange:(patch:Config)=>void}) {
  const [assetId,setAssetId]=useState("");
  const [settings,setSettings]=useState<Config>({start_seconds:0,end_seconds:10,roles:["style"],fields:["palette"],include_narrative:false,max_frames:8,proxy_edge:480,scene_threshold:.3,max_interval_seconds:300,time_budget_seconds:120,motion_windows:3,audio_mode:"off",semantic_executor:"none",local_endpoint:"http://127.0.0.1:11434/v1",local_model:"",semantic_max_tokens:2048});
  const [analysis,setAnalysis]=useState<Config|null>(null), [draft,setDraft]=useState<Config[]>([]);
  const [title,setTitle]=useState("Профиль референса"),[approved,setApproved]=useState<Config|null>(null),[revision,setRevision]=useState(0);
  const [busy,setBusy]=useState(false),[progress,setProgress]=useState(""),[error,setError]=useState("");
  const [analysisId,setAnalysisId]=useState(""),[loaded,setLoaded]=useState<Record<string,Config>>({});
  const bindings:Config[]=value.reference_profiles||[];
  const asset=assets.find(a=>a.id===assetId);
  const patch=(v:Config)=>{setSettings(old=>({...old,...v}));setAnalysis(null);setApproved(null);setError("");};
  useEffect(()=>{
    let alive=true;
    Promise.all(bindings.map(async b=>{
      try {return [b.profile_id+":"+b.revision,await api(`/story/references/profiles/${b.profile_id}/revisions/${b.revision}`)] as const;}
      catch(e){return [b.profile_id+":"+b.revision,{error:(e as Error).message}] as const;}
    })).then(rows=>{if(alive)setLoaded(Object.fromEntries(rows));});
    return()=>{alive=false;};
  },[JSON.stringify(bindings)]);
  useEffect(()=>{
    if(!busy||!analysisId)return;
    const timer=setInterval(()=>api(`/story/references/analyses/${analysisId}`).then(r=>setProgress(r.stage||r.status)).catch(()=>{}),500);
    return()=>clearInterval(timer);
  },[busy,analysisId]);
  const analyze=async()=>{
    if(!asset)return;
    setBusy(true);setError("");setApproved(null);setAnalysis(null);setProgress("metadata");
    const body={...settings,asset_id:asset.id,expected_sha256:asset.hash,...(asset.category==="image"?{start_seconds:0,end_seconds:null}:{})};
    try{
      const identity=await post("/story/references/identity",body);setAnalysisId(identity.id);
      const report=await post("/story/references/analyze",body);
      setAnalysis(report);setDraft(settings.fields.map((field:string)=>report.observations.find((r:Config)=>r.field===field)||{field,value:"",evidence_frame_ids:[],provenance:"user",limitations:"Авторское уточнение; моделью не проверено."}));
      try{const latest=await api(`/story/references/profiles/${report.id}`);setRevision(latest.revision);}catch{setRevision(0);}
    }catch(e){setError((e as Error).message);}finally{setBusy(false);}
  };
  const approve=async()=>{
    if(!analysis)return;
    setError("");
    try{const profile=await post("/story/references/profiles",{analysis_id:analysis.id,expected_revision:revision,title,observations:draft.filter(r=>r.value.trim())});setApproved(profile);setRevision(profile.revision);}
    catch(e){setError((e as Error).message);}
  };
  const apply=()=>{
    if(!approved)return;
    const next={profile_id:approved.id,revision:approved.revision,digest:approved.digest,fields:approved.observations.map((r:Config)=>r.field),block_ids:[]};
    const exists=bindings.findIndex(b=>b.profile_id===next.profile_id);
    onChange({reference_profiles:exists<0?[...bindings,next]:bindings.map((b,i)=>i===exists?next:b)});
  };
  const available=Array.from(new Set(settings.roles.flatMap((role:string)=>byRole[role]) as string[]));
  if(settings.include_narrative)available.push("narrative");
  return <Section title="Видеореференсы · анализ и профиль" open={false}>
    <p className="microcopy">Измерения кадров выбранного интервала: палитра, яркость, смены планов и ограниченный анализ движения. Исходное видео и звук не вставляются в Story. Утверждённый профиль применяется только после отдельного выбора.</p>
    <fieldset disabled={busy}><Select label="Исходник видеореференса" value={assetId} options={[["","Выберите импортированное видео или изображение"],...assets.filter(a=>["image","video"].includes(a.category)).map(a=>[a.id,a.name] as [string,string])]} onChange={id=>{
      setAssetId(id);const selected=assets.find(a=>a.id===id);setTitle(selected?.name||"Профиль референса");patch({start_seconds:0,end_seconds:Math.min(selected?.metadata.duration||10,30)});
    }}/>
    {asset&&<div className="channel-card">
      <strong>{asset.name}</strong><p className="microcopy">{asset.category} · {asset.metadata.width}×{asset.metadata.height} · {asset.metadata.duration||0} с · SHA {asset.hash.slice(0,12)}</p>
      {asset.category==="video"?<video src={asset.url} controls preload="metadata" style={{maxWidth:"100%",maxHeight:240}}/>:<img src={asset.url} alt="Исходник референса" style={{maxWidth:"100%",maxHeight:240}}/>}
      {asset.category==="video"&&<div className="form-grid"><NumberField label="Начало интервала референса, с" value={settings.start_seconds} min={0} step={.1} onChange={start_seconds=>patch({start_seconds})}/><NumberField label="Конец интервала референса, с" value={settings.end_seconds} min={.1} step={.1} onChange={end_seconds=>patch({end_seconds})}/></div>}
    </div>}
    </fieldset>
    <fieldset disabled={busy}><legend>Роли и переносимые свойства</legend>
      {Object.entries(roles).map(([role,label])=><Toggle key={role} label={`Референс: ${label}`} value={settings.roles.includes(role)} onChange={enabled=>{
        const next=enabled?[...settings.roles,role]:settings.roles.filter((r:string)=>r!==role);
        const allowed=next.flatMap((r:string)=>byRole[r]);if(settings.include_narrative)allowed.push("narrative");
        patch({roles:next,fields:settings.fields.filter((f:string)=>allowed.includes(f))});
      }}/>)}
      <Toggle label="Включить сюжет отдельно" value={settings.include_narrative} onChange={include_narrative=>patch({include_narrative,fields:include_narrative?settings.fields:settings.fields.filter((f:string)=>f!=="narrative")})}/>
      {available.map(field=><Toggle key={field} label={`Перенести: ${fields[field]}`} value={settings.fields.includes(field)} onChange={enabled=>patch({fields:enabled?[...settings.fields,field]:settings.fields.filter((f:string)=>f!==field)})}/>)}
      <NumberField label="Максимум репрезентативных кадров" min={2} max={20} value={settings.max_frames} onChange={max_frames=>patch({max_frames})}/>
      <NumberField label="Максимальный интервал анализа, с" min={1} max={7200} value={settings.max_interval_seconds} onChange={max_interval_seconds=>patch({max_interval_seconds})}/>
      <NumberField label="Лимит локального анализа, с" min={5} max={600} value={settings.time_budget_seconds} onChange={time_budget_seconds=>patch({time_budget_seconds})}/>
      <Select label="Аудио референса" value={settings.audio_mode} options={[["off","Не анализировать"],["energy","Измерить энергию; без распознавания речи"]]} onChange={audio_mode=>patch({audio_mode})}/>
      <Select label="Смысловой анализ референса" value={settings.semantic_executor} options={[["none","Только локальные измерения"],["local_vlm","Установленная локальная мультимодальная модель"]]} onChange={semantic_executor=>patch({semantic_executor})}/>
      {settings.semantic_executor==="local_vlm"&&<><Field label="Endpoint локальной VLM"><input value={settings.local_endpoint} onChange={e=>patch({local_endpoint:e.target.value})}/></Field><Field label="Точная модель VLM"><input value={settings.local_model} onChange={e=>patch({local_model:e.target.value})}/></Field><p className="notice">Модель должна принимать изображения. Отправляется только показанная ограниченная выборка; отсутствие установленной модели останавливает смысловой анализ. API-оплата не выполняется.</p></>}
    </fieldset>
    <p className="microcopy">Стоимость сторонних API: $0. Локальные вычисления ограничены выбранным временем. Платный анализ пока не подключён к общему бюджету выпуска. При неизменных байтах, интервале и настройках используется проверенный кэш.</p>
    <button disabled={!asset||busy||!settings.fields.length||!settings.roles.length} onClick={analyze}>{busy?`Анализ: ${progress}`:"Анализировать выбранный интервал"}</button>
    {busy&&analysisId&&<button onClick={()=>post(`/story/references/analyses/${analysisId}/cancel`,{}).catch(e=>setError(e.message))}>Отменить локальный анализ</button>}
    {error&&<p role="alert" className="notice">{error}</p>}
    {analysis&&<div className="channel-card" data-testid="reference-analysis">
      <strong>{analysis.cache_hit?"Проверенный кэш анализа":"Анализ завершён"}</strong>
      {!!analysis.archive_origin?.length&&<p className="notice">Это сохранённые наблюдения внешнего архива, принятого пользователем. Их авторство и достоверность не подтверждены локальным повторным анализом.</p>}
      <p>{analysis.source.bytes} байт · {analysis.frames.length} кадров · интервал {analysis.interval.join("–")} с · смен планов: {analysis.measurements.cuts_seconds.length} · полный проход интервала: {analysis.coverage.scene_scan_complete?"да":"нет"}</p>
      <div style={{display:"flex",flexWrap:"wrap",gap:10}}>{analysis.frames.map((frame:Config)=><figure key={frame.id} style={{margin:0,maxWidth:180}}><a href={frame.url} target="_blank" rel="noreferrer"><img src={frame.url} width={170} alt={`Кадр ${frame.id}`}/></a><figcaption>{frame.id} · PTS {frame.pts_seconds??"изображение"} с</figcaption></figure>)}</div>
      <p className="notice">Неизвестно: {analysis.unknown_fields.map((f:string)=>fields[f]).join(", ")||"нет в выбранных свойствах"}. По умолчанию ритм передаётся в подсказку I2V. Для измеренного ритма доступен отдельный выбор «Повтор ритма внутри блока» с просмотром изменений. Камера и procedural demo не исполняют motion prompt. Процедурные изображения применяют только палитру из HEX-цветов; другие свойства требуют модели изображений.</p>
      <details><summary>Измерения, покрытие и ограничения</summary><pre style={{whiteSpace:"pre-wrap"}}>{JSON.stringify({motion:analysis.measurements.motion,coverage:analysis.coverage,cost:analysis.cost,limitations:analysis.limitations},null,2)}</pre></details>
      <Field label="Название утверждаемого профиля"><input maxLength={200} value={title} onChange={e=>{setTitle(e.target.value);setApproved(null);}}/></Field>
      {draft.map((row,i)=><Field key={row.field} label={`Профиль: ${fields[row.field]} (${row.provenance})`}><textarea maxLength={2000} value={row.value} onChange={e=>{setDraft(old=>old.map((v,n)=>n===i?{...v,value:e.target.value,provenance:"user"}:v));setApproved(null);}}/><small>{row.limitations} {row.evidence_frame_ids.join(", ")}</small></Field>)}
      <button disabled={!draft.some(r=>r.value.trim())||!title.trim()} onClick={approve}>Утвердить профиль v{revision+1}</button>
      {approved&&<button onClick={apply}>Применить утверждённый профиль в этом проекте / канале</button>}
    </div>}
    {bindings.map((binding,index)=>{
      const profile=loaded[binding.profile_id+":"+binding.revision];
      const update=(patch:Config)=>onChange({reference_profiles:bindings.map((b,i)=>i===index?{...b,...patch}:b)});
      return <div className="channel-card" key={`${binding.profile_id}-${index}`}>
        <strong>{profile?.title||binding.profile_id.slice(0,12)} · v{binding.revision}</strong>
        {!!profile?.archive_origin?.length&&<p className="microcopy">История импортирована из внешнего архива и принята пользователем. Авторство архива не подтверждено цифровой подписью.</p>}
        {profile?.error&&<p role="alert">{profile.error}</p>}
        <p>Применяются: {binding.fields.map((f:string)=>fields[f]).join(", ")}</p>
        {(profile?.observations||[]).map((row:Config)=><Toggle key={row.field} label={`Применять ${fields[row.field]} · профиль ${index+1}`} value={binding.fields.includes(row.field)} onChange={enabled=>update({fields:enabled?[...binding.fields,row.field]:binding.fields.filter((f:string)=>f!==row.field)})}/>)}
        <Field label={`Блоки профиля ${index+1} (пусто — все)`}><input value={(binding.block_ids||[]).join(", ")} onChange={e=>update({block_ids:e.target.value.split(",").map(v=>v.trim()).filter(Boolean)})}/></Field>
        <StoryReferenceExecution value={value} binding={binding} index={index} onChange={update}/>
        <button disabled={busy} onClick={async()=>{
          try {
            const saved=await api(`/story/references/analyses/${binding.profile_id}`);
            const latest=await api(`/story/references/profiles/${binding.profile_id}`);
            setAnalysis(saved);setSettings(saved.settings);setAnalysisId(saved.id);setTitle(profile.title);
            setDraft(profile.observations);setRevision(latest.revision);setApproved(null);
            setAssetId(assets.find(a=>a.hash===saved.source_sha256)?.id||"");setError("");
          } catch(e) {setError((e as Error).message);}
        }}>Открыть профиль {index+1} для новой версии</button>
        <button className="text-button" onClick={()=>onChange({reference_profiles:bindings.filter((_,i)=>i!==index)})}>Удалить привязку профиля {index+1}</button>
      </div>;
    })}
    <StoryReferenceArchives bindings={bindings} onApply={reference_profiles=>onChange({reference_profiles})}/>
  </Section>;
}
