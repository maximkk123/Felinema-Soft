import { useEffect, useState } from 'react';
import { post } from './api';
import type { Asset, Config } from './api';
import { Field, Section, Select, Toggle } from './StudioTools';

const kinds: Record<string,string> = {character:'Персонаж',location:'Место',object:'Предмет'};
const names: Record<string,string> = {appearance:'Внешность',proportions:'Пропорции',distinctive_features:'Отличительные черты',architecture:'Архитектура',landmarks:'Ориентиры',environment:'Окружение',material:'Материал',clothing:'Одежда',injury:'Травма',age:'Возраст',condition:'Состояние',time_of_day:'Время суток',weather:'Погода',location_id:'Местоположение',holder_id:'Владелец',available:'Доступен в мире'};
const traitFields: Record<string,string[]> = {character:['appearance','proportions','distinctive_features'],location:['architecture','landmarks','environment'],object:['appearance','material','distinctive_features']};
const stateFields: Record<string,string[]> = {character:['clothing','injury','age','appearance','location_id','available'],location:['condition','time_of_day','weather','available'],object:['condition','appearance','location_id','holder_id','available']};
const lists = ['distinctive_features','landmarks'];
const emptyWorld = {id:'story-world',version:1,entities:[],scenes:[]};

export function StoryWorldControls({value,assets,onChange}:{value:Config;assets:Asset[];onChange:(patch:Config)=>void}) {
  const world:Config = value.world_state || emptyWorld;
  const entities:Config[] = world.entities || [], scenes:Config[] = world.scenes || [];
  const blocks:Config[] = value.story_blocks || [];
  const [kind,setKind]=useState('character'),[report,setReport]=useState<Config|null>(null),[error,setError]=useState(''),[busy,setBusy]=useState(false);
  const [event,setEvent]=useState<Config>({block_id:'',entity_id:'',field:'clothing',value:'',clear:false,reason:'',quote:'',moment:'before_scene'});
  useEffect(()=>{setReport(null);setError('');},[JSON.stringify(value.world_state),JSON.stringify(blocks)]);
  const change=(patch:Config)=>onChange({world_state:{...world,...patch,version:(world.version||1)+1}});
  const edit=(id:string,patch:Config)=>change({entities:entities.map(card=>card.entity_id===id?{...card,...patch,version:card.version+1}:card)});
  const scene=(id:string)=>scenes.find(row=>row.block_id===id)||{block_id:id,visible_entity_ids:[],transitions:[]};
  const editScene=(id:string,patch:Config)=>change({scenes:scenes.some(row=>row.block_id===id)?scenes.map(row=>row.block_id===id?{...row,...patch}:row):[...scenes,{...scene(id),...patch}]});
  const add=()=>change({entities:[...entities,{entity_id:kind+'-'+crypto.randomUUID().slice(0,8),kind,name:kinds[kind],version:1,traits:{},initial:{},references:[]}]});
  const chosen=entities.find(card=>card.entity_id===event.entity_id);
  const saveEvent=async()=>{
    setError('');
    try {
      const block=blocks.find(row=>row.block_id===event.block_id);
      if(!block||!chosen||!event.reason.trim()||!event.quote.trim())throw new Error('Выберите блок и карточку, заполните причину и точную цитату.');
      const index=block.text.indexOf(event.quote);
      if(index<0||block.text.indexOf(event.quote,index+1)>=0)throw new Error('Цитата должна встречаться в выбранном блоке ровно один раз. Расширьте её или используйте весь блок.');
      const start=Array.from(block.text.slice(0,index)).length;
      const source_sha256=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',new TextEncoder().encode(block.text)))).map(byte=>byte.toString(16).padStart(2,'0')).join('');
      const patchValue=event.clear?null:event.field==='available'?event.value==='true':event.value;
      editScene(block.block_id,{transitions:[...scene(block.block_id).transitions,{id:'change-'+crypto.randomUUID().slice(0,8),entity_id:chosen.entity_id,moment:event.moment,patch:{[event.field]:patchValue},reason:event.reason,evidence:{source_sha256,start,end:start+Array.from(event.quote).length,quote:event.quote}}]});
      setEvent({...event,reason:'',quote:''});
    } catch(e){setError((e as Error).message);}
  };
  const preview=async()=>{setBusy(true);setError('');try{setReport(await post('/story/world/preview',value));}catch(e){setError((e as Error).message);}finally{setBusy(false);}};
  return <Section title="Мир истории · персонажи, места и предметы" open={false}>
    <p className="microcopy">Карточки хранят узнаваемые свойства и эталоны. Изменения одежды, возраста и состояния связываются с точной цитатой готового блока. Скрытый из кадра предмет сохраняется в мире. Проверка ниже проверяет связи и исходные материалы; художественное совпадение требует просмотра готовых кадров.</p>
    <Select label="Тип новой карточки мира" value={kind} options={Object.entries(kinds)} onChange={setKind}/>
    <button onClick={add} disabled={entities.length>=100}>Добавить карточку мира</button>
    {entities.map(card=><div className="channel-card" key={card.entity_id} data-testid="world-entity">
      <strong>{kinds[card.kind]} · {card.entity_id} · v{card.version}</strong>
      <Field label={`Имя карточки ${card.entity_id}`}><input maxLength={200} value={card.name} onChange={e=>edit(card.entity_id,{name:e.target.value})}/></Field>
      {traitFields[card.kind].map(field=><Field key={field} label={`${names[field]} · ${card.entity_id}`}><textarea maxLength={2000} value={lists.includes(field)?(card.traits[field]||[]).join('\n'):card.traits[field]||''} onChange={e=>edit(card.entity_id,{traits:{...card.traits,[field]:lists.includes(field)?e.target.value.split('\n').filter(Boolean):e.target.value}})}/></Field>)}
      <details><summary>Начальное состояние</summary>{stateFields[card.kind].map(field=>{
        const set=(next:any)=>{const initial={...card.initial};if(next==='')delete initial[field];else initial[field]=next;edit(card.entity_id,{initial});};
        const label=`Изначально: ${names[field]} · ${card.entity_id}`;
        if(field==='available')return <Select key={field} label={label} value={card.initial[field]===undefined?'':String(card.initial[field])} options={[["","Не задано"],["true","Да"],["false","Нет"]]} onChange={v=>set(v===''?'':v==='true')}/>;
        if(['location_id','holder_id'].includes(field))return <Select key={field} label={label} value={card.initial[field]||''} options={[["","Не задано"],...entities.filter(row=>row.kind===(field==='location_id'?'location':'character')).map(row=>[row.entity_id,row.name] as [string,string])]} onChange={set}/>;
        return <Field key={field} label={label}><input maxLength={2000} value={card.initial[field]||''} onChange={e=>set(e.target.value)}/></Field>;
      })}</details>
      <Select label={`Добавить эталон · ${card.entity_id}`} value="" options={[["","Выберите изображение"],...assets.filter(a=>a.category==='image'&&!card.references.some((r:Config)=>r.asset_id===a.id)).map(a=>[a.id,a.name] as [string,string])]} onChange={id=>{const asset=assets.find(a=>a.id===id);if(asset)edit(card.entity_id,{references:[...card.references,{id:'ref-'+crypto.randomUUID().slice(0,8),asset_id:id,sha256:asset.hash,version:1}]});}}/>
      {card.references.map((ref:Config)=><div key={ref.id}><span>{assets.find(a=>a.id===ref.asset_id)?.name||ref.asset_id} · SHA {ref.sha256.slice(0,12)}</span><button onClick={()=>edit(card.entity_id,{references:card.references.filter((row:Config)=>row.id!==ref.id)})}>Убрать эталон {ref.id}</button></div>)}
      <button onClick={()=>change({entities:entities.filter(row=>row.entity_id!==card.entity_id)})}>Удалить карточку {card.entity_id}</button>
    </div>)}
    {!blocks.length&&<p className="notice">Сначала сохраните готовый текст как сюжетные блоки во вкладке сценария. Затем выберите видимые карточки и переходы по сценам.</p>}
    {scenes.filter(row=>!blocks.some(block=>block.block_id===row.block_id)).map(row=><p className="notice" key={row.block_id}>Блок {row.block_id} отсутствует в текущем сценарии. Его переходы сохранены; восстановите блок или явно удалите привязку. <button onClick={()=>change({scenes:scenes.filter(other=>other.block_id!==row.block_id)})}>Удалить привязку мира {row.block_id}</button></p>)}
    {blocks.map(block=><div className="channel-card" key={block.block_id}>
      <strong>Сцена {block.block_id}</strong><p>{block.text}</p>
      {entities.map(card=><Toggle key={card.entity_id} label={`В кадре ${block.block_id}: ${card.name}`} value={scene(block.block_id).visible_entity_ids.includes(card.entity_id)} onChange={yes=>editScene(block.block_id,{visible_entity_ids:yes?[...scene(block.block_id).visible_entity_ids,card.entity_id]:scene(block.block_id).visible_entity_ids.filter((id:string)=>id!==card.entity_id)})}/>)}
      {scene(block.block_id).transitions.map((transition:Config)=><div key={transition.id}><p>{transition.entity_id}: {Object.entries(transition.patch).map(([key,v])=>`${names[key]||key} → ${v===null?'сброс':String(v)}`).join('; ')} · {transition.moment==='before_scene'?'в этой сцене':'после сцены'}</p><blockquote>{transition.evidence.quote}</blockquote><p>{transition.reason}</p><button onClick={()=>editScene(block.block_id,{transitions:scene(block.block_id).transitions.filter((row:Config)=>row.id!==transition.id)})}>Удалить переход {transition.id}</button></div>)}
    </div>)}
    {!!blocks.length&&!!entities.length&&<details><summary>Изменение по сюжету</summary>
      <Select label="Блок изменения мира" value={event.block_id} options={[["","Выберите блок"],...blocks.map(row=>[row.block_id,row.heading||row.block_id] as [string,string])]} onChange={block_id=>setEvent({...event,block_id,quote:''})}/>
      <Select label="Карточка изменения мира" value={event.entity_id} options={[["","Выберите карточку"],...entities.map(row=>[row.entity_id,row.name] as [string,string])]} onChange={entity_id=>setEvent({...event,entity_id,field:stateFields[entities.find(row=>row.entity_id===entity_id)?.kind||'character'][0],value:''})}/>
      {chosen&&<Select label="Изменяемое свойство мира" value={event.field} options={stateFields[chosen.kind].map(field=>[field,names[field]])} onChange={field=>setEvent({...event,field,value:field==='available'?'true':''})}/>}
      <Select label="Момент изменения мира" value={event.moment} options={[["before_scene","Показать новое состояние в этой сцене"],["after_scene","Показать новое состояние со следующей сцены"]]} onChange={moment=>setEvent({...event,moment})}/>
      <Toggle label="Явно сбросить прежнее свойство" value={event.clear} onChange={clear=>setEvent({...event,clear})}/>
      {!event.clear&&(event.field==='available'?<Select label="Новое значение состояния" value={event.value} options={[["true","Да"],["false","Нет"]]} onChange={v=>setEvent({...event,value:v})}/>:['location_id','holder_id'].includes(event.field)?<Select label="Новое значение состояния" value={event.value} options={[["","Выберите карточку"],...entities.filter(row=>row.kind===(event.field==='location_id'?'location':'character')).map(row=>[row.entity_id,row.name] as [string,string])]} onChange={v=>setEvent({...event,value:v})}/>:<Field label="Новое значение состояния"><input maxLength={2000} value={event.value} onChange={e=>setEvent({...event,value:e.target.value})}/></Field>)}
      <Field label="Причина изменения мира"><textarea maxLength={2000} value={event.reason} onChange={e=>setEvent({...event,reason:e.target.value})}/></Field>
      <Field label="Точная цитата из выбранного блока"><textarea maxLength={6000} value={event.quote} onChange={e=>setEvent({...event,quote:e.target.value})}/></Field>
      <button onClick={saveEvent}>Сохранить переход мира</button>
    </details>}
    <button disabled={busy} onClick={preview}>{busy?'Проверяется…':'Проверить состояния и эталоны'}</button>
    {error&&<p role="alert" className="notice">{error}</p>}
    {report&&<div data-testid="world-preview"><p>Связи и цитаты проверены. Эталонов: {report.resolved_references.length}. Платных вызовов: {report.paid_calls}. Художественное постоянство автоматически не подтверждено.</p>{report.warnings.map((warning:string)=><p className="notice" key={warning}>{warning}</p>)}{report.scenes.map((row:Config)=><details key={row.block_id}><summary>Состояние в кадре {row.block_id}</summary><pre style={{whiteSpace:'pre-wrap'}}>{JSON.stringify(row.properties,null,2)}</pre></details>)}</div>}
  </Section>;
}
