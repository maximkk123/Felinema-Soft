import type { Config } from './api';
import { Field, Select } from './StudioTools';

export function PronunciationControls({value,onChange,label='Словарь произношения',inherited=false}:{value:Config|null|undefined;onChange:(value:Config|null)=>void;label?:string;inherited?:boolean}) {
  const entries:Config[]=value?.entries||[];
  const save=(next:Config[])=>onChange({id:value?.id||`dictionary-${crypto.randomUUID()}`,version:(value?.version||0)+1,entries:next});
  const update=(id:string,patch:Config)=>save(entries.map(row=>row.id===id?{...row,...patch,version:(row.version||1)+1}:row));
  return <details><summary>{label}{value?` · версия ${value.version}`:inherited?' · наследуется от канала':' · без замен'}</summary>
    <p className="microcopy">Заменяется только вход синтезатора. Сценарий и субтитры сохраняют исходное написание. Замены обычным текстом доступны всем текущим движкам; качество нужно прослушать. Нативные IPA/SSML не подключены.</p>
    {entries.map((row,index)=><article key={row.id} className="story-scene-card">
      <Field label={`Термин ${index+1}`}><input maxLength={200} value={row.term} onChange={e=>update(row.id,{term:e.target.value})}/></Field>
      <Select label={`Метод ${index+1}`} value={row.kind||'alias'} options={[["alias","Замена обычным текстом"],["ipa","IPA · нужен явный fallback"]]} onChange={kind=>update(row.id,{kind})}/>
      <Field label={`Произношение ${index+1}`}><input maxLength={400} value={row.value} onChange={e=>update(row.id,{value:e.target.value})}/></Field>
      <Select label={`Граница термина ${index+1}`} value={row.match_mode||'word'} options={[["word","Отдельное слово"],["substring","Вхождение, включая CJK без пробелов"]]} onChange={match_mode=>update(row.id,{match_mode})}/>
      <Field label={`Locale термина ${index+1}`}><input value={row.locale||''} placeholder="Все языки или en / en-US" onChange={e=>update(row.id,{locale:e.target.value||null})}/></Field>
      {row.kind==='ipa'&&<><Select label={`Fallback ${index+1}`} value={row.unsupported||'error'} options={[["error","Остановить: фонемы не поддерживаются"],["alias","Явно использовать текстовую замену"],["unchanged","Явно оставить исходное произношение"]]} onChange={unsupported=>update(row.id,{unsupported})}/>{row.unsupported==='alias'&&<Field label={`Текст fallback ${index+1}`}><input value={row.fallback_alias||''} onChange={e=>update(row.id,{fallback_alias:e.target.value})}/></Field>}</>}
      <button type="button" onClick={()=>save(entries.filter(item=>item.id!==row.id))}>Удалить термин {index+1}</button>
    </article>)}
    <button type="button" onClick={()=>save([...entries,{id:`term-${crypto.randomUUID()}`,version:1,term:'',value:'',kind:'alias',locale:null,case_sensitive:true,unsupported:'error',fallback_alias:''}])}>Добавить термин</button>
    {inherited&&<button type="button" onClick={()=>onChange(null)}>Наследовать словарь канала</button>}
    <button type="button" onClick={()=>save([])}>Без замен в этом профиле</button>
  </details>;
}
