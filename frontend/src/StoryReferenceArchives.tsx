import { useState } from 'react';
import { api, post } from './api';
import type { Config } from './api';
import { Toggle } from './StudioTools';

export function StoryReferenceArchives({bindings,onApply}:{bindings:Config[];onApply:(bindings:Config[])=>void}) {
  const [includeSources,setIncludeSources]=useState(false),[busy,setBusy]=useState(false),[error,setError]=useState('');
  const [exported,setExported]=useState<Config|null>(null),[preview,setPreview]=useState<Config|null>(null),[accepted,setAccepted]=useState(false),[receipt,setReceipt]=useState<Config|null>(null);
  const exportProfiles=async()=>{
    setBusy(true);setError('');setExported(null);
    try{setExported(await post('/story/references/archives/export',{bindings,include_source_media:includeSources}));}
    catch(e){setError((e as Error).message);}finally{setBusy(false);}
  };
  const inspect=async(file:File|undefined)=>{
    if(!file)return;setBusy(true);setError('');setPreview(null);setReceipt(null);setAccepted(false);
    try{const form=new FormData();form.set('archive',file);setPreview(await api('/story/references/archives/inspect',{method:'POST',body:form}));}
    catch(e){setError((e as Error).message);}finally{setBusy(false);}
  };
  const restore=async()=>{
    if(!preview)return;setBusy(true);setError('');
    try{setReceipt(await post('/story/references/archives/import',{upload_id:preview.upload_id,expected_sha256:preview.archive_sha256,accept_external_history:accepted}));window.dispatchEvent(new Event('felinema-assets-changed'));}
    catch(e){setError((e as Error).message);}finally{setBusy(false);}
  };
  return <details><summary>Архив профилей и доказательств</summary>
    <p className="microcopy">Переносит выбранные привязки, всю историю их утверждённых версий и кадры анализа. Исходные видео и изображения включаются только по отдельному выбору. Озвучка и изображения готовых Story в этот архив не входят.</p>
    <Toggle label="Включить оригиналы референсов в архив" value={includeSources} onChange={setIncludeSources}/>
    <button disabled={busy||!bindings.length} onClick={exportProfiles}>Подготовить архив профилей</button>
    {exported&&<p><a href={exported.url} download>Скачать архив профилей ZIP</a> · {exported.revisions} версий · оригиналов: {exported.source_media_included} · SHA {exported.sha256.slice(0,12)}</p>}
    <label className="field"><span>Импорт архива профилей ZIP</span><input type="file" accept=".zip,application/zip" disabled={busy} onChange={e=>inspect(e.target.files?.[0])}/></label>
    {preview&&<div className="channel-card" data-testid="reference-archive-preview"><p>Проверено: профилей {preview.profile_count}, кадров {preview.evidence_frames}, оригиналов {preview.source_media_count}. История ещё не импортирована.</p>
      {preview.profiles.map((profile:Config)=><p key={profile.id}>{profile.title} · версий {profile.revisions} · источник SHA {profile.source_sha256.slice(0,12)}</p>)}
      <p className="notice">SHA подтверждает целостность, но не автора архива и не достоверность его наблюдений. Импорт сохраняет происхождение как внешнюю историю. Платные запросы и задания не запускаются.</p>
      <Toggle label="Принимаю показанную внешнюю историю профилей" value={accepted} onChange={setAccepted}/>
      <button disabled={busy||!accepted} onClick={restore}>Импортировать принятую историю</button>
    </div>}
    {receipt&&<div data-testid="reference-archive-imported"><p>Импорт завершён. Оригиналов в медиатеке: {Object.keys(receipt.source_asset_ids_by_sha256).length}. Платных вызовов: {receipt.paid_calls}.</p><p className="microcopy">Применение заменит текущие привязки совпадающих профилей точными версиями и областями из архива. Остальные профили сохранятся.</p>
      <button onClick={()=>{const ids=new Set(receipt.bindings.map((row:Config)=>row.profile_id));onApply([...bindings.filter(row=>!ids.has(row.profile_id)),...receipt.bindings]);}}>Применить привязки архива</button>
    </div>}
    {error&&<p role="alert" className="notice">{error}</p>}
  </details>;
}
