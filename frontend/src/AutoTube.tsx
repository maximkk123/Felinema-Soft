import { useEffect, useState } from "react";
import {
  ArrowUpRight,
  Check,
  Play,
  Save,
  ShieldCheck,
  Square,
  WandSparkles,
} from "lucide-react";
import { api, post, put, statuses } from "./api";
import type { Asset, Config, Job } from "./api";
import { StudioCat } from "./StudioIdentity";
import { Field, NumberField, Select, Toggle } from "./StudioTools";
import { Story } from "./Story";
import { ChannelWorkspace } from "./ChannelWorkspace";
import { VideoPreview } from "./VideoPreview";
import { StorySourcePicker } from "./StorySourcePicker";
import { LocalRoleControls, localRoleSelection } from "./LocalRoleControls";
import { ProviderPacksButton } from "./ProviderPacks";
const tabs = [
  ["overview", "Обзор"],
  ["production", "Производство"],
  ["agents", "Агенты и API"],
  ["channels", "Каналы и календарь"],
  ["episodes", "Выпуски и журнал"],
];
export function AutoTube({
  config: c,
  onChange: change,
  onJob,
  onError,
  job,
  assets,
  openSettings,
}: {
  config: Config;
  onChange: (patch: Config) => void;
  onJob: (job: Job) => void;
  onError: (message: string) => void;
  job?: Job;
  assets: Asset[];
  openSettings: () => void;
}) {
  const [tab, setTab] = useState("overview");
  const [status, setStatus] = useState<Config>({});
  const [doctor, setDoctor] = useState<Config | null>(null);
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  const [selectedStoryJob, setSelectedStoryJob] = useState<Job>();
  useEffect(() => {
    let alive = true;
    const update = () =>
      api("/autotube/status")
        .then((value) => {
          if (alive) setStatus(value);
        })
        .catch(() => {});
    update();
    const timer = setInterval(update, 2000);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);
  const patch = (key: string, values: Config) => {
    setSaved(false);
    change({ [key]: { ...c[key], ...values } });
  };
  const perform = async (action: string) => {
    setBusy(true);
    setSaved(false);
    try {
      if (action === "save" || action === "start" || action === "doctor") {
        await put("/autotube/config", { config: c });
        setSaved(true);
      }
      if (action === "demo") {
        const result = await post<Job>("/autotube/demo");
        onJob(result);
        setTab("episodes");
      } else if (action === "doctor") setDoctor(await post("/autotube/doctor"));
      else if (action !== "save") setStatus(await post(`/autotube/${action}`));
    } catch (error) {
      onError((error as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const episodes: Config[] = status.jobs || [];
  const configuredStory = c.production?.story || {};
  const minimumSeconds = c.production?.target_duration_seconds ?? configuredStory.duration_min_seconds ?? configuredStory.target_duration_seconds;
  const productionStory = { ...configuredStory, ...(!["exact", "range"].includes(configuredStory.duration_mode)
    ? { duration_mode: "minimum", duration_min_seconds: minimumSeconds, target_duration_seconds: minimumSeconds } : {}) };
  const storyMinimum = (story: Config) => ["minimum", "range"].includes(story.duration_mode)
    ? story.duration_min_seconds ?? story.target_duration_seconds
    : story.duration_mode === "exact" ? Math.max(1, story.target_duration_seconds - (story.duration_tolerance_seconds ?? 0))
    : story.target_duration_seconds;
  const publishingChannels = (c.channels || []).filter((channel: Config) =>
    (channel.publishing ?? c.publishing)?.enabled).length;
  const channelFormats = [
    ["story", "Story"], ["faceless", "Faceless"], ["edits", "Edits"],
    ["autocut", "AutoCut"], ["general", "General"],
  ].map(([id, label]) => ({ label, count: (c.channels || []).filter((channel: Config) =>
    (channel.production ?? c.production)?.format === id).length })).filter(item => item.count > 0);
  return (
    <div className="autotube-workspace">
      <div className="modebar">
        <div>
          <span className="eyebrow">AUTOTUBE / АВТОМАТИЗАТОР КАНАЛОВ</span>
          <h1>
            Ваш канал. Свой ритм<span className="title-dot">.</span>
          </h1>
        </div>
        <div className="inline-actions">
          <ProviderPacksButton mode={tab === "production" ? c.production?.format || "all" : "all"} label="Наборы для AutoTube" />
          <span className={`badge ${status.running ? "sage" : ""}`}>
            ●{" "}
            {status.running
              ? "Производство запущено"
              : "Производство остановлено"}
          </span>
          <button
            className="button subtle"
            disabled={busy || status.running}
            onClick={() => perform("save")}
          >
            {saved ? <Check size={15} /> : <Save size={15} />}{" "}
            {saved ? "Сохранено" : "Сохранить настройки"}
          </button>
        </div>
      </div>
      <div
        className="workspace-tabs"
        role="tablist"
        aria-label="Вкладки AutoTube"
      >
        {tabs.map(([id, text]) => (
          <button
            role="tab"
            aria-selected={tab === id}
            key={id}
            onClick={() => setTab(id)}
          >
            {text}
          </button>
        ))}
      </div>
      <div
        className={`autotube-content ${tab === "production" && c.production?.format === "story" ? "has-story" : tab === "channels" ? "has-channels" : ""}`}
      >
        {tab === "overview" && (
          <div className="overview-grid">
            <div className="welcome-card">
              <div>
                <span className="eyebrow">СОЗДАВАЙТЕ ПО РАСПИСАНИЮ</span>
                <h2>
                  Больше места
                  <br />
                  для ваших идей.
                </h2>
                <p>
                  Настройте формат, материалы и время. Felinema соберёт выпуски
                  в фоновом режиме, пока приложение открыто.
                </p>
                <div className="inline-actions">
                  <button
                    className="button primary"
                    disabled={busy}
                    onClick={() => perform(status.running ? "stop" : "start")}
                  >
                    {status.running ? <Square size={16} /> : <Play size={16} />}{" "}
                    {status.running
                      ? "Остановить расписание"
                      : "Запустить планировщик"}
                  </button>
                  <button
                    className="button subtle"
                    onClick={() => perform("doctor")}
                    disabled={busy}
                  >
                    <ShieldCheck size={16} />
                    Диагностика
                  </button>
                </div>
              </div>
              <StudioCat state={status.running ? "render" : "welcome"} />
            </div>
            <div className="demo-card">
              <span className="badge sage">$0 API · БЕЗ ПУБЛИКАЦИИ</span>
              <h3>Первый выпуск — бесплатно</h3>
              <p>
                Проверьте настоящий MP4: локальные иллюстрации, движение
                объектов, озвучка и субтитры.
              </p>
              <button
                className="button subtle full"
                disabled={busy}
                onClick={() => perform("demo")}
              >
                <WandSparkles size={16} />
                Создать бесплатный деморолик
              </button>
              <small>
                Процедурная анимация для проверки, без AI-оживления персонажей.
              </small>
            </div>
            <div className="panel overview-metrics">
              <div>
                <span>ФОРМАТЫ КАНАЛОВ</span>
                {channelFormats.length ? channelFormats.map(({ label, count }) =>
                  <strong key={label}>{label} <small>· {count}</small></strong>) : <strong>Нет каналов</strong>}
                <small>По настройкам каждого канала; при отсутствии своего профиля используется формат по умолчанию.</small>
              </div>
              <div>
                <span>КАНАЛЫ</span>
                <strong>
                  {c.channels?.length || 0}
                  <small> / 100</small>
                </strong>
              </div>
              <div>
                <span>МЕСЯЧНЫЙ ЛИМИТ</span>
                <strong>${c.budget?.monthly_limit_usd}</strong>
              </div>
              <div>
                <span>ПУБЛИКАЦИЯ YOUTUBE</span>
                <strong>
                  {publishingChannels ? `Каналов: ${publishingChannels}` : "Выключена"}
                </strong>
                <small>{publishingChannels
                  ? "Включена в настройках этих каналов. Загрузка требует подключения YouTube и запуска расписания; демо и тесты остаются на компьютере."
                  : "Видео сохраняются только на компьютере. Публикация включается отдельно в настройках канала."}</small>
              </div>
            </div>
            <section className="panel form-card">
              <h3>Общий бюджет и рабочий режим</h3>
              <Select
                label="Режим всего AutoTube"
                value={c.mode || "demo"}
                options={[
                  ["demo", "Демо · без внешних генераций"],
                  ["live", "Рабочие профили каналов"],
                ]}
                onChange={(v) => change({ mode: v })}
              />
              <NumberField
                label="Общий месячный лимит API, USD"
                value={c.budget?.monthly_limit_usd || 20}
                min={0.01}
                step={1}
                onChange={(v) => patch("budget", { monthly_limit_usd: v })}
              />
              <Toggle
                label="Разрешить регулярные платные операции в рамках принятых смет"
                value={c.budget?.paid_operations_approved || false}
                onChange={(v) =>
                  patch("budget", { paid_operations_approved: v })
                }
              />
              <p className="microcopy">
                До платного расписания канал должен иметь принятые курс и
                исходную смету. Публикация включается отдельно в профиле канала.
              </p>
            </section>
            {doctor && (
              <div className="panel diagnostic-card">
                <h3>
                  {doctor.ok
                    ? "Локальная диагностика пройдена"
                    : "Проверьте настройки"}
                </h3>
                {(doctor.checks || []).map((check: Config, i: number) => (
                  <p key={i} className={check.ok ? "" : "error-text"}>
                    {check.ok ? "✓" : "!"} {check.name} · {check.detail}
                  </p>
                ))}
                {(doctor.warnings || []).map((warning: string, i: number) => (
                  <p key={i}>{warning}</p>
                ))}
              </div>
            )}
          </div>
        )}
        {tab === "production" && (
          <>
            <section className="panel form-card">
              <h3>Производство по умолчанию</h3>
              <p className="microcopy">Эти формат и исходники используются каналами без собственного производственного профиля.
                Формат отдельного канала меняется во вкладке «Каналы и календарь» → «Формат и исходники».</p>
            </section>
            <div className="production-controls">
              <Select
                label="Производственный формат"
                value={c.production.format}
                options={[
                  ["edits", "Edits"],
                  ["story", "Story"],
                  ["faceless", "Faceless"],
                  ["autocut", "AutoCut"],
                  ["general", "General"],
                ]}
                onChange={(v) => patch("production", { format: v })}
              />
              <Select
                label="Рабочий режим"
                value={c.mode}
                options={[
                  ["demo", "Demo · без API"],
                  ["live", "Live · по настройкам"],
                ]}
                onChange={(v) => change({ mode: v })}
              />
              <Select
                label="Откуда брать материал"
                value={c.production.mode}
                options={[
                  ["prompt", "По мастер-промпту"],
                  ["sources", "Из моих исходников"],
                  ["niche", "Автоматическая ниша"],
                ]}
                onChange={(v) => patch("production", { mode: v })}
              />
            </div>
            <div className="panel form-card">
              <h3>Проверка сценария</h3>
              <Toggle label="Проверка фактов и сценария" value={c.editorial_review?.enabled}
                onChange={(v) => patch("editorial_review", { enabled: v })}
                hint="По умолчанию выключена. Техническая проверка MP4 выполняется всегда." />
              <NumberField label="Исправления сценария, максимум" value={c.editorial_review?.max_retries ?? 1}
                min={0} max={2} step={1} onChange={(v) => patch("editorial_review", { max_retries: v })} />
              <p className="microcopy">От 0 до 2 попыток по замечаниям включённой проверки или при отклонении похожего сюжета.
                Они входят в предварительную смету и действующий лимит. Техническое возобновление не создаёт новую творческую попытку.</p>
            </div>
            {c.production.format === "story" ? (
              <>
              <StorySourcePicker episodes={episodes} job={job} onSelect={setSelectedStoryJob}
                onLoadConfig={story => patch("production", { story, target_duration_seconds: storyMinimum(story) })} />
              <Story
                config={productionStory}
                onChange={(v) => {
                  const story = { ...productionStory, ...v };
                  patch("production", {
                    story,
                    ...(["duration_mode", "target_duration_seconds", "duration_min_seconds", "duration_tolerance_seconds"].some(key => v[key] !== undefined)
                      ? { target_duration_seconds: storyMinimum(story) } : {}),
                  });
                }}
                onJob={onJob}
                onError={onError}
                job={selectedStoryJob}
                assets={assets}
                nested
                allowNaturalDuration={false}
              />
              </>
            ) : (
              <div className="production-form">
                <div className="panel form-card">
                  <h3>Задача выпуска</h3>
                  <Field label="Мастер-промпт">
                    <textarea
                      rows={6}
                      value={c.production.master_prompt || ""}
                      onChange={(e) =>
                        patch("production", { master_prompt: e.target.value })
                      }
                      placeholder="Тема серии, аудитория, тон, содержание и пожелания к монтажу"
                    />
                  </Field>
                  <div className="fields-row">
                    {c.production.format !== "autocut" && <NumberField
                      label="Минимальная длительность выпуска, с"
                      value={c.production.target_duration_seconds}
                      min={1}
                      max={7200}
                      onChange={(v) =>
                        patch("production", { target_duration_seconds: v })
                      }
                    />}
                    <Select
                      label="Разрешение MP4"
                      value={c.production.resolution}
                      options={["480p", "720p", "1080p", "1440p", "2160p"]}
                      onChange={(v) => patch("production", { resolution: v })}
                    />
                    <Select
                      label="Ориентация"
                      value={c.production.aspect_ratio}
                      options={[
                        ["vertical", "9:16"],
                        ["horizontal", "16:9"],
                        ["square", "1:1"],
                      ]}
                      onChange={(v) => patch("production", { aspect_ratio: v })}
                    />
                  </div>
                  {c.production.format === "autocut" && <div className="fields-row">
                    {([['min_duration', 'Минимум, с', 15], ['max_duration', 'Максимум, с', 60]] as const).map(([key, label, fallback]) =>
                      <NumberField key={key} label={label} value={c.production.project_config?.autocut?.[key] ?? fallback} min={1} max={14400}
                        onChange={value => patch("production", { project_config: { ...c.production.project_config,
                          autocut: { ...c.production.project_config?.autocut, [key]: value } } })} />)}
                  </div>}
                  {c.production.format !== "autocut" && <p className="microcopy">
                    Это нижняя граница: выпуск может быть длиннее, чтобы сохранить
                    весь материал и завершение. Пустые паузы и обрезка ради
                    указанного числа не используются.
                  </p>}
                  <h3>Исходники из медиатеки</h3>
                  {assets
                    .filter((a) => a.category === "video")
                    .map((asset) => (
                      <Toggle
                        key={asset.id}
                        label={asset.name}
                        value={(c.production.source_asset_ids || []).includes(
                          asset.id,
                        )}
                        onChange={(v) =>
                          patch("production", {
                            source_asset_ids: v
                              ? [
                                  ...(c.production.source_asset_ids || []),
                                  asset.id,
                                ]
                              : c.production.source_asset_ids.filter(
                                  (id: string) => id !== asset.id,
                                ),
                          })
                        }
                      />
                    ))}
                  {!assets.some((a) => a.category === "video") && (
                    <p className="microcopy">Импортируйте видео в медиатеку.</p>
                  )}
                </div>
                <div className="panel form-card">
                  <h3>Правила производства</h3>
                  <NumberField
                    label="Месячный бюджет, USD"
                    value={c.budget?.monthly_limit_usd}
                    min={0}
                    step={1}
                    onChange={(v) => patch("budget", { monthly_limit_usd: v })}
                  />
                  <Field label="Часовой пояс">
                    <input
                      value={c.timezone || "Europe/Minsk"}
                      onChange={(e) => change({ timezone: e.target.value })}
                    />
                  </Field>
                  <Toggle
                    label="Права на выбранные материалы подтверждены"
                    value={c.production.rights_confirmed}
                    onChange={(v) =>
                      patch("production", { rights_confirmed: v })
                    }
                  />
                </div>
              </div>
            )}
          </>
        )}
        {tab === "agents" && (
          <div className="agents-layout">
            <div className="panel form-card">
              <h3>Общий исполнитель</h3>
              <p>
                Роли могут использовать один профиль и один ключ. Секреты
                хранятся отдельно от проекта.
              </p>
              <Select
                label="Провайдер"
                value={c.llm?.provider || "fal"}
                options={[
                  ["fal", "fal.ai"],
                  ["openai_compatible", "Совместимый Chat Completions API"],
                  ["local_model", "Локальная модель · без внешнего API"],
                ]}
                onChange={(v) => patch("llm", localRoleSelection(v, c.llm || {}))}
              />
              {c.llm?.provider === "local_model" ? <LocalRoleControls value={c.llm} onChange={value => patch("llm", value)} label="Общий исполнитель" /> : <Field label="Точный ID модели">
                <input
                  value={c.llm?.model || ""}
                  onChange={(e) => patch("llm", { model: e.target.value })}
                />
              </Field>}
              {c.llm?.provider === "openai_compatible" && (
                <Field label="Base URL">
                  <input
                    value={c.llm?.base_url || ""}
                    onChange={(e) => patch("llm", { base_url: e.target.value })}
                  />
                </Field>
              )}
              <button className="button subtle" onClick={openSettings}>
                Подключения и ключи
                <ArrowUpRight size={15} />
              </button>
            </div>
            <div className="role-grid">
              {[
                ["editor", "Редактор", "Тема и ракурс выпуска"],
                [
                  "researcher",
                  "Исследователь",
                  "Источники при включённой проверке",
                ],
                ["writer", "Сценарист", "Связный текст и завершённая история"],
                ["director", "Режиссёр", "Сцены и монтажный план"],
                [
                  "quality",
                  "Контроль качества",
                  "Дополнительный редакторский проход",
                ],
                [
                  "publisher",
                  "Оформление выпуска",
                  "Название, описание, главы",
                ],
                [
                  "analyst",
                  "Аналитик",
                  "Производственные ошибки и рекомендации",
                ],
              ].map(([id, title, detail]) => (
                <div className="panel role-card" key={id}>
                  <span className="eyebrow">{id}</span>
                  <h3>{title}</h3>
                  <p>{detail}</p>
                  <Toggle
                    label="Индивидуальный профиль"
                    value={c.agent_profiles?.[id]?.enabled}
                    onChange={(v) =>
                      change({
                        agent_profiles: {
                          ...c.agent_profiles,
                          [id]: { ...c.agent_profiles?.[id], enabled: v },
                        },
                      })
                    }
                  />
                  {c.agent_profiles?.[id]?.enabled && (
                    <Field label="Модель">
                      <input
                        value={c.agent_profiles?.[id]?.model || ""}
                        placeholder="Пусто — общий профиль"
                        onChange={(e) =>
                          change({
                            agent_profiles: {
                              ...c.agent_profiles,
                              [id]: {
                                ...c.agent_profiles[id],
                                model: e.target.value,
                              },
                            },
                          })
                        }
                      />
                    </Field>
                  )}
                </div>
              ))}
            </div>
          </div>
        )}
        {tab === "channels" && (
          <ChannelWorkspace
            config={c}
            onChange={change}
            assets={assets}
            episodes={episodes}
            onJob={onJob}
            onError={onError}
            openSettings={openSettings}
          />
        )}
        {tab === "episodes" && (
          <div className="episodes-layout">
            <div className="panel form-card">
              <h3>Выпуски</h3>
              {!episodes.length ? (
                <p className="microcopy">
                  Выпусков пока нет. Создайте бесплатное демо или запустите
                  настроенное производство.
                </p>
              ) : (
                episodes.map((episode) => (
                  <div className="episode" key={episode.id}>
                    <span className="badge">
                      {statuses[episode.state] || episode.state}
                    </span>
                    <h3>{episode.topic || "Новый выпуск"}</h3>
                    {episode.video_url && (
                      <VideoPreview
                        src={episode.video_url}
                        mediaId={episode.id}
                        label="Готовый выпуск AutoTube"
                      />
                    )}
                    {episode.error && (
                      <p className="notice error">{episode.error}</p>
                    )}
                    {episode.next_attempt_at > 0 && <p className="muted">Следующая попытка: {new Date(episode.next_attempt_at * 1000).toLocaleString()}</p>}
                    {["failed", "interrupted", "cancelled"].includes(
                      episode.state,
                    ) && (
                      <button
                        className="button subtle"
                        onClick={() =>
                          post(`/autotube/jobs/${episode.id}/retry`)
                            .then(() => api("/autotube/status"))
                            .then(setStatus)
                            .catch((e) => onError(e.message))
                        }
                      >
                        Повторить выпуск
                      </button>
                    )}
                  </div>
                ))
              )}
            </div>
            <div className="panel form-card">
              <h3>Журнал процесса</h3>
              <div className="event-log">
                {(status.logs || [])
                  .slice(-40)
                  .reverse()
                  .map((event: any, i: number) => (
                    <div key={i}>
                      <time>
                        {typeof event === "object"
                          ? event.at || event.created || ""
                          : ""}
                      </time>
                      <p>
                        {typeof event === "string"
                          ? event
                          : event.message ||
                            event.detail ||
                            JSON.stringify(event)}
                      </p>
                    </div>
                  ))}
              </div>
              <button
                className="button subtle full"
                disabled={busy}
                onClick={() => perform("demo")}
              >
                <WandSparkles size={16} />
                Создать ещё одно демо
              </button>
            </div>
          </div>
        )}
      </div>
    </div>
  );
}
