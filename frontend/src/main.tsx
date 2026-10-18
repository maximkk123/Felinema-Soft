import { StrictMode, useCallback, useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import {
  ArrowUpRight,
  Bot,
  Check,
  Clapperboard,
  Download,
  Folder,
  FolderOpen,
  Image,
  Layers3,
  ListVideo,
  LoaderCircle,
  PawPrint,
  Plus,
  Save,
  Scissors,
  Settings2,
  Sparkles,
  Trash2,
  Upload,
  X,
} from "lucide-react";
import { active, api, importAssets, post, put, statuses } from "./api";
import type { Asset, Config, Job, Mode, Project } from "./api";
import { Empty, Modal } from "./StudioIdentity";
import { Editor, AssetIcon } from "./Editor";
import { Story } from "./Story";
import { AutoTube } from "./AutoTube";
import { Publishing } from "./Publishing";
import { AssetRights } from "./AssetRights";
import { ProcessingSettings } from "./ProcessingSettings";
import { ProviderPacksButton } from "./ProviderPacks";
import { Field, Select } from "./StudioTools";
import { version as appVersion } from "../package.json";
import "./style.css";
import "./features.css";

type Workspace = {
  config: Config;
  id?: string;
  name: string;
  dirty: boolean;
  revision: number;
};
const modes: Mode[] = [
  "edits",
  "general",
  "faceless",
  "autocut",
  "story",
  "autotube",
];
const navigation = [
  { id: "edits", name: "Edits", icon: Clapperboard },
  { id: "general", name: "General", icon: Layers3 },
  { id: "faceless", name: "Faceless", icon: Image },
  { id: "autocut", name: "AutoCut", icon: Scissors },
  { id: "story", name: "Story", icon: Sparkles },
  { id: "autotube", name: "AutoTube", icon: Bot },
] as const;
const cacheKey = "felinema-workspaces-v070";
function readDrafts(): Partial<Record<Mode, Workspace>> {
  try {
    const value = JSON.parse(localStorage.getItem(cacheKey) || "{}");
    return value && typeof value === "object" ? value : {};
  } catch {
    return {};
  }
}
function App() {
  const [mode, setMode] = useState<Mode>("general");
  const [workspaces, setWorkspaces] = useState<
    Partial<Record<Mode, Workspace>>
  >({});
  const workspaceRef = useRef(workspaces);
  workspaceRef.current = workspaces;
  const [assets, setAssets] = useState<Asset[]>([]);
  const [jobs, setJobs] = useState<Job[]>([]);
  const [selectedJobs, setSelectedJobs] = useState<
    Partial<Record<Mode, string>>
  >({});
  const [health, setHealth] = useState<Config | null>(null);
  const [capabilities, setCapabilities] = useState<Config>({});
  const [error, setError] = useState("");
  const [notice, setNotice] = useState("");
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let alive = true;
    const refresh = () => api<Asset[]>("/assets").then(value => { if (alive) setAssets(value); })
      .catch(reason => { if (alive) setError(reason.message); });
    window.addEventListener("felinema-assets-changed", refresh);
    return () => { alive = false; window.removeEventListener("felinema-assets-changed", refresh); };
  }, []);
  const [uploading, setUploading] = useState<number | null>(null);
  const [dialog, setDialog] = useState("");
  const [projects, setProjects] = useState<Project[]>([]);
  const [trash, setTrash] = useState(false);
  const [query, setQuery] = useState("");
  const [deleteProject, setDeleteProject] = useState<Project | null>(null);
  const [confirmName, setConfirmName] = useState("");
  const [opening, setOpening] = useState<Project | null>(null);
  const [connections, setConnections] = useState<Config[]>([]);
  const [keyInputs, setKeyInputs] = useState<Record<string, string>>({});
  useEffect(() => {
    const openConfiguration = (event: Event) => {
      const target = (event as CustomEvent).detail?.target;
      if (target !== "settings" && target !== "processing") return;
      setDialog(target);
      if (target === "settings") api<Config[]>("/connections").then(setConnections).catch(reason => setError(reason.message));
    };
    window.addEventListener("felinema-open-configuration", openConfiguration);
    return () => window.removeEventListener("felinema-open-configuration", openConfiguration);
  }, []);
  const [motion, setMotion] = useState("system");
  const [jsonDraft, setJsonDraft] = useState("");
  const [presets, setPresets] = useState<Project[]>([]);
  const workspace = workspaces[mode];
  const currentJob =
    jobs.find((j) => j.id === selectedJobs[mode]) ||
    jobs.find((j) => j.mode === mode);
  const activeJobs = jobs.filter(active);
  const projectRequest = useRef(0);
  useEffect(() => {
    let alive = true;
    const drafts = readDrafts();
    Promise.all(
      modes.map(async (id) => {
        const config = await api(
          id === "story"
            ? "/story/defaults"
            : id === "autotube"
              ? "/autotube/config"
              : `/defaults/${id}`,
        );
        const draft = drafts[id];
        const restored = draft?.config
          ? { ...draft, config: { ...config, ...draft.config } }
          : {
              config,
              name: config.name || config.title || `Новый ${id}`,
              dirty: false,
              revision: 0,
            };
        if (id === "autotube") {
          const storyDefaults = await api("/story/defaults");
          restored.config = {
            ...restored.config,
            production: {
              ...restored.config.production,
              story: { ...storyDefaults, ...restored.config.production.story },
            },
          };
        }
        return [id, restored] as const;
      }),
    )
      .then((entries) => {
        if (alive) setWorkspaces(Object.fromEntries(entries));
      })
      .catch((e) => {
        if (alive) setError(e.message);
      });
    api<Asset[]>("/assets")
      .then((value) => {
        if (alive) setAssets(value);
      })
      .catch((e) => {
        if (alive) setError(e.message);
      });
    api("/capabilities")
      .then((value) => {
        if (alive) setCapabilities(value);
      })
      .catch(() => {});
    api("/settings")
      .then((value) => {
        if (alive) setMotion(value.motion || "system");
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);
  useEffect(() => {
    if (Object.keys(workspaces).length)
      try {
        localStorage.setItem(cacheKey, JSON.stringify(workspaces));
      } catch {
        /* Saved projects remain durable if local drafts exceed quota. */
      }
  }, [workspaces]);
  useEffect(() => {
    let alive = true;
    const update = () => {
      api<Job[]>("/jobs")
        .then((value) => {
          if (alive) setJobs(value);
        })
        .catch(() => {});
      api("/health")
        .then((value) => {
          if (alive) setHealth(value);
        })
        .catch(() => {
          if (alive) setHealth(null);
        });
    };
    update();
    const timer = setInterval(update, 1500);
    return () => {
      alive = false;
      clearInterval(timer);
    };
  }, []);
  useEffect(() => {
    document.documentElement.dataset.motion = motion;
  }, [motion]);
  const update = useCallback((target: Mode, patch: Config) => {
    setWorkspaces((all) => {
      const old = all[target];
      if (!old) return all;
      return {
        ...all,
        [target]: {
          ...old,
          config: { ...old.config, ...patch },
          dirty: true,
          revision: old.revision + 1,
        },
      };
    });
  }, []);
  const onJob = (job: Job) => {
    setJobs((all) => [
      job,
      ...all.filter((existing) => existing.id !== job.id),
    ]);
    setSelectedJobs((all) => ({ ...all, [mode]: job.id, [job.mode]: job.id }));
    setNotice(job.status === "queued" ? "Задание добавлено в очередь. Можно продолжать редактировать." : "Состояние задания обновлено.");
  };
  const refreshProjects = useCallback(() => {
    const token = ++projectRequest.current;
    api<Project[]>(
      `/projects?trash=${trash}&q=${encodeURIComponent(query)}&sort=updated`,
    )
      .then((value) => {
        if (token === projectRequest.current) setProjects(value);
      })
      .catch((e) => setError(e.message));
  }, [trash, query]);
  useEffect(() => {
    if (dialog === "projects") refreshProjects();
  }, [dialog, refreshProjects]);
  const save = async () => {
    if (!workspace || busy) return;
    const snapshot = workspace;
    const target = mode;
    setBusy(true);
    try {
      const body = {
        name: snapshot.name,
        mode: target,
        config: snapshot.config,
      };
      const saved = await (snapshot.id
        ? put<Project>(`/projects/${snapshot.id}`, body)
        : post<Project>("/projects", body));
      setWorkspaces((all) => {
        const current = all[target];
        if (!current || current.id !== snapshot.id) return all;
        return {
          ...all,
          [target]: {
            ...current,
            id: saved.id,
            dirty: current.revision !== snapshot.revision,
          },
        };
      });
      setNotice("Проект сохранён на компьютере.");
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const importFiles = async (files: File[]) => {
    if (!files.length || uploading !== null) return;
    setUploading(0);
    const target = mode;
    try {
      const result = await importAssets(files, setUploading);
      setAssets((all) => [
        ...all.filter((old) => !result.assets.some((a) => a.id === old.id)),
        ...result.assets,
      ]);
      if (["edits", "general", "autocut"].includes(target)) {
        const visual = result.assets.filter(
          (a) =>
            ["video", "image"].includes(a.category) ||
            ["video", "image"].includes(a.metadata.type || ""),
        );
        setWorkspaces((all) => {
          const old = all[target];
          if (!old || !visual.length) return all;
          return {
            ...all,
            [target]: {
              ...old,
              dirty: true,
              revision: old.revision + 1,
              config: {
                ...old.config,
                clips: [
                  ...old.config.clips,
                  ...visual.map((a) => ({
                    asset_id: a.id,
                    start: 0,
                    end: a.metadata.duration || 5,
                    speed: 1,
                  })),
                ],
              },
            },
          };
        });
      }
      if (result.errors.length)
        setError(
          result.errors.map((item) => `${item.name}: ${item.error}`).join("\n"),
        );
      else setNotice(`Импортировано файлов: ${result.assets.length}`);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setUploading(null);
    }
  };
  const run = async (kind: string, plan?: Config) => {
    if (!workspace || busy) return;
    setBusy(true);
    const snapshot = workspace;
    const target = mode;
    try {
      const validation = await post("/preflight", {
        mode: target,
        config: snapshot.config,
        kind,
      });
      if (!validation.ok)
        throw new Error(
          (validation.errors || [])
            .map((item: any) =>
              typeof item === "string"
                ? item
                : item.message || JSON.stringify(item),
            )
            .join("\n") || "Проверьте параметры задания.",
        );
      const job = await post<Job>("/jobs", {
        mode: target,
        config: snapshot.config,
        kind,
        ...(snapshot.id ? { project_id: snapshot.id } : {}),
        ...(plan ? { plan } : {}),
      });
      onJob(job);
      if (validation.warnings?.length)
        setNotice(validation.warnings.join(" · "));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const commitOpenProject = (project: Project) => {
    setOpening(null);
    const target = project.mode;
    setWorkspaces((all) => ({
      ...all,
      [target]: {
        config: project.config,
        id: project.id,
        name: project.name,
        dirty: false,
        revision: (all[target]?.revision || 0) + 1,
      },
    }));
    setMode(target);
    setDialog("");
    setNotice(`Открыт проект «${project.name}».`);
  };
  const openProject = (project: Project) => {
    const draft = workspaceRef.current[project.mode];
    if (draft?.dirty) {
      setOpening(project);
      return;
    }
    commitOpenProject(project);
  };
  const saveBeforeOpen = async () => {
    if (!opening) return;
    const target = opening;
    const draft = workspaceRef.current[target.mode];
    if (!draft) return;
    setBusy(true);
    try {
      const body = {
        name: draft.name,
        mode: target.mode,
        config: draft.config,
      };
      await (draft.id
        ? put(`/projects/${draft.id}`, body)
        : post("/projects", body));
      if (workspaceRef.current[target.mode]?.revision !== draft.revision)
        throw new Error(
          "Проект изменился во время сохранения. Повторите открытие.",
        );
      commitOpenProject(target);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const removeProject = async () => {
    if (!deleteProject) return;
    try {
      await api(`/projects/${deleteProject.id}`, {
        method: "DELETE",
        body: JSON.stringify({ confirm_name: confirmName }),
      });
      setWorkspaces((all) => {
        const next = { ...all };
        for (const key of modes) {
          if (next[key]?.id === deleteProject.id)
            next[key] = { ...next[key]!, id: undefined, dirty: true };
        }
        return next;
      });
      setDeleteProject(null);
      setConfirmName("");
      refreshProjects();
      setNotice("Проект в корзине. Исходники и готовые видео сохранены.");
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const exportConfig = () => {
    if (!workspace) return;
    const blob = new Blob(
      [
        JSON.stringify(
          { name: workspace.name, mode, config: workspace.config },
          null,
          2,
        ),
      ],
      { type: "application/json" },
    );
    const url = URL.createObjectURL(blob);
    const link = document.createElement("a");
    link.href = url;
    link.download = `${workspace.name.replace(/[\\/:*?"<>|]/g, "-")}.felinema.json`;
    link.click();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  };
  const openSettings = () => {
    setDialog("settings");
    api<Config[]>("/connections")
      .then(setConnections)
      .catch((e) => setError(e.message));
  };
  const keyAction = async (provider: string, remove = false) => {
    try {
      if (remove) await api(`/providers/${provider}/key`, { method: "DELETE" });
      else {
        if (!keyInputs[provider]?.trim()) return;
        await put(`/providers/${provider}/key`, { key: keyInputs[provider] });
      }
      setKeyInputs((all) => ({ ...all, [provider]: "" }));
      setConnections(await api<Config[]>("/connections"));
      setNotice(
        remove
          ? "Ключ удалён из хранилища приложения. Переменная окружения может оставаться активной."
          : "Ключ сохранён в защищённом хранилище.",
      );
    } catch (e) {
      setError((e as Error).message);
    }
  };
  useEffect(() => {
    const listener = (event: KeyboardEvent) => {
      if ((event.ctrlKey || event.metaKey) && event.key.toLowerCase() === "s") {
        event.preventDefault();
        void save();
      }
    };
    window.addEventListener("keydown", listener);
    return () => window.removeEventListener("keydown", listener);
  });
  return (
    <div className="app">
      <a className="skip-link" href="#workspace">
        Перейти к рабочей области
      </a>
      <nav className="rail" aria-label="Основная навигация">
        <a
          className="brand"
          href="#"
          onClick={(e) => e.preventDefault()}
          aria-label="Felinema Studio"
        >
          <img src="/cat.svg" alt="" />
          <strong>FELINEMA</strong>
          <small>СТУДИЯ</small>
        </a>
        <div className="rail-items">
          {navigation.map(({ id, name, icon: Icon }) => (
            <button
              key={id}
              className={mode === id ? "active" : ""}
              aria-current={mode === id ? "page" : undefined}
              onClick={() => setMode(id)}
            >
              <Icon size={21} />
              <span>{name}</span>
            </button>
          ))}
        </div>
        <div className="rail-bottom">
          <button onClick={() => setDialog("projects")}>
            <FolderOpen size={20} />
            <span>Проекты</span>
          </button>
          <button onClick={openSettings}>
            <Settings2 size={20} />
            <span>Настройки</span>
          </button>
          <PawPrint className="paw" size={17} />
          <small>
            made for
            <br />
            your stories
          </small>
        </div>
      </nav>
      <div className="main-shell">
        <header className="topbar">
          <div className="project-identity">
            <span className="studio-wordmark">
              Felinema <small>CREATIVE STUDIO</small>
            </span>
            <div className="project-title-row">
              <input
                aria-label="Название проекта"
                value={workspace?.name || ""}
                placeholder="Загрузка проекта…"
                onChange={(e) => {
                  const name = e.target.value;
                  setWorkspaces((all) => {
                    const old = all[mode];
                    if (!old) return all;
                    return {
                      ...all,
                      [mode]: {
                        ...old,
                        name,
                        dirty: true,
                        revision: old.revision + 1,
                        config: {
                          ...old.config,
                          ...(mode === "story"
                            ? { title: name }
                            : mode === "autotube"
                              ? {}
                              : { name }),
                        },
                      },
                    };
                  });
                }}
              />
              <span
                className={`save-status ${workspace?.dirty ? "dirty" : ""}`}
              >
                {workspace?.dirty
                  ? "Есть изменения"
                  : workspace?.id
                    ? "Сохранённый проект"
                    : "Несохранённый проект"}
              </span>
            </div>
          </div>
          <div className="top-actions">
            <button title="Проекты" onClick={() => setDialog("projects")}>
              <Folder size={17} />
              <span>Проекты</span>
            </button>
            <button title="Медиатека" onClick={() => setDialog("library")}>
              <Image size={17} />
              <span>Медиатека</span>
            </button>
            <button title="Очередь" onClick={() => setDialog("queue")}>
              <ListVideo size={17} />
              <span>Очередь</span>
              {activeJobs.length > 0 && <b>{activeJobs.length}</b>}
            </button>
            <button title="Публикация" onClick={() => setDialog("publishing")}>
              <Upload size={17} />
              <span>Публикация</span>
            </button>
            <button
              className="icon-button"
              title="Настройки"
              aria-label="Открыть настройки"
              onClick={openSettings}
            >
              <Settings2 size={18} />
            </button>
            <button
              className="button save-button"
              onClick={save}
              disabled={!workspace || busy}
            >
              <Save size={15} />
              <span>Сохранить</span>
            </button>
          </div>
        </header>
        {(error || notice) && (
          <div
            className={`toast ${error ? "error" : ""}`}
            role={error ? "alert" : "status"}
          >
            <span>{error || notice}</span>
            <button
              className="icon-button"
              aria-label="Закрыть уведомление"
              onClick={() => {
                setError("");
                setNotice("");
              }}
            >
              <X size={16} />
            </button>
          </div>
        )}
        <main id="workspace" tabIndex={-1}>
          {!workspace ? (
            <Empty title="Открываем вашу студию…" state="waiting">
              Подключаем локальный движок и загружаем сохранённые настройки.
            </Empty>
          ) : mode === "story" ? (
            <Story
              config={workspace.config}
              onChange={(patch) => update(mode, patch)}
              onJob={onJob}
              onError={setError}
              job={currentJob}
              assets={assets}
            />
          ) : mode === "autotube" ? (
            <AutoTube
              config={workspace.config}
              onChange={(patch) => update(mode, patch)}
              onJob={onJob}
              onError={setError}
              job={currentJob}
              assets={assets}
              openSettings={openSettings}
            />
          ) : (
            <Editor
              key={mode}
              mode={mode}
              config={workspace.config}
              onChange={(patch) => update(mode, patch)}
              assets={assets}
              importFiles={importFiles}
              uploading={uploading}
              job={currentJob}
              onJob={onJob}
              run={run}
              busy={busy}
              openLibrary={() => setDialog("library")}
            />
          )}
        </main>
        <footer className="statusbar">
          <span>
            <i className={health?.ok ? "online" : "offline"} />
            {health?.ok ? "Локальный движок" : "Нет связи с движком"}
            {health?.worker && !health.worker.alive
              ? " · worker не отвечает"
              : ""}
          </span>
          <span>
            {activeJobs.length
              ? `В работе: ${activeJobs.length}`
              : "Ваши материалы остаются на компьютере"}
          </span>
          <span>FELINEMA {appVersion}</span>
        </footer>
      </div>
      {dialog === "publishing" && (
        <Modal
          error={error}
          onDismissError={() => setError("")}
          title="Публикация"
          wide
          onClose={() => setDialog("")}
        >
          <Publishing jobs={jobs} onError={setError} />
        </Modal>
      )}
      {dialog === "library" && (
        <Modal
          error={error}
          onDismissError={() => setError("")}
          title="Медиатека"
          wide
          onClose={() => setDialog("")}
        >
          <div className="dialog-toolbar">
            <p>Одна библиотека для всех проектов.</p>
            <label className="button primary">
              <Upload size={16} />
              Добавить файлы
              <input
                type="file"
                multiple
                hidden
                onChange={(e) => importFiles(Array.from(e.target.files || []))}
              />
            </label>
          </div>
          {uploading !== null && <progress max={100} value={uploading} />}
          <div className="library-grid">
            {assets.map((asset) => (
              <div className="panel library-item" key={asset.id}>
                <div className="library-thumbnail">
                  {asset.category === "image" ? (
                    <img src={asset.url} alt="" />
                  ) : (
                    <AssetIcon asset={asset} />
                  )}
                </div>
                <strong>{asset.name}</strong>
                <AssetRights asset={asset} />
                <small>
                  {asset.category} ·{" "}
                  {asset.metadata.width
                    ? `${asset.metadata.width} × ${asset.metadata.height}`
                    : "локальный файл"}
                </small>
                <div className="inline-actions">
                  <a
                    href={asset.url}
                    target="_blank"
                    rel="noreferrer"
                    className="text-button"
                  >
                    Открыть
                    <ArrowUpRight size={13} />
                  </a>
                  <button
                    className="icon-button danger push-right"
                    aria-label={`Удалить ${asset.name}`}
                    onClick={() =>
                      api(`/assets/${asset.id}`, { method: "DELETE" })
                        .then(() =>
                          setAssets((all) =>
                            all.filter((a) => a.id !== asset.id),
                          ),
                        )
                        .catch((e) => setError(e.message))
                    }
                  >
                    <Trash2 size={15} />
                  </button>
                </div>
              </div>
            ))}
          </div>
          {!assets.length && (
            <Empty title="Пока пусто" state="library">
              Импортируйте видео, изображения, музыку или субтитры.
            </Empty>
          )}
        </Modal>
      )}
      {dialog === "projects" && (
        <Modal
          error={error}
          onDismissError={() => setError("")}
          title="Ваши проекты"
          wide
          onClose={() => {
            setDialog("");
            setDeleteProject(null);
            setOpening(null);
          }}
        >
          {opening ? (
            <div className="delete-confirm">
              <h3>Сохранить текущий проект перед открытием?</h3>
              <p>
                Во вкладке {opening.mode} есть несохранённые изменения: «
                {workspaces[opening.mode]?.name}».
              </p>
              <div className="inline-actions">
                <button
                  className="button subtle"
                  onClick={() => setOpening(null)}
                >
                  Отмена
                </button>
                <button
                  className="button subtle"
                  onClick={() => commitOpenProject(opening)}
                >
                  Открыть без сохранения
                </button>
                <button
                  className="button primary"
                  disabled={busy}
                  onClick={saveBeforeOpen}
                >
                  Сохранить и открыть
                </button>
              </div>
            </div>
          ) : deleteProject ? (
            <div className="delete-confirm">
              <h3>Перенести «{deleteProject.name}» в корзину?</h3>
              <p>
                Исходные материалы, готовые видео и настройки подключений
                сохранятся.
              </p>
              <Field label="Введите точное имя проекта">
                <input
                  value={confirmName}
                  onChange={(e) => setConfirmName(e.target.value)}
                  autoFocus
                />
              </Field>
              <div className="inline-actions">
                <button
                  className="button subtle"
                  onClick={() => setDeleteProject(null)}
                >
                  Отмена
                </button>
                <button
                  className="button danger"
                  disabled={confirmName !== deleteProject.name}
                  onClick={removeProject}
                >
                  Перенести в корзину
                </button>
              </div>
            </div>
          ) : (
            <>
              <div className="dialog-toolbar">
                <div className="segmented">
                  <button aria-pressed={!trash} onClick={() => setTrash(false)}>
                    Активные
                  </button>
                  <button aria-pressed={trash} onClick={() => setTrash(true)}>
                    Корзина
                  </button>
                </div>
                <input
                  placeholder="Поиск проектов"
                  aria-label="Поиск проектов"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                />
                <button
                  className="button subtle"
                  onClick={() => {
                    if (!workspace) return;
                    setWorkspaces((all) => ({
                      ...all,
                      [mode]: {
                        ...workspace,
                        id: undefined,
                        name: `${workspace.name} — копия`,
                        dirty: true,
                        revision: workspace.revision + 1,
                      },
                    }));
                    setDialog("");
                  }}
                >
                  Создать копию текущего
                </button>
              </div>
              {!projects.length ? (
                <Empty
                  title={trash ? "Корзина пуста" : "Сохраните первую историю"}
                >
                  Проекты сохраняют выбранные материалы и все настройки.
                </Empty>
              ) : (
                <div className="project-grid">
                  {projects.map((project) => (
                    <div className="panel project-card" key={project.id}>
                      <span className="eyebrow">
                        {project.mode?.toUpperCase()}
                      </span>
                      <h3>{project.name}</h3>
                      <small>
                        Обновлён:{" "}
                        {new Date(project.updated).toLocaleString("ru-RU")}
                      </small>
                      <div className="inline-actions">
                        {trash ? (
                          <button
                            className="button subtle"
                            onClick={() =>
                              post(`/projects/${project.id}/restore`)
                                .then(refreshProjects)
                                .catch((e) => setError(e.message))
                            }
                          >
                            Восстановить
                          </button>
                        ) : (
                          <>
                            <button
                              className="button subtle"
                              onClick={() => openProject(project)}
                            >
                              Открыть
                              <ArrowUpRight size={13} />
                            </button>
                            <button
                              className="icon-button danger push-right"
                              aria-label={`В корзину ${project.name}`}
                              onClick={() =>
                                api(`/projects/${project.id}/deletion-preview`)
                                  .then((value) => {
                                    if (!value.can_delete)
                                      throw new Error(
                                        "Сначала дождитесь или отмените активные задания проекта.",
                                      );
                                    setDeleteProject(project);
                                    setConfirmName("");
                                  })
                                  .catch((e) => setError(e.message))
                              }
                            >
                              <Trash2 size={16} />
                            </button>
                          </>
                        )}
                      </div>
                    </div>
                  ))}
                </div>
              )}
              <div className="dialog-footer">
                <button className="text-button" onClick={exportConfig}>
                  <Download size={14} />
                  Экспорт текущего проекта JSON
                </button>
                <label className="text-button">
                  <Upload size={14} />
                  Импорт JSON
                  <input
                    hidden
                    type="file"
                    accept=".json"
                    onChange={async (e) => {
                      const file = e.target.files?.[0];
                      if (!file) return;
                      try {
                        const value = JSON.parse(await file.text());
                        const target: Mode = value.mode || value.config?.mode;
                        if (!modes.includes(target))
                          throw new Error("Неизвестный режим проекта.");
                        const validated = await post("/config/validate", {
                          mode: target,
                          config: value.config,
                        });
                        setWorkspaces((all) => ({
                          ...all,
                          [target]: {
                            config: validated,
                            name: value.name || "Импортированный проект",
                            dirty: true,
                            revision: 0,
                          },
                        }));
                        setMode(target);
                        setDialog("");
                      } catch (error) {
                        setError((error as Error).message);
                      }
                    }}
                  />
                </label>
              </div>
            </>
          )}
        </Modal>
      )}
      {dialog === "queue" && (
        <Modal
          error={error}
          onDismissError={() => setError("")}
          title="Очередь и результаты"
          wide
          onClose={() => setDialog("")}
        >
          {!jobs.length ? (
            <Empty title="У историй нет очереди. Пока" state="waiting">
              Здесь появятся создание видео, этапы и готовые файлы.
            </Empty>
          ) : (
            <div className="jobs-list">
              {jobs.map((job) => (
                <div className="panel job-card" key={job.id}>
                  <div className="job-heading">
                    <span
                      className={`badge ${job.status === "completed" ? "sage" : job.status === "failed" ? "coral" : ""}`}
                    >
                      {active(job) && (
                        <LoaderCircle size={13} className="spinner" />
                      )}
                      {statuses[job.status] || job.status}
                    </span>
                    <strong>
                      {job.config.name || job.config.title || job.mode}{" "}
                      <small>· {job.kind}</small>
                    </strong>
                    <time>
                      {new Date(job.created).toLocaleTimeString("ru-RU")}
                    </time>
                  </div>
                  <progress max={1} value={job.progress || 0} />
                  <p>{job.error || job.events?.at(-1)?.message || job.stage}</p>
                  <div className="inline-actions">
                    {active(job) && (
                      <button
                        className="button subtle"
                        onClick={() =>
                          post(`/jobs/${job.id}/cancel`).catch((e) =>
                            setError(e.message),
                          )
                        }
                      >
                        Отменить задание
                      </button>
                    )}
                    {["failed", "cancelled", "interrupted", "partial"].includes(
                      job.status,
                    ) && (
                      <button
                        className="button subtle"
                        onClick={() =>
                          post<Job>(`/jobs/${job.id}/retry`)
                            .then(onJob)
                            .catch((e) => setError(e.message))
                        }
                      >
                        Повторить
                      </button>
                    )}
                    {job.result?.output_url && (
                      <>
                        <button
                          className="button subtle"
                          onClick={() => {
                            setSelectedJobs((all) => ({
                              ...all,
                              [job.mode]: job.id,
                            }));
                            setMode(job.mode);
                            setDialog("");
                          }}
                        >
                          Показать в студии
                        </button>
                        <a
                          className="button primary"
                          href={job.result.output_url}
                          download
                        >
                          <Download size={14} />
                          Скачать MP4
                        </a>
                      </>
                    )}
                    {job.kind === "plan" && job.status === "completed" && (
                      <span className="microcopy">
                        План готов. Видео ещё не создано.
                      </span>
                    )}
                  </div>
                  {job.result?.files && (
                    <div className="artifact-links">
                      {job.result.files.map((name: string) => (
                        <a
                          key={name}
                          href={`/api/jobs/${job.id}/files/${encodeURIComponent(name)}`}
                          target="_blank"
                          rel="noreferrer"
                        >
                          {name}
                          <ArrowUpRight size={11} />
                        </a>
                      ))}
                    </div>
                  )}
                  <details className="event-details">
                    <summary>Журнал этапов</summary>
                    <div className="event-log">
                      {job.events?.map((event, i) => (
                        <div key={i}>
                          <time>
                            {event.at} · {event.stage}
                          </time>
                          <p>{event.message}</p>
                        </div>
                      ))}
                    </div>
                  </details>
                </div>
              ))}
            </div>
          )}
        </Modal>
      )}
      {dialog === "settings" && (
        <Modal
          error={error}
          onDismissError={() => setError("")}
          title="Настройки студии"
          wide
          onClose={() => setDialog("")}
        >
          <div className="settings-grid">
            <div>
              <h3>Интерфейс</h3>
              <Select
                label="Анимации интерфейса"
                value={motion}
                options={[
                  ["system", "Как в системе"],
                  ["full", "Включена"],
                  ["reduced", "Уменьшена"],
                ]}
                onChange={(value) => {
                  setMotion(value);
                  put("/settings", { motion: value }).catch((e) =>
                    setError(e.message),
                  );
                }}
              />
              <p className="microcopy">
                Настройка не влияет на воспроизведение видео.
              </p>
              <h3>Проект</h3>
              <ProviderPacksButton mode={mode === "autotube" ? workspace?.config.production?.format : mode} className="button subtle full" />
              <button
                className="button subtle full"
                onClick={() => {
                  setJsonDraft(JSON.stringify(workspace?.config, null, 2));
                  setDialog("json");
                }}
              >
                Редактор конфигурации JSON
              </button>
              <button
                className="button subtle full"
                onClick={() =>
                  api<Project[]>("/presets")
                    .then((value) => {
                      setPresets(value);
                      setDialog("presets");
                    })
                    .catch((e) => setError(e.message))
                }
              >
                Наборы настроек
              </button>
              <button
                className="button subtle full"
                onClick={() => setDialog("processing")}
              >
                Исполнители, локальные модели и каталог
              </button>
              <h3>Диагностика</h3>
              <div className="notice">
                <p>API: {health?.ok ? "доступен" : "недоступен"}</p>
                <p>
                  Worker:{" "}
                  {health?.worker?.alive
                    ? "работает"
                    : "нет актуального сигнала"}
                </p>
                <p>FFmpeg: {health?.ffmpeg ? "доступен" : "не найден"}</p>
                <p>Версия: {health?.version || appVersion}</p>
              </div>
              <details>
                <summary>Возможности этой установки</summary>
                <pre className="diagnostics-json">
                  {JSON.stringify(capabilities, null, 2)}
                </pre>
              </details>
            </div>
            <div>
              <h3>Подключения</h3>
              <p className="microcopy">
                Ключи нужны только выбранным облачным этапам. Локальный монтаж и
                демо работают без них.
              </p>
              {connections.length ? (
                connections.map((connection) => {
                  const provider =
                    connection.provider || connection.id || connection.name;
                  return (
                    <div className="connection" key={provider}>
                      <div>
                        <strong>{connection.label || provider}</strong>
                        <span
                          className={`badge ${connection.configured ? "sage" : ""}`}
                        >
                          {connection.configured ? "Настроен" : "Нет ключа"}
                        </span>
                      </div>
                      <label className="sr-only" htmlFor={`key-${provider}`}>
                        Ключ {provider}
                      </label>
                      <input
                        id={`key-${provider}`}
                        type="password"
                        autoComplete="off"
                        placeholder="Новый ключ · пусто = оставить прежний"
                        value={keyInputs[provider] || ""}
                        onChange={(e) =>
                          setKeyInputs((all) => ({
                            ...all,
                            [provider]: e.target.value,
                          }))
                        }
                      />
                      <div className="inline-actions">
                        <button
                          className="button subtle"
                          disabled={!keyInputs[provider]}
                          onClick={() => keyAction(provider)}
                        >
                          Сохранить ключ
                        </button>
                        {connection.configured && (
                          <button
                            className="text-button danger"
                            onClick={() => keyAction(provider, true)}
                          >
                            Удалить
                          </button>
                        )}
                      </div>
                    </div>
                  );
                })
              ) : (
                <p className="notice">
                  Список подключений загружается из локального движка.
                </p>
              )}
            </div>
          </div>
        </Modal>
      )}
      {dialog === "processing" && workspace && (
        <Modal
          error={error}
          onDismissError={() => setError("")}
          title="Исполнители и модели"
          wide
          onClose={() => setDialog("")}
        >
          <ProcessingSettings
            config={workspace.config}
            onChange={(patch) => update(mode, patch)}
            onError={setError}
          />
        </Modal>
      )}
      {dialog === "json" && (
        <Modal
          error={error}
          onDismissError={() => setError("")}
          title="Конфигурация проекта"
          wide
          onClose={() => setDialog("")}
        >
          <p>
            Проверка схемы не запускает создание видео. Поля, не показанные в
            формах, сохраняются.
          </p>
          <textarea
            className="json-editor"
            aria-label="JSON конфигурации"
            value={jsonDraft}
            onChange={(e) => setJsonDraft(e.target.value)}
          />
          <div className="dialog-footer">
            <button
              className="button primary"
              onClick={async () => {
                const target = mode;
                const revision = workspace?.revision;
                try {
                  const parsed = JSON.parse(jsonDraft);
                  const value = await post("/config/validate", {
                    mode: target,
                    config: parsed,
                  });
                  if (workspaceRef.current[target]?.revision !== revision)
                    throw new Error(
                      "Проект изменился. Откройте конфигурацию заново.",
                    );
                  update(target, value);
                  setDialog("");
                  setNotice("Конфигурация проверена и применена.");
                } catch (e) {
                  setError((e as Error).message);
                }
              }}
            >
              <Check size={15} />
              Проверить и применить
            </button>
          </div>
        </Modal>
      )}
      {dialog === "presets" && (
        <Modal
          error={error}
          onDismissError={() => setError("")}
          title="Наборы настроек"
          onClose={() => setDialog("")}
        >
          <button
            className="button primary"
            onClick={() =>
              workspace &&
              post<Project>("/presets", {
                name: workspace.name,
                mode,
                config: workspace.config,
              })
                .then((value) => setPresets((all) => [value, ...all]))
                .catch((e) => setError(e.message))
            }
          >
            <Plus size={15} />
            Сохранить текущие настройки
          </button>
          {presets
            .filter((p) => p.mode === mode)
            .map((preset) => (
              <div className="preset-row" key={preset.id}>
                <span>{preset.name}</span>
                <button
                  className="button subtle"
                  onClick={() => {
                    update(mode, preset.config);
                    setDialog("");
                  }}
                >
                  Применить
                </button>
                <button
                  className="icon-button danger"
                  aria-label={`Удалить набор ${preset.name}`}
                  onClick={() =>
                    api(`/presets/${preset.id}`, { method: "DELETE" })
                      .then(() =>
                        setPresets((all) =>
                          all.filter((p) => p.id !== preset.id),
                        ),
                      )
                      .catch((e) => setError(e.message))
                  }
                >
                  <Trash2 size={15} />
                </button>
              </div>
            ))}
        </Modal>
      )}
    </div>
  );
}
createRoot(document.getElementById("root")!).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
