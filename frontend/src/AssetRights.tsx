import { useState } from "react";
import { api, put } from "./api";
import type { Asset, Config } from "./api";
import { Field, Select } from "./StudioTools";

const initial = {state:"active",basis:"unknown",author:"",source:"",terms:"",attribution:"",modification:null,youtube_publication:null,commercial_use:null,valid_from:null,valid_through:null,no_expiry:false};
const actions = [["modification","Переработка"],["youtube_publication","Публикация на YouTube"],["commercial_use","Коммерческое использование"]];
export function AssetRights({asset}:{asset:Asset}) {
  const [saved,setSaved]=useState<Config|null>(null),[value,setValue]=useState<Config>(initial);
  const [opened,setOpened]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState("");
  const apply=(result:Config)=>{setSaved(result);setValue(result.current?.declaration || initial);};
  const load=async()=>{setOpened(true);setBusy(true);setError("");try{apply(await api(`/assets/${asset.id}/rights`));}catch(e){setError((e as Error).message);}finally{setBusy(false);}};
  const change=(patch:Config)=>setValue(old=>({...old,...patch}));
  const save=async()=>{if(!saved)return;setBusy(true);setError("");try{apply(await put(`/assets/${asset.id}/rights`,{...value,sha256:saved.sha256,expected_revision:saved.revision}));}catch(e){setError((e as Error).message);}finally{setBusy(false);}};
  return <div className="asset-rights" role="group" data-open={opened} aria-label={`Основания использования ${asset.name}`}>
    <button type="button" onClick={()=>opened?setOpened(false):load()}>{opened?"Скрыть основания":"Основания использования"}</button>
    {opened&&<div>
      {busy&&<p role="status">Проверяем файл и сохраняем основание…</p>}
      {error&&<p role="alert">{error}</p>}
      {saved&&<>
        <p role="status">{saved.assessment.status==="declared_permitted"?"Публикация заявлена разрешённой":"Основание публикации не установлено"} · версия {saved.revision}</p>
        <p className="microcopy">Ваше основание относится к этой версии файла. Felinema сохраняет заявление, но не подтверждает его юридическую силу. Неизвестные разрешения остаются неизвестными.</p>
        <Select label="Состояние основания" value={value.state} onChange={state=>change({state})} options={[["active","Действует"],["revoked","Отозвано"]]} />
        <Select label="Основание" value={value.basis} onChange={basis=>change({basis})} options={[["unknown","Не установлено"],["own_work","Собственная работа"],["license","Лицензия"],["permission","Разрешение правообладателя"],["public_domain","Общественное достояние"]]} />
        <Field label="Автор / правообладатель"><input aria-label="Автор / правообладатель" value={value.author} maxLength={1000} onChange={e=>change({author:e.target.value})}/></Field>
        <Field label="Источник основания"><textarea aria-label="Источник основания" value={value.source} maxLength={4000} onChange={e=>change({source:e.target.value})}/></Field>
        <Field label="Условия использования"><textarea aria-label="Условия использования" value={value.terms} maxLength={8000} onChange={e=>change({terms:e.target.value})}/></Field>
        <Field label="Требуемая атрибуция"><textarea aria-label="Требуемая атрибуция" value={value.attribution} maxLength={4000} onChange={e=>change({attribution:e.target.value})}/></Field>
        {actions.map(([key,label])=><Select key={key} label={label} value={value[key]===null?"unknown":value[key]?"yes":"no"} onChange={v=>change({[key]:v==="unknown"?null:v==="yes"})} options={[["unknown","Не установлено"],["yes","Разрешено"],["no","Запрещено"]]}/>)}
        <Field label="Действует с"><input type="date" value={value.valid_from||""} onChange={e=>change({valid_from:e.target.value||null})}/></Field>
        <label><input type="checkbox" checked={value.no_expiry} onChange={e=>change({no_expiry:e.target.checked,valid_through:e.target.checked?null:value.valid_through})}/>Условия явно не ограничивают срок</label>
        {!value.no_expiry&&<Field label="Действует по"><input type="date" value={value.valid_through||""} onChange={e=>change({valid_through:e.target.value||null})}/></Field>}
        <button type="button" disabled={busy} onClick={save}>Сохранить основание</button>
        <button type="button" disabled={busy} onClick={load}>Загрузить текущую версию</button>
        <p className="microcopy">В истории сохранено версий: {saved.history_total}. Отзыв не удаляет прежнее основание.</p>
      </>}
    </div>}
  </div>;
}
