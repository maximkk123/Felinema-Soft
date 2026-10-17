import { useEffect, useState } from "react";
import { post } from "./api";
import type { Asset, Config, Job } from "./api";
import { Toggle } from "./StudioTools";

export function CourseCandidatePreview({ channelId, candidate, assets, config, busy, action, onJob }: {
  channelId: string; candidate: Config; assets: Asset[]; config: Config; busy: boolean;
  action: (fn: () => Promise<void>, persist?: boolean) => Promise<void>; onJob: (job: Job) => void;
}) {
  const [quote, setQuote] = useState<Config | null>(null);
  const [approved, setApproved] = useState(false);
  useEffect(() => { setQuote(null); setApproved(false); }, [candidate.id, candidate.version, config]);
  const body = { candidate_id: candidate.id, version: candidate.version };
  const references = (candidate.evidence?.references || []).filter((item: Config) => item.asset_id);
  return <section aria-label="Образец сохранённой версии курса">
    <h4>Референсы этой версии</h4>
    {references.length ? references.map((item: Config) => {
      const asset = assets.find(value => value.id === item.asset_id);
      const exact = asset && asset.hash === item.observed?.hash;
      return <figure key={item.asset_id}>
        {exact && asset.category === "image" && <img src={asset.url} alt={`Референс курса: ${asset.name}`} loading="lazy" style={{ maxWidth: "100%", maxHeight: 180 }} />}
        {exact && asset.category === "video" && <video src={asset.url} controls preload="metadata" style={{ maxWidth: "100%", maxHeight: 180 }} />}
        <figcaption>{asset?.name || item.asset_id}{!exact && " · исходный материал недоступен или изменён"}</figcaption>
        <details><summary>Сохранённый SHA-256</summary><code style={{ overflowWrap: "anywhere" }}>{item.observed?.hash || "Не записан"}</code></details>
      </figure>;
    }) : <p>Референсы к этой версии не прикреплены. Описание и палитра выше — творческое предложение.</p>}
    <h4>Смета короткого теста · версия {candidate.version}</h4>
    <p className="microcopy">До 4 сцен и целевая длительность до 30 секунд; полная озвучка может увеличить длительность. Используется сохранённый профиль производства и именно этот кандидат. Готовый сценарий сохраняется. Новые изображения создаются только выбранным исполнителем при наличии ресурсов и разрешения.</p>
    <button className="button subtle" disabled={busy} onClick={() => action(async () => {
      setApproved(false); setQuote(null);
      setQuote(await post(`/autotube/channels/${channelId}/course/test-estimate`, body));
    })}>Рассчитать образец этой версии</button>
    {quote && <div role="status">
      <p>Версия {quote.candidate_version} · ${Number(quote.estimated_usd).toFixed(3)} API · {quote.within_budget ? "в пределах бюджета" : "профиль или бюджет требует изменения"}.</p>
      <p>Готовность: {quote.readiness.admissible ? "можно запустить явный тест" : "есть ограничения"}.</p>
      {[...new Set<string>([...(quote.readiness.reasons || []), ...(quote.readiness.unknowns || []), ...(quote.readiness_errors || [])])].map(reason => <p key={reason}>{reason}</p>)}
      <p className="microcopy">Собственные изображения и локальная процедурная проба проверяют сборку, но не доказывают качество будущей AI-генерации. Курс остаётся предложением; публикация и планировщик не включаются.</p>
      {quote.requires_paid_approval && <Toggle label={`Разрешаю образец этой версии на $${Number(quote.estimated_usd).toFixed(3)} API`} value={approved} onChange={setApproved} />}
      <button className="button primary" disabled={busy || !quote.within_budget || !quote.readiness.admissible || (quote.requires_paid_approval && !approved)} onClick={() => action(async () => {
        onJob(await post<Job>(`/autotube/channels/${channelId}/course/test`, { ...body, quote_sha256: quote.quote_sha256, approved_cost_usd: approved ? quote.estimated_usd : null }));
      })}>Создать образец этой версии</button>
    </div>}
  </section>;
}
