import { useEffect, useState } from "react";
import { api } from "./api";
import type { Config } from "./api";

const labels: Record<string, string> = {
  preparing: "Подготовка начата; завершение пока не подтверждено",
  failed: "Подготовка завершилась ошибкой",
  response_available: "Ответ подготовлен; состояние версии показано ниже",
  candidate_saved: "Версия курса сохранена",
  outcome_unknown: "Исход отправки неизвестен — нужна сверка",
  historical_provider_operation: "Сохранённая операция провайдера",
  reserved: "Резерв до отправки", submitting: "Отправка без подтверждённого исхода",
  submitted: "Принято провайдером", running: "Обрабатывается", succeeded: "Ответ получен",
  downloaded: "Результат сохранён", failed_confirmed: "Отказ подтверждён", cancelled: "Отменено",
};
const money = (value: number) => `$${Number(value).toFixed(4)}`;

export function CourseSetupCosts({ channelId, busy }: { channelId: string; busy: boolean }) {
  const [value, setValue] = useState<Config | null>(null), [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let alive = true;
    setValue(null); setError("");
    if (!busy) api<Config>(`/autotube/channels/${channelId}/course/setup-costs`)
      .then(result => { if (alive) setValue(result); })
      .catch(reason => { if (alive) setError(String(reason.message)); });
    return () => { alive = false; };
  }, [channelId, busy, revision]);
  return <section className="channel-card" aria-label="Расходы настройки курса">
    <h3>Подбор курса: расходы и статус</h3>
    <p className="microcopy">За все сохранённые периоды этого канала. Отказ от кандидата сохраняет расходы. Просмотр и обновление статуса не запускают модель.</p>
    <button className="button subtle" disabled={busy} onClick={() => setRevision(previous => previous + 1)}>Обновить расходы подбора</button>
    {error && <p role="alert">{error}</p>}
    {value && <>
      <p>Подтверждённая сумма в журнале провайдера: {value.provider_confirmed_spend_usd == null ? "не получена" : money(value.provider_confirmed_spend_usd)}.</p>
      {value.provider_operation_count > 0 && <p>Неподтверждённые оценки и резервы провайдера: {money(value.provider_unconfirmed_estimate_usd)} · операций {value.provider_operation_count}.</p>}
      {value.provider_receipt_absent && <p>Записей провайдера нет. Это само по себе не подтверждает нулевую стоимость внешнего запроса.</p>}
      <p>Внутренний резерв AutoTube: {money(value.workflow_reservation_usd)}. Это отдельная запись того же планирования; она не прибавляется к суммам провайдера.</p>
      {value.local_rule_versions.length > 0 && <p>Локальные правила: {value.local_rule_versions.length} сохранённых предложений · $0 внешних API.</p>}
      {value.unknown_operation_ids.length > 0 && <p role="status" className="notice error">Есть неизвестный исход запроса. Резерв сохранён; автоматический повтор не выполняется. Сверьте историю выбранного провайдера.</p>}
      {value.groups.map((group: Config) => <details key={group.job_id}>
        <summary>{labels[group.status] || group.status}{group.attempt ? ` · ${group.attempt.provider} / ${group.attempt.model}` : ""}</summary>
        {group.attempt?.error && <p>{group.attempt.error}</p>}
        {group.known_local_only && <p>Подтверждённый локальный путь · $0 внешних API.</p>}
        <p>{group.versions.length ? group.versions.map((version: Config) => `Версия ${version.version}: ${version.state}`).join("; ") : "Сохранённой версии для этой операции нет; её расходы и статус остаются в журнале."}</p>
        {group.operations.map((operation: Config) => <p key={operation.operation_id}>{operation.provider} / {operation.model} · {labels[operation.status] || operation.status} · резерв {money(operation.reserved_estimate_usd)} · подтверждено {operation.confirmed_spend_usd == null ? "неизвестно" : money(operation.confirmed_spend_usd)}</p>)}
        <code style={{ overflowWrap: "anywhere" }}>{group.job_id}</code>
      </details>)}
    </>}
  </section>;
}
