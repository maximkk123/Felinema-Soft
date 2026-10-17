import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import type { Config } from "./api";
import { Field, Section, Select } from "./StudioTools";

export function effectiveContentLanguages(c: Config) {
  const p=c.language_profile || {}, script=p.script_language || c.language || "ru", voice=p.voice_locale || script;
  return { script_language:script, voice_locale:voice, subtitle_language:p.subtitle_language || voice, packaging_language:p.packaging_language || voice };
}
export function voiceLanguageConfig(c: Config): Config { return { ...c, language:effectiveContentLanguages(c).voice_locale }; }
export function voiceLanguagePatch(c: Config, patch: Config): Config {
  const { language, ...rest }=patch;
  return language ? { ...rest, language_profile:{...c.language_profile,voice_locale:language} } : rest;
}

const roleNames: Record<string,string>={narration:"озвучки",subtitles:"субтитров",packaging:"оформления"};
function TranslationEditor({ role, value, onChange, sourceSegments, jobId }: {
  role:string; value:Config; onChange:(value:Config)=>void; sourceSegments:Config[]; jobId?:string;
}) {
  const [loaded,setLoaded]=useState<Config[] | null>(null);
  const [json,setJson]=useState("");
  const [error,setError]=useState("");
  const [loading,setLoading]=useState(false);
  const requestRevision=useRef(0),currentJob=useRef(jobId);currentJob.current=jobId;
  useEffect(()=>{setLoaded(null);setError("");setLoading(false);return()=>{++requestRevision.current;};},[jobId]);
  const rows=loaded || sourceSegments;
  const supplied=value.segments || [];
  const changeText=(source:Config,text:string)=>{
    const others=supplied.filter((item:Config)=>item.source_id!==source.id);
    onChange({...value,segments:text.trim() ? [...others,{source_id:source.id,source_text:source.text,text,revision:`manual-${Date.now()}`}] : others});
  };
  const load=async()=>{
    if(!jobId)return;
    const revision=++requestRevision.current;
    const current=()=>revision===requestRevision.current && currentJob.current===jobId;
    const accept=(rows:Config[])=>{if(current())setLoaded(rows);};
    setLoading(true);setError("");
    try {
      const base=`/jobs/${encodeURIComponent(jobId)}/files/`;
      if(role==="narration")accept((await api(base+"narration-inputs.json")).segments);
      else if(role==="subtitles") {
        try { accept((await api(base+"subtitle-inputs.json")).segments); }
        catch { const result=await api(base+"spoken-cues.json");
          accept(result.cues.map((cue:Config,i:number)=>({id:result.source_ids?.[i] || `cue-${String(i+1).padStart(6,"0")}`,text:cue.text}))); }
      } else {
        const result=await api(base+"packaging-inputs.json"),metadata=result.metadata,items:Config[]=[];
        for(const field of ["title","description"])if(metadata[field])items.push({id:field,text:metadata[field]});
        (metadata.tags || []).forEach((text:string,i:number)=>{if(text)items.push({id:`tag-${String(i+1).padStart(3,"0")}`,text});});
        (metadata.chapters || []).forEach((chapter:Config,i:number)=>{if(chapter.title)items.push({id:`chapter-${String(i+1).padStart(3,"0")}`,text:chapter.title});});
        accept(items);
      }
    } catch(e) { if(current())setError((e as Error).message+". Исходные сегменты появятся после соответствующего этапа подготовки; запрос не запускает генерацию."); }
    finally {if(current())setLoading(false);}
  };
  return <details className="translation-editor"><summary>Варианты перевода {roleNames[role]}</summary>
    <Select label={`Способ перевода ${roleNames[role]}`} value={value.mode || "provided"} options={[["provided","Мои готовые варианты"],["auto","Автоматически выбранным текстовым провайдером"]]} onChange={mode=>onChange({...value,mode})}/>
    <p className="microcopy">Готовые правки закрепляются за исходным текстом. Если он изменился, устаревший перевод останавливает сборку. Автоперевод использует действующие модель, лимит и разрешение оплаты; переключение настройки само по себе запросов не отправляет.</p>
    <button type="button" className="button subtle" disabled={!jobId || loading} onClick={load}>Загрузить исходные сегменты {roleNames[role]}</button>
    {rows.map(source=>{
      const current=supplied.find((item:Config)=>item.source_id===source.id);
      const stale=current && current.source_text.trim().replace(/\s+/g," ")!==String(source.text).trim().replace(/\s+/g," ");
      return <div className="cue" key={source.id}>
        <p className="microcopy">{source.id} · Исходник: {source.text}</p>
        {stale && <p role="alert">Исходник изменился. Проверьте и заново сохраните перевод.</p>}
        <Field label={`Перевод ${roleNames[role]} · ${source.id}`}><textarea aria-label={`Перевод ${roleNames[role]} · ${source.id}`} rows={2} value={current?.text || ""} onChange={event=>changeText(source,event.target.value)}/></Field>
      </div>;
    })}
    {!rows.length && <p className="microcopy">Загрузите исходные сегменты выбранного результата, включая частично завершённый. Для первого запуска можно предоставить варианты с точными source_id/source_text в JSON ниже.</p>}
    <details><summary>JSON вариантов {roleNames[role]}</summary>
      <button type="button" className="button subtle" onClick={()=>setJson(JSON.stringify(supplied,null,2))}>Показать сохранённые варианты {roleNames[role]}</button>
      <Field label={`JSON перевода ${roleNames[role]}`}><textarea aria-label={`JSON перевода ${roleNames[role]}`} rows={6} value={json} onChange={event=>setJson(event.target.value)}/></Field>
      <button type="button" className="button subtle" onClick={()=>{
        try {
          const parsed=JSON.parse(json);
          if(!Array.isArray(parsed) || parsed.some(item=>!item || !["source_id","source_text","text"].every(key=>typeof item[key]==="string" && item[key].trim())))throw new Error("Нужен массив объектов source_id, source_text, text, revision (необязательно).");
          if(new Set(parsed.map(item=>item.source_id)).size!==parsed.length)throw new Error("ID сегментов не должны повторяться.");
          onChange({...value,segments:parsed.map(item=>({...item,revision:item.revision || "1"}))});setError("");
        } catch(e) {setError((e as Error).message);}
      }}>Применить JSON перевода {roleNames[role]}</button>
    </details>
    {error && <p role="alert">{error}</p>}
  </details>;
}

