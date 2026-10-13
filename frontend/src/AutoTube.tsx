import { useEffect, useState } from "react";
import {
  ArrowUpRight,
  CalendarDays,
  Check,
  CircleHelp,
  Play,
  Plus,
  Save,
  ShieldCheck,
  Square,
  Trash2,
  WandSparkles,
} from "lucide-react";
import { api, post, put, statuses } from "./api";
import type { Asset, Config, Job } from "./api";
import { StudioCat } from "./StudioIdentity";
import { Field, NumberField, Select, Toggle } from "./StudioTools";
import { Story } from "./Story";
import { VideoPreview } from "./VideoPreview";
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
  const patch = (key: string, values: Config) =>
    change({ [key]: { ...c[key], ...values } });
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
  const updateChannel = (index: number, values: Config) =>
    change({
      channels: c.channels.map((ch: Config, i: number) =>
        i === index ? { ...ch, ...values } : ch,
      ),
    });
  const episodes: Config[] = status.jobs || [];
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
        className={`autotube-content ${tab === "production" && c.production?.format === "story" ? "has-story" : ""}`}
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
                      : "Запустить производство"}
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
                <span>ФОРМАТ</span>
                <strong>{c.production?.format?.toUpperCase()}</strong>
              </div>
              <div>
                <span>КАНАЛЫ</span>
                <strong>
                  {c.channels?.length || 0}
                  <small> / 10</small>
                </strong>
              </div>
              <div>
                <span>МЕСЯЧНЫЙ ЛИМИТ</span>
                <strong>${c.budget?.monthly_limit_usd}</strong>
              </div>
              <div>
                <span>ПУБЛИКАЦИЯ</span>
                <strong>
                  {c.publishing?.enabled ? "Включена" : "Локально"}
                </strong>
              </div>
            </div>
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
            <div className="production-controls">
              <Select
                label="Производственный формат"
                value={c.production.format}
                options={[
                  ["edits", "Edits"],
                  ["story", "Story"],
                  ["faceless", "Faceless"],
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
            {c.production.format === "story" ? (
              <Story
                config={c.production.story}
                onChange={(v) =>
                  patch("production", {
                    story: { ...c.production.story, ...v },
                  })
                }
                onJob={onJob}
                onError={onError}
                job={job}
                assets={assets}
                nested
              />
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
                    <NumberField
                      label="Длительность выпуска, с"
                      value={c.production.target_duration_seconds}
                      min={1}
                      max={1800}
                      onChange={(v) =>
                        patch("production", { target_duration_seconds: v })
                      }
                    />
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
                  <Toggle
                    label="Проверка фактов и сценария"
                    value={c.editorial_review?.enabled}
                    onChange={(v) => patch("editorial_review", { enabled: v })}
                    hint="По умолчанию выключена. Техническая проверка MP4 выполняется всегда."
                  />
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
                ]}
                onChange={(v) => patch("llm", { provider: v })}
              />
              <Field label="Точный ID модели">
                <input
                  value={c.llm?.model || ""}
                  onChange={(e) => patch("llm", { model: e.target.value })}
                />
              </Field>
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
          <div className="channels-layout">
            <div className="panel form-card">
              <h3>Локальное расписание</h3>
              <Field label="Часовой пояс IANA">
                <input
                  value={c.timezone}
                  onChange={(e) => change({ timezone: e.target.value })}
                />
              </Field>
              <Toggle
                label="Запускать AutoTube с приложением"
                value={c.scheduler.auto_start}
                onChange={(v) => patch("scheduler", { auto_start: v })}
              />
              <NumberField
                label="Планировать на дней вперёд"
                value={c.scheduler.lookahead_days}
                min={1}
                max={35}
                onChange={(v) => patch("scheduler", { lookahead_days: v })}
              />
              <Toggle
                label="Публиковать готовые выпуски на YouTube"
                value={c.publishing.enabled}
                onChange={(v) => patch("publishing", { enabled: v })}
              />
              <Toggle
                label="Контент для детей"
                value={c.publishing.made_for_kids}
                onChange={(v) => patch("publishing", { made_for_kids: v })}
              />
              <p className="notice">
                <CircleHelp size={15} />
                Для производства компьютер должен быть включён. Публикация
                требует отдельного OAuth выбранного канала.
              </p>
              <button
                className="button subtle full"
                disabled={c.channels.length >= 10}
                onClick={() =>
                  change({
                    channels: [
                      ...c.channels,
                      {
                        id: `channel-${Date.now()}`,
                        name: `Канал ${c.channels.length + 1}`,
                        enabled: true,
                        youtube_channel_id: "",
                        schedule: [{ weekday: 0, time: "12:00", kind: "long" }],
                      },
                    ],
                  })
                }
              >
                <Plus size={16} />
                Добавить канал
              </button>
            </div>
            <div className="channel-list">
              {c.channels.map((channel: Config, i: number) => (
                <div className="panel form-card" key={channel.id}>
                  <div className="inline-actions">
                    <CalendarDays size={19} />
                    <h3>{channel.name}</h3>
                    <button
                      className="icon-button danger push-right"
                      aria-label={`Удалить канал ${channel.name}`}
                      onClick={() =>
                        change({
                          channels: c.channels.filter(
                            (_: unknown, j: number) => i !== j,
                          ),
                        })
                      }
                    >
                      <Trash2 size={16} />
                    </button>
                  </div>
                  <Field label="Название канала">
                    <input
                      value={channel.name}
                      onChange={(e) =>
                        updateChannel(i, { name: e.target.value })
                      }
                    />
                  </Field>
                  <Field label="YouTube Channel ID">
                    <input
                      value={channel.youtube_channel_id || ""}
                      placeholder="UC… · необязательно для локальных выпусков"
                      onChange={(e) =>
                        updateChannel(i, { youtube_channel_id: e.target.value })
                      }
                    />
                  </Field>
                  <Toggle
                    label="Канал активен"
                    value={channel.enabled}
                    onChange={(v) => updateChannel(i, { enabled: v })}
                  />
                  {channel.schedule.map((slot: Config, j: number) => (
                    <div className="fields-row" key={j}>
                      <Select
                        label="День недели"
                        value={slot.weekday}
                        options={[
                          "Понедельник",
                          "Вторник",
                          "Среда",
                          "Четверг",
                          "Пятница",
                          "Суббота",
                          "Воскресенье",
                        ].map((day, k) => [k, day])}
                        onChange={(v) =>
                          updateChannel(i, {
                            schedule: channel.schedule.map(
                              (s: Config, k: number) =>
                                j === k ? { ...s, weekday: Number(v) } : s,
                            ),
                          })
                        }
                      />
                      <Field label="Время">
                        <input
                          type="time"
                          value={slot.time}
                          onChange={(e) =>
                            updateChannel(i, {
                              schedule: channel.schedule.map(
                                (s: Config, k: number) =>
                                  j === k ? { ...s, time: e.target.value } : s,
                              ),
                            })
                          }
                        />
                      </Field>
                      <Select
                        label="Тип"
                        value={slot.kind}
                        options={["short", "long", "custom"]}
                        onChange={(v) =>
                          updateChannel(i, {
                            schedule: channel.schedule.map(
                              (s: Config, k: number) =>
                                j === k ? { ...s, kind: v } : s,
                            ),
                          })
                        }
                      />
                      <button
                        className="icon-button"
                        aria-label="Удалить время публикации"
                        onClick={() =>
                          updateChannel(i, {
                            schedule: channel.schedule.filter(
                              (_: unknown, k: number) => k !== j,
                            ),
                          })
                        }
                      >
                        <Trash2 size={15} />
                      </button>
                    </div>
                  ))}
                  <button
                    className="text-button"
                    onClick={() =>
                      updateChannel(i, {
                        schedule: [
                          ...channel.schedule,
                          { weekday: 1, time: "12:00", kind: "long" },
                        ],
                      })
                    }
                  >
                    + Добавить время
                  </button>
                </div>
              ))}
            </div>
          </div>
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
