import { useEffect, useState } from 'react';
import { api,post,put,type Config,type Job } from './api';
import { Field,NumberField,Select,Toggle } from './StudioTools';

export function StoryWorldExtractionControls({value,onChange,job,onJob}:{value:Config;onChange:(patch:Config)=>void;job?:Job;onJob:(job:Job)=>void}) {
  const settings:Config={mode:'off',max_source_characters:30000,max_output_tokens:8192,max_cost_usd:.5,chunk_source_characters:6000,max_chunks:20,overlap_blocks:1,analysis_revision:0,...value.world_extraction};
  const [record,setRecord]=useState<Config|null>(null),[text,setText]=useState(''),[error,setError]=useState(''),[busy,setBusy]=useState(false),[confirmed,setConfirmed]=useState(false);
  const accept=(next:Config)=>{setRecord(next);setText(JSON.stringify(next.candidate||next.candidate_draft||{},null,2));setConfirmed(false);};
  useEffect(()=>{let live=true;setConfirmed(false);if(!job){setRecord(null);return;}void api<Config>(`/story/jobs/${job.id}/world/extraction`).then(next=>{if(live)accept(next);}).catch(e=>{if(live)setError(e.message);});return()=>{live=false;};},[job?.id,job?.status,job?.revision]);
  const run=async(action:()=>Promise<void>)=>{setBusy(true);setError('');try{await action();}catch(e){setError((e as Error).message);}finally{setBusy(false);}};
  const patch=(data:Config)=>onChange({world_extraction:{...settings,...data}});
  const labels:Record<string,string>={clothing:'Одежда',holder_id:'У кого предмет',location_id:'Место',condition:'Состояние',appearance:'Внешность',available:'Присутствие',injury:'Повреждение',age:'Возраст',time_of_day:'Время суток',weather:'Погода',proportions:'Пропорции',distinctive_features:'Особые приметы',architecture:'Архитектура',landmarks:'Ориентиры',environment:'Окружение'};
  const describe=(properties:Config)=>Object.entries(properties).filter(([,v])=>v!==''&&(!Array.isArray(v)||v.length)).map(([key,v])=>`${labels[key]||key}: ${v===null?'снято':Array.isArray(v)?v.join(', '):String(v)}`).join('; ');
  const inherited=record?.decision?.kind==='inherited_source_approval';
  const dirty=!!record?.candidate&&text!==JSON.stringify(record.candidate,null,2);
  return <section className="channel-card" data-testid="world-extraction">
    <h4>Извлечь мир из полного сценария</h4>
    <p className="microcopy">Выбранная текстовая модель предложит карточки и переходы с цитатами из всех блоков. Анализ расходует общий бюджет этого же Story. Перед озвучкой и изображениями задание остановится для проверки. Локальные правила не выполняют смысловой анализ.</p>
    <Select label="Извлечение мира" value={settings.mode} options={[["off","Только авторские карточки"],["review","Модель → моя проверка → продолжение"]]} onChange={mode=>patch({mode})}/>
    {settings.mode==='review'&&<div className="form-grid">
      <NumberField label="Лимит извлечения мира, USD" value={settings.max_cost_usd} min={.01} max={100} step={.1} onChange={max_cost_usd=>patch({max_cost_usd})}/>
      <NumberField label="Максимум символов полного сценария" value={settings.max_source_characters} min={100} max={1000000} onChange={max_source_characters=>patch({max_source_characters})}/>
      <NumberField label="Символов в части (целые блоки)" value={settings.chunk_source_characters} min={1000} max={60000} onChange={chunk_source_characters=>patch({chunk_source_characters})}/>
      <NumberField label="Максимум частей анализа" value={settings.max_chunks} min={1} max={200} onChange={max_chunks=>patch({max_chunks})}/>
      <NumberField label="Предыдущих блоков контекста" value={settings.overlap_blocks} min={0} max={3} onChange={overlap_blocks=>patch({overlap_blocks})}/>
      <NumberField label="Версия нового анализа (0 — исходная)" value={settings.analysis_revision} min={0} max={1000000} onChange={analysis_revision=>patch({analysis_revision})}/>
      <p className="microcopy">Для нескольких частей заранее учитываются все запросы и одно согласование. Слишком длинный отдельный блок нужно разделить явно. Изменение версии разрешает новый анализ в прежнем общем бюджете; повтор неизвестного запроса автоматически не отправляется.</p>
      <NumberField label="Предел токенов ответа о мире" value={settings.max_output_tokens} min={1024} max={32768} onChange={max_output_tokens=>patch({max_output_tokens})}/>
    </div>}
    {record&&record.status!=='not_started'&&<>
      <p>Анализ: {record.status}. Художественное постоянство и точность смысла не подтверждены автоматически.</p>
      {record.plan&&<p data-testid="world-extraction-plan">Полный план: {record.plan.parts.length} частей + {record.plan.reconcile_calls} согласование. Сохранено ответов: {record.part_responses?.length||0}/{record.plan.calls}. {record.response_kind==='partial_provider_responses'?'Покрытие ответами модели неполное; полный кандидат требует явного исправления и проверки.':''}</p>}
      {inherited&&<p>Мир уже проверен в исходном задании; пересборка не вызывает модель. Смысловые изменения требуют отдельной проверки исходного выпуска.</p>}
      {record.error&&<p role="alert">{record.error}</p>}
      <details><summary>Полный источник анализа и ID блоков</summary>{record.source?.blocks?.map((block:Config)=><div key={block.block_id}><strong>{block.block_id}</strong><p>{block.text}</p></div>)}</details>
      {record.candidate&&<div data-testid="world-candidate-readable">
        <h4>Предложенные карточки</h4>
        {record.candidate.world.entities.map((card:Config)=><article key={card.entity_id}><strong>{card.name}</strong><p>{describe(card.traits)}{Object.keys(card.traits).length&&Object.keys(card.initial).length?' · ':''}{describe(card.initial)}</p>
          {record.candidate.field_evidence.filter((proof:Config)=>proof.entity_id===card.entity_id).map((proof:Config)=><p className="microcopy" key={proof.field}>Основание: {proof.block_id} — «{proof.evidence.quote}»</p>)}</article>)}
        <h4>Изменения по блокам</h4>
        {record.candidate.world.scenes.map((scene:Config)=><article key={scene.block_id}><strong>{scene.block_id}</strong><p>В кадре: {scene.visible_entity_ids.map((id:string)=>record.candidate.world.entities.find((card:Config)=>card.entity_id===id)?.name||id).join(', ')||'никто не выбран'}</p>
          {scene.transitions.map((event:Config)=><p key={event.id}>{record.candidate.world.entities.find((card:Config)=>card.entity_id===event.entity_id)?.name}: {describe(event.patch)}. {event.reason}. Основание: «{event.evidence.quote}»</p>)}</article>)}
        {record.candidate.limitations?.length>0&&<p>Ограничения: {record.candidate.limitations.join('; ')}</p>}
      </div>}
      <details><summary>Правки карточек и оснований</summary>
      <Field label="Кандидат мира и точные основания"><textarea aria-label="Кандидат мира и точные основания" rows={18} value={text} onChange={event=>{setText(event.target.value);setConfirmed(false);}}/></Field>
      <button disabled={busy||inherited||job?.status!=='paused'} onClick={()=>run(async()=>{if(!job)return;accept(await put(`/story/jobs/${job.id}/world/extraction/candidate`,{expected_revision:job.revision,expected_identity:record.identity,expected_candidate_sha256:record.candidate_sha256||null,candidate:JSON.parse(text)}));})}>Проверить и сохранить правки кандидата</button></details>
      <Toggle label="Я проверил все блоки, свойства и цитаты этого кандидата" value={confirmed} onChange={setConfirmed}/>
      <button disabled={busy||inherited||dirty||!confirmed||!record.candidate_sha256||job?.status!=='paused'} onClick={()=>run(async()=>{
        if(!job)return;
        accept(await post(`/story/jobs/${job.id}/world/extraction/approve`,{expected_revision:job.revision,expected_identity:record.identity,expected_candidate_sha256:record.candidate_sha256,expected_source_sha256:record.source.sha256,expected_baseline_world_sha256:record.binding.baseline_world_sha256,confirm:true}));
        onJob(await post(`/story/jobs/${job.id}/resume`,{expected_revision:job.revision}));
      })}>Применить мир и продолжить это же задание</button>
      {dirty&&<p>Сначала сохраните и проверьте изменённого кандидата.</p>}
    </>}
    {error&&<p role="alert" className="notice error">{error}</p>}
  </section>;
}
