import { useEffect, useState } from "react";
import { api } from "./api";
import type { Config, Job } from "./api";
import { Select } from "./StudioTools";
import { isStoryJob, storyConfigOfJob } from "./storyJobs";

const storageKey = "felinema-autotube-story-source-v1";

export function StorySourcePicker({ episodes, job, onSelect, onLoadConfig }: {
  episodes: Config[]; job?: Job; onSelect: (job: Job | undefined) => void; onLoadConfig: (config: Config) => void;
}) {
  const [selected, setSelected] = useState(() => localStorage.getItem(storageKey) || "");
  const [source, setSource] = useState<Job>();
  const [error, setError] = useState("");
  useEffect(() => {
    if (isStoryJob(job)) setSelected(job.id);
  }, [job?.id]);
  useEffect(() => {
    localStorage.setItem(storageKey, selected);
    setSource(undefined); onSelect(undefined); setError("");
    if (!selected) return;
    let alive = true;
    const controller = new AbortController();
    const update = () => api<Job>(`/jobs/${encodeURIComponent(selected)}`, { signal: controller.signal })
      .then(value => {
        if (!isStoryJob(value)) throw new Error("Выбранное задание не содержит сюжетных сцен Story.");
        if (alive) { setSource(value); onSelect(value); setError(""); }
      }).catch(reason => { if (alive && reason.name !== "AbortError") setError(reason.message); });
    update();
    const timer = setInterval(update, 2000);
    return () => { alive = false; controller.abort(); clearInterval(timer); };
  }, [selected, onSelect]);
  const options: [string, string][] = [["", "Выберите сохранённый выпуск"]];
  for (const episode of episodes.filter(item => item.job_id && ["story", "faceless"].includes(item.format))) {
    if (!options.some(([id]) => id === episode.job_id)) options.push([episode.job_id,
      `${episode.channel} · ${episode.topic || episode.kind} · ${episode.job_id.slice(0, 8)}`]);
  }
  if (selected && !options.some(([id]) => id === selected)) options.push([selected, `${source?.config.title || "Локальная пересборка"} · ${selected.slice(0, 8)}`]);
  return <div className="panel form-card">
    <Select label="Результат AutoTube для редактирования сцен" value={selected} options={options} onChange={setSelected} />
    <p className="microcopy">Выбор сохранится после перезапуска. Карточки относятся к выбранному заданию; текущий черновик меняется только явной командой. Пересборка создаёт отдельный локальный результат и не заменяет выпуск в очереди публикации.</p>
    {error && <p role="alert" className="notice error">{error}</p>}
    <button type="button" disabled={!source} onClick={() => source && onLoadConfig(storyConfigOfJob(source))}>Взять настройки выбранного задания</button>
  </div>;
}
