import { useEffect, useRef, useState } from "react";
import { Image } from "lucide-react";
import { api, post } from "./api";
import type { Asset, Config } from "./api";
import { Modal } from "./StudioIdentity";
import { Field, NumberField, Select } from "./StudioTools";

export function ThumbnailGallery({
  value,
  onChange,
  script = "",
  assets = [],
}: {
  value: Config;
  onChange: (v: Config) => void;
  script?: string;
  assets?: Asset[];
}) {
  const [open, setOpen] = useState(false);
  const [templates, setTemplates] = useState<Config[]>([]);
  const [draft, setDraft] = useState<Config>(value || {});
  const [preview, setPreview] = useState("");
  const [name, setName] = useState("");
  const [titles, setTitles] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [selecting, setSelecting] = useState(false);
  const draftRef = useRef(draft);
  const selectionRequest = useRef(0);
  const previewRequest = useRef(0);
  useEffect(() => {
    if (open)
      api<Config[]>("/thumbnail-templates")
        .then(setTemplates)
        .catch((e) => setError(e.message));
  }, [open]);
  const updateDraft = (next: Config) => {
    draftRef.current = next;
    setDraft(next);
  };
  const patch = (v: Config) => updateDraft({ ...draftRef.current, ...v });
  const render = async (config = draft) => {
    const request = ++previewRequest.current;
    try {
      const r = await post<Config>("/thumbnail-templates/render", {
        config,
        asset_id: config.source_asset_id,
        title: config.title || "История одного путешествия",
        orientation: "landscape",
      });
      if (request === previewRequest.current) {
        setPreview(r.url);
        setError("");
      }
    } catch (e) {
      if (request === previewRequest.current) setError((e as Error).message);
    }
  };
  return (
    <>
      <button
        className="button subtle full"
        onClick={() => {
          selectionRequest.current++;
          previewRequest.current++;
          updateDraft(value || {});
          setPreview("");
          setSelecting(false);
          setOpen(true);
        }}
      >
        <Image size={16} />
        Галерея обложек · {value?.template_id || "cinematic"}
      </button>
      {open && (
        <Modal
          title="Обложка выпуска"
          wide
          onClose={() => setOpen(false)}
          error={error}
          onDismissError={() => setError("")}
        >
          <div className="gallery-layout">
            <div className="template-grid">
              {templates.map((t) => (
                <button
                  className={`thumbnail-card ${draft.template_id === t.id ? "selected" : ""}`}
                  key={t.id}
                  onClick={async () => {
                    const request = ++selectionRequest.current;
                    const previous = draftRef.current;
                    setSelecting(true);
                    try {
                      const r = await post<Config>(
                        "/thumbnail-templates/apply",
                        { template_id: t.id, current: previous },
                      );
                      if (request !== selectionRequest.current) return;
                      // Typing remains available while the template loads. A late
                      // response must preserve every field edited since the click.
                      const edited = Object.fromEntries(
                        Object.entries(draftRef.current).filter(
                          ([key, value]) =>
                            JSON.stringify(value) !== JSON.stringify(previous[key]),
                        ),
                      );
                      const next = {
                        ...r,
                        title: previous.title || r.title,
                        channel_name: previous.channel_name || r.channel_name,
                        ...edited,
                      };
                      updateDraft(next);
                      await render(next);
                    } catch (e) {
                      if (request === selectionRequest.current)
                        setError((e as Error).message);
                    } finally {
                      if (request === selectionRequest.current) setSelecting(false);
                    }
                  }}
                >
                  <img
                    src={t.preview_url}
                    alt={`Обложка ${t.name}`}
                    loading="lazy"
                  />
                  <strong>{t.name}</strong>
                  <small>{t.description}</small>
                </button>
              ))}
            </div>
            <div>
              {preview && (
                <img
                  className="thumbnail-full-preview"
                  src={preview}
                  alt="Реальная обложка выпуска"
                />
              )}
              <Field label="Текст обложки">
                <textarea
                  rows={3}
                  value={draft.title || ""}
                  onChange={(e) => patch({ title: e.target.value })}
                />
              </Field>
              <button
                className="text-button"
                disabled={!script.trim()}
                onClick={async () => {
                  try {
                    const r = await post<Config>(
                      "/thumbnail-templates/title-candidates",
                      { script, count: 3 },
                    );
                    setTitles(r.candidates);
                  } catch (e) {
                    setError((e as Error).message);
                  }
                }}
              >
                Предложить по сценарию · $0 API
              </button>
              {titles.map((t, i) => (
                <button
                  className="title-candidate"
                  key={i}
                  onClick={() => patch({ title: t })}
                >
                  {t}
                </button>
              ))}
              <Field label="Подпись канала">
                <input
                  value={draft.channel_name || ""}
                  onChange={(e) => patch({ channel_name: e.target.value })}
                />
              </Field>
              <Select
                label="Изображение обложки"
                value={draft.source || "scene"}
                options={[
                  ["scene", "Кадр готовой сцены · бесплатно"],
                  ["asset", "Из медиатеки"],
                  ["generate", "Отдельная генерация · входит в смету"],
                ]}
                onChange={(v) => patch({ source: v })}
              />
              {draft.source === "asset" && (
                <Select
                  label="Файл для обложки"
                  value={draft.source_asset_id || ""}
                  options={[
                    ["", "Выберите изображение"],
                    ...assets
                      .filter((a) => a.category === "image")
                      .map((a) => [a.id, a.name] as [string, string]),
                  ]}
                  onChange={(v) => patch({ source_asset_id: v || null })}
                />
              )}
              {draft.source === "generate" && (
                <Field label="Запрос изображения обложки">
                  <textarea
                    value={draft.generation_prompt || ""}
                    onChange={(e) =>
                      patch({ generation_prompt: e.target.value })
                    }
                  />
                </Field>
              )}
              <div className="fields-row">
                <NumberField
                  label="Размер заголовка"
                  value={draft.title_size || 72}
                  min={24}
                  max={180}
                  onChange={(v) => patch({ title_size: v })}
                />
                <Field label="Цвет заголовка">
                  <input
                    type="color"
                    value={draft.text_color || "#ffffff"}
                    onChange={(e) => patch({ text_color: e.target.value })}
                  />
                </Field>
              </div>
              <button className="button subtle" onClick={() => render()}>
                Обновить локальный предпросмотр
              </button>
              <p className="microcopy">
                Текст накладывается локально. Образец без выбранного кадра
                показывает композицию шаблона. Платное изображение создаётся при
                производстве с общей сметой.
              </p>
              <Field label="Название своего шаблона">
                <input value={name} onChange={(e) => setName(e.target.value)} />
              </Field>
              <button
                className="text-button"
                disabled={!name.trim()}
                onClick={async () => {
                  try {
                    await post("/thumbnail-templates/custom", {
                      name,
                      config: draft,
                    });
                    setTemplates(await api("/thumbnail-templates"));
                    setName("");
                  } catch (e) {
                    setError((e as Error).message);
                  }
                }}
              >
                Сохранить шаблон
              </button>
              <button
                className="button primary full"
                disabled={selecting}
                onClick={() => {
                  onChange(draft);
                  setOpen(false);
                }}
              >
                Применить обложку
              </button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
