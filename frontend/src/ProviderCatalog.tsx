import { useEffect, useState } from "react";
import { api, post, put } from "./api";
import type { Config } from "./api";
import { Field, NumberField, Toggle } from "./StudioTools";

export function ProviderCatalog() {
  const [services, setServices] = useState<Config[]>([]);
  const [editing, setEditing] = useState<Config | null>(null);
  const [error, setError] = useState("");
  const [report, setReport] = useState<Config | null>(null);
  const [busy, setBusy] = useState(false);
  const refresh = async () =>
    setServices(await api<Config[]>("/provider-services"));
  useEffect(() => {
    refresh().catch((e) => setError(e.message));
  }, []);
  return (
    <section className="provider-directory">
      <h3>Провайдеры, подключения и тарифы</h3>
      <p className="microcopy">
        API-ключ — средство доступа. Цена зависит от модели и объёма операций;
        подписка на чат не означает оплаченный API. Подтверждённые и неизвестные
        ставки показаны отдельно.
      </p>
      {services.map((s) => (
        <article className="panel provider-service" key={s.provider}>
          <div className="inline-actions">
            <h4>{s.name}</h4>
            <span className="badge">
              {s.authentication === "oauth"
                ? "OAuth"
                : s.authentication === "none"
                  ? "Без ключа"
                  : s.configured
                    ? "Ключ настроен"
                    : "Нужен ключ"}
            </span>
          </div>
          <div className="provider-links">
            {[
              ["signup", "Создать аккаунт"],
              ["keys", "Получить ключ"],
              ["billing", "Баланс / подписка"],
              ["pricing", "Официальные цены"],
              ["docs", "Документация"],
            ].map(
              ([key, label]) =>
                s[key] && (
                  <a key={key} href={s[key]} target="_blank" rel="noreferrer">
                    {label} ↗
                  </a>
                ),
            )}
          </div>
          {s.models?.map((m: Config) => (
            <div className="model-tariff-row" key={m.id}>
              <div>
                <strong>{m.name}</strong>
                <small>
                  {m.role} · {m.id}
                </small>
                <small>
                  {m.pricing_verified
                    ? "Ставка подтверждена"
                    : "Ставка требует проверки"}{" "}
                  ·{" "}
                  {m.pricing_checked_at ||
                    m.checked_at ||
                    m.price_checked_at ||
                    "дата не подтверждена"}
                </small>
              </div>
              <div>
                <strong>
                  {m.price?.usd == null ? "Неизвестно" : `$${m.price.usd}`}
                </strong>
                <small>/{m.price?.unit || "неизвестная единица"}</small>
              </div>
              <button
                className="text-button"
                onClick={() =>
                  setEditing({
                    id: m.id,
                    usd: m.price?.usd || 0,
                    ...(m.price_4k_usd != null
                      ? { usd_4k: m.price_4k_usd }
                      : {}),
                    unit: m.price?.unit || "image",
                    source: m.source || "",
                    checked_at: new Date().toISOString().slice(0, 10),
                    reviewed: false,
                    note: "Пользовательская оценка",
                  })
                }
              >
                Уточнить ставку
              </button>
            </div>
          ))}
          {["fal", "openai", "elevenlabs"].includes(s.provider) && (
            <button
              className="text-button"
              disabled={busy}
              onClick={async () => {
                setBusy(true);
                try {
                  setReport(
                    await post("/provider-prices/refresh", {
                      provider: s.provider,
                    }),
                  );
                  await refresh();
                } catch (e) {
                  setError((e as Error).message);
                } finally {
                  setBusy(false);
                }
              }}
            >
              Проверить официальный источник
            </button>
          )}
        </article>
      ))}
      {editing && (
        <div className="tariff-edit panel">
          <h4>Тариф модели {editing.id}</h4>
          <div className="fields-row">
            <NumberField
              label="Ставка, USD"
              value={editing.usd}
              min={0}
              step={0.0001}
              onChange={(v) => setEditing({ ...editing, usd: v })}
            />
            <Field label="Единица тарифа">
              <input
                value={editing.unit}
                onChange={(e) =>
                  setEditing({ ...editing, unit: e.target.value })
                }
              />
            </Field>
          </div>
          {editing.usd_4k != null && (
            <NumberField
              label="Ставка изображения 4K, USD"
              value={editing.usd_4k}
              min={0}
              step={0.0001}
              onChange={(v) => setEditing({ ...editing, usd_4k: v })}
            />
          )}
          <Field label="Официальный источник тарифа">
            <input
              value={editing.source}
              onChange={(e) =>
                setEditing({ ...editing, source: e.target.value })
              }
            />
          </Field>
          <Field label="Дата проверки тарифа">
            <input
              type="date"
              value={editing.checked_at}
              onChange={(e) =>
                setEditing({ ...editing, checked_at: e.target.value })
              }
            />
          </Field>
          <Toggle
            label="Я проверил ставку и единицу оплаты"
            value={editing.reviewed}
            onChange={(v) => setEditing({ ...editing, reviewed: v })}
          />
          <div className="inline-actions">
            <button
              className="button primary"
              disabled={!editing.reviewed || busy}
              onClick={async () => {
                setBusy(true);
                try {
                  const { id, ...payload } = editing;
                  await put(`/provider-tariffs/${id}`, payload);
                  setEditing(null);
                  await refresh();
                } catch (e) {
                  setError((e as Error).message);
                } finally {
                  setBusy(false);
                }
              }}
            >
              Сохранить версию тарифа
            </button>
            <button className="button subtle" onClick={() => setEditing(null)}>
              Отмена
            </button>
          </div>
        </div>
      )}
      {report && (
        <details open>
          <summary>Результат проверки источника</summary>
          <pre className="json-readout">{JSON.stringify(report, null, 2)}</pre>
        </details>
      )}
      {error && (
        <p role="alert" className="notice error">
          {error}
        </p>
      )}
    </section>
  );
}
