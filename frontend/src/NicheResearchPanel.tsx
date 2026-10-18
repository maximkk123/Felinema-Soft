import { useEffect, useRef, useState } from "react";
import { api, post } from "./api";
import type { Config } from "./api";

export function NicheResearchPanel({ channelId, language, niche, onChange, onConnect }: {
  channelId: string; language: string; niche: Config; onChange: (patch: Config) => void;
  onConnect: () => void;
}) {
  const [query, setQuery] = useState("");
  const region = niche.research_region || "US";
  const [report, setReport] = useState<Config | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [run, setRun] = useState<Config | null>(null);
  const [pendingId, setPendingId] = useState<string | null>(null);
  const [uncertain, setUncertain] = useState<Config | null>(null);
  const dataEpoch = useRef(0);
  const cancellation = useRef(new Map<string, Promise<void>>());
  const currentChannel = useRef(channelId);
  currentChannel.current = channelId;
  const scope = niche.research_scope || "sample";
  useEffect(() => {
    let current = true;
    const epoch = ++dataEpoch.current;
    setReport(null); setError(""); setRun(null); setBusy(false); setPendingId(null);
    try { setUncertain(JSON.parse(sessionStorage.getItem(`niche-attempt:${channelId}`) || "null")); }
    catch { setUncertain(null); }
    api<{ report: Config | null }>(`/autotube/channels/${channelId}/niche/research`)
      .then(value => { if (current && dataEpoch.current === epoch) setReport(value.report); })
      .catch(reason => { if (current && dataEpoch.current === epoch) setError(String(reason.message)); });
    api<{ run: Config | null }>(`/autotube/channels/${channelId}/niche/discovery`)
      .then(value => { if (current && dataEpoch.current === epoch) setRun(value.run); })
      .catch(reason => { if (current && dataEpoch.current === epoch) setError(String(reason.message)); });
    return () => { current = false; };
  }, [channelId]);
  useEffect(() => {
    if (!busy || !pendingId) return;
    let current = true;
    const timer = setInterval(() => {
      const epoch = dataEpoch.current;
      api<{ run: Config | null }>(`/autotube/channels/${channelId}/niche/discovery`)
        .then(value => { if (current && dataEpoch.current === epoch && value.run?.id === pendingId) setRun(value.run); })
        .catch(() => {}); // The initiating request reports the actionable error.
    }, 750);
    return () => { current = false; clearInterval(timer); };
  }, [busy, pendingId, channelId]);
  async function collect() {
    const requestedChannel = channelId;
    const epoch = ++dataEpoch.current;
    setBusy(true); setError("");
    try {
      const value = await post<Config>(`/autotube/channels/${channelId}/niche/research`, { query, region, language: language.split("-")[0].toLowerCase(), max_results: 12 });
      if (currentChannel.current === requestedChannel && dataEpoch.current === epoch) setReport(value);
    }
    catch (reason) { if (currentChannel.current === requestedChannel) setError(reason instanceof Error ? reason.message : String(reason)); }
    finally { if (currentChannel.current === requestedChannel) setBusy(false); }
  }
  async function discover(resume = false) {
    const requestedChannel = channelId;
    const previous = resume ? uncertain || run : null;
    const id = previous?.id || crypto.randomUUID();
    const options = previous?.options || { region, language: language.split("-")[0].toLowerCase(), max_queries: niche.research_max_queries ?? 2, max_quota_units: niche.research_max_quota_units ?? 203, max_results: 12 };
    const { version: _version, ...requestOptions } = options;
    ++dataEpoch.current;
    const attempt = { id, options: requestOptions };
    sessionStorage.setItem(`niche-attempt:${channelId}`, JSON.stringify(attempt));
    setUncertain(null);
    setBusy(true); setPendingId(id); setError("");
    const applyResult = (value: Config) => {
      if (currentChannel.current !== requestedChannel || value.id !== id) return;
      ++dataEpoch.current; // Invalidate older poll responses as well as initial reads.
      setRun(value); setReport(value.report);
      if (value.status !== "running") {
        sessionStorage.removeItem(`niche-attempt:${requestedChannel}`); setUncertain(null);
      }
    };
    try {
      let value = await post<Config>(`/autotube/channels/${channelId}/niche/discovery`, { ...requestOptions, request_id: id });
      const cancelTask = cancellation.current.get(id);
      if (cancelTask) {
        await cancelTask;
        const latest = await api<{ run: Config | null }>(`/autotube/channels/${channelId}/niche/discovery`);
        if (latest.run && latest.run.id === id) value = latest.run;
      }
      applyResult(value);
    } catch (reason) {
      if (currentChannel.current === requestedChannel) {
        ++dataEpoch.current;
        setError(reason instanceof Error ? reason.message : String(reason)); setUncertain(attempt);
        // The server may have committed before the response was lost. A failed
        // read retains the exact UUID/options for an idempotent explicit retry.
        try {
          const latest = await api<{ run: Config | null }>(`/autotube/channels/${channelId}/niche/discovery`);
          if (latest.run && latest.run.id === id) applyResult(latest.run);
        } catch { /* Keep the attempted identity; never allocate another here. */ }
      }
    } finally {
      if (currentChannel.current === requestedChannel) { setBusy(false); setPendingId(null); }
    }
  }
  async function cancel() {
    if (!run) return;
    const requestedChannel = channelId;
    const id = run.id;
    ++dataEpoch.current;
    const task = (async () => {
      try {
        await post(`/autotube/channels/${channelId}/niche/discovery/${id}/cancel`, {});
        if (currentChannel.current !== requestedChannel) return;
        setRun(previous => previous?.id === id ? { ...previous, cancelled: true } : previous);
        const latest = await api<{ run: Config | null }>(`/autotube/channels/${channelId}/niche/discovery`);
        if (currentChannel.current === requestedChannel && latest.run && latest.run.id === id) {
          ++dataEpoch.current; setRun(latest.run); setReport(latest.run.report);
        }
      } catch (reason) {
        if (currentChannel.current === requestedChannel) setError(reason instanceof Error ? reason.message : String(reason));
      }
    })();
    cancellation.current.set(id, task);
    await task;
  }
  return <section className="channel-card">
    <h3>Исследование по данным YouTube</h3>
    <p className="muted">Использует подключённый OAuth-канал и его сетевой маршрут. Открытие показывает сохранённые наблюдения.</p>
    <button className="text-button" onClick={onConnect}>Настроить подключение YouTube для исследования</button>
    <p className="microcopy">Для рекомендации по наблюдениям: подключите свой канал, получите примеры или исследуйте темы, затем выберите исполнителя «Модель редактора» и нажмите «Предложить нишу и стиль». Получение данных и предложение — отдельные действия.</p>
    <label>Глубина исследования<select value={scope} onChange={e => onChange({ research_scope: e.target.value })}>
      <option value="sample">Текущая подборка · до двух запросов</option>
      <option value="discovery">Самостоятельный поиск тем · ограниченные ветки</option>
    </select></label>
    {scope === "sample" && <label>Тема для поиска (необязательно)<input value={query} maxLength={200} onChange={e => setQuery(e.target.value)} /></label>}
    <label>Регион YouTube<input value={region} maxLength={2} onChange={e => onChange({ research_region: e.target.value.toUpperCase() })} /></label>
    {scope === "discovery" && <>
      <label>Максимум поисковых гипотез<input type="number" min={1} max={4} value={niche.research_max_queries ?? 2} onChange={e => onChange({ research_max_queries: Number(e.target.value) })} /></label>
      <label>Предел единиц квоты YouTube<input type="number" min={102} max={405} value={niche.research_max_quota_units ?? 203} onChange={e => onChange({ research_max_quota_units: Number(e.target.value) })} /></label>
      <p className="muted">Программа получает текущую подборку, строит поисковые гипотезы из её названий и уточняет их в пределах квоты. Поиск стоит 100 единиц квоты, получение сведений — 1. Это ресурс YouTube API, а не денежная цена. Повтор использует сохранённые ответы; неинформативные ветки останавливаются.</p>
    </>}
    <label>Исследование при автоматическом выборе ниши<select value={niche.research_mode || "off"} onChange={e => onChange({ research_mode: e.target.value })}>
      <option value="off">Автообновление выключено · сохранённые данные доступны</option>
      <option value="youtube">Свежие примеры YouTube перед API-предложением</option>
    </select></label>
    <p className="microcopy">Выключение автообновления не удаляет полученные вами наблюдения: подходящий сохранённый отчёт передаётся модели. При выключенном автообновлении и отсутствии отчёта модель работает только по брифу; локальные шаблоны отчёты не используют.</p>
    {niche.research_mode === "youtube" && <>
      <label>Обновлять наблюдения через часов<input type="number" min={24} max={168} value={niche.research_refresh_hours || 24} onChange={e => onChange({ research_refresh_hours: Number(e.target.value) })} /></label>
      <p className="muted">Сохраните профиль канала. При первом автоматическом выборе программа получит примеры и передаст их выбранному API-сценаристу. При ошибке OAuth, сети или пустой выборке выбор остановится; действующий курс канала не меняется. После ошибки повтор откладывается на час.</p>
    </>}
    {scope === "sample"
      ? <button className="button subtle" disabled={busy} onClick={collect}>{busy ? "Получение наблюдений…" : "Получить актуальные примеры"}</button>
      : <button className="button subtle" disabled={busy || !!uncertain || run?.status === "running"} onClick={() => discover(false)}>{busy ? "Исследование тем…" : "Исследовать темы самостоятельно"}</button>}
    {(run?.status === "running" || uncertain) && !busy && <button className="button subtle" onClick={() => discover(true)}>Продолжить сохранённый поиск</button>}
    {uncertain && <p className="notice">Ответ не подтверждён. Продолжение использует тот же запрос и сохранённые пределы квоты.</p>}
    {run?.status === "running" && !run.cancelled && <button className="button subtle" onClick={cancel}>Остановить поиск</button>}
    {run && <p>Поиск: {run.status}. Зарезервировано {run.reserved_quota_units} из {run.options.max_quota_units} единиц квоты. {run.cancelled && "Отмена сохранена; текущий запрос может завершиться."}</p>}
    {error && <p className="notice error" role="alert">{error}</p>}
    {report && <>
      <p>Наблюдение: {report.observed_at}. Регион: {report.region}. Язык запроса: {report.language}. Срок хранения: до {report.expires_at}.</p>
      <p className="muted">Счётчик просмотров — исходные данные, не скорость роста или прогноз прибыли. Формат и faceless остаются unknown до анализа самого видео. Производные рейтинги YouTube отключены.</p>
      {report.diagnostic && <p className="notice">{report.diagnostic}</p>}
      {(report.evidence_cards || []).map((card: Config) => <article className="channel-card" key={card.id} data-research-card={card.id}>
        <h4>Тематическая гипотеза: {card.topic_hypothesis}</h4>
        <p>{card.video_ids.length} наблюдений, {card.channel_ids.length} разных ID каналов. Данные получены {card.observed_at}.</p>
        <p className="muted">Общая аудитория, faceless и конкуренция ещё не подтверждены просмотром. Возможная новая подача: самостоятельная озвученная история с оригинальными иллюстрациями. Перед выбором курса проверяются её требования к производству.</p>
        <p>Проверка текущего производства: {card.production_feasibility?.status || "ожидает проверки"}.</p>
        {(card.production_feasibility?.reasons || []).map((reason: string) => <p className="notice" key={reason}>{reason}</p>)}
        <ul>{card.video_ids.map((id: string) => <li key={id}><a href={`https://www.youtube.com/watch?v=${id}`} target="_blank" rel="noreferrer">{(report.items || []).find((item: Config) => item.video_id === id)?.title || id}</a></li>)}</ul>
      </article>)}
      <ul>{(report.items || []).map((item: Config) => <li key={item.video_id}>
        <a href={item.url} target="_blank" rel="noreferrer">{item.title}</a>
        {" · "}{item.statistics?.viewCount ?? "неизвестно"} просмотров · опубликовано {item.published_at || "неизвестно"}
      </li>)}</ul>
      <p className="muted">Последнее актуальное наблюдение передаётся следующему API-предложению ниши. Локальный подбор показывает только творческую гипотезу. Факты и творческие предположения сохраняются отдельно.</p>
    </>}
  </section>;
}
