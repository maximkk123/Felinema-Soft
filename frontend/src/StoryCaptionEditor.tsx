import { useEffect, useState } from "react";
import { api } from "./api";
import type { Config, Job } from "./api";
import { SubtitleCueEditor } from "./SubtitleCueEditor";

export function StoryCaptionEditor({ config, change, job, onError }: {
  config: Config; change: (patch: Config) => void; job?: Job; onError: (message: string) => void;
}) {
  const [loading, setLoading] = useState(false);
  const [audioUrl, setAudioUrl] = useState<string>();
  useEffect(() => setAudioUrl(undefined), [job?.id]);
  const load = async () => {
    if (!job) return;
    setLoading(true);
    try {
      const result = await api(`/story/jobs/${encodeURIComponent(job.id)}/captions`);
      change({ subtitle_cues: result.cues });
      setAudioUrl(result.audio_url);
    } catch (error) { onError((error as Error).message); }
    finally { setLoading(false); }
  };
  return <div>
    <button type="button" disabled={!job || job.mode !== "story" || loading || ["queued", "running"].includes(job.status)} onClick={load}>Загрузить реплики Story из результата</button>
    <p className="microcopy">Редактируются тайминги и разбиение полной озвучки. Текст должен сохранять все озвученные слова; изменение слов самой истории требует правки сценария и переозвучки. Время отсчитывается от начала речи без добавочного хука.</p>
    {config.subtitle_cues != null && <SubtitleCueEditor key={job?.id} cues={config.subtitle_cues}
      onChange={subtitle_cues => change({ subtitle_cues })}
      videoUrl={audioUrl || (job?.mode === "story" ? `/api/jobs/${encodeURIComponent(job.id)}/files/narration.wav` : undefined)} />}
  </div>;
}
