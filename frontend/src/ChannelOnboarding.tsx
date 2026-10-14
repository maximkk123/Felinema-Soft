import { useEffect, useState } from "react";
import { api, post, put } from "./api";
import type { Config } from "./api";
import { BrandingControls } from "./BrandingControls";
import { Field, Select } from "./StudioTools";

export function ChannelOnboarding({
  channel,
  onChange,
}: {
  channel: Config;
  onChange: (v: Config) => void;
}) {
  const [draft, setDraft] = useState<Config>({
    name: channel.name,
    desired_handle: "",
    description: "",
    language: channel.language || "ru",
    keywords: [],
  });
  const [setup, setSetup] = useState<Config>({});
  const [kit, setKit] = useState<Config | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [palette, setPalette] = useState("sage");
  const [oauth, setOauth] = useState<Config | null>(null);
  useEffect(() => {
    let alive = true;
    api<Config>(`/autotube/channels/${channel.id}/setup`)
      .then((r) => {
        if (alive) {
          setSetup(r);
          setDraft(r.draft || r);
        }
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, [channel.id]);
  const palettes: Record<string, [string, string]> = {
    sage: ["#14241F", "#E9AE94"],
    mystery: ["#181326", "#B6A1DD"],
    technology: ["#10212D", "#63D8DE"],
    documentary: ["#252923", "#F1CA65"],
    storybook: ["#F2DFC0", "#865431"],
    minimal: ["#E8EAE1", "#41533F"],
  };
  const perform = async (fn: () => Promise<void>) => {
    setBusy(true);
    try {
      setError("");
      await fn();
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const persist = async () => {
    const payload = Object.fromEntries(
      [
        "name",
        "desired_handle",
        "description",
        "keywords",
        "language",
        "avatar_asset_id",
        "banner_asset_id",
        "browser_creation_completed",
        "manual_branding_completed",
      ]
        .filter((k) => draft[k] !== undefined)
        .map((k) => [k, draft[k]]),
    );
    setSetup(await put(`/autotube/channels/${channel.id}/setup`, payload));
  };
  return (
    <section className="channel-card channel-onboarding">
      <h3>Создать новый канал</h3>
      <p>
        Подготовьте бренд и настройки в Felinema, затем пройдите официальный шаг
        создания на YouTube.
      </p>
      <Field label="Название нового канала">
        <input
          value={draft.name || ""}
          onChange={(e) => setDraft({ ...draft, name: e.target.value })}
        />
      </Field>
      <Field label="Желаемый @handle">
        <input
          value={draft.desired_handle || ""}
          onChange={(e) =>
            setDraft({ ...draft, desired_handle: e.target.value })
          }
          placeholder="Доступность подтверждает YouTube"
        />
      </Field>
      <Field label="Описание канала">
        <textarea
          rows={4}
          value={draft.description || ""}
          onChange={(e) => setDraft({ ...draft, description: e.target.value })}
        />
      </Field>
      <Select
        label="Палитра бренд-комплекта"
        value={palette}
        onChange={(v) => {
          setPalette(v);
          onChange({
            branding: {
              ...channel.branding,
              background_color: palettes[v][0],
              accent_color: palettes[v][1],
              text_color: ["storybook", "minimal"].includes(v)
                ? "#182620"
                : "#F2F4EE",
            },
          });
        }}
        options={[
          ["sage", "Шалфей и коралл"],
          ["mystery", "Сумеречные истории"],
          ["technology", "Технологический"],
          ["documentary", "Документальный"],
          ["storybook", "Книжный"],
          ["minimal", "Светлый минимализм"],
        ]}
      />
      <BrandingControls
        value={channel.branding || {}}
        kit
        onChange={(branding) => onChange({ branding })}
      />
      <div className="inline-actions">
        <button
          className="button subtle"
          disabled={busy}
          onClick={() => perform(persist)}
        >
          Сохранить проект канала
        </button>
        <button
          className="button primary"
          disabled={busy || !draft.name?.trim()}
          onClick={() =>
            perform(async () => {
              await persist();
              const branding = {
                ...channel.branding,
                channel_name: draft.name,
              };
              setKit(
                await post("/thumbnail-templates/brand-kit", {
                  config: branding,
                }),
              );
              onChange({ branding });
            })
          }
        >
          Подготовить бренд · $0 API
        </button>
      </div>
      {kit && (
        <div className="brand-kit">
          <img
            src={kit.urls?.["banner-safe-area.png"]}
            alt="Шапка 2560×1440 с безопасной областью текста"
          />
          <div className="inline-actions">
            {Object.entries(kit.urls || {}).map(([name, url]) => (
              <a key={name} href={String(url)} download className="text-button">
                {name}
              </a>
            ))}
          </div>
          <p className="microcopy">
            Внутренняя рамка — безопасная область текста для телефона. Полная
            шапка видна на ТВ. Файлы подготовлены локально; изменения YouTube
            ещё не применены.
          </p>
        </div>
      )}
      <ol className="wizard-steps">
        <li>
          <a
            href={
              setup.official_links?.create ||
              "https://www.youtube.com/create_channel"
            }
            target="_blank"
            rel="noreferrer"
            onClick={() => {
              void perform(persist);
            }}
          >
            Открыть создание канала на YouTube
          </a>
        </li>
        <li>
          <button
            className="text-button"
            disabled={busy}
            onClick={() =>
              perform(async () => {
                await persist();
                setOauth(
                  await post("/autotube/connect", {
                    channel_id: channel.id,
                    manage_channel: true,
                  }),
                );
              })
            }
          >
            Вернуться и подключить через OAuth
          </button>
          {oauth?.authorize_url && (
            <a href={oauth.authorize_url} target="_blank" rel="noreferrer">
              Официальный вход Google
            </a>
          )}
        </li>
        <li>
          <a
            href="https://studio.youtube.com/"
            target="_blank"
            rel="noreferrer"
          >
            Применить имя, аватар и шапку в YouTube Studio
          </a>
        </li>
      </ol>
      <p className="notice">
        {setup.oauth_verified
          ? "OAuth подтверждён. Проверьте точный идентификатор канала."
          : "Локальный проект готовится отдельно от реального YouTube-канала. Создание на платформе требует вашего участия."}
      </p>
      {error && (
        <p role="alert" className="notice error">
          {error}
        </p>
      )}
    </section>
  );
}