export function ContentLanguageProfile({value:c,onChange}: {value:Config;onChange:(patch:Config)=>void}) {
  const [languages,setLanguages]=useState<Config[]>([]),[error,setError]=useState("");
  useEffect(()=>{let active=true;api<Config[]>("/languages").then(rows=>{if(active)setLanguages(rows);}).catch(e=>{if(active)setError(e.message);});return()=>{active=false;};},[]);
  const profile=c.language_profile || {},effective=effectiveContentLanguages(c);
  const options=(key:string,label:string):[string,string][]=>{
    const rows=languages.map(row=>[row.id || row.code,`${row.name} (${row.id || row.code})`] as [string,string]);
    if(profile[key] && !rows.some(row=>row[0]===profile[key]))rows.unshift([profile[key],profile[key]]);
    return [["",label],...rows];
  };
  return <>
    <div className="fields-row">
      {[["script_language","Язык исходного сценария",`Основной язык проекта (${c.language || "ru"})`],["voice_locale","Язык и локаль озвучки","Как у сценария"],["subtitle_language","Язык субтитров","Как у озвучки"],["packaging_language","Язык оформления выпуска","Как у озвучки"]].map(([key,label,inherit])=><Select key={key} label={label} value={profile[key] || ""} options={options(key,inherit)} onChange={language=>onChange({language_profile:{...profile,[key]:language || null}})}/>)}
    </div>
    <p className="microcopy" aria-label="Применяемые языки">Сценарий: {effective.script_language}; голос: {effective.voice_locale}; субтитры: {effective.subtitle_language}; оформление: {effective.packaging_language}.</p>
    {error && <p role="alert">{error}</p>}
  </>;
}

