import { useState } from 'react';
import { api, post } from './api';
import type { Config, Job } from './api';
import { Section, Toggle } from './StudioTools';
import { isStoryJob, storyConfigOfJob } from './storyJobs';

export function StoryJobArchives({job,onJob,change}:{job?:Job;onJob:(job:Job)=>void;change:(config:Config)=>void}) {
  const [includeSources,setIncludeSources]=useState(false),[includeFactualSources,setIncludeFactualSources]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const [includeFont,setIncludeFont]=useState(false);
  const [exported,setExported]=useState<Config|null>(null),[preview,setPreview]=useState<Config|null>(null),[accepted,setAccepted]=useState(false),[receipt,setReceipt]=useState<Config|null>(null);
  const exportStory=async()=>{
    if(!isStoryJob(job))return;setBusy(true);setError('');setExported(null);
    try{setExported(await post(`/story/jobs/${encodeURIComponent(job.id)}/history/${job.revision||0}/export`,{include_reference_sources:includeSources,include_factual_sources:includeFactualSources,include_font_source:includeFont}));}
    catch(e){setError((e as Error).message);}finally{setBusy(false);}
  };
  const inspect=async(file:File|undefined)=>{
    if(!file)return;setBusy(true);setError('');setPreview(null);setReceipt(null);setAccepted(false);
    try{const form=new FormData();form.set('archive',file);setPreview(await api('/story/archives/inspect',{method:'POST',body:form}));}
    catch(e){setError((e as Error).message);}finally{setBusy(false);}
  };
  const restore=async()=>{
    if(!preview)return;setBusy(true);setError('');
    try{const result=await post<Config>('/story/archives/import',{upload_id:preview.upload_id,expected_sha256:preview.archive_sha256,accept_external_history:accepted});setReceipt(result);setPreview(null);change(storyConfigOfJob(result.job));onJob(result.job);window.dispatchEvent(new Event('felinema-assets-changed'));}
    catch(e){setError((e as Error).message);}finally{setBusy(false);}
  };
  return <Section title="Перенос готового Story" open={false}>
    <p className="microcopy">ZIP сохраняет готовое видео, озвучку, изображения, клипы, выбранные профили и материалы их анализа. После импорта можно сразу пересобрать видео из этих материалов без повторной генерации.</p>
    <p className="microcopy">Поддерживаются исходная версия отдельного Story и готовый factual Story с неизменными доказательствами источников и проверки речи. Выбранный TTF/OTF переносится при включении оригинала. Курсы, извлечение мира, другие внешние материалы, прежние ручные подтверждения и редактировавшаяся история пока требуют следующего этапа переноса: архив сообщит конкретную причину.</p>
    <Toggle label="Добавить оригиналы референсов в архив Story" value={includeSources} onChange={setIncludeSources}/>
    <Toggle label="Добавить исходные файлы factual источников" value={includeFactualSources} onChange={setIncludeFactualSources}/>
    <Toggle label="Добавить исходный TTF/OTF шрифт" value={includeFont} onChange={setIncludeFont}/>
    {includeFont&&<p className="microcopy">Архив сохранит оригинал и имеющиеся сведения о лицензии. Условия распространения определяются лицензией шрифта.</p>}
    <button disabled={busy||!isStoryJob(job)||job.status!=='completed'} onClick={exportStory}>Подготовить перенос готового Story</button>
    {exported&&<p><a href={exported.url} download>Скачать готовый Story ZIP</a> · {exported.cache_entries} групп материалов · SHA {exported.sha256.slice(0,12)}</p>}
    <label className="field"><span>Импорт готового Story ZIP</span><input type="file" accept=".zip,application/zip" disabled={busy} onChange={e=>inspect(e.target.files?.[0])}/></label>
    {preview&&<div data-testid="story-archive-preview"><p>Проверен архив «{preview.title}»: {preview.cache_entries} групп материалов. Импорт ещё не выполнен.</p>
      {preview.factual_proof_included&&<p>Включены исходные источники и автоматические проверки factual Story. Это внешняя история проверки, а не новое подтверждение истинности человеком.</p>}
      {preview.prior_external_origins>0&&<p>Сохранена история предыдущих переносов: {preview.prior_external_origins}. Прежние разрешения на оплату и публикацию не переносятся.</p>}
      {preview.font&&<p data-testid="story-archive-font">Шрифт: {preview.font.original_name} · {preview.font.family}. {preview.font.license_status==='embedded_metadata_only'?'Встроенные сведения о лицензии сохранены.':'Встроенные сведения о лицензии отсутствуют.'} Предыдущих переносов шрифта: {preview.font.prior_external_origins}.</p>}
      <p className="notice">SHA подтверждает целостность, но не автора и не художественное качество. Внешнее происхождение сохраняется; импорт не разрешает оплату или публикацию.</p>
      <Toggle label="Принимаю внешнюю историю этого Story" value={accepted} onChange={setAccepted}/>
      <button disabled={busy||!accepted} onClick={restore}>Импортировать готовый Story</button>
    </div>}
    {receipt&&<p data-testid="story-archive-imported">Story перенесён в отдельное локальное задание {receipt.job.id.slice(0,8)}. Генерация не запускалась. Откройте сцены и нажмите «Пересобрать из готовых материалов».</p>}
    {error&&<p role="alert" className="notice">{error}</p>}
  </Section>;
}
