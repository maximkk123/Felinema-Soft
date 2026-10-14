import { useEffect, useState } from "react";
import { ArrowUpRight, Download, ShieldCheck } from "lucide-react";
import { api, post } from "./api";
import { ProviderCatalog } from "./ProviderCatalog";
import type { Config } from "./api";
import { Field, NumberField, Select, Toggle } from "./StudioTools";
export function ProcessingSettings({
  config,
  onChange,
  onError,
}: {
  config: Config;
  onChange: (patch: Config) => void;
  onError: (message: string) => void;
}) {
  const [models, setModels] = useState<Config[]>([]);
  const [profiles, setProfiles] = useState<Config[]>([]);
  const [catalog, setCatalog] = useState<Config[]>([]);
  const [roles, setRoles] = useState<Config[]>([]);
  const [profile, setProfile] = useState("local-native");
  const [busy, setBusy] = useState("");
  const [tests, setTests] = useState<Config>({});
  useEffect(() => {
    let alive = true;
    const refresh = () =>
      api<Config[]>("/local-models")
        .then((value) => {
          if (alive) setModels(value);
        })
        .catch(() => {});
    refresh();
    api<Config[]>("/provider-profiles")
      .then((value) => {
        if (alive) setProfiles(value);
      })
      .catch(() => {});
    api<Config[]>("/provider-capabilities")
      .then((value) => {
        if (alive) setCatalog(value);
      })
      .catch(() => {});
    const timer = setInterval(refresh, 2500);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);
  const inspect = () =>
    post("/provider-roles/inspect", { config, kind: "automatic" })
      .then((value) => setRoles(value.roles))
      .catch((e) => onError(e.message));
  const apply = async () => {
    setBusy("profile");
    try {
      onChange(await post(`/provider-profiles/${profile}/apply`, { config }));
    } catch (error) {
      onError((error as Error).message);
    } finally {
      setBusy("");
    }
  };
  return (
    <div className="processing-settings">
      <ProviderCatalog />
      <div className="settings-grid">
        <section>
          <h3>Локальное распознавание речи</h3>
          <p className="microcopy">
            Модели устанавливаются отдельным действием. Экспорт не скачивает
            веса автоматически.
          </p>
          {models.map((model) => (
            <div className="panel local-model-card" key={model.id}>
              <div className="inline-actions">
                <h3>Whisper {model.id}</h3>
                <span className="badge push-right">
                  {model.installed
                    ? "Установлена"
                    : model.state === "not_installed"
                      ? "Не установлена"
                      : model.state}
                </span>
              </div>
              <p>
                {model.quality} · {model.size_mb} МБ
              </p>
              <small>
                Лицензия {model.license} · runtime{" "}
                {model.runtime_ready ? "доступен" : "нужен faster-whisper"}
              </small>
              {["queued", "downloading", "verifying"].includes(model.state) && (
                <progress max={1} value={model.progress || 0} />
              )}
              <div className="inline-actions">
                {model.installed && config.subtitles ? (
                  <button
                    className="button subtle"
                    onClick={() =>
                      onChange({
                        subtitles: {
                          ...config.subtitles,
                          provider: "local",
                          source: "asr",
                          model_path: model.path,
                        },
                      })
                    }
                  >
                    Использовать в проекте
                  </button>
                ) : (
                  <button
                    className="button subtle"
                    disabled={
                      !!busy ||
                      ["queued", "downloading", "verifying"].includes(
                        model.state,
                      )
                    }
                    onClick={async () => {
                      setBusy(model.id);
                      try {
                        await post(`/local-models/${model.id}/install`, {
                          confirm: true,
                          explicit: true,
                        });
                        setModels(await api<Config[]>("/local-models"));
                      } catch (e) {
                        onError((e as Error).message);
                      } finally {
                        setBusy("");
                      }
                    }}
                  >
                    <Download size={14} />
                    Установить {model.size_mb} МБ
                  </button>
                )}
                <a
                  className="text-button"
                  href={model.license_source}
                  target="_blank"
                  rel="noreferrer"
                >
                  Источник
                  <ArrowUpRight size={12} />
                </a>
              </div>
              {model.error && <p className="error-text">{model.error}</p>}
            </div>
          ))}
        </section>
        <section>
          {config.automation && (
            <>
              <h3>Исполнители этапов</h3>
              <Select
                label="Профиль обработки"
                value={profile}
                options={profiles.map((value) => [value.id, value.name])}
                onChange={setProfile}
              />
              <button
                className="button subtle full"
                disabled={!!busy}
                onClick={apply}
              >
                Применить профиль без разрешения расходов
              </button>
              <NumberField
                label="Лимит автоматического планирования, USD"
                value={config.automation.budget_usd}
                min={0}
                step={0.1}
                onChange={(value) =>
                  onChange({
                    automation: { ...config.automation, budget_usd: value },
                  })
                }
              />
              <Toggle
                label="Разрешить платное планирование"
                value={config.automation.approved}
                onChange={(value) =>
                  onChange({
                    automation: { ...config.automation, approved: value },
                  })
                }
              />
              <button className="button subtle full" onClick={inspect}>
                <ShieldCheck size={14} />
                Показать используемые роли
              </button>
              {roles.map((role) => (
                <div className="role-inspection" key={role.role}>
                  <strong>
                    {role.role} · {role.active ? "активна" : "не используется"}
                  </strong>
                  <p>
                    {role.provider} / {role.model || "по умолчанию"}
                  </p>
                  <small>
                    {role.local
                      ? "Локально"
                      : role.configured
                        ? "Ключ настроен"
                        : "Ключ отсутствует"}
                    {!role.implementation_available
                      ? " · исполнитель недоступен"
                      : ""}
                  </small>
                  {role.data_sent?.length > 0 && (
                    <p className="microcopy">
                      Передаются: {role.data_sent.join(", ")}
                    </p>
                  )}
                </div>
              ))}
            </>
          )}
          <h3>Диагностика подключения</h3>
          <p className="microcopy">
            Запрос каталога моделей или голосов проверяет доступ к аккаунту без
            генерации и оплаты.
          </p>
          {["openai", "elevenlabs"].map((provider) => (
            <div className="connection" key={provider}>
              <div>
                <strong>{provider}</strong>
                <button
                  className="button subtle"
                  onClick={() =>
                    post(`/providers/${provider}/test`, { remote: true })
                      .then((value) =>
                        setTests((all) => ({ ...all, [provider]: value })),
                      )
                      .catch((e) => onError(e.message))
                  }
                >
                  Проверить доступ
                </button>
              </div>
              {tests[provider] && <p>{tests[provider].message}</p>}
            </div>
          ))}
        </section>
      </div>
      <h3>Каталог генеративных моделей</h3>
      <p className="microcopy">
        Выбор высокого разрешения экспорта не подтверждает нативную детализацию
        AI-модели. Неизвестный актуальный тариф блокирует строгий платный
        запуск.
      </p>
      <div className="model-catalog">
        {catalog.map((model) => (
          <div className="panel model-card" key={model.id}>
            <span className="eyebrow">
              {model.provider} / {model.role}
            </span>
            <h3>{model.name}</h3>
            <Field label="Точный ID">
              <input readOnly value={model.id} />
            </Field>
            <p>
              {model.pricing_verified
                ? "Подтверждённый тариф"
                : "Архивная оценка · текущий тариф не подтверждён"}
              : ${model.price?.usd} / {model.price?.unit}
            </p>
            <p className="microcopy">{model.verification_note}</p>
            <a
              className="text-button"
              href={model.source}
              target="_blank"
              rel="noreferrer"
            >
              Официальная документация
              <ArrowUpRight size={12} />
            </a>
          </div>
        ))}
      </div>
    </div>
  );
}
