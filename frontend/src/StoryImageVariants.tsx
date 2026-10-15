import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import type { Asset, Config } from "./api";

const money = (value: number) => `$${Number(value).toFixed(4)}`;

export function StoryImageVariants({ jobId, jobStatus, scene, onSelect, disabled = false }: {
  jobId: string; jobStatus?: string; scene: Config; onSelect: (asset: Asset) => void; disabled?: boolean;
}) {
  const [count, setCount] = useState(2);
  const [report, setReport] = useState<Config | null>(null);
  const [error, setError] = useState("");
  const [approved, setApproved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [cancelNotice, setCancelNotice] = useState("");
  const [recovering, setRecovering] = useState<string | null>(null);
  const batchId = useRef<string | null>(null);
  const sequence = useRef(0);
  const route = `/story/jobs/${encodeURIComponent(jobId)}/scenes/${encodeURIComponent(scene.block_id)}/image-variants`;
  useEffect(() => {
    const current = ++sequence.current;
    const controller = new AbortController();
    setReport(null); setError(""); setCancelNotice(""); setRecovering(null); setApproved(false); setBusy(false); batchId.current = null;
    api(`${route}?count=${count}`, { signal: controller.signal })
      .then(value => { if (sequence.current === current) setReport(value); })
      .catch(error => { if (error.name !== "AbortError" && sequence.current === current) setError(error.message); });
    return () => { controller.abort(); sequence.current++; };
  }, [route, count, scene.image?.cache_key, scene.image?.sha256, jobStatus]);
  useEffect(() => { if (disabled) setApproved(false); }, [disabled]);
  const quote = report?.quote;
  const paid = ["fal", "openai"].includes(quote?.provider);
  const blocked = ["queued", "running", "paused", "pausing"].includes(jobStatus || "") || quote?.errors?.length || report?.batches?.some((batch: Config) => ["generating", "outcome_unknown"].includes(batch.status));
  const generate = async () => {
    if (!report || busy) return;
    const current = sequence.current;
    batchId.current ||= crypto.randomUUID();
    setBusy(true); setError(""); setCancelNotice("");
    try {
      const batch = await api(route, { method: "POST", body: JSON.stringify({ batch_id: batchId.current, count,
        expected_image_identity: report.source_image_identity, paid_approved: approved }) });
      if (sequence.current !== current) return;
      setReport((previous: Config | null) => previous ? { ...previous, batches: [...previous.batches.filter((item: Config) => item.batch_id !== batch.batch_id), batch] } : previous);
      setApproved(false);
      if (["ready", "partial", "failed", "cancelled"].includes(batch.status)) batchId.current = null;
      if (batch.error) setError(batch.error);
    } catch (error: any) {
      if (sequence.current === current) setError(`${error.message} Повторное нажатие проверяет ту же партию; её ID сохранён.`);
    } finally {
      if (sequence.current === current) setBusy(false);
    }
  };
  const cancel = async () => {
    const id = batchId.current;
    if (!id) return;
    const current = sequence.current;
    try {
      const result = await api(`${route}/${encodeURIComponent(id)}/cancel`, { method: "POST" });
      if (sequence.current === current) setCancelNotice(result.message);
    } catch (error: any) {
      if (sequence.current === current) setError(error.message);
    }
  };
  const recover = async (id: string) => {
    const current = sequence.current;
    setRecovering(id); setError("");
    try {
      const batch = await api(`${route}/${encodeURIComponent(id)}/recover`, { method: "POST" });
      if (sequence.current === current) setReport((previous: Config | null) => previous ? { ...previous, batches: previous.batches.map((item: Config) => item.batch_id === id ? batch : item) } : previous);
    } catch (error: any) {
      if (sequence.current === current) setError(error.message);
    } finally {
      if (sequence.current === current) setRecovering(null);
    }
  };
  return <details className="story-image-variants">
    <summary>Варианты картинки: {scene.heading || scene.block_id}</summary>
    <p className="microcopy">Генерируются по сохранённому промпту этой сцены. Один вариант — один запрос; озвучка и другие сцены сохраняются. Выбор готовой картинки не обращается к API. Оживление выбранной картинки может потребовать отдельного запуска.</p>
    {disabled && <p className="microcopy">Промпт или текст изменён. Сначала создайте результат текущей версии, затем закажите варианты по нему.</p>}
    {["paused", "pausing"].includes(jobStatus || "") && <p className="microcopy">Во время паузы можно выбрать сохранённую картинку; новая партия доступна после завершения рендера.</p>}
    <label>Количество вариантов <select aria-label={`Количество вариантов: ${scene.block_id}`} value={count} disabled={busy} onChange={event => setCount(Number(event.target.value))}>
      {[1, 2, 3, 4].map(value => <option key={value} value={value}>{value}</option>)}
    </select></label>
    {quote?.batch_allowance_usd != null && <p className="microcopy">{quote.provider === "demo" ? "Локальные рисованные демо-изображения, без AI API" : `${quote.model} · ${quote.width} × ${quote.height} · ${quote.reference_count} референсов`} · резерв партии {money(quote.batch_allowance_usd)}. Это оценка, не счёт провайдера. Бюджет выпуска включает прежние расходы.</p>}
    {quote?.errors?.map((text: string) => <p className="microcopy" key={text}>{text}</p>)}
    {paid && <label className="check"><input type="checkbox" checked={approved} disabled={busy || disabled || !!blocked || !quote} onChange={event => setApproved(event.target.checked)} />Разрешаю отдельный расход на эту партию вариантов</label>}
    <button type="button" disabled={busy || disabled || !quote || !!blocked || (paid && !approved)} onClick={generate}>{busy ? "Создаются варианты…" : "Создать варианты этой сцены"}</button>
    {busy && <button type="button" onClick={cancel} disabled={!!cancelNotice}>Остановить оставшиеся варианты</button>}
    {cancelNotice && <p role="status" className="microcopy">{cancelNotice}</p>}
    {error && <p role="alert" className="notice error">{error}</p>}
    {report?.batches?.map((batch: Config) => <div key={batch.batch_id} className="story-variant-batch" aria-label={`Партия ${batch.batch_id}`}>
      <p className="microcopy">Партия {batch.batch_id.slice(0, 8)} · {batch.status === "ready" ? "Готово" : batch.status === "outcome_unknown" ? "Исход запроса не подтверждён; повторная оплата остановлена" : batch.status === "generating" ? "Запрос начат; обновите страницу для проверки сохранённых результатов" : batch.status === "cancelled" ? "Оставшиеся варианты остановлены; принятый запрос может быть оплачен" : "Готова часть вариантов или есть ошибка"}</p>
      {batch.status !== "ready" && <><button type="button" disabled={busy || !!recovering} onClick={() => recover(batch.batch_id)}>{recovering === batch.batch_id ? "Проверяются файлы…" : "Восстановить только сохранённые варианты"}</button><p className="microcopy">Проверяет готовые изображения и сохранённые ответы. Новых запросов к провайдеру не отправляет.</p></>}
      {batch.variants.map((variant: Config) => <div key={variant.index} className="story-variant-card">
        {variant.asset ? <><a href={variant.asset.url} target="_blank" rel="noreferrer"><img src={variant.asset.url} alt={`Вариант ${variant.index + 1}: ${scene.heading || scene.block_id}`} loading="lazy" style={{ maxWidth: "100%", width: 280, maxHeight: 240, objectFit: "contain" }} /></a>
          <button type="button" disabled={disabled} onClick={() => onSelect(variant.asset)}>Выбрать вариант {variant.index + 1}</button></> : <p className="microcopy">Вариант {variant.index + 1}: {variant.error || "Ожидается сохранённый результат"}</p>}
      </div>)}
    </div>)}
  </details>;
}
