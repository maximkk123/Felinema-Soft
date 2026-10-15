export type Mode =
  | "edits"
  | "general"
  | "faceless"
  | "autocut"
  | "story"
  | "autotube";
// Configs are server-validated, versioned documents. Unexposed fields are preserved.
export type Config = Record<string, any>;
export interface Asset {
  id: string;
  name: string;
  category: string;
  hash: string;
  url: string;
  metadata: {
    duration?: number;
    width?: number;
    height?: number;
    has_audio?: boolean;
    type?: string;
  };
}
export interface Project {
  id: string;
  name: string;
  mode: Mode;
  config: Config;
  updated: string;
  deleted_at?: string | null;
}
export interface Job {
  id: string;
  mode: Mode;
  kind: string;
  project_id?: string;
  config: Config;
  status: string;
  stage: string;
  progress: number;
  error?: string;
  created: string;
  updated: string;
  result?: Config | null;
  revision?: number;
  pause_requested?: number;
  events?: { at: string; stage: string; message: string }[];
}
export const active = (job: Job) => ["queued", "running"].includes(job.status);
export const statuses: Record<string, string> = {
  queued: "В очереди",
  running: "Создаётся",
  completed: "Готово",
  failed: "Ошибка",
  cancelled: "Отменено",
  interrupted: "Прервано",
  partial: "Частично готово",
  paused: "На паузе",
  ready: "Готово локально",
  blocked: "Заблокировано",
  waiting_connection: "Ожидание соединения",
  waiting_quota: "Ожидание квоты",
  waiting_metadata: "Ожидание оформления",
  upload_uncertain: "Исход загрузки не подтверждён",
  scheduled: "Запланировано",
  published: "Опубликовано",
};
export async function api<T = Config>(
  path: string,
  init: RequestInit = {},
): Promise<T> {
  let response: Response;
  const headers = new Headers(init.headers);
  if (init.method && init.method !== "GET") headers.set("X-Felinema", "1");
  if (init.body && !(init.body instanceof FormData))
    headers.set("Content-Type", "application/json");
  try {
    response = await fetch(`/api${path}`, { ...init, headers });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError")
      throw error;
    throw new Error(
      "Нет связи с локальным движком. Проверьте, что Felinema запущена.",
    );
  }
  const text = await response.text();
  let data: any;
  try {
    data = text ? JSON.parse(text) : {};
  } catch {
    data = null;
  }
  if (!response.ok) {
    const raw = data?.detail ?? data?.error;
    const detail =
      typeof raw === "string"
        ? raw
        : Array.isArray(raw)
          ? raw
              .map(
                (item: Config) => `${(item.loc || []).join(".")}: ${item.msg}`,
              )
              .join("; ")
          : !text.startsWith("<")
            ? text.slice(0, 300)
            : response.statusText;
    const id =
      response.headers.get("X-Request-ID") ||
      response.headers.get("X-Correlation-ID") ||
      data?.error_id;
    throw new Error(
      `${detail || "Ошибка локального сервера"} (HTTP ${response.status}${id ? ` · ${id}` : ""})`,
    );
  }
  if (data === null)
    throw new Error("Движок вернул ответ в неожиданном формате.");
  return data as T;
}
export const post = <T = Config>(path: string, body: unknown = {}) =>
  api<T>(path, { method: "POST", body: JSON.stringify(body) });
export const put = <T = Config>(path: string, body: unknown) =>
  api<T>(path, { method: "PUT", body: JSON.stringify(body) });
export function importAssets(
  files: File[],
  progress: (percent: number) => void,
): Promise<{ assets: Asset[]; errors: { name: string; error: string }[] }> {
  return new Promise((resolve, reject) => {
    const request = new XMLHttpRequest();
    request.open("POST", "/api/assets");
    request.setRequestHeader("X-Felinema", "1");
    request.upload.onprogress = (e) => {
      if (e.lengthComputable) progress(Math.round((e.loaded / e.total) * 100));
    };
    request.onerror = () =>
      reject(new Error("Импорт прерван: нет связи с движком."));
    request.onload = () => {
      let result;
      try {
        result = JSON.parse(request.responseText);
      } catch {
        reject(new Error(`Ошибка импорта (HTTP ${request.status})`));
        return;
      }
      if (request.status >= 200 && request.status < 300) resolve(result);
      else
        reject(
          new Error(
            typeof result.detail === "string"
              ? result.detail
              : `Ошибка импорта (HTTP ${request.status})`,
          ),
        );
    };
    const form = new FormData();
    files.forEach((file) => form.append("files", file));
    request.send(form);
  });
}
export const duration = (seconds = 0) =>
  `${Math.floor(seconds / 60)
    .toString()
    .padStart(2, "0")}:${Math.floor(seconds % 60)
    .toString()
    .padStart(2, "0")}`;
export function dimensions(
  resolution: number | string,
  aspect: string,
): [number, number] {
  const size = Number(String(resolution).replace("p", ""));
  const long =
    (
      {
        360: 640,
        480: 854,
        720: 1280,
        1080: 1920,
        1440: 2560,
        2160: 3840,
      } as Record<number, number>
    )[size] || Math.round((size * 16) / 9 / 2) * 2;
  return aspect === "16:9"
    ? [long, size]
    : aspect === "1:1"
      ? [size, size]
      : [size, long];
}
