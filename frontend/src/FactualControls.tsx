import {useEffect, useRef, useState} from 'react';
import type {Config} from './api';
import {post} from './api';
import {Field, Select, Toggle} from './StudioTools';

const categories:[string,string][]=[['general','Общая тема'],['children','Детская'],['medical','Медицина'],['financial','Финансы'],['legal','Право'],['political','Политика'],['news','Новости'],['other_sensitive','Другая чувствительная тема']];
const blank={title:'',url:'',excerpt:'',data_as_of:'',date_basis:''};
export function FactualControls({production,onChange,channelId}:{production:Config;onChange:(value:Config)=>void;channelId:string}) {
  const policy=production.factual || {schema_version:1,category:'general',source_mode:'search',sources:[],visual_disclosure:'synthetic_illustration',disclosure_text:''};
  const [draft,setDraft]=useState(blank);const [error,setError]=useState('');const [busy,setBusy]=useState(false);const [readiness,setReadiness]=useState<Config|null>(null);
  const latest=useRef('');latest.current=JSON.stringify({channelId,production});
  useEffect(()=>{setReadiness(null)},[production]);
  const patch=(value:Config)=>onChange({factual:{...policy,...value}});
  async function add() {
    setBusy(true);setError('');const identity=latest.current;
    try {
      if(!draft.title.trim()||!draft.excerpt.trim()||!/^https?:\/\//.test(draft.url))throw new Error('Введите название, адрес источника и точную выдержку.');
      if(draft.data_as_of&&(!draft.date_basis||!draft.excerpt.includes(draft.date_basis)))throw new Error('Для даты данных нужна точная цитата из выдержки, подтверждающая эту дату.');
      const bytes=await crypto.subtle.digest('SHA-256',new TextEncoder().encode(draft.excerpt));
      const excerpt_sha256=Array.from(new Uint8Array(bytes)).map(value=>value.toString(16).padStart(2,'0')).join('');
      if(identity!==latest.current)throw new Error('Профиль изменился во время сохранения выдержки; повторите добавление.');
      patch({source_mode:'provided',sources:[...(policy.sources||[]),{id:'S-'+crypto.randomUUID(),...draft,data_as_of:draft.data_as_of||null,excerpt_sha256,observed_at:new Date().toISOString(),method:'user_supplied'}]});
      setDraft(blank);
    } catch(e){setError((e as Error).message)} finally{setBusy(false)}
  }
  return <details className="channel-card"><summary>Факты, источники и даты</summary>
    <Toggle label="Вымышленная история" value={production.fiction!==false} onChange={fiction=>onChange({fiction})}/>
    <Select label="Категория достоверности" value={policy.category||'general'} options={categories} onChange={category=>patch({category})}/>
    {policy.category&&policy.category!=='general'&&<p className="notice">Этот кандидат будет остановлен до расходов: специализированная проверка чувствительной темы ещё не подключена.</p>}
    {production.fiction===false&&<>
      <p>Фактическому выпуску нужны включённые роли исследования и проверки. Сохранённые цитаты подтверждают происхождение материала; автоматический отчёт не гарантирует истинность.</p>
      <Select label="Происхождение источников" value={policy.source_mode||'search'} options={[["search","Поиск Tavily по разрешённому бюджету"],["provided","Мои сохранённые выдержки — без поиска"]]} onChange={source_mode=>{if(source_mode==='search'&&(policy.sources||[]).length){setError('Сначала удалите сохранённые выдержки или экспортируйте профиль.');return}patch({source_mode})}}/>
      <Select label="Как обозначать изображения" value={policy.visual_disclosure||'synthetic_illustration'} options={[["synthetic_illustration","Синтетические иллюстрации"],["reconstruction","Художественная реконструкция"],["documentary_sources","Документальные исходники"]]} onChange={visual_disclosure=>patch({visual_disclosure})}/>
      <Field label="Дополнение к раскрытию"><textarea value={policy.disclosure_text||''} onChange={event=>patch({disclosure_text:event.target.value})}/></Field>
      <p>Дата сохранения и дата самих данных учитываются отдельно. Если дата данных неизвестна, она останется неизвестной. Для сгенерированных Story используется обозначение иллюстрации или реконструкции.</p>
      {policy.source_mode==='provided'&&<fieldset disabled={busy}>
        <Field label="Название источника"><input value={draft.title} onChange={event=>setDraft({...draft,title:event.target.value})}/></Field>
        <Field label="Адрес источника"><input type="url" value={draft.url} onChange={event=>setDraft({...draft,url:event.target.value})}/></Field>
        <Field label="Точная выдержка"><textarea rows={5} value={draft.excerpt} onChange={event=>setDraft({...draft,excerpt:event.target.value})}/></Field>
        <Field label="Дата данных, если известна"><input type="date" value={draft.data_as_of} onChange={event=>setDraft({...draft,data_as_of:event.target.value})}/></Field>
        <Field label="Цитата, подтверждающая дату"><input value={draft.date_basis} onChange={event=>setDraft({...draft,date_basis:event.target.value})}/></Field>
        <button type="button" onClick={()=>void add()}>Сохранить выдержку в профиле</button>
        {(policy.sources||[]).map((source:Config)=><article key={source.id}><strong>{source.title}</strong><p>{source.url||`Медиа ${source.asset_id}`}</p><p>Данные: {source.data_as_of||'дата неизвестна'} · Сохранено: {source.observed_at}</p><blockquote>{source.excerpt}</blockquote><button type="button" onClick={()=>patch({sources:policy.sources.filter((item:Config)=>item.id!==source.id)})}>Удалить выдержку из будущих выпусков</button></article>)}
      </fieldset>}
    </>}
    <button type="button" onClick={async()=>{setError('');const identity=latest.current;try{const result=await post<Config>(`/autotube/channels/${channelId}/factual/readiness`,{production});if(identity===latest.current)setReadiness(result)}catch(e){if(identity===latest.current)setError((e as Error).message)}}}>Проверить происхождение без API-расходов</button>
    {error&&<p role="alert">{error}</p>}
    {readiness&&<div role="status"><p>{readiness.ready?'Проверка структуры пройдена; редакционная проверка и качество ещё не подтверждены.':'Производство остановлено до расходов.'}</p>{(readiness.errors||[]).map((value:string)=><p key={value}>{value}</p>)}</div>}
  </details>;
}

export function FactualEvidenceReport({metadata}:{metadata:Config}) {
  const report=metadata?.editorial_review;const ledger=report?.claim_ledger;
  if(!ledger)return null;
  return <details><summary>Происхождение утверждений: {ledger.claims.length}</summary>
    <p>Проверена целостность цитат. Независимая истинность и полнота автоматическим отчётом не гарантируются.</p>
    <p>{metadata.factual_disclosure?.text}</p>
    {(report.sources||[]).map((source:Config)=><p key={source.id}>{source.id} · {source.title} · {source.url||source.asset_id} · Данные: {source.data_as_of||'дата неизвестна'} · Сохранено: {source.observed_at}</p>)}
    {(ledger.claims||[]).map((claim:Config)=><article key={claim.id}><strong>{{fact:'Факт',estimate:'Оценка',hypothesis:'Гипотеза'}[claim.kind as string]}</strong><blockquote>{claim.quote}</blockquote><p>{claim.support==='supported'?'Поддержано указанными выдержками':claim.support==='contradicted'?'Противоречие с выдержками':'Нет поддержки'} · Источники: {claim.citations.map((item:Config)=>item.source_id).join(', ')||'нет'}</p></article>)}
  </details>;
}
