import { useEffect, useState } from "react";
import { api, post } from "./api";
import type { Config } from "./api";

export function NicheResearchPanel({ channelId, language, niche, onChange }: {
  channelId: string; language: string; niche: Config; onChange: (patch: Config) => void;
}) {
  const [query, setQuery] = useState("");
  const region = niche.research_region || "US";
  const [report, setReport] = useState<Config | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let current = true;
    setReport(null); setError("");
    api<{ report: Config | null }>(`/autotube/channels/${channelId}/niche/research`)
      .then(value => { if (current) setReport(value.report); })
      .catch(reason => { if (current) setError(String(reason.message)); });
    return () => { current = false; };
  }, [channelId]);
  async function collect() {
    setBusy(true); setError("");
    try { setReport(await post(`/autotube/channels/${channelId}/niche/research`, { query, region, language: language.split("-")[0].toLowerCase(), max_results: 12 })); }
    catch (reason) { setError(reason instanceof Error ? reason.message : String(reason)); }
    finally { setBusy(false); }
  }
  return <section className="channel-card">
    <h3>Исследование по данным YouTube</h3>
    <p className="muted">Использует подключённый OAuth-канал и его сетевой маршрут. Без темы получает текущую подборку YouTube. До двух read-only запросов; публикация не выполняется.</p>
    <label>Тема для поиска (необязательно)<input value={query} maxLength={200} onChange={e => setQuery(e.target.value)} /></label>
    <label>Регион YouTube<input value={region} maxLength={2} onChange={e => onChange({ research_region: e.target.value.toUpperCase() })} /></label>
    <label>Исследование при автоматическом выборе ниши<select value={niche.research_mode || "off"} onChange={e => onChange({ research_mode: e.target.value })}>
      <option value="off">Выключено · творческая гипотеза без свежих данных</option>
      <option value="youtube">Свежие примеры YouTube перед API-предложением</option>
    </select></label>
    {niche.research_mode === "youtube" && <>
      <label>Обновлять наблюдения через часов<input type="number" min={24} max={168} value={niche.research_refresh_hours || 24} onChange={e => onChange({ research_refresh_hours: Number(e.target.value) })} /></label>
      <p className="muted">Сохраните профиль канала. При первом автоматическом выборе программа получит примеры и передаст их выбранному API-сценаристу. При ошибке OAuth, сети или пустой выборке выбор остановится; действующий курс канала не меняется. После ошибки повтор откладывается на час.</p>
    </>}
    <button className="button subtle" disabled={busy} onClick={collect}>{busy ? "Получение наблюдений…" : "Получить актуальные примеры"}</button>
    {error && <p className="notice error" role="alert">{error}</p>}
    {report && <>
      <p>Наблюдение: {report.observed_at}. Срок хранения: до {report.expires_at}.</p>
      <p className="muted">Счётчик просмотров — исходные данные, не скорость роста или прогноз прибыли. Формат и faceless остаются unknown до анализа самого видео. Производные рейтинги YouTube отключены.</p>
      <ul>{(report.items || []).map((item: Config) => <li key={item.video_id}>
        <a href={item.url} target="_blank" rel="noreferrer">{item.title}</a>
        {" · "}{item.statistics?.viewCount ?? "неизвестно"} просмотров · опубликовано {item.published_at || "неизвестно"}
      </li>)}</ul>
      <p className="muted">Последнее актуальное наблюдение передаётся следующему API-предложению ниши. Локальный подбор показывает только творческую гипотезу. Факты и творческие предположения сохраняются отдельно.</p>
    </>}
  </section>;
}
