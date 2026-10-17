import { useEffect, useRef, useState } from "react";
import { ArrowUpRight, Check, Download, Plus, Upload } from "lucide-react";
import { api, post } from "./api";
import type { Config, Job } from "./api";
import { Field, Select, Toggle } from "./StudioTools";
import { VideoPreview } from "./VideoPreview";
function jobLanguages(job?: Job) {
  const c = job?.config.faceless?.story_config || job?.config || {};
  const profile = c.language_profile || {};
  const voice = profile.voice_locale || profile.script_language || c.language || "ru";
  return { language: profile.packaging_language || voice, audio_language: job?.mode === "story" || job?.config.faceless?.story_config ? voice : null };
}
export function Publishing({
  jobs,
  onError,
}: {
  jobs: Job[];
  onError: (message: string) => void;
}) {
  const eligible = jobs.filter(
    (job) =>
      job.status === "completed" &&
      job.kind !== "preview" &&
      job.result?.output_url,
  );
  const [selected, setSelected] = useState(eligible[0]?.id || "");
  const [accounts, setAccounts] = useState<Config[]>([]);
  const [account, setAccount] = useState("");
  const [metadata, setMetadata] = useState<Config>({
    title: "",
    description: "",
    tags: [],
    ...jobLanguages(eligible[0]),
    privacy: "private",
    made_for_kids: false,
    contains_synthetic_media: true,
    commercial_use: false,
  });
  const [accountName, setAccountName] = useState("Мой YouTube");
  const [channel, setChannel] = useState("");
  const [oauthClient, setOauthClient] = useState<Config | null>(null);
  const [connection, setConnection] = useState<Config | null>(null);
  const [uploads, setUploads] = useState<Config[]>([]);
  const [busy, setBusy] = useState(false);
  const [materialRights, setMaterialRights] = useState<Config | null>(null);
  const [confirm, setConfirm] = useState(false);
  const job = eligible.find((value) => value.id === selected);
  const currentJob = useRef(selected);
  currentJob.current = selected;
  useEffect(() => {
    let alive = true;
    api<Config[]>("/youtube/accounts")
      .then((value) => {
        if (alive) setAccounts(value);
      })
      .catch(() => {});
    api<Config[]>("/youtube/uploads")
      .then((value) => {
        if (alive) setUploads(value);
      })
      .catch(() => {});
    const timer = setInterval(() => {
      api<Config[]>("/youtube/uploads")
        .then((value) => {
          if (alive) setUploads(value);
        })
        .catch(() => {});
    }, 2500);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);
  useEffect(() => {
    if (
      !connection?.id ||
      !["pending", "connecting"].includes(connection.status)
    )
      return;
    let alive = true;
    const timer = setInterval(
      () =>
        api(`/youtube/connect/${connection.id}`)
          .then((value) => {
            if (!alive) return;
            setConnection(value);
            if (value.status === "connected" || value.status === "completed")
              api<Config[]>("/youtube/accounts").then(setAccounts);
          })
          .catch(() => {}),
      2000,
    );
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, [connection?.id, connection?.status]);
  const generate = async () => {
    const requestedJob = selected;
    setBusy(true);
    try {
      const value = await post("/publishing/generate", {
        job_id: selected,
        output_index: 0,
      });
      if (currentJob.current !== requestedJob) return;
      setMaterialRights(value.material_rights || null);
      setMetadata((current) => ({
        ...current,
        title: value.title || "",
        description: value.description || "",
        tags: Array.isArray(value.tags) ? value.tags : [],
        language: value.language || "ru",
        audio_language: value.audio_language || null,
      }));
    } catch (error) {
      if (currentJob.current === requestedJob) onError((error as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const connect = async () => {
    setBusy(true);
    try {
      const result = await post("/youtube/connect", {
        name: accountName,
        ...(oauthClient ? { client_json: oauthClient } : {}),
        ...(channel ? { youtube_channel_id: channel } : {}),
      });
      setConnection(result);
      setOauthClient(null);
    } catch (error) {
      onError((error as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const publish = async () => {
    setBusy(true);
    try {
      const value = await post("/youtube/uploads", {
        account_id: account,
        job_id: selected,
        output_index: 0,
        ...metadata,
        confirm: true,
      });
      setUploads((all) => [value, ...all]);
      setConfirm(false);
    } catch (error) {
      onError((error as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <div className="publishing-layout">
      <div>
        <h3>Готовое видео</h3>
        <Select
          label="Проверенный результат"
          value={selected}
          options={[
            ["", "Выберите готовый MP4"],
            ...eligible.map(
              (j) =>
                [
                  j.id,
                  `${j.config.title || j.config.name || j.mode} · ${new Date(j.created).toLocaleString("ru-RU")}`,
                ] as [string, string],
            ),
          ]}
          onChange={(v) => {
            setSelected(v);
            setMaterialRights(null);
            setMetadata((current) => ({ ...current, ...jobLanguages(eligible.find((value) => value.id === v)) }));
            setConfirm(false);
          }}
        />
        {materialRights && <p role="status" className="microcopy">{materialRights.status === "declared_permitted" ? "Основания для фактически использованных материалов указаны. Они будут проверены ещё раз при отправке, включая коммерческий режим и обложку." : materialRights.detail}</p>}
        {job ? (
          <>
            <div className="publish-preview">
              <VideoPreview
                src={job.result?.output_url}
                mediaId={job.id}
                label="Готовый MP4 для публикации"
              />
            </div>
            <a
              className="button subtle full"
              href={job.result?.output_url}
              download
            >
              <Download size={15} />
              Скачать видео на компьютер
            </a>
          </>
        ) : (
          <p className="notice">
            Сначала создайте полный экспорт. Предпросмотры и монтажные планы
            нельзя публиковать как готовый выпуск.
          </p>
        )}
        <h3>Подключить YouTube</h3>
        <Field label="Имя подключения">
          <input
            value={accountName}
            onChange={(e) => setAccountName(e.target.value)}
          />
        </Field>
        <Field label="ID канала UC… (необязательно)">
          <input value={channel} onChange={(e) => setChannel(e.target.value)} />
        </Field>
        <label className="button subtle full">
          <Plus size={14} />
          {oauthClient
            ? "OAuth JSON выбран"
            : "Выбрать Google Desktop OAuth JSON"}
          <input
            hidden
            type="file"
            accept=".json"
            onChange={async (e) => {
              const file = e.target.files?.[0];
              if (!file) return;
              try {
                setOauthClient(JSON.parse(await file.text()));
              } catch {
                onError("Не удалось прочитать Google OAuth JSON.");
              }
            }}
          />
        </label>
        <p className="microcopy">
          Или используйте Client ID и Client Secret из настроек подключений.
          Секреты не сохраняются в проект.
        </p>
        <button className="button subtle" disabled={busy} onClick={connect}>
          Начать вход в Google
          <ArrowUpRight size={14} />
        </button>
        {connection?.authorize_url && (
          <a
            className="notice oauth-link"
            href={connection.authorize_url}
            target="_blank"
            rel="noreferrer"
          >
            Открыть защищённый вход Google
            <ArrowUpRight size={14} />
          </a>
        )}
        {connection && (
          <p className="microcopy">
            Состояние подключения: {connection.status}
          </p>
        )}
      </div>
      <div>
        <h3>Оформление публикации</h3>
        <button
          className="button subtle full"
          disabled={!selected || busy}
          onClick={generate}
        >
          Заполнить по готовому выпуску
        </button>
        <Field label="Заголовок">
          <input
            maxLength={100}
            value={metadata.title}
            onChange={(e) =>
              setMetadata({ ...metadata, title: e.target.value })
            }
          />
        </Field>
        <Field label="Описание">
          <textarea
            rows={6}
            maxLength={5000}
            value={metadata.description}
            onChange={(e) =>
              setMetadata({ ...metadata, description: e.target.value })
            }
          />
        </Field>
        <Field label="Теги через запятую">
          <input
            value={metadata.tags.join(", ")}
            onChange={(e) =>
              setMetadata({
                ...metadata,
                tags: e.target.value
                  .split(",")
                  .map((v) => v.trim())
                  .filter(Boolean),
              })
            }
          />
        </Field>
        <Select
          label="Канал для загрузки"
          value={account}
          options={[
            ["", "Выберите подключённый канал"],
            ...accounts.map(
              (a) =>
                [a.id, a.name || a.title || a.channel_id || a.id] as [
                  string,
                  string,
                ],
            ),
          ]}
          onChange={setAccount}
        />
        <Field label="Язык названия и описания (например, ru, en, pt-BR)">
          <input
            value={metadata.language}
            maxLength={35}
            onChange={(e) => setMetadata({ ...metadata, language: e.target.value })}
          />
        </Field>
        <Field label="Язык озвучки (необязательно)">
          <input value={metadata.audio_language || ""} maxLength={35} onChange={(e) => setMetadata({ ...metadata, audio_language: e.target.value || null })} />
        </Field>
        <Select
          label="Доступ"
          value={metadata.privacy}
          options={[
            ["private", "Личное видео"],
            ["unlisted", "По ссылке"],
            ["public", "Открытый доступ"],
          ]}
          onChange={(v) => setMetadata({ ...metadata, privacy: v })}
        />
        <Toggle
          label="Видео для детей"
          value={metadata.made_for_kids}
          onChange={(v) => setMetadata({ ...metadata, made_for_kids: v })}
        />
        <Toggle
          label="Содержит синтетические сцены"
          value={metadata.contains_synthetic_media}
          onChange={(v) =>
            setMetadata({ ...metadata, contains_synthetic_media: v })
          }
        />
        <Toggle
          label="Коммерческое использование видео"
          value={metadata.commercial_use}
          onChange={(v) => setMetadata({ ...metadata, commercial_use: v })}
        />
        <Toggle
          label="Подтверждаю отправку на выбранный канал"
          value={confirm}
          onChange={setConfirm}
        />
        <button
          className="button primary full"
          disabled={
            !selected || !account || !metadata.title || !confirm || busy
          }
          onClick={publish}
        >
          <Upload size={16} />
          Отправить на YouTube
        </button>
        {uploads.length > 0 && (
          <div className="uploads-list">
            <h3>История загрузок</h3>
            {uploads.map((upload) => (
              <p key={upload.id}>
                <Check size={13} /> {upload.title || upload.job_id} ·{" "}
                {upload.status}
                {upload.error && (
                  <span className="error-text">{upload.error}</span>
                )}
                {["metadata_pending", "privacy_pending", "privacy_failed", "thumbnail_pending", "thumbnail_failed", "failed", "unknown", "upload_uncertain", "rights_blocked"].includes(upload.status) && <button
                  type="button" className="button subtle" disabled={busy}
                  onClick={async () => {
                    setBusy(true);
                    try {
                      const result = await post(`/youtube/uploads/${upload.id}/retry`, {});
                      setUploads(all => all.map(item => item.id === result.id ? result : item));
                    } catch (error) { onError((error as Error).message); }
                    finally { setBusy(false); }
                  }}>Продолжить для этого видео</button>}
              </p>
            ))}
          </div>
        )}
      </div>
    </div>
  );
}