export function SubtitleDelivery({value:c,onChange}: {value:Config;onChange:(patch:Config)=>void}) {
  const value=c.subtitle_delivery;
  const defaults={spoken:{files:[],embed:false},display:{files:["srt","vtt","ass"],embed:false},default_track:"none"};
  const patch=(role:string,change:Config)=>{
    const next={...value,[role]:{...value[role],...change}};
    if(next.default_track===role && !next[role].embed)next.default_track="none";
    onChange({subtitle_delivery:next});
  };
  return <details className="subtitle-delivery"><summary>Дорожки и экспорт субтитров</summary>
    <label><input type="checkbox" aria-label="Независимые дорожки субтитров" checked={!!value} onChange={e=>onChange({subtitle_delivery:e.target.checked?defaults:null})}/> Настроить дорожки отдельно</label>
    <p className="microcopy">Вшитый в изображение перевод включается настройкой «Субтитры». Переключаемые дорожки MP4 и отдельные файлы настраиваются ниже. Изменения требуют локальной сборки; готовые речь, перевод, изображения и анимация используются повторно.</p>
    {value && <>
      {[["spoken","Текст озвучки до словаря произношения"],["display","Выбранные субтитры / перевод"]].map(([role,label])=><fieldset key={role}><legend>{label}</legend>
        <label><input type="checkbox" aria-label={`${label}: в MP4`} checked={!!value[role]?.embed} onChange={e=>patch(role,{embed:e.target.checked})}/> Переключаемая дорожка MP4</label>
        {["srt","vtt","ass"].map(format=><label key={format}><input type="checkbox" aria-label={`${label}: ${format.toUpperCase()}`} checked={(value[role]?.files || []).includes(format)} onChange={e=>patch(role,{files:e.target.checked?[...(value[role]?.files || []),format]:(value[role]?.files || []).filter((f:string)=>f!==format)})}/> {format.toUpperCase()}</label>)}
      </fieldset>)}
      <Select label="Дорожка MP4 по умолчанию" value={value.default_track || "none"} options={[["none","Выключены"],...(value.spoken?.embed?[["spoken","Текст озвучки"] as [string,string]]:[]),...(value.display?.embed?[["display","Выбранный перевод"] as [string,string]]:[])]} onChange={default_track=>onChange({subtitle_delivery:{...value,default_track}})}/>
      <p className="microcopy">SRT, VTT и дорожки MP4 сохраняют текст и время, но не сложную анимацию ASS. ASS сохраняет стиль проекта; его отображение зависит от проигрывателя. Текст озвучки содержит слова до замен произношения, а исходный сценарий и текст для синтеза хранятся отдельно. Перевод использует интервалы фраз, без выдуманных пословных меток.</p>
    </>}
  </details>;
}

export function ContentLanguages({value:c,onChange,sourceBlocks,jobId}: {
  value:Config;onChange:(patch:Config)=>void;sourceBlocks?:Config[];jobId?:string;
}) {
  const [error,setError]=useState("");
  const [glossary,setGlossary]=useState("");
  const settings=c.translations || {};
  const blocks=(sourceBlocks || c.story_blocks || []).map((block:Config)=>({id:block.block_id || block.id,text:block.text || block.narration}));
  for(const comment of c.audio?.commentary || [])blocks.push({id:`commentary:${comment.id}`,text:comment.text});
  if(c.hook?.mode==="manual" && c.hook.text)blocks.unshift({id:"hook",text:c.hook.text});
  return <Section title="Языки сценария, речи, субтитров и оформления" open={false}>
    <p className="microcopy">Исходный сценарий сохраняется. Смена языка субтитров не меняет голос. Для разных языков переводные фразы используют реальные интервалы речи; пословные метки между языками не копируются.</p>
    <ContentLanguageProfile value={c} onChange={onChange}/>
    <SubtitleDelivery value={c} onChange={onChange}/>
    <p className="microcopy">Выберите совместимый голос в настройках озвучки. Неподдерживаемая локаль останавливает подготовку; автоматической смены языка нет. Перевод не подтверждает сохранность всех смыслов: проверьте имена, термины и утверждения.</p>
    {Object.keys(roleNames).map(role=><TranslationEditor key={role} role={role} value={settings[role] || {mode:"provided",segments:[]}} onChange={value=>onChange({translations:{...settings,[role]:value}})} sourceSegments={role==="narration" ? blocks : []} jobId={jobId}/>)}
    <details><summary>Закреплённые имена и термины</summary>
      <p className="microcopy">Формат: [{`{"source":"Alice","targets":{"ru":"Алиса","de":"Alice"}}`}]. Указанный перевод обязателен в сегментах, где встречается исходный термин; числа сохраняются без автоматического изменения единиц.</p>
      <button type="button" className="button subtle" onClick={()=>setGlossary(JSON.stringify(settings.glossary || [],null,2))}>Показать словарь перевода</button>
      <Field label="JSON словаря перевода"><textarea aria-label="JSON словаря перевода" rows={4} value={glossary} onChange={event=>setGlossary(event.target.value)}/></Field>
      <button type="button" className="button subtle" onClick={()=>{try {const parsed=JSON.parse(glossary);if(!Array.isArray(parsed))throw new Error("Нужен массив терминов.");onChange({translations:{...settings,glossary:parsed}});setError("");}catch(e){setError((e as Error).message);}}}>Применить словарь перевода</button>
    </details>
    {error && <p role="alert">{error}</p>}
  </Section>;
}
