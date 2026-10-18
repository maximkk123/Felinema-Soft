import { useEffect, useRef, useState } from "react";
import { CourseApproval } from "./CourseApproval";
import { CreativePolicyControls } from "./CreativePolicyControls";
import { CreativeOutputProfiles } from "./CreativeOutputProfiles";
import { FactualControls, FactualEpisodeEvidence } from "./FactualControls";
import {
  Check,
  Heart,
  Plus,
  Search,
  Save,
  Play,
  ArrowUpRight,
} from "lucide-react";
import { api, post, put, statuses } from "./api";
import type { Asset, Config, Job } from "./api";
import { Empty } from "./StudioIdentity";
import {
  Field,
  NumberField,
  OutputSettings,
  Select,
  Toggle,
} from "./StudioTools";
import { LanguageVoice } from "./LanguageVoice";
import { PronunciationControls } from "./PronunciationControls";
import { ContentLanguageProfile, effectiveContentLanguages, SubtitleDelivery } from "./ContentLanguages";
import { NicheResearchPanel } from "./NicheResearchPanel";
import { SubtitleGallery } from "./SubtitleGallery";
import { HookControls } from "./HookControls";
import { FilmControls } from "./FilmControls";
import { NetworkPanel } from "./NetworkPanel";
import { VideoPreview } from "./VideoPreview";
import { MonthlyBudget } from "./MonthlyBudget";
import { ThumbnailGallery } from "./ThumbnailGallery";
import { BrandingControls } from "./BrandingControls";
import { ChannelOnboarding } from "./ChannelOnboarding";
import { BrandProjects } from "./BrandProjects";
import { ProviderCatalog } from "./ProviderCatalog";
import { VisualReferences } from "./VisualReferences";
import { StoryVideoReferences } from "./StoryVideoReferences";
import { OpenAIImageControls } from "./OpenAIImageControls";
import { LocalImageControls } from "./LocalImageControls";
import { ChannelAgentProviders } from "./ChannelAgentProviders";
import { CreativePresetTools } from "./CreativePresetTools";
import { CourseCandidatePreview } from "./CourseCandidatePreview";
import { CourseSetupCosts } from "./CourseSetupCosts";
import { CourseProposalSource } from "./CourseProposalSource";
import { DeleteChannelProfile } from "./DeleteChannelProfile";
import { ProviderPacksButton } from "./ProviderPacks";

const sections = [
  ["overview", "Обзор"],
  ["niche", "Ниша и контент"],
  ["format", "Формат и исходники"],
  ["style", "Стиль"],
  ["publishing", "Обложки и публикация"],
  ["budget", "API и бюджет"],
  ["schedule", "Планировщик"],
  ["history", "Тест и история"],
];
const formats: [string, string][] = [
  ["story", "Story"],
  ["faceless", "Faceless"],
  ["edits", "Edits"],
  ["autocut", "AutoCut"],
  ["general", "General"],
];
const characters: [string, string][] = [
  ["auto", "Автоматически по сюжету"],
  ["new_per_story", "Новые персонажи"],
  ["recurring", "Повторяющиеся персонажи / серия"],
  ["none", "Без персонажей"],
];

