import { useEffect, useRef, useState } from "react";
import { api, post } from "./api";
import type { Config } from "./api";

export function GeminiProjectPolicy({ projectId, rpm, parallel }: { projectId: string; rpm: number; parallel: number }) {
  const [policy, setPolicy] = useState<Config | null>(null);
  const [confirm, setConfirm] = useState(false);
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState("");
  const revision = useRef(0);
  useEffect(() => {
    const token = ++revision.current;
    const controller = new AbortController();
    setPolicy(null); setConfirm(false); setMessage("");
    if (projectId.trim()) api<Config>(`/gemini/project-policy?project_id=${encodeURIComponent(projectId)}`, { signal: controller.signal })
      .then(value => { if (token === revision.current) setPolicy(value); }).catch(error => { if (error.name !== "AbortError" && token === revision.current) setMessage(error.message); });
    return () => { ++revision.current; controller.abort(); };
  }, [projectId]);
  useEffect(() => { setConfirm(false); }, [rpm, parallel]);
  return <>
    {policy?.persisted && <p className="notice">Сохранённый общий предел этого проекта: {policy.effective_requests_per_minute} запросов/мин, одновременно {policy.effective_max_parallel}. Следующий запуск применит {Math.min(rpm, policy.effective_requests_per_minute)} запросов/мин и {Math.min(parallel, policy.effective_max_parallel)} одновременно.</p>}
    <details className="channel-card" data-testid="gemini-project-policy">
    <summary>Общая локальная очередь Google-проекта</summary>
    {policy && <p className="microcopy">{policy.persisted ? `Проект ${projectId}: ${policy.effective_requests_per_minute} запросов/мин, одновременно ${policy.effective_max_parallel}. Версия ${policy.revision}.` : "Общая политика ещё не сохранена."}</p>}
    <p className="microcopy">Новая общая политика: {rpm} запросов/мин, одновременно {parallel}. Она действует для всех ключей и каналов этого проекта. Более низкие пределы отдельного профиля сохраняются. Текущие запросы должны завершиться; история вызовов и ожидание после 429 сохраняются.</p>
    <label><input type="checkbox" checked={confirm} onChange={e => setConfirm(e.target.checked)} />Подтверждаю общий предел всех каналов этого Google-проекта</label>
    <button type="button" disabled={!policy || !confirm || busy} onClick={async () => {
      const token = revision.current;
      setBusy(true); setMessage("");
      try {
        const value = await post("/gemini/project-policy", { project_id: projectId, requests_per_minute: rpm, max_parallel: parallel, expected_revision: policy!.revision, confirm: true });
        if (token !== revision.current) return;
        setPolicy(value);
        setMessage("Общая локальная политика сохранена. Квота Google и платные разрешения не изменены."); setConfirm(false);
      } catch (error) { if (token === revision.current) setMessage((error as Error).message); }
      finally { if (token === revision.current) setBusy(false); }
    }}>Применить общую политику проекта</button>
    <button type="button" disabled={!projectId.trim() || busy} onClick={async () => {
      const token = revision.current;
      setBusy(true); setConfirm(false);
      try {
        const value = await api(`/gemini/project-policy?project_id=${encodeURIComponent(projectId)}`);
        if (token !== revision.current) return;
        setPolicy(value); setMessage("");
      }
      catch (error) { if (token === revision.current) setMessage((error as Error).message); }
      finally { if (token === revision.current) setBusy(false); }
    }}>Перечитать общую политику</button>
    {message && <p role="status">{message}</p>}
  </details></>;
}
