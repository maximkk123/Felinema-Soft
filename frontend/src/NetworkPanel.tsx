import { useEffect, useState } from "react";
import { api, post, put } from "./api";
import type { Config } from "./api";
import { Field, NumberField, Select } from "./StudioTools";

export function NetworkPanel({
  channel,
  onChange,
}: {
  channel: Config;
  onChange: (patch: Config) => void;
}) {
  const [profiles, setProfiles] = useState<Config[]>([]);
  const [editing, setEditing] = useState(false);
  const [draft, setDraft] = useState<Config>({
    label: "Мой прокси",
    mode: "proxy",
    scheme: "http",
    host: "",
    port: 8080,
    username: "",
    password: "",
    required: true,
    dns: "remote",
    scope: "publishing",
    monthly_cost_usd: 0,
    billing_account_id: "",
    traffic_gb_per_video: null,
    traffic_usd_per_gb: null,
    traffic_limit_gb: 0,
    expires_at: "",
  });
  const [error, setError] = useState("");
  const [result, setResult] = useState<Config | null>(null);
  const [busy, setBusy] = useState(false);
  const refresh = async () => {
    const r = await api<Config>("/network-profiles");
    setProfiles(r.profiles || []);
  };
  useEffect(() => {
    refresh().catch((e) => setError(e.message));
  }, []);
  const profile = profiles.find((p) => p.id === channel.network_profile_id);
  const save = async () => {
    setBusy(true);
    setError("");
    try {
      const r = draft.id
        ? await put<Config>(`/network-profiles/${draft.id}`, draft)
        : await post<Config>("/network-profiles", draft);
      await refresh();
      onChange({
        network_profile_id: r.id,
        network_profile_version: r.version,
      });
      setEditing(false);
      setDraft((d) => ({ ...d, password: "", username: "" }));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const test = async (kind: string) => {
    if (!profile) return;
    setBusy(true);
    try {
      setResult(await post(`/network-profiles/${profile.id}/test`, { kind }));
      await refresh();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <section className="channel-card">
      <h3>Сеть и подключение</h3>
      <Select
        label="Сетевой профиль канала"
        value={channel.network_profile_id || ""}
        options={[
          ["", "Прямое соединение"],
          ...profiles.map((p) => [p.id, p.label] as [string, string]),
        ]}
        onChange={(id) => {
          const p = profiles.find((p) => p.id === id);
          onChange({
            network_profile_id: id || null,
            network_profile_version: p?.version || null,
          });
          setResult(null);
        }}
      />
      {profile && (
        <>
          <p className="microcopy">
            {profile.scheme} · {profile.host}:{profile.port} ·{" "}
            {profile.required ? "Обязательный маршрут" : "Профиль подключения"}
          </p>
          <div className="inline-actions">
            <button
              className="button subtle"
              disabled={busy}
              onClick={() => test("connection")}
            >
              Проверить соединение
            </button>
            <button
              className="button subtle"
              disabled={busy}
              onClick={() => test("ip")}
            >
              Проверить внешний IP
            </button>
            <a
              className="text-button"
              href={`/api/network-profiles/${profile.id}/export`}
              download
            >
              Экспорт без пароля
            </a>
          </div>
        </>
      )}
      <button className="text-button" onClick={() => setEditing(!editing)}>
        {editing ? "Закрыть форму" : "+ Новый прокси"}
      </button>
      {editing && (
        <div className="network-form">
          <Field label="Имя профиля">
            <input
              value={draft.label}
              onChange={(e) => setDraft({ ...draft, label: e.target.value })}
            />
          </Field>
          <Select
            label="Тип прокси"
            value={draft.scheme}
            options={[
              ["http", "HTTP CONNECT"],
              ["https", "HTTPS proxy"],
              ["socks5", "SOCKS5 · remote DNS"],
            ]}
            onChange={(v) => setDraft({ ...draft, scheme: v })}
          />
          <div className="fields-row">
            <Field label="Сервер">
              <input
                autoComplete="off"
                value={draft.host}
                onChange={(e) => setDraft({ ...draft, host: e.target.value })}
                placeholder="proxy.example.com"
              />
            </Field>
            <NumberField
              label="Порт"
              value={draft.port}
              min={1}
              max={65535}
              onChange={(v) => setDraft({ ...draft, port: v })}
            />
          </div>
          <div className="fields-row">
            <Field label="Логин прокси">
              <input
                autoComplete="off"
                value={draft.username}
                onChange={(e) =>
                  setDraft({ ...draft, username: e.target.value })
                }
              />
            </Field>
            <Field label="Пароль прокси">
              <input
                type="password"
                autoComplete="new-password"
                value={draft.password}
                onChange={(e) =>
                  setDraft({ ...draft, password: e.target.value })
                }
              />
            </Field>
          </div>
          <p className="microcopy">
            Обязательный прокси: при отказе прямое соединение не используется.
          </p>
          <NumberField
            label="Прокси за месяц, USD"
            value={draft.monthly_cost_usd}
            min={0}
            step={0.1}
            onChange={(v) => setDraft({ ...draft, monthly_cost_usd: v })}
          />
          <Field label="Общий платёжный аккаунт сети">
            <input aria-label="Общий платёжный аккаунт сети" value={draft.billing_account_id || ""} maxLength={120}
              onChange={e=>setDraft({...draft,billing_account_id:e.target.value})} />
            <small>Один ID для нескольких маршрутов одной подписки. Пусто — отдельный счёт этого профиля. Тарифы должны совпадать.</small>
          </Field>
          <div className="fields-row">
            <Field label="Трафик, ГБ на видео">
              <input type="number" min={0} max={1000} step="0.01" value={draft.traffic_gb_per_video ?? ""}
                onChange={e=>setDraft({...draft,traffic_gb_per_video:e.target.value===""?null:Number(e.target.value)})} />
            </Field>
            <Field label="Цена трафика, USD/ГБ">
              <input type="number" min={0} max={1000} step="0.01" value={draft.traffic_usd_per_gb ?? ""}
                onChange={e=>setDraft({...draft,traffic_usd_per_gb:e.target.value===""?null:Number(e.target.value)})} />
            </Field>
          </div>
          <p className="microcopy">Пустые значения означают неизвестную стоимость. Для тарифа без платы за трафик явно укажите цену 0. Это ваши допущения, не измерение провайдера.</p>
          <button
            className="button primary"
            disabled={busy || !draft.host.trim()}
            onClick={save}
          >
            Сохранить и назначить
          </button>
        </div>
      )}
      <p className="microcopy">
        Маршрут применяется к YouTube API и публикации. Вход в Google
        открывается в системном браузере с его собственными сетевыми
        настройками. Остальные AI-сервисы используют общую сеть приложения.
      </p>
      {result && (
        <pre className="json-readout">{JSON.stringify(result, null, 2)}</pre>
      )}
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
    </section>
  );
}