export function ChannelWorkspace({
  config: c,
  onChange: change,
  assets,
  episodes,
  onJob,
  onError,
  openSettings,
}: {
  config: Config;
  onChange: (patch: Config) => void;
  assets: Asset[];
  episodes: Config[];
  onJob: (job: Job) => void;
  onError: (message: string) => void;
  openSettings: () => void;
}) {
  const [selected, setSelected] = useState(c.channels?.[0]?.id || "");
  const [section, setSection] = useState("overview");
  const [showBrandProjects, setShowBrandProjects] = useState(false);
  const [connectionQuota, setConnectionQuota] = useState<Config>({});
  useEffect(() => { void api<Config>("/autotube/connection-quota").then(setConnectionQuota).catch(() => {}); }, [c.channels]);
  const [query, setQuery] = useState("");
  const [filter, setFilter] = useState("all");
  const [busy, setBusy] = useState(false);
  const [saved, setSaved] = useState(false);
  useEffect(() => {
    setSaved(false);
  }, [c]);
  const [course, setCourse] = useState<Config>({});
  const [courseDraft, setCourseDraft] = useState<Config>({});
  const [editingCourse, setEditingCourse] = useState(false);
  const [testPreview, setTestPreview] = useState(true);
  const [testApproved, setTestApproved] = useState(false);
  const [estimate, setEstimate] = useState<Config | null>(null);
  const [workingForecast, setWorkingForecast] = useState<Config | null>(null);
  const [testEstimate, setTestEstimate] = useState<Config | null>(null);
  const [accounts, setAccounts] = useState<Config[]>([]);
  const [oauth, setOauth] = useState<Config | null>(null);
  const channels: Config[] = c.channels || [];
  const channel = channels.find((ch) => ch.id === selected) || channels[0];
  const production: Config = channel?.production || c.production || {};
  const story: Config = production.story || {};
  const project: Config = production.project_config || {};
  const isStory = ["story", "faceless"].includes(production.format);
  const activeIds: string[] = c.scheduler?.active_channel_ids || [];
  const selectedId = channel?.id;
  const selectedChannelRef = useRef(selectedId);
  selectedChannelRef.current = selectedId;
  const bodyRef = useRef<HTMLFieldSetElement>(null);
  useEffect(() => {
    bodyRef.current?.scrollTo({ top: 0 });
  }, [section, selectedId]);
  const patch = (p: Config) => {
    change({
      channels: channels.map((ch) =>
        ch.id === selectedId ? { ...ch, ...p } : ch,
      ),
    });
    setSaved(false);
    setTestEstimate(null);
    setWorkingForecast(null);
  };
  const prod = (p: Config) => patch({ production: { ...production, ...p } });
  const storyChange = (p: Config) => prod({ story: { ...story, ...p } });
  const budgetChange = (p: Config) =>
    patch({ budget: { ...channel.budget, ...p } });
  const nicheChange = (p: Config) =>
    patch({ niche: { ...channel.niche, ...p } });
  const projectChange = (p: Config) =>
    prod({ project_config: { ...project, ...p } });
  const refreshCourse = async () => {
    if (!selectedId) return;
    setCourse(await api(`/autotube/channels/${selectedId}/course`));
  };
  useEffect(() => {
    let alive = true;
    setCourse({});
    setEditingCourse(false);
    setEstimate(null);
    setTestEstimate(null);
    setTestApproved(false);
    if (selectedId)
      api(`/autotube/channels/${selectedId}/course`)
        .then((r) => {
          if (alive) setCourse(r);
        })
        .catch(() => {});
    return () => {
      alive = false;
    };
  }, [selectedId]);
  useEffect(() => {
    api<Config[]>("/youtube/accounts")
      .then(setAccounts)
      .catch(() => {});
  }, []);
  useEffect(() => {
    if (!oauth?.id || !["pending", "connecting"].includes(oauth.status)) return;
    const timer = setInterval(
      () =>
        api<Config>(`/youtube/connect/${oauth.id}`)
          .then(async (r) => {
            setOauth(r);
            if (r.status === "connected")
              setAccounts(await api("/youtube/accounts"));
          })
          .catch((e) => onError(e.message)),
      1500,
    );
    return () => clearInterval(timer);
  }, [oauth?.id, oauth?.status]);
  const save = async () => {
    await put("/autotube/config", { config: c });
    setSaved(true);
  };
  const action = async (fn: () => Promise<void>, persist = true) => {
    setBusy(true);
    try {
      if (persist) await save();
      await fn();
    } catch (e) {
      onError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const propose = () =>
    action(async () => {
      await post(`/autotube/channels/${selectedId}/niche/propose`, {
        mode: channel.niche?.mode || "auto",
        text: channel.niche?.text || "",
        reference_asset_ids: channel.niche?.reference_asset_ids || [],
        method: channel.niche?.proposal_method || "local",
      });
      await refreshCourse();
      setSection("niche");
    });
  const decide = (decision: string) =>
    action(async () => {
      await post(`/autotube/channels/${selectedId}/course/${decision}`, {
        candidate_id: course.candidate?.id || course.candidate?.candidate_id,
        version: course.candidate?.version,
      });
      await refreshCourse();
      const fresh = await api<Config>("/autotube/config");
      change({ channels: fresh.channels });
    });
  const proposeAnother = () => action(async () => {
    await post(`/autotube/channels/${selectedId}/course/reject`, {
      candidate_id: course.candidate.id || course.candidate.candidate_id,
      version: course.candidate.version,
    });
    try {
      await post(`/autotube/channels/${selectedId}/niche/propose`, {
        mode: channel.niche?.mode || "auto", text: channel.niche?.text || "",
        reference_asset_ids: channel.niche?.reference_asset_ids || [],
        method: channel.niche?.proposal_method || "local",
      });
    } finally {
      await refreshCourse();
    }
  });
  const add = async () => {
    if (channels.length >= 100) return;
    await action(async () => {
      const defaults = await api("/story/defaults");
      const id = `channel-${Date.now()}`;
      const added = {
        id,
        name: `Канал ${channels.length + 1}`,
        enabled: true,
        operating_mode: "manual",
        scheduler_enabled: false,
        timezone: c.timezone || "Europe/Minsk",
        language: "ru",
        favorite: false,
        niche: {
          mode: "auto",
          text: "",
          reference_asset_ids: [],
          require_initial_approval: true,
          trust_auto_selection: false,
        },
        active_course_id: null,
        network_profile_id: null,
        budget: {
          target_per_video_usd: 1.5,
          hard_per_video_usd: 2,
          daily_limit_usd: 20,
          monthly_limit_usd: 60,
          allowed_variance_pct: 15,
          economy_policy: "pause",
        },
        publishing: { ...c.publishing, enabled: false },
        production: {
          ...structuredClone(c.production),
          format: "story",
          story: defaults,
          source_asset_ids: [],
        },
        youtube_channel_id: "",
        schedule: [{ weekday: 0, time: "12:00", kind: "long" }],
      };
      change({ channels: [...channels, added] });
      setSelected(id);
      setSection("niche");
    }, false);
  };
  const duplicate = () => {
    if (!channel || channels.length >= 100) return;
    const id = `channel-${Date.now()}`;
    const copy = {
      ...structuredClone(channel),
      id,
      name: `${channel.name} · копия`,
      youtube_channel_id: "",
      operating_mode: "manual",
      scheduler_enabled: false,
      active_course_id: null,
      network_profile_id: null,
      network_profile_version: null,
      profile_version: 1,
      publishing: { ...channel.publishing, enabled: false },
    };
    change({ channels: [...channels, copy] });
    setSelected(id);
  };
  const removeChannel = async () => {
    const id = selectedId;
    if (!id) return;
    setBusy(true);
    try {
      const stored = await api<Config>("/autotube/channels");
      // Newly created unsaved drafts have no server profile to retire.
      if (stored.channels.some((item: Config) => item.id === id))
        await api(`/autotube/channels/${encodeURIComponent(id)}`, { method: "DELETE" });
      const remaining = channels.filter((item) => item.id !== id);
      change({ channels: remaining, scheduler: {
        ...c.scheduler, active_channel_ids: activeIds.filter((item) => item !== id),
      } });
      setSelected(remaining[0]?.id || "");
      setSection("overview");
      setQuery("");
      setFilter("all");
    } finally { setBusy(false); }
  };
  const visible = channels.filter(
    (ch) =>
      `${ch.name} ${ch.id}`.toLowerCase().includes(query.toLowerCase()) &&
      (filter === "all" ||
        (filter === "favorites" && ch.favorite) ||
        (filter === "active" && activeIds.includes(ch.id)) ||
        (filter === "manual" && ch.operating_mode === "manual")),
  );
  const currentEpisodes = episodes.filter(
    (e) => (e.channel_id || e.channel) === selectedId,
  );
  const candidate: Config | undefined = course.candidate;
  const activeCourse = course.active;
  const cp = candidate?.profile || candidate?.course || candidate || {};
  if (showBrandProjects) return <BrandProjects onClose={() => setShowBrandProjects(false)} onOpenChannel={async (id, destination = "publishing") => {
    const value = await api<Config>("/autotube/config"); change(value); setSelected(id); setSection(destination); setShowBrandProjects(false);
  }} />;
  if (!channel)
    return (
      <Empty title="Начните с проекта канала">
        <button className="button primary" onClick={add}>
          Создать проект канала
        </button>
      </Empty>
    );
  return (
    <div className="channel-workspace">
      <aside className="channel-sidebar" aria-label="Список каналов">
        <div className="channel-count">
          <strong>
            {connectionQuota.verified_distinct_connected ?? "?"}
            <small> / 100 подключённых</small>
          </strong>
          <span>{channels.length} локальных профилей · {activeIds.length} в активной группе</span>
        </div>
        <div className="search-field">
          <Search size={15} />
          <input
            aria-label="Поиск каналов"
            value={query}
            onChange={(e) => setQuery(e.target.value)}
            placeholder="Найти канал"
          />
        </div>
        <Select
          label="Фильтр каналов"
          value={filter}
          options={[
            ["all", "Все каналы"],
            ["favorites", "Избранные"],
            ["active", "Активная группа"],
            ["manual", "Ручная работа"],
          ]}
          onChange={setFilter}
        />
        <div className="channel-nav-list">
          {visible.map((ch) => (
            <button
              className={`channel-nav-item ${ch.id === selectedId ? "selected" : ""}`}
              key={ch.id}
              onClick={() => setSelected(ch.id)}
              aria-pressed={ch.id === selectedId}
            >
              <span className="channel-avatar">{ch.name.slice(0, 1)}</span>
              <span>
                <strong>{ch.name}</strong>
                <small>
                  {ch.youtube_channel_id
                    ? "YouTube подключён"
                    : "Локальный профиль"}{" "}
                  · {ch.operating_mode === "autotube" ? "AutoTube" : "Вручную"}
                </small>
              </span>
              {ch.favorite && <Heart size={12} fill="currentColor" />}
            </button>
          ))}
        </div>
        <button className="button primary full" disabled={busy} onClick={() => setShowBrandProjects(true)}><Plus size={15} />Создать новый канал</button>
        <button className="button subtle full" disabled={busy} onClick={() => { setSection("publishing"); }}>Подключить существующий канал</button>
        <button
          className="button subtle full"
          disabled={channels.length >= 1000 || busy}
          onClick={add}
        >
          <Plus size={15} />
          Создать проект канала
        </button>
      </aside>
      <div className="channel-page">
        <header className="channel-page-header">
          <div className="channel-title">
            <span className="channel-avatar large">
              {channel.name.slice(0, 1)}
            </span>
            <div>
              <span className="eyebrow">ВАШЕ ПРОСТРАНСТВО КАНАЛА</span>
              <h2>{channel.name}</h2>
              <small>
                {channel.youtube_channel_id ||
                  "Проект канала · YouTube ещё не подключён"}
              </small>
            </div>
          </div>
          <div className="inline-actions">
            <ProviderPacksButton mode={production.format || "all"} channelId={selectedId} label="Наборы для этого формата" />
            <DeleteChannelProfile key={selectedId} name={channel.name} disabled={busy} onDelete={removeChannel} />
            <button
              className="icon-button"
              aria-label="Закрепить канал"
              aria-pressed={!!channel.favorite}
              onClick={() => patch({ favorite: !channel.favorite })}
            >
              <Heart
                size={17}
                fill={channel.favorite ? "currentColor" : "none"}
              />
            </button>
            <button
              className="button subtle"
              aria-label="Сохранить канал"
              disabled={busy}
              onClick={() => action(async () => {})}
            >
              {saved ? <Check size={15} /> : <Save size={15} />}
              {saved ? "Сохранено" : "Сохранить канал"}
            </button>
          </div>
        </header>
        <div className="channel-mode-row">
          <div className="segmented" aria-label="Режим выбранного канала">
            <button
              aria-pressed={channel.operating_mode !== "autotube"}
              onClick={() => patch({ operating_mode: "manual" })}
            >
              Ручная работа
            </button>
            <button
              aria-pressed={channel.operating_mode === "autotube"}
              onClick={() => patch({ operating_mode: "autotube" })}
            >
              AutoTube
            </button>
          </div>
          <span className="microcopy">
            {channel.operating_mode === "autotube"
              ? "Новые выпуски по сохранённому курсу и расписанию"
              : "Каждое новое производство запускаете вы"}
          </span>
        </div>
        <nav className="channel-section-tabs" aria-label="Разделы канала">
          {sections.map(([id, title]) => (
            <button
              key={id}
              aria-current={section === id ? "page" : undefined}
              onClick={() => setSection(id)}
            >
              {title}
            </button>
          ))}
        </nav>
        <fieldset
          ref={bodyRef}
          className="channel-section-body"
          disabled={busy}
        >
          {section === "overview" && (
            <div className="channel-two-columns">
              <section className="channel-card">
                <span className="eyebrow">ОДИН КУРС · НОВЫЕ ИСТОРИИ</span>
                <h3>
                  {activeCourse
                    ? "Курс принят"
                    : candidate
                      ? "Ожидает первого решения"
                      : "Выберите направление"}
                </h3>
                <p>
                  {activeCourse?.profile?.niche ||
                    activeCourse?.profile?.topic ||
                    "AutoTube предложит нишу и стиль. После принятия они сохраняются, а сюжеты каждого выпуска будут новыми."}
                </p>
                <button
                  className="button primary"
                  onClick={() => setSection("niche")}
                >
                  Задать нишу
                </button>
                <button
                  className="text-button"
                  onClick={duplicate}
                  disabled={channels.length >= 100}
                >
                  Скопировать профиль без OAuth
                </button>
                <Field label="Название канала">
                  <input
                    value={channel.name}
                    onChange={(e) => patch({ name: e.target.value })}
                  />
                </Field>
              </section>
              <section className="channel-card">
                <h3>Готовность канала</h3>
                <dl className="facts">
                  <dt>Формат</dt>
                  <dd>{production.format?.toUpperCase()}</dd>
                  <dt>Язык</dt>
                  <dd>{channel.language}</dd>
                  <dt>Курс</dt>
                  <dd>
                    {activeCourse
                      ? `Версия ${activeCourse.version}`
                      : "Начальное одобрение"}
                  </dd>
                  <dt>Активная группа</dt>
                  <dd>
                    {activeIds.includes(selectedId) ? "Выбран" : "Не выбран"}
                  </dd>
                  <dt>API на выпуск</dt>
                  <dd>
                    Цель ${channel.budget?.target_per_video_usd ?? 1.5} · предел
                    ${channel.budget?.hard_per_video_usd ?? 2}
                  </dd>
                  <dt>Последний выпуск</dt>
                  <dd>{currentEpisodes[0]?.topic || "Пока нет"}</dd>
                </dl>
                {channel.pause_reason && (
                  <p className="notice error">{channel.pause_reason}</p>
                )}
                <button
                  className="button subtle"
                  onClick={() => setSection("history")}
                >
                  Проверить контент
                </button>
              </section>
            </div>
          )}
          {section === "niche" && (
            <div className="channel-two-columns">
              <NicheResearchPanel key={channel.id} channelId={channel.id} language={channel.language || "ru"} niche={channel.niche || {}} onChange={nicheChange} onConnect={() => setSection("publishing")} />
              <CourseSetupCosts key={`course-costs:${channel.id}`} channelId={channel.id} busy={busy} />
              <section className="channel-card">
                <h3>Задать нишу</h3>
                <Select
                  label="Источник направления"
                  value={channel.niche?.mode || "auto"}
                  options={[
                    ["auto", "Предложить направление без исходной темы"],
                    ["references", "По моим материалам"],
                  ]}
                  onChange={(v) => nicheChange({ mode: v })}
                />
                {channel.niche?.mode === "references" && (
                  <>
                    <Field label="Текст ниши">
                      <textarea
                        rows={5}
                        value={channel.niche?.text || ""}
                        onChange={(e) => nicheChange({ text: e.target.value })}
                        placeholder="Достаточно текста, картинки или видео — можно что-то одно"
                      />
                    </Field>
                    <div className="asset-choice-list">
                      {assets
                        .filter((a) => ["image", "video"].includes(a.category))
                        .map((a) => (
                          <Toggle
                            key={a.id}
                            label={a.name}
                            value={(
                              channel.niche?.reference_asset_ids || []
                            ).includes(a.id)}
                            onChange={(v) =>
                              nicheChange({
                                reference_asset_ids: v
                                  ? [
                                      ...(channel.niche?.reference_asset_ids ||
                                        []),
                                      a.id,
                                    ]
                                  : channel.niche.reference_asset_ids.filter(
                                      (id: string) => id !== a.id,
                                    ),
                              })
                            }
                          />
                        ))}
                    </div>
                    <Field label="Что взять из референсов">
                      <input
                        value={channel.niche?.reference_preferences || ""}
                        onChange={(e) =>
                          nicheChange({ reference_preferences: e.target.value })
                        }
                        placeholder="Необязательно: стиль, атмосфера, структура"
                      />
                    </Field>
                  </>
                )}
                <Select
                  label="Исполнитель предложения ниши"
                  value={channel.niche?.proposal_method || "local"}
                  options={[
                    ["local", "Готовые локальные шаблоны · $0 API"],
                    ["api", "Выбранная модель редактора: локально или через API"],
                  ]}
                  onChange={(v) => nicheChange({ proposal_method: v })}
                />
                <div className="notice">
                  {(channel.niche?.proposal_method || "local") === "local" ? <p>
                    Сейчас выбран готовый шаблон. Без своего текста программа использует четыре заранее заданных направления; повтор запроса сохраняет тот же вариант. Исследование YouTube этот исполнитель не использует.
                  </p> : <p>
                    Предложение создаёт выбранная модель редактора. Для выбора по данным YouTube сначала получите наблюдения в панели исследования. Платный провайдер требует настроенного ключа и разрешённого бюджета.
                  </p>}
                  <button className="text-button" onClick={() => setSection("budget")}>Настроить модель редактора</button>
                </div>
                <Toggle
                  label="Сначала одобрить нишу"
                  value={channel.niche?.require_initial_approval ?? true}
                  onChange={(v) => nicheChange({ require_initial_approval: v })}
                />
                <Toggle
                  label="Доверить первоначальный выбор софту"
                  value={channel.niche?.trust_auto_selection || false}
                  onChange={(v) => nicheChange({ trust_auto_selection: v })}
                />
                <button
                  className="button primary"
                  disabled={busy}
                  onClick={propose}
                >
                  Предложить нишу и стиль
                </button>
                {candidate && <button className="button subtle" disabled={busy || editingCourse} onClick={proposeAnother}>
                  Не подходит — предложить другую
                </button>}
                <p className="microcopy">
                  Повтор обычного запроса сохраняет прежний выбор и результат модели. «Не подходит — предложить другую» отклоняет текущую версию и запрашивает новый вариант выбранным способом; API-модель может потребовать новый расход. Заданная вами тема остаётся ограничением.
                </p>
                <p className="microcopy">
                  Локальные правила измеряют палитру и технические признаки;
                  содержание картинки или видео они не распознают. Смысловой анализ использует
                  выбранную локальную или API-модель редактора; внешние запросы требуют разрешённого бюджета. Выбор ниши
                  сохраняется для этого канала и сам не включает публикацию.
                </p>
              </section>
              <section className="channel-card">
                <h3>
                  {candidate
                    ? "Предложенный курс"
                    : "Здесь появится предложение"}
                </h3>
                {candidate ? (
                  <>
                    <span className="badge">
                      {candidate.state} · версия {candidate.version}
                    </span>
                    <CourseApproval course={candidate} />
                    <CourseProposalSource course={candidate} />
                    {candidate.evidence?.production_feasibility && <div className="notice">
                      <p>Проверка производства: {candidate.evidence.production_feasibility.status}.</p>
                      {[...(candidate.evidence.production_feasibility.reasons || []), ...(candidate.evidence.production_feasibility.unknowns || [])].map((reason: string) => <p key={reason}>{reason}</p>)}
                      <p>При одобрении программа повторно проверит актуальный профиль. Качество будущего выпуска и права на материалы оцениваются отдельно.</p>
                    </div>}
                    {editingCourse ? (
                      <>
                        {[
                          ["niche", "Ниша курса"],
                          ["brief", "Направление и подача"],
                          ["audience", "Аудитория курса"],
                          ["genre", "Жанр курса"],
                        ].map(([key, label]) => (
                          <Field key={key} label={label}>
                            <textarea
                              aria-label={label}
                              rows={2}
                              value={courseDraft[key] || ""}
                              onChange={(e) =>
                                setCourseDraft({
                                  ...courseDraft,
                                  [key]: e.target.value,
                                })
                              }
                            />
                          </Field>
                        ))}
                        <Field label="Название визуального стиля">
                          <input
                            aria-label="Название визуального стиля"
                            value={courseDraft.visual_style?.name || ""}
                            onChange={(e) =>
                              setCourseDraft({
                                ...courseDraft,
                                visual_style: {
                                  ...courseDraft.visual_style,
                                  name: e.target.value,
                                },
                              })
                            }
                          />
                        </Field>
                        <Field label="Описание визуального стиля">
                          <textarea
                            aria-label="Описание визуального стиля"
                            rows={3}
                            value={courseDraft.visual_style?.description || ""}
                            onChange={(e) =>
                              setCourseDraft({
                                ...courseDraft,
                                visual_style: {
                                  ...courseDraft.visual_style,
                                  description: e.target.value,
                                },
                              })
                            }
                          />
                        </Field>
                        <Select
                          label="Персонажи курса"
                          value={courseDraft.character_policy || "auto"}
                          options={characters}
                          onChange={(v) =>
                            setCourseDraft({
                              ...courseDraft,
                              character_policy: v,
                            })
                          }
                        />
                        <Field label="Первые темы курса · по одной на строке">
                          <textarea aria-label="Первые темы курса · по одной на строке" rows={5} value={(courseDraft.first_topics || []).join("\n")} onChange={e => setCourseDraft({ ...courseDraft, first_topics: e.target.value.split("\n") })} />
                        </Field>
                        {candidate.evidence?.discovery_id && <>
                          <Field label="ID карточки исследования"><input value={courseDraft.research_card_id || ""} onChange={e => setCourseDraft({ ...courseDraft, research_card_id: e.target.value || null })} /></Field>
                          <Select label="Материалы для предложенного курса" value={courseDraft.production_requirements?.media_origin || "generated"}
                            options={[["generated", "Новые сгенерированные иллюстрации"], ["provided", "Собственные зарегистрированные иллюстрации"], ["recording", "Новая съёмка реального мира"]]}
                            onChange={v => setCourseDraft({ ...courseDraft, production_requirements: { ...courseDraft.production_requirements, media_origin: v } })} />
                          <Toggle label="Курсу требуется движение объектов каждой сцены" value={courseDraft.production_requirements?.object_motion_required || false}
                            onChange={v => setCourseDraft({ ...courseDraft, production_requirements: { ...courseDraft.production_requirements, object_motion_required: v } })} />
                          <Toggle label="Курсу требуется постоянный персонаж" value={courseDraft.production_requirements?.recurring_subject_required || false}
                            onChange={v => setCourseDraft({ ...courseDraft, production_requirements: { ...courseDraft.production_requirements, recurring_subject_required: v } })} />
                        </>}
                        <button
                          className="button primary"
                          onClick={() =>
                            action(async () => {
                              await post(
                                `/autotube/channels/${selectedId}/course/edit`,
                                {
                                  candidate_id:
                                    candidate.id || candidate.candidate_id,
                                  version: candidate.version,
                                  profile: { ...courseDraft, first_topics: (courseDraft.first_topics || []).map((topic: string) => topic.trim()).filter(Boolean) },
                                },
                              );
                              await refreshCourse();
                              setEditingCourse(false);
                            })
                          }
                        >
                          Сохранить новую версию
                        </button>
                      </>
                    ) : (
                      <>
                        <CourseSummary profile={cp} />
                        <CourseCandidatePreview channelId={selectedId} candidate={candidate} assets={assets} config={c} busy={busy} action={action} onJob={onJob} />
                        <div className="inline-actions">
                          <button
                            className="button primary"
                            disabled={busy || candidate.state === "rejected"}
                            onClick={() => decide("approve")}
                          >
                            Одобрить нишу и стиль
                          </button>
                          <button
                            className="button subtle"
                            disabled={busy}
                            onClick={() => {
                              setCourseDraft(structuredClone(cp));
                              setEditingCourse(true);
                            }}
                          >
                            Изменить
                          </button>
                          <button
                            className="text-button"
                            onClick={() => setSection("overview")}
                          >
                            Решить позже
                          </button>
                        </div>
                      </>
                    )}
                  </>
                ) : (
                  <p>
                    Можно оставить тему пустой. Принятый стиль закрепится за
                    этим каналом, а постоянные персонажи останутся опцией.
                  </p>
                )}
                {activeCourse && (
                  <details>
                    <summary>
                      Действующий курс · версия {activeCourse.version}
                    </summary>
                    <CourseSummary
                      profile={activeCourse.profile || activeCourse}
                    />
                    <CourseApproval course={activeCourse} />
                    <CourseProposalSource course={activeCourse} />
                    <button className="button subtle" disabled={busy || Boolean(candidate)}
                      onClick={() => action(async () => {
                        const next = await post<Config>(`/autotube/channels/${selectedId}/course/revise-active`, { active_id: activeCourse.id, version: activeCourse.version });
                        if (selectedChannelRef.current !== selectedId) return;
                        setCourse(next);
                        setCourseDraft(structuredClone(next.candidate.profile));
                        setEditingCourse(true);
                      }, false)}>Изменить действующий курс</button>
                    {candidate && <p className="microcopy">Сначала завершите решение по существующему предложению или отредактируйте его. Незавершённые правки сохраняются.</p>}
                  </details>
                )}
                <CreativePresetTools key={selectedId} channelId={selectedId} course={course} beforeWrite={save} onChange={setCourse} />
              </section>
            </div>
          )}
          {section === "format" && (
            <div className="channel-two-columns">
              <section className="channel-card">
                <h3>Формат и исходники</h3>
                <FactualControls key={selectedId} production={production} onChange={prod} channelId={selectedId} />
                <Select
                  label="Формат канала"
                  value={production.format}
                  options={formats}
                  onChange={async (v) => {
                    try {
                      const defaults = ["story", "faceless"].includes(v)
                        ? await api("/story/defaults")
                        : await api(`/defaults/${v}`);
                      prod({
                        format: v,
                        ...(["story", "faceless"].includes(v)
                          ? { story: { ...defaults, ...story } }
                          : {
                              project_config: {
                                ...defaults,
                                ...project,
                                mode: v,
                              },
                            }),
                      });
                    } catch (e) {
                      onError((e as Error).message);
                    }
                  }}
                />
                {production.format !== "autocut" && <NumberField
                  label="Минимальная длительность выпуска, с"
                  value={production.target_duration_seconds ?? story.duration_min_seconds ?? story.target_duration_seconds ?? 60}
                  min={1}
                  max={7200}
                  onChange={(v) =>
                    prod({
                      target_duration_seconds: v,
                      ...(isStory
                        ? { story: { ...story, duration_mode: "minimum", duration_min_seconds: v, target_duration_seconds: v } }
                        : {}),
                    })
                  }
                />}
                {production.format !== "autocut" && <p className="microcopy">
                  Это нижняя граница. Полный материал и завершение сохраняются,
                  поэтому выпуск может быть длиннее. Пустые паузы и обрезка ради
                  указанного числа не используются.
                </p>}
                {isStory && ["exact", "range"].includes(story.duration_mode) && <p className="notice">
                  В дополнительных настройках Story выбран {story.duration_mode === "exact" ? "точный хронометраж" : "диапазон длительности"}.
                  Изменение минимума переключит выпуск на режим «Не короче указанного».
                </p>}
                {production.format === "autocut" && <div className="fields-row">
                  {([['min_duration', 'Минимум, с', 15], ['max_duration', 'Максимум, с', 60]] as const).map(([key, label, fallback]) =>
                    <NumberField key={key} label={label} value={project.autocut?.[key] ?? fallback} min={1} max={14400}
                      onChange={value => projectChange({ autocut: { ...project.autocut, [key]: value } })} />)}
                </div>}
                {isStory && (
                  <>
                    <NumberField
                      label="Количество сцен / изображений"
                      value={story.generation_count || 20}
                      min={1}
                      max={200}
                      onChange={(v) => storyChange({ generation_count: v })}
                    />
                    <Select
                      label="Персонажи"
                      value={story.character_mode || "auto"}
                      options={characters}
                      onChange={(v) => storyChange({ character_mode: v })}
                    />
                    <Field label="Необязательные правила персонажей">
                      <textarea
                        rows={3}
                        value={story.characters || ""}
                        onChange={(e) =>
                          storyChange({ characters: e.target.value })
                        }
                      />
                    </Field>
                    <p className="notice">
                      Story и Faceless создают новые сцены из курса канала.
                      Исходники для каждого выпуска не обязательны.
                    </p>
                  </>
                )}
                <Field label="Мастер-промпт канала">
                  <textarea
                    rows={5}
                    value={production.master_prompt || ""}
                    onChange={(e) => prod({ master_prompt: e.target.value })}
                  />
                </Field>
              </section>
              <section className="channel-card">
                <h3>Качество и медиапул</h3>
                {isStory ? (
                  <OutputSettings config={story} change={storyChange} story />
                ) : (
                  <>
                    <Select
                      label="Разрешение канала"
                      value={production.resolution || "1080p"}
                      options={["480p", "720p", "1080p", "1440p", "2160p"]}
                      onChange={(v) =>
                        prod({
                          resolution: v,
                          project_config: {
                            ...project,
                            resolution: parseInt(v),
                          },
                        })
                      }
                    />
                    <Select
                      label="Кадр канала"
                      value={production.aspect_ratio || "horizontal"}
                      options={[
                        ["horizontal", "16:9"],
                        ["vertical", "9:16"],
                        ["square", "1:1"],
                      ]}
                      onChange={(v) => prod({ aspect_ratio: v })}
                    />
                    <div className="asset-choice-list">
                      {assets
                        .filter((a) => ["video", "image"].includes(a.category))
                        .map((a) => (
                          <Toggle
                            key={a.id}
                            label={a.name}
                            value={(production.source_asset_ids || []).includes(
                              a.id,
                            )}
                            onChange={(v) =>
                              prod({
                                source_asset_ids: v
                                  ? [
                                      ...(production.source_asset_ids || []),
                                      a.id,
                                    ]
                                  : production.source_asset_ids.filter(
                                      (id: string) => id !== a.id,
                                    ),
                              })
                            }
                          />
                        ))}
                    </div>
                    <Toggle
                      label="Права на материалы подтверждены"
                      value={production.rights_confirmed || false}
                      onChange={(v) => prod({ rights_confirmed: v })}
                    />
                    <Select
                      label="Повторное использование медиапула"
                      value={channel.media_reuse_policy || "unused_intervals"}
                      options={[
                        [
                          "unused_intervals",
                          "Только неиспользованные интервалы",
                        ],
                        [
                          "allow_reviewed_reuse",
                          "Разрешённое повторное использование",
                        ],
                      ]}
                      onChange={(v) => patch({ media_reuse_policy: v })}
                    />
                    <p className="microcopy">
                      При исчерпании медиапула канал ожидает материалы. Другие
                      каналы продолжают работу.
                    </p>
                  </>
                )}
                {["edits", "autocut"].includes(production.format) &&
                  project.mode && (
                    <FilmControls
                      mode={production.format}
                      config={project}
                      onChange={projectChange}
                    />
                  )}
              </section>
            </div>
          )}
          {section === "style" && (
            <div className="channel-two-columns">
              <section className="channel-card">
                <h3>Язык, голос и визуальный стиль</h3>
                <ContentLanguageProfile value={channel} onChange={patch}/>
                <PronunciationControls label="Словарь произношения канала" value={channel.pronunciation} onChange={pronunciation=>patch({pronunciation})}/>
                <p className="microcopy">Это языки канала по умолчанию. Явные языки в настройках Story имеют приоритет; готовые переводы редактируются в Story. Выбор языка голоса ниже закрепляет его для текущего формата.</p>
                <LanguageVoice
                  key={channel.id}
                  languageLabel="Язык голоса формата"
                  config={{ ...story, channel_id:channel.id, pronunciation_inherited:story.pronunciation==null&&Boolean(channel.pronunciation?.entries?.length), preview_pronunciation:story.pronunciation??channel.pronunciation, language: effectiveContentLanguages({language:channel.language,language_profile:{...channel.language_profile,...Object.fromEntries(Object.entries(story.language_profile || {}).filter(([,v])=>v!=null))}}).voice_locale }}
                  onChange={({language,...p}) => storyChange({...p,...(language ? {language_profile:{...story.language_profile,voice_locale:language}} : {})})}
                />
                <Field label="Фиксированный визуальный стиль">
                  <textarea
                    rows={5}
                    value={story.visual_style || ""}
                    onChange={(e) =>
                      storyChange({ visual_style: e.target.value })
                    }
                  />
                </Field>
                {isStory && <StoryVideoReferences value={story} assets={assets} onChange={storyChange} />}
                {isStory && <CreativePolicyControls key={channel.id} config={story} onChange={storyChange} course={activeCourse || undefined} />}
                {isStory && <CreativeOutputProfiles key={channel.id + "-output"} config={story} profiles={production.story_output_profiles || {}} onChange={value => prod({ story_output_profiles: value })} />}
                {isStory && <VisualReferences value={story} assets={assets} onChange={storyChange} />}
                <Select
                  label="Изображения канала"
                  value={story.image_provider || "demo"}
                  options={[
                    ["demo", "Процедурный образец"],
                    ["local", "Локальный Stable Diffusion 1.x"],
                    ["fal", "fal.ai · изображения"],
                    ["openai", "OpenAI · GPT Image Sunburst / Flare"],
                    ["assets", "Собственные изображения"],
                  ]}
                  onChange={(v) =>
                    storyChange({
                      image_provider: v,
                      paid_generation_approved: false,
                    })
                  }
                />
                {story.image_provider === "openai" && <OpenAIImageControls value={story.openai_image || {}} story={story} onChange={(p) => storyChange({ openai_image: { ...story.openai_image, ...p } })} />}
                {story.image_provider === "local" && <LocalImageControls key={channel.id} config={story} onChange={storyChange} />}
                <Field label="Модель изображений fal.ai">
                  <input
                    value={story.image_model || ""}
                    onChange={(e) =>
                      storyChange({ image_model: e.target.value })
                    }
                  />
                </Field>
                <Select
                  label="Исполнитель анимации"
                  value={story.animation_provider || "demo"}
                  options={[
                    ["demo", "Процедурное демо"],
                    ["local", "Локальная LTX · CUDA / CPU"],
                    ["camera", "Движение камеры · без I2V"],
                    ["fal", "fal.ai · I2V"],
                  ]}
                  onChange={(v) =>
                    storyChange({
                      animation_provider: v,
                      animation_resolution: "480p",
                      paid_generation_approved: false,
                    })
                  }
                />
                <Select
                  label="Нативная анимация"
                  value={story.animation_resolution || "480p"}
                  options={
                    story.animation_provider === "local"
                      ? [
                          ["160p", "160p · CPU-проба"],
                          ["480p", "480p · нативно"],
                        ]
                      : ["480p", "720p"]
                  }
                  onChange={(v) =>
                    storyChange({
                      animation_resolution: v,
                      ...(story.animation_provider === "fal"
                        ? {
                            animation_model: `fal-ai/longcat-video/distilled/image-to-video/${v}`,
                          }
                        : {}),
                    })
                  }
                />
                {story.animation_provider === "local" && (
                  <>
                    <Select
                      label="Устройство LTX"
                      value={story.local_device || "auto"}
                      options={[
                        ["auto", "Автовыбор"],
                        ["cuda", "NVIDIA CUDA"],
                        ["cpu", "CPU · экспериментально"],
                      ]}
                      onChange={(v) => storyChange({ local_device: v })}
                    />
                    <Field label="Python среды LTX">
                      <input
                        value={story.local_python || ""}
                        onChange={(e) =>
                          storyChange({ local_python: e.target.value })
                        }
                      />
                    </Field>
                    <Field label="Каталог весов LTX">
                      <input
                        value={story.local_model_dir || ""}
                        onChange={(e) =>
                          storyChange({ local_model_dir: e.target.value })
                        }
                      />
                    </Field>
                    <p className="microcopy">
                      CPU работает значительно медленнее. 160p — низкое
                      разрешение пробы; экспорт 1080p / 4K масштабирует готовые
                      кадры.
                    </p>
                  </>
                )}
                <Select
                  label="Режим анимации"
                  value={story.animation_mode || "loop"}
                  options={[
                    ["loop", "Экономные петли"],
                    ["continuous", "Новые клипы на всю длительность"],
                  ]}
                  onChange={(v) => storyChange({ animation_mode: v })}
                />
                <p className="microcopy">
                  Нативное разрешение генерации и выбранный финальный экспорт до
                  4K — отдельные параметры.
                </p>
              </section>
              <section className="channel-card">
                <h3>Хук и субтитры канала</h3>
                {isStory && <SubtitleDelivery value={story} onChange={storyChange} />}
                <SubtitleGallery
                  selectionContext={{ course_snapshot: course.active || course.candidate }}
                  value={
                    isStory
                      ? story.subtitle_style || {}
                      : project.subtitles || {}
                  }
                  onChange={(v) =>
                    isStory
                      ? storyChange({ subtitle_style: v })
                      : projectChange({ subtitles: v })
                  }
                  format={
                    isStory
                      ? story.orientation === "portrait"
                        ? "9:16"
                        : story.orientation === "square"
                          ? "1:1"
                          : "16:9"
                      : project.format
                  }
                />
                <HookControls
                  config={isStory ? story : project}
                  mode={isStory ? "story" : production.format}
                  onChange={(v) =>
                    isStory
                      ? storyChange({ hook: v })
                      : projectChange({ hook: v })
                  }
                />
                {isStory && (
                  <BrandingControls
                    value={channel.branding || story.branding || {}}
                    onChange={(branding) =>
                      patch({
                        branding,
                        production: {
                          ...production,
                          story: { ...story, branding },
                        },
                      })
                    }
                  />
                )}
                <p className="microcopy">
                  Настройки этого канала независимы. Изменение оформления не
                  должно заново генерировать неизменные сцены или голос.
                </p>
              </section>
            </div>
          )}
          {section === "publishing" && (
            <div className="channel-two-columns">
              <section className="channel-card">
                <h3>Подключить существующий канал</h3>
                <Select
                  label="Подключённый YouTube-канал"
                  value={channel.youtube_channel_id || ""}
                  options={[
                    ["", "Ещё не подключён"],
                    ...accounts.map(
                      (a) =>
                        [
                          a.youtube_channel_id,
                          `${a.name} · ${a.youtube_channel_id}`,
                        ] as [string, string],
                    ),
                  ]}
                  onChange={(v) => {
                    if (!v) { patch({ youtube_channel_id: "" }); return; }
                    const account = accounts.find(a => a.youtube_channel_id === v);
                    if (account) void action(async () => {
                      await post(`/autotube/channels/${selectedId}/bind-account`, { account_id: account.id, expected_youtube_channel_id: v });
                      change(await api<Config>("/autotube/config"));
                    });
                  }}
                />
                <button
                  className="button subtle"
                  disabled={busy}
                  onClick={() =>
                    action(async () => {
                      setOauth(
                        await post("/youtube/connect", {
                          name: channel.name,
                          youtube_channel_id:
                            channel.youtube_channel_id || undefined,
                        }),
                      );
                    })
                  }
                >
                  Подключить через Google OAuth
                </button>
                {oauth?.authorize_url && (
                  <a
                    className="button primary"
                    href={oauth.authorize_url}
                    target="_blank"
                    rel="noreferrer"
                  >
                    Открыть официальный вход
                    <ArrowUpRight size={14} />
                  </a>
                )}
                {oauth && (
                  <p>
                    {oauth.status === "connected"
                      ? "Доступ подтверждён. Выберите точный channelId выше."
                      : oauth.status}
                  </p>
                )}
                <p className="microcopy">
                  Google-аккаунт и YouTube-канал — разные сущности. Действующее
                  оформление сохраняется при подключении.
                </p>
                <Toggle
                  label="Автоматическая публикация этого канала"
                  value={channel.publishing?.enabled || false}
                  onChange={(v) =>
                    patch({
                      publishing: {
                        ...c.publishing,
                        ...channel.publishing,
                        enabled: v,
                      },
                    })
                  }
                />
                <Toggle
                  label="Контент для детей"
                  value={channel.publishing?.made_for_kids || false}
                  onChange={(v) =>
                    patch({
                      publishing: {
                        ...c.publishing,
                        ...channel.publishing,
                        made_for_kids: v,
                      },
                    })
                  }
                />
                <Toggle
                  label="Синтетический контент"
                  value={channel.publishing?.contains_synthetic_media ?? true}
                  onChange={(v) =>
                    patch({
                      publishing: {
                        ...c.publishing,
                        ...channel.publishing,
                        contains_synthetic_media: v,
                      },
                    })
                  }
                />
              </section>
              <div>
                <ThumbnailGallery
                  value={story.thumbnail_style || {}}
                  onChange={(v) => storyChange({ thumbnail_style: v })}
                  script={story.script_text || ""}
                  assets={assets}
                />
                <ChannelOnboarding
                  key={selectedId}
                  channel={channel}
                  onChange={(p) =>
                    patch({
                      ...p,
                      ...(p.branding
                        ? {
                            production: {
                              ...production,
                              story: { ...story, branding: p.branding },
                            },
                          }
                        : {}),
                    })
                  }
                />
                <NetworkPanel
                  key={selectedId}
                  channel={channel}
                  onChange={patch}
                />
              </div>
            </div>
          )}
          {section === "budget" && (
            <div className="channel-two-columns">
              <ChannelAgentProviders key={channel.id} channel={channel} globalConfig={c} onChange={patch} />
              <section className="channel-card">
                <h3>API и пределы расходов</h3>
                <button className="button subtle" onClick={openSettings}>
                  Подключения и ключи
                </button>
                <NumberField
                  label="Цель на выпуск, USD"
                  value={channel.budget?.target_per_video_usd ?? 1.5}
                  min={0}
                  step={0.1}
                  onChange={(v) => budgetChange({ target_per_video_usd: v })}
                />
                <NumberField
                  label="Жёсткий лимит на выпуск, USD"
                  value={channel.budget?.hard_per_video_usd ?? 2}
                  min={0}
                  step={0.1}
                  onChange={(v) => budgetChange({ hard_per_video_usd: v })}
                />
                <NumberField
                  label="Мой бюджет на канал в месяц, USD"
                  value={channel.budget?.monthly_limit_usd ?? 60}
                  min={0}
                  step={1}
                  onChange={(v) => budgetChange({ monthly_limit_usd: v })}
                />
                <NumberField
                  label="Лимит канала в сутки, USD"
                  value={channel.budget?.daily_limit_usd ?? 20}
                  min={0}
                  step={1}
                  onChange={(v) => budgetChange({ daily_limit_usd: v })}
                />
                <NumberField
                  label="Допустимое отклонение, %"
                  value={channel.budget?.allowed_variance_pct ?? 15}
                  min={0}
                  max={100}
                  onChange={(v) => budgetChange({ allowed_variance_pct: v })}
                />
                <Select
                  label="Если смета выросла"
                  value={channel.budget?.economy_policy || "pause"}
                  options={[
                    ["pause", "Приостановить платные операции"],
                    [
                      "approved_fallbacks",
                      "Только заранее разрешённые альтернативы",
                    ],
                  ]}
                  onChange={(v) => budgetChange({ economy_policy: v })}
                />
                <details>
                  <summary>Каталог сервисов и тарифы</summary>
                  <ProviderCatalog />
                </details>
                <p className="microcopy">
                  Ключ даёт доступ к сервису. Оплачиваются реальные операции;
                  локальное время и электричество учитываются отдельно.
                </p>
              </section>
              <section className="channel-card">
                <h3>Смета профиля</h3>
                <MonthlyBudget
                  channel={channel}
                  availableChannels={channels}
                  workspaceLimit={c.budget?.monthly_limit_usd || 20}
                  onApply={patch}
                />
                <button
                  className="button subtle"
                  disabled={busy}
                  onClick={() =>
                    action(async () =>
                      setWorkingForecast(
                        await api(`/autotube/channels/${selectedId}/budget`),
                      ),
                    )
                  }
                >
                  Проверить смету рабочего расписания
                </button>
                {workingForecast && (
                  <div className="notice">
                    <h4>Текущий прогноз по расписанию</h4>
                    <p>
                      {workingForecast.baseline?.monthly_usd == null
                        ? "Тарифы неизвестны"
                        : `$${Number(workingForecast.baseline.monthly_usd).toFixed(2)} API / месяц`}{" "}
                      · {workingForecast.forecast?.total?.new_productions} новых
                      выпусков
                    </p>
                    <dl aria-label="Эксплуатационные расходы рабочего расписания">
                      {[["Полная стоимость в месяц",workingForecast.baseline?.operational_monthly_usd],
                        ["Предстоящий платёж",workingForecast.baseline?.cash_payment_monthly_usd],
                        ["Разовая настройка в этом месяце",workingForecast.baseline?.setup_usd]].map(([label,value])=>(
                        <div key={String(label)}><dt>{label}</dt><dd>{typeof value==="number"?`$${value.toFixed(2)}`:"Неизвестно"}</dd></div>
                      ))}
                    </dl>
                    {(workingForecast.forecast?.warnings || []).map((message:string,index:number)=><p className="microcopy" key={index}>{message}</p>)}
                    <button
                      className="button primary"
                      disabled={busy || !workingForecast.baseline?.prices_known}
                      onClick={() =>
                        action(async () => {
                          const baseline = await post(
                            `/autotube/channels/${selectedId}/budget/accept`,
                            {
                              forecast_hash: workingForecast.forecast_hash,
                              month: workingForecast.baseline.month,
                            },
                          );
                          budgetChange({ baseline });
                        }, false)
                      }
                    >
                      Принять исходную смету курса
                    </button>
                  </div>
                )}
                <button
                  className="button primary"
                  disabled={busy || !isStory}
                  onClick={() =>
                    action(
                      async () =>
                        setEstimate(await post("/story/estimate", story)),
                      false,
                    )
                  }
                >
                  Рассчитать выпуск
                </button>
                {estimate && (
                  <>
                    <strong className="cost-number">
                      {estimate.total == null
                        ? "Цена неизвестна"
                        : `$${Number(estimate.total).toFixed(3)}`}
                    </strong>
                    <p>
                      {estimate.within_budget
                        ? "В пределах выбранного лимита"
                        : "Лимит или подтверждение тарифов требует проверки"}
                    </p>
                    {(estimate.warnings || []).map((w: string, i: number) => (
                      <p className="microcopy" key={i}>
                        {w}
                      </p>
                    ))}
                    <details>
                      <summary>Статьи и допущения</summary>
                      <pre className="json-readout">
                        {JSON.stringify(estimate, null, 2)}
                      </pre>
                    </details>
                  </>
                )}
                {channel.budget?.baseline && (
                  <details>
                    <summary>Принятая исходная смета</summary>
                    <pre className="json-readout">
                      {JSON.stringify(channel.budget.baseline, null, 2)}
                    </pre>
                  </details>
                )}
              </section>
            </div>
          )}
          {section === "schedule" && (
            <div className="channel-two-columns">
              <section className="channel-card">
                <h3>Планировщик этого канала</h3>
                {channel.schedule_execution && (
                  <p className="notice">
                    Применён расчёт{" "}
                    {channel.schedule_execution.scenario_month || ""}: с{" "}
                    {channel.schedule_execution.start_date || "начала месяца"}{" "}
                    по {channel.schedule_execution.stop_date || "конец месяца"}.
                    Готовых выпусков:{" "}
                    {channel.schedule_execution.ready_episode_ids?.length || 0}.
                    Тестов без публикации:{" "}
                    {channel.schedule_execution.test_videos || 0}.
                  </p>
                )}

                <Toggle
                  label="Планировать новые выпуски канала"
                  value={channel.scheduler_enabled || false}
                  onChange={(v) => patch({ scheduler_enabled: v })}
                />
                <Toggle
                  label="Включить в активную группу"
                  value={activeIds.includes(selectedId)}
                  onChange={(v) =>
                    change({
                      scheduler: {
                        ...c.scheduler,
                        active_channel_ids: v
                          ? [...activeIds, selectedId]
                          : activeIds.filter((id) => id !== selectedId),
                      },
                    })
                  }
                />
                <p className="microcopy">
                  Производство начнётся только для режима AutoTube, включённого
                  расписания, активной группы и принятого курса.
                </p>
                <Field label="Часовой пояс канала">
                  <input
                    value={channel.timezone || c.timezone}
                    onChange={(e) => patch({ timezone: e.target.value })}
                  />
                </Field>
                {(channel.schedule || []).map((slot: Config, i: number) => (
                  <div className="fields-row" key={i}>
                    <Select
                      label={`День выпуска ${i + 1}`}
                      value={slot.weekday}
                      options={["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"].map(
                        (d, j) => [j, d],
                      )}
                      onChange={(v) =>
                        patch({
                          schedule: channel.schedule.map(
                            (s: Config, j: number) =>
                              i === j ? { ...s, weekday: +v } : s,
                          ),
                        })
                      }
                    />
                    <Field label={`Время выпуска ${i + 1}`}>
                      <input
                        type="time"
                        value={slot.time}
                        onChange={(e) =>
                          patch({
                            schedule: channel.schedule.map(
                              (s: Config, j: number) =>
                                i === j ? { ...s, time: e.target.value } : s,
                            ),
                          })
                        }
                      />
                    </Field>
                    <button
                      className="text-button"
                      disabled={channel.schedule.length <= 1}
                      onClick={() =>
                        patch({
                          schedule: channel.schedule.filter(
                            (_: unknown, j: number) => j !== i,
                          ),
                        })
                      }
                    >
                      Удалить
                    </button>
                  </div>
                ))}
                <button
                  className="text-button"
                  disabled={channel.schedule?.length >= 28}
                  onClick={() =>
                    patch({
                      schedule: [
                        ...channel.schedule,
                        {
                          weekday: (channel.schedule.at(-1)?.weekday + 1) % 7,
                          time: "12:00",
                          kind: "long",
                        },
                      ],
                    })
                  }
                >
                  + Время публикации
                </button>
                <button
                  className="button primary"
                  disabled={busy || channel.operating_mode !== "autotube"}
                  onClick={() =>
                    action(async () => {
                      const r = await post<Config>(
                        `/autotube/channels/${selectedId}/activate`,
                      );
                      if (r.config) change(r.config);
                    })
                  }
                >
                  Сохранить курс и включить AutoTube
                </button>
              </section>
              <section className="channel-card">
                <h3>Общая активная группа и ресурсы</h3>
                <strong>
                  {activeIds.length} из {channels.length} профилей выбрано
                </strong>
                <NumberField
                  label="Лимит активной группы"
                  value={c.scheduler.active_group_limit || 100}
                  min={Math.max(1, activeIds.length)}
                  max={100}
                  onChange={(v) =>
                    change({
                      scheduler: { ...c.scheduler, active_group_limit: v },
                    })
                  }
                />
                {[
                  ["max_concurrent_renders", "Рендеров одновременно", 16],
                  ["max_local_model_jobs", "Локальных моделей одновременно", 8],
                  ["max_provider_requests", "Запросов провайдерам", 32],
                  ["max_uploads", "Загрузок YouTube", 10],
                ].map(([key, title, max]) => (
                  <NumberField
                    key={String(key)}
                    label={String(title)}
                    value={c.scheduler[String(key)] || 1}
                    min={1}
                    max={Number(max)}
                    onChange={(v) =>
                      change({ scheduler: { ...c.scheduler, [key]: v } })
                    }
                  />
                ))}
                <div className="active-channel-selection">
                  {channels.map((ch) => (
                    <Toggle
                      key={ch.id}
                      label={ch.name}
                      value={activeIds.includes(ch.id)}
                      onChange={(v) =>
                        change({
                          scheduler: {
                            ...c.scheduler,
                            active_channel_ids: v
                              ? [...activeIds, ch.id]
                              : activeIds.filter((id) => id !== ch.id),
                          },
                        })
                      }
                    />
                  ))}
                </div>
                <p className="microcopy">
                  100 выбранных каналов не означают 100 одновременных рендеров.
                  Число обработчиков, API-квоты и общий бюджет ограничиваются
                  отдельно.
                </p>
              </section>
            </div>
          )}
          {section === "history" && (
            <div className="channel-two-columns">
              <section className="channel-card">
                <span className="badge sage">
                  $0 API · НЕТ ВНЕШНИХ AI-ЗАПРОСОВ
                </span>
                <h3>Бесплатная демонстрация</h3>
                <p>
                  Короткий процедурный Story с локальным голосом. Проверяет
                  сборку MP4; отличается от производства по вашему профилю.
                </p>
                <button
                  className="button subtle"
                  disabled={busy}
                  onClick={() =>
                    action(
                      async () => onJob(await post<Job>("/autotube/demo")),
                      false,
                    )
                  }
                >
                  Создать бесплатную демонстрацию
                </button>
                <hr />
                <h3>Тестовый выпуск этого канала — без публикации</h3>
                {episodes.filter(item=>item.channel===selectedId).map(item=><FactualEpisodeEvidence key={item.id} episode={item}/>) }
                <Toggle
                  label="Короткий предварительный образец"
                  value={testPreview}
                  onChange={setTestPreview}
                />
                <p className="microcopy">
                  {testPreview
                    ? "Образец до 4 сцен с целью 30 секунд. Готовые сюжетные блоки озвучиваются целиком; их измеренная длительность может быть больше. Рабочий профиль сохраняется."
                    : "Полная выбранная длительность и параметры канала."}{" "}
                  Выбранные API могут быть платными. Тест имеет отдельную
                  запрещающую публикацию политику.
                </p>
                <button
                  className="button subtle"
                  disabled={busy}
                  onClick={() =>
                    action(async () =>
                      setTestEstimate(
                        await api(
                          `/autotube/channels/${selectedId}/test-estimate`,
                        ),
                      ),
                    )
                  }
                >
                  Рассчитать тест
                </button>
                {testEstimate && (
                  <p className="notice">
                    Смета теста: $
                    {Number(testEstimate.estimated_usd).toFixed(3)} API ·{" "}
                    {testEstimate.within_budget
                      ? "в лимите"
                      : "лимит не проходит"}
                    . Публикация запрещена.
                  </p>
                )}
                {testEstimate?.requires_paid_approval && (
                  <Toggle
                    label={`Разрешаю тест по профилю в пределах $${channel.budget?.hard_per_video_usd ?? 2}`}
                    value={testApproved}
                    onChange={setTestApproved}
                  />
                )}
                <button
                  className="button primary"
                  disabled={
                    busy ||
                    !testEstimate ||
                    !testEstimate.within_budget ||
                    (testEstimate.requires_paid_approval && !testApproved)
                  }
                  onClick={() =>
                    action(async () =>
                      onJob(
                        await post<Job>(
                          `/autotube/channels/${selectedId}/test`,
                          {
                            preview: testPreview,
                            approved_cost_usd: testApproved
                              ? (channel.budget?.hard_per_video_usd ?? 2)
                              : 0,
                          },
                        ),
                      ),
                    )
                  }
                >
                  <Play size={15} />
                  Создать тестовый выпуск
                </button>
              </section>
              <section className="channel-card">
                <h3>История именно этого канала</h3>
                {!currentEpisodes.length && <p>Выпусков пока нет.</p>}
                {currentEpisodes.map((e) => (
                  <article className="episode" key={e.id} data-episode-id={e.id}>
                    <span className="badge">
                      {statuses[e.state] || e.state}
                    </span>
                    <h4>{e.topic}</h4>
                    {e.error && <p className="error-text">{e.error}</p>}
                    {e.video_url && (
                      <VideoPreview
                        src={e.video_url}
                        label={e.topic || "Выпуск канала"}
                      />
                    )}
                    {e.video_url && (
                      <a className="text-button" href={e.video_url} download>
                        Скачать MP4
                      </a>
                    )}
                    <small>
                      {e.publish_policy === "never"
                        ? "Тест · публикация запрещена"
                        : e.publish_policy}
                    </small>
                  </article>
                ))}
              </section>
            </div>
          )}
        </fieldset>
      </div>
    </div>
  );
}

function CourseSummary({ profile }: { profile: Config }) {
  const summary = Object.entries(profile).filter(
    ([, value]) => typeof value === "string" || typeof value === "number",
  );
  return (
    <div className="course-summary">
      {summary.map(([key, value]) => (
        <div key={key}>
          <span>
            {(
              {
                niche: "Ниша",
                topic: "Тематика",
                audience: "Аудитория",
                genre: "Жанр",
                brief: "Направление и подача",
                story_structure: "Структура историй",
                tone: "Подача",
                visual_style: "Визуальный стиль",
                language: "Язык",
                character_policy: "Персонажи",
              } as Record<string, string>
            )[key] || key}
          </span>
          <p>{key === "character_policy" ? characters.find(([id]) => id === value)?.[1] || String(value) : String(value)}</p>
        </div>
      ))}
      {profile.visual_style && <div><span>Визуальный стиль</span><p>{profile.visual_style.name}</p><p>{profile.visual_style.description}</p>
        <div aria-label="Палитра курса" style={{ display: "flex", gap: 8, flexWrap: "wrap" }}>{(profile.visual_style.palette || []).map((color: string) => <span key={color} style={{ borderBottom: `12px solid ${/^#[a-fA-F0-9]{6}$/.test(color) ? color : "transparent"}`, padding: 4 }}>{color}</span>)}</div>
        {profile.visual_style.lighting && <p>Свет: {profile.visual_style.lighting}</p>}
        {profile.visual_style.composition && <p>Композиция: {profile.visual_style.composition}</p>}
      </div>}
      <div><span>Первые возможные темы</span>{profile.first_topics?.length ? <ol>{profile.first_topics.map((topic: string, index: number) => <li key={`${index}:${topic}`}>{topic}</li>)}</ol> : <p>В этой сохранённой версии темы ещё не заданы. Добавьте их через «Изменить».</p>}</div>
      <details>
        <summary>Полный профиль и происхождение</summary>
        <pre className="json-readout">{JSON.stringify(profile, null, 2)}</pre>
      </details>
    </div>
  );
}
