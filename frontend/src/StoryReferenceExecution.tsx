import {useEffect, useState} from "react";
import {post} from "./api";
import type {Config} from "./api";
import {NumberField, Select} from "./StudioTools";

/** Typed local edit choice, kept separate from descriptive approved observations. */
export function StoryReferenceExecution({value,binding,index,onChange}:{value:Config;binding:Config;index:number;onChange:(patch:Config)=>void}) {
  const [choice,setChoice]=useState<Config>({transition:"cut",transition_seconds:.25});
  const [preview,setPreview]=useState<Config|null>(null),[error,setError]=useState(""),[busy,setBusy]=useState(false);
  useEffect(()=>{setChoice(binding.execution||{transition:"cut",transition_seconds:.25});setPreview(null);},[JSON.stringify(binding)]);
  if(!binding.fields.includes("rhythm"))return null;
  const update=(patch:Config)=>{setChoice(old=>({...old,...patch,accepted_mapping_digest:null}));setPreview(null);setError("");};
  const inspect=async()=>{
    setBusy(true);setError("");setPreview(null);
    try {
      const execution={mode:"repeat_within_block",transition:choice.transition,transition_seconds:choice.transition_seconds,accepted_mapping_digest:null};
      setPreview(await post("/story/references/execution-preview",{...value,reference_profiles:value.reference_profiles.map((b:Config,i:number)=>i===index?{...b,execution}:b)}));
    } catch(e){setError((e as Error).message);} finally {setBusy(false);}
  };
  const mapping=preview?.mappings.find((m:Config)=>m.binding_index===index);
  return <div className="channel-card" data-testid={`reference-execution-${index}`}>
    <strong>Повтор ритма внутри блока</strong>
    <p className="microcopy">Измеренная последовательность длин планов повторяется внутри каждого выбранного блока до конца полной озвучки. Каждый план перезапускает уже готовый клип или выбранную камеру. Авторские блоки и слова сохраняются. Это отдельный монтажный выбор; тип перехода исходника пока неизвестен.</p>
    <Select label={`Переход плана ритма ${index+1}`} value={choice.transition} options={[["cut","Авторский выбор: прямая склейка"],["crossfade","Авторский выбор: плавное смешивание"]]} onChange={transition=>update({transition})}/>
    {choice.transition==="crossfade"&&<NumberField label={`Длительность перехода ритма ${index+1}, с`} min={.05} max={2} step={.05} value={choice.transition_seconds} onChange={transition_seconds=>update({transition_seconds})}/>}
    <button disabled={busy} onClick={inspect}>Показать изменения ритма {index+1}</button>
    {error&&<p role="alert">{error}</p>}
    {preview&&<div>
      <p>Длины планов референса: {mapping?.shot_lengths_seconds.join(" / ")} с. На частоте {mapping?.fps} кадров/с.</p>
      {mapping?.transition==="crossfade"&&<p>Переход: запрошено {mapping.transition_requested_seconds} с → {mapping.transition_frames} кадров ({(mapping.transition_frames/mapping.fps).toFixed(4)} с).</p>}
      <p className="notice">Ниже расчёт по длине текста или заданной длительности. После полной озвучки сохраняется точный покадровый план; речь не сокращается. Последний план может стать короче, границы округляются до кадра.</p>
      {preview.estimated_plans.filter((p:Config)=>mapping?.block_ids.includes(p.block_id)).map((p:Config)=><p key={p.block_id}>
        Блок {p.block_id}: {p.diff.original_blocks} → {p.diff.result_blocks} блок; {p.diff.visual_shots} планов; повторённых планов {p.diff.additional_cycle_shots}; последний укорочен: {p.diff.last_shortened?"да":"нет"}; дополнительные кадры смешивания: {p.diff.visual_handle_frames}. Поправки округления: {p.diff.quantization_seconds.map((n:number)=>n.toFixed(4)).join(" / ")} с.
      </p>)}
      {preview.conflicts.map((c:Config,i:number)=><p role="alert" key={i}>Конфликт предварительного расчёта: {c.block_id}: {c.message}</p>)}
      <p className="microcopy">Не поддерживается: {preview.unsupported.join("; ")}.</p>
      <button disabled={!mapping||preview.conflicts.length>0} onClick={()=>onChange({execution:{mode:"repeat_within_block",transition:choice.transition,transition_seconds:choice.transition_seconds,accepted_mapping_digest:mapping.digest}})}>Применить повтор ритма внутри блока {index+1}</button>
    </div>}
    {binding.execution&&<><p>Сохранён исполняемый план: {binding.execution.transition==="crossfade"?"плавное смешивание":"прямая склейка"}. Изменение FPS или области требует нового просмотра.</p><button className="text-button" onClick={()=>onChange({execution:null})}>Отключить исполняемый ритм {index+1}</button></>}
  </div>;
}
