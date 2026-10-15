import { useEffect, useRef, useState } from "react";
import { api, post, put } from "./api";
import type { Asset, Config } from "./api";
import { BrandingControls } from "./BrandingControls";
import { Field, Select, Toggle } from "./StudioTools";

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
  const [images, setImages] = useState<Asset[]>([]);
  const [confirmedAccount, setConfirmedAccount] = useState("");
  const draftMatchesSaved = !!setup.draft && Object.keys(setup.draft).every(key => JSON.stringify(draft[key]) === JSON.stringify(setup.draft[key]));
  const aliveRef = useRef(true);
  useEffect(() => { aliveRef.current = true; return () => { aliveRef.current = false; }; }, []);
  useEffect(() => { setConfirmedAccount(""); }, [draft, setup.youtube_channel_id]);
  const refreshImages = async () => {
    const values = await api<Asset[]>("/assets");
    if (aliveRef.current) setImages(values.filter(value => value.category === "image"));
  };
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
    void refreshImages().catch(() => {});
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
      if (aliveRef.current) setError((e as Error).message);
    } finally {
      if (aliveRef.current) setBusy(false);
    }
  };
  const persist = async (value: Config = draft) => {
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
        .filter((k) => value[k] !== undefined)
        .map((k) => [k, value[k]]),
    );
    const saved = await put(`/autotube/channels/${channel.id}/setup`, payload);
    if (aliveRef.current) setSetup(saved);
    return saved;
  };
  return (
    <section className="channel-card channel-onboarding" data-testid="channel-onboarding">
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
      <Field label="Язык оформления канала" hint="Код языка, например ru, en или pt-BR.">
        <input value={draft.language || "ru"} onChange={e => setDraft({ ...draft, language: e.target.value })} />
      </Field>
      <Field label="Ключевые слова канала" hint="Разделяйте фразы запятыми; не более 30.">
        <input value={(draft.keywords || []).join(", ")} onChange={e => setDraft({ ...draft, keywords: e.target.value.split(",").map(value => value.trim()) })} onBlur={() => setDraft({ ...draft, keywords: (draft.keywords || []).filter(Boolean) })} />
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
          onClick={() => perform(async () => { await persist(); })}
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
              const generated = await post("/thumbnail-templates/brand-kit", { config: branding });
              if (!aliveRef.current) return;
              setKit(generated);
              const next = { ...draft, ...generated.assets };
              setDraft(next);
              await persist(next);
              await refreshImages();
              if (!aliveRef.current) return;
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
      <Select label="Аватар из медиатеки" value={draft.avatar_asset_id || ""}
        options={[["", "Не выбран"], ...images.map(value => [value.id, value.name] as [string, string])]}
        onChange={value => setDraft({ ...draft, avatar_asset_id: value || null })} />
      <Select label="Шапка из медиатеки" value={draft.banner_asset_id || ""}
        options={[["", "Сохранить существующую шапку YouTube"], ...images.map(value => [value.id, value.name] as [string, string])]}
        onChange={value => setDraft({ ...draft, banner_asset_id: value || null })} />
      {(draft.avatar_asset_id || draft.banner_asset_id) && <div className="brand-kit">
        {draft.avatar_asset_id && <a href={`/api/assets/${encodeURIComponent(draft.avatar_asset_id)}/file`} download className="text-button">Скачать выбранный аватар</a>}
        {draft.banner_asset_id && <>
          <img src={`/api/assets/${encodeURIComponent(draft.banner_asset_id)}/file`} alt="Выбранная шапка для применения без направляющих" />
          <a href={`/api/assets/${encodeURIComponent(draft.banner_asset_id)}/file`} download className="text-button">Скачать выбранную шапку</a>
        </>}
      </div>}
      <ol className="wizard-steps">
        <li>
          <a
            href={
              setup.official_links?.create_or_select_channel ||
              "https://www.youtube.com/create_channel"
            }
            target="_blank"
            rel="noreferrer"
            onClick={() => {
              void perform(async () => { await persist(); });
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
      <Toggle label="Я завершил создание или выбор канала на YouTube" value={!!draft.browser_creation_completed} onChange={value => setDraft({ ...draft, browser_creation_completed: value })} />
      <button className="button subtle" disabled={busy} onClick={() => perform(async () => {
        const value = await api<Config>(`/autotube/channels/${channel.id}/setup`);
        if (!aliveRef.current) return;
        setSetup(value);
        setConfirmedAccount("");
        if (value.oauth_verified) onChange({ youtube_channel_id: value.youtube_channel_id });
      })}>Проверить подключённый канал</button>
      {setup.youtube_channel_id && <p>Идентификатор YouTube: <strong>{setup.youtube_channel_id}</strong></p>}
      <Toggle label="Я вручную проверил имя, handle и аватар в YouTube Studio" value={!!draft.manual_branding_completed} onChange={value => setDraft({ ...draft, manual_branding_completed: value })} hint="Сохраняется ваша отметка. API не подтверждает эти изменения." />
      {setup.oauth_verified && <>
        <p className="microcopy">Применение изменит описание, ключевые слова, язык и выбранную шапку указанного канала. Имя, handle и аватар применяются в YouTube Studio. Публикация видео не включается.</p>
        <Toggle label={`Разрешаю применить это оформление к ${setup.youtube_channel_id}`} value={confirmedAccount === setup.youtube_channel_id} onChange={value => setConfirmedAccount(value ? setup.youtube_channel_id : "")} />
        <button className="button primary" disabled={busy || confirmedAccount !== setup.youtube_channel_id} onClick={() => perform(async () => {
          const approvedAccount = confirmedAccount;
          const saved = await persist();
          if (!aliveRef.current) return;
          if (!approvedAccount || saved.youtube_channel_id !== approvedAccount) throw new Error("Подключение изменилось. Проверьте новый идентификатор и подтвердите оформление снова.");
          const result = await post(`/autotube/channels/${channel.id}/setup/apply-branding`, { confirm: true, expected_youtube_channel_id: approvedAccount, expected_draft_revision: saved.draft_revision });
          if (aliveRef.current) { setSetup(result); setConfirmedAccount(""); }
        })}>Применить оформление к YouTube</button>
      </>}
      {setup.branding_api_verified && draftMatchesSaved && <p className="notice">YouTube подтвердил описание, ключевые слова, язык{setup.draft?.banner_asset_id ? " и выбранную шапку" : ""} для сохранённой версии {setup.draft_revision}. Последующие изменения на YouTube автоматически не отслеживаются.</p>}
      {setup.branding_api_verified && !draftMatchesSaved && <p className="notice">Изменённый черновик ещё не применён и не проверен на YouTube.</p>}
      {setup.branding_readback && !setup.branding_api_verified && <p className="notice">Ответ YouTube не подтвердил все запрошенные поля. Проверьте оформление в YouTube Studio.</p>}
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
