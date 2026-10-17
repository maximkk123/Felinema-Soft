import { useEffect, useRef, useState } from "react";
import { api, post, put } from "./api";
import type { Config, Job } from "./api";
import { Section } from "./StudioTools";
import { isStoryJob, storyConfigOfJob } from "./storyJobs";
import { StoryJobArchives } from "./StoryJobArchives";

function canonical(value: any): string {
  if (Array.isArray(value)) return `[${value.map(canonical).join(",")}]`;
  if (value && typeof value === "object") return `{${Object.keys(value).sort().map(key => `${JSON.stringify(key)}:${canonical(value[key])}`).join(",")}}`;
  return JSON.stringify(value);
}

export function StoryJobControls({ config, change, job, onJob, onError }: {
  config: Config; change: (patch: Config) => void; job?: Job; onJob: (job: Job) => void; onError: (error: string) => void;
}) {
  const [busy, setBusy] = useState(false);
  const [baseRevision, setBaseRevision] = useState<number>();
  const [history, setHistory] = useState<Config>();
  const [undo, setUndo] = useState<Config[]>([]), [redo, setRedo] = useState<Config[]>([]);
  const previous = useRef(config), restoring = useRef(false);
  const configIdentity = canonical(config);
  useEffect(() => { previous.current=config; setUndo([]);setRedo([]);restoring.current=false; }, [job?.id]);
  useEffect(() => {
    if (canonical(previous.current) === configIdentity) return;
    if (restoring.current) restoring.current=false;
    else { const old=previous.current;setUndo(values=>[...values.slice(-99),old]);setRedo([]); }
    previous.current=config;
  }, [configIdentity]);
  useEffect(() => { setBaseRevision(job?.revision || 0); setHistory(undefined); }, [job?.id]);
  useEffect(() => {
    if (!isStoryJob(job)) return;
    const controller = new AbortController();
    api(`/story/jobs/${encodeURIComponent(job.id)}/history`, {signal:controller.signal})
      .then(setHistory).catch(error => { if(error.name !== "AbortError") onError(error.message); });
    return () => controller.abort();
  }, [job?.id,job?.revision,job?.status]);
  const archives=<StoryJobArchives job={job} onJob={onJob} change={change}/>;
  if (!isStoryJob(job)) return archives;
  const perform = async (action: "pause" | "save" | "resume") => {
    setBusy(true);
    try {
      const path = `/story/jobs/${encodeURIComponent(job.id)}`;
      const updated = action === "save"
        ? await put<Job>(`${path}/draft`, {config,expected_revision:baseRevision})
        : await post<Job>(`${path}/${action}`, action === "resume" ? {expected_revision:baseRevision} : {});
      if (action === "save") { setBaseRevision(updated.revision || 0); change(storyConfigOfJob(updated)); }
      onJob(updated);
    } catch(error) { onError((error as Error).message); }
    finally { setBusy(false); }
  };
  const dirty = canonical(config) !== canonical(storyConfigOfJob(job));
  return <>{archives}<Section title="Пауза, продолжение и история задания" open={false}>
    <p className="microcopy">Задание {job.id.slice(0,8)} · версия {job.revision || 0}. Обычные правки формы остаются черновиком. Сохранение ниже меняет это же задание только после подтверждённой паузы и сохраняет предыдущую версию.</p>
    {["queued","running"].includes(job.status) && <button type="button" disabled={busy || !!job.pause_requested} onClick={()=>perform("pause")}>{job.pause_requested ? "Ожидаем завершения активного этапа…" : "Приостановить после текущего этапа"}</button>}
    {["failed","interrupted","cancelled"].includes(job.status) && <button type="button" disabled={busy} onClick={()=>perform("pause")}>Открыть остановленное задание для правок</button>}
    {!!job.pause_requested && job.status === "running" && <p className="microcopy">Текущий запрос продолжает выполняться и сохранит ответ. Редактирование задания откроется после освобождения worker; отмена запроса не выполняется.</p>}
    {job.status === "paused" && <>
      <p className="notice">Пауза подтверждена. Можно изменить сцены и сохранить версию, затем продолжить это же задание.</p>
      <button type="button" disabled={busy || !undo.length} onClick={()=>{
        const old=undo[undo.length-1];setUndo(values=>values.slice(0,-1));setRedo(values=>[...values,config]);restoring.current=true;change(old);
      }}>Отменить правку черновика</button>
      <button type="button" disabled={busy || !redo.length} onClick={()=>{
        const next=redo[redo.length-1];setRedo(values=>values.slice(0,-1));setUndo(values=>[...values,config]);restoring.current=true;change(next);
      }}>Повторить правку черновика</button>
      <button type="button" onClick={()=>{change(storyConfigOfJob(job));setBaseRevision(job.revision || 0);}}>Взять текущие настройки задания</button>
      <button type="button" disabled={busy || !dirty} onClick={()=>perform("save")}>Сохранить правки в это задание</button>
      <button type="button" disabled={busy || dirty || baseRevision !== (job.revision || 0)} onClick={()=>perform("resume")}>Продолжить это же задание</button>
      {dirty && <p className="microcopy">Сначала сохраните изменения. Возобновление использует сохранённые настройки и проверяет актуальную смету и разрешение оплаты.</p>}
      {baseRevision !== (job.revision || 0) && <p role="alert" className="notice error">Версия изменилась в другом окне. Ваш черновик сохранён в форме; загрузите текущие настройки перед новой записью.</p>}
    </>}
    {history?.entries?.map((entry: Config) => <div key={entry.revision} className="story-scene-actions">
      <span>Версия {entry.revision} · {entry.created}</span>
      <button type="button" disabled={busy} onClick={()=>{change(storyConfigOfJob({...job,config:entry.config}));setBaseRevision(history.revision);}}>Взять версию {entry.revision} в черновик</button>
      {entry.snapshot && <a href={`/api/story/jobs/${encodeURIComponent(job.id)}/history/${entry.revision}/snapshot`} download>Архив материалов версии {entry.revision}</a>}
    </div>)}
  </Section></>;
}
