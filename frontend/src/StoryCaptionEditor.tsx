import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import type { Config, Job } from "./api";
import { SubtitleCueEditor } from "./SubtitleCueEditor";
import { isStoryJob } from "./storyJobs";

export function StoryCaptionEditor({ config, change, job, onError }: {
  config: Config; change: (patch: Config) => void; job?: Job; onError: (message: string) => void;
}) {
  const [loading, setLoading] = useState(false);
  const [audioUrl, setAudioUrl] = useState<string>();
  const [display, setDisplay] = useState<Config>();
  const latest = useRef({ change, jobId: job?.id });
  latest.current = { change, jobId: job?.id };
  const request = useRef(0);
  useEffect(() => {
    ++request.current; setLoading(false); setAudioUrl(undefined); setDisplay(undefined);
    return () => { ++request.current; };
  }, [job?.id]);
  const load = async () => {
    if (!job) return;
    const token = ++request.current;
    setLoading(true);
    try {
      const result = await api(`/story/jobs/${encodeURIComponent(job.id)}/captions`);
      if (token !== request.current || latest.current.jobId !== job.id) return;
      // Nested workspaces merge this patch into their current Story settings.
      // An older callback captured before the request can restore stale fields.
      latest.current.change({ subtitle_cues: result.cues });
      setAudioUrl(result.audio_url);
      setDisplay(result);
    } catch (error) { if (token === request.current) onError((error as Error).message); }
    finally { if (token === request.current) setLoading(false); }
  };
  return <div>
    <button type="button" disabled={!isStoryJob(job) || loading || ["queued", "running"].includes(job.status)} onClick={load}>Загрузить реплики Story из результата</button>
    <p className="microcopy">Тайминги озвучки: редактируются время и разбиение полной речи. Текст должен сохранять все озвученные слова; изменение слов самой истории требует правки сценария и переозвучки. Время отсчитывается от начала речи без добавочного хука. Перевод субтитров меняется отдельно в «Варианты перевода субтитров»; после разбиения реплик проверьте привязки перевода.</p>
    {display?.languages?.subtitle_language !== display?.languages?.voice_locale && display?.display_cues && <details><summary>Отображаемый перевод субтитров · {display.languages.subtitle_language}</summary>
      <p className="microcopy">Только просмотр. Редактор ниже сохраняет слова озвучки ({display.languages.voice_locale}); перевод не подменяет её разметку.</p>
      {display.display_cues.map((cue:Config,index:number)=><p key={index}>{Number(cue.start).toFixed(2)}–{Number(cue.end).toFixed(2)} · {cue.text}</p>)}
    </details>}
    {config.subtitle_cues != null && <SubtitleCueEditor key={job?.id} cues={config.subtitle_cues}
      onChange={subtitle_cues => change({ subtitle_cues })}
      videoUrl={audioUrl || (isStoryJob(job) ? `/api/jobs/${encodeURIComponent(job.id)}/files/narration.wav` : undefined)} />}
  </div>;
}
