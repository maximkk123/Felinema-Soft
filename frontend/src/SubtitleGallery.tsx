import { useEffect, useState } from "react";
import { Heart, Search, Captions, Check } from "lucide-react";
import { api, post, put } from "./api";
import type { Asset, Config } from "./api";
import { Modal } from "./StudioIdentity";
import { Field, NumberField, Select, Toggle, Section } from "./StudioTools";

export function SubtitleGallery({
  value,
  onChange,
  videoUrl,
  assetId,
  assets = [],
  format = "9:16",
}: {
  value: Config;
  onChange: (style: Config) => void;
  videoUrl?: string;
  assetId?: string;
  assets?: Asset[];
  format?: string;
}) {
  const [open, setOpen] = useState(false);
  const [styles, setStyles] = useState<Config[]>([]);
  const [query, setQuery] = useState("");
  const [category, setCategory] = useState("");
  const [favorites, setFavorites] = useState(false);
  const [draft, setDraft] = useState(value);
  const [preview, setPreview] = useState("");
  const [error, setError] = useState("");
  const [name, setName] = useState("");
  const [time, setTime] = useState(0.8);
  const [text, setText] = useState(
    "Каждая история начинается здесь. Every story starts here.",
  );
  const [busy, setBusy] = useState(false);
  const [animated, setAnimated] = useState(false);
  const patch = (v: Config) => setDraft((d) => ({ ...d, ...v }));
  const refresh = async () => {
    const result = await api<Config[] | Config>("/subtitle-styles");
    setStyles(
      Array.isArray(result) ? result : result.templates || result.styles || [],
    );
  };
  useEffect(() => {
    if (open) refresh().catch((e) => setError(e.message));
  }, [open]);
  useEffect(() => {
    if (!open || !draft) return;
    const controller = new AbortController();
    const timer = setTimeout(() => {
      api<Config>("/subtitles/preview", {
        method: "POST",
        body: JSON.stringify({
          config: { ...draft, enabled: true },
          text,
          time,
          format,
          resolution: 360,
          ...(assetId ? { asset_id: assetId, source_time: 0 } : {}),
        }),
        signal: controller.signal,
      })
        .then((r) => {
          setPreview(r.image);
          setError("");
        })
        .catch((e) => {
          if (e.name !== "AbortError") setError(e.message);
        });
    }, 250);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [open, draft, text, time, format, assetId]);
  const select = async (item: Config) => {
    setBusy(true);
    try {
      setDraft(
        await post("/subtitle-styles/apply", {
          template_id: item.id,
          current: draft,
        }),
      );
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const filtered = styles.filter(
    (s) =>
      (!query ||
        `${s.name} ${s.description || ""}`
          .toLowerCase()
          .includes(query.toLowerCase())) &&
      (!category || s.category === category) &&
      (!favorites || s.favorite),
  );
  return (
    <>
      <button
        className="button subtle full"
        onClick={() => {
          setDraft(value || {});
          setOpen(true);
        }}
      >
        <Captions size={16} />
        Галерея субтитров · {value?.preset || "Clean"}
      </button>
      {open && (
        <Modal
          title="Галерея субтитров"
          wide
          onClose={() => setOpen(false)}
          error={error}
          onDismissError={() => setError("")}
        >
          <div className="gallery-layout">
            <div className="gallery-catalog">
              <div className="search-field">
                <Search size={16} />
                <input
                  aria-label="Поиск стиля субтитров"
                  value={query}
                  onChange={(e) => setQuery(e.target.value)}
                  placeholder="Название или настроение"
                />
              </div>
              <div className="fields-row">
                <Select
                  label="Категория"
                  value={category}
                  onChange={setCategory}
                  options={[
                    ["", "Все категории"],
                    ...Array.from(
                      new Set(styles.map((s) => s.category).filter(Boolean)),
                    ).map((s) => [s, s] as [string, string]),
                  ]}
                />
                <Toggle
                  label="Избранное"
                  value={favorites}
                  onChange={setFavorites}
                />
              </div>
              <div className="template-grid">
                {filtered.map((s) => (
                  <article
                    className={`template-card ${draft.template_id === s.id ? "selected" : ""}`}
                    key={s.id}
                  >
                    <button
                      className="template-select"
                      disabled={busy}
                      onClick={() => select(s)}
                    >
                      <img
                        className="subtitle-template-image"
                        src={`${s.preview_url.split("?")[0]}?format=png&language=ru`}
                        alt={`Рендер ${s.name}`}
                        loading="lazy"
                      />
                      <strong>{s.name}</strong>
                      <small>{s.description || s.category}</small>
                      <small>
                        {s.renderer ||
                          s.compatibility?.renderer ||
                          "Локальный libass"}{" "}
                        · v{s.version || s.style?.template_version || 1}
                      </small>
                    </button>
                    <button
                      className="favorite-button"
                      aria-label={`${s.favorite ? "Убрать из" : "Добавить в"} избранное ${s.name}`}
                      aria-pressed={!!s.favorite}
                      onClick={async () => {
                        try {
                          await put("/subtitle-styles/favorites", {
                            id: s.id,
                            favorite: !s.favorite,
                          });
                          await refresh();
                        } catch (e) {
                          setError((e as Error).message);
                        }
                      }}
                    >
                      <Heart
                        size={15}
                        fill={s.favorite ? "currentColor" : "none"}
                      />
                    </button>
                  </article>
                ))}
              </div>
              {!filtered.length && (
                <p className="microcopy">По этому запросу стилей нет.</p>
              )}
            </div>
            <div className="gallery-preview-column">
              <div
                className="subtitle-real-preview"
                style={{ aspectRatio: format.replace(":", "/") }}
              >
                {videoUrl && (
                  <video
                    src={videoUrl}
                    controls
                    muted
                    aria-label="Текущее видео под субтитрами"
                  />
                )}
                {preview ? (
                  <img
                    src={preview}
                    alt="Фактический предпросмотр субтитров libass"
                  />
                ) : (
                  <span>Рендерим образец…</span>
                )}
              </div>
              <p className="microcopy">
                Предпросмотр создаёт тот же локальный рендерер, что и экспорт.
                Ползунок показывает фазы анимации; без точных словесных меток
                используется фразовый режим.
              </p>
              <button
                className="text-button"
                disabled={!styles.some((s) => s.id === draft.template_id)}
                onClick={() => setAnimated(!animated)}
              >
                Анимированный образец шаблона
              </button>
              {animated && styles.some((s) => s.id === draft.template_id) && (
                <video
                  className="subtitle-animation"
                  controls
                  src={`${styles.find((s) => s.id === draft.template_id)?.preview_url.split("?")[0]}?format=mp4&language=ru`}
                  aria-label="Реальный анимированный образец субтитров"
                />
              )}
              <Field label="Фаза анимации">
                <input
                  type="range"
                  min={0}
                  max={3}
                  step={0.1}
                  value={time}
                  onChange={(e) => setTime(+e.target.value)}
                />
              </Field>
              <Field label="Текст для проверки">
                <textarea
                  rows={2}
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                />
              </Field>
              <Section title="Оформление текста">
                <Field label="Шрифт">
                  <input
                    value={draft.font || "DejaVu Sans"}
                    onChange={(e) => patch({ font: e.target.value })}
                  />
                </Field>
                <Select
                  label="Импортированный шрифт"
                  value={draft.font_asset || ""}
                  options={[
                    ["", "Системный шрифт"],
                    ...assets
                      .filter((a) => a.category === "font")
                      .map((a) => [a.id, a.name] as [string, string]),
                  ]}
                  onChange={(v) => patch({ font_asset: v || null })}
                  hint="Добавьте TTF/OTF через медиатеку. Файл используется и в preview, и в экспорте."
                />
                <div className="fields-row">
                  <NumberField
                    label="Размер при 1080p"
                    value={draft.size || 42}
                    min={8}
                    max={200}
                    onChange={(v) => patch({ size: v })}
                  />
                  <NumberField
                    label="Интервал букв"
                    value={draft.spacing || 0}
                    min={-5}
                    max={20}
                    step={0.1}
                    onChange={(v) => patch({ spacing: v })}
                  />
                </div>
                <div className="fields-row">
                  <Toggle
                    label="Жирный"
                    value={draft.bold ?? true}
                    onChange={(v) =>
                      patch({ bold: v, font_weight: v ? 700 : 400 })
                    }
                  />
                  <Toggle
                    label="ПРОПИСНЫЕ"
                    value={draft.uppercase || false}
                    onChange={(v) => patch({ uppercase: v })}
                  />
                </div>
                <div className="fields-row">
                  {[
                    ["color", "Текст"],
                    ["accent_color", "Акцент"],
                    ["outline_color", "Обводка"],
                    ["background_color", "Фон"],
                  ].map(([key, label]) => (
                    <Field key={key} label={label}>
                      <input
                        type="color"
                        value={draft[key] || "#ffffff"}
                        onChange={(e) => patch({ [key]: e.target.value })}
                      />
                    </Field>
                  ))}
                </div>
                <div className="fields-row">
                  <NumberField
                    label="Обводка"
                    value={draft.outline ?? 2}
                    min={0}
                    max={10}
                    step={0.5}
                    onChange={(v) => patch({ outline: v })}
                  />
                  <NumberField
                    label="Тень"
                    value={draft.shadow ?? 1}
                    min={0}
                    max={10}
                    step={0.5}
                    onChange={(v) => patch({ shadow: v })}
                  />
                </div>
                <Toggle
                  label="Плашка под текстом"
                  value={draft.background || false}
                  onChange={(v) => patch({ background: v })}
                />
                <NumberField
                  label="Непрозрачность плашки"
                  value={draft.background_opacity ?? 0.6}
                  min={0}
                  max={1}
                  step={0.05}
                  onChange={(v) => patch({ background_opacity: v })}
                />
              </Section>
              <Section title="Расположение и анимация" open={false}>
                <Select
                  label="Положение"
                  value={draft.position || "bottom"}
                  onChange={(v) => patch({ position: v })}
                  options={[
                    ["bottom", "Снизу"],
                    ["center", "По центру"],
                    ["top", "Сверху"],
                  ]}
                />
                <div className="fields-row">
                  <NumberField
                    label="Вертикальные поля"
                    value={draft.margin ?? 55}
                    min={0}
                    max={500}
                    onChange={(v) => patch({ margin: v })}
                  />
                  <NumberField
                    label="Боковые поля"
                    value={draft.margin_horizontal ?? 55}
                    min={0}
                    max={500}
                    onChange={(v) => patch({ margin_horizontal: v })}
                  />
                </div>
                <div className="fields-row">
                  <NumberField
                    label="Строк на экране"
                    value={draft.max_lines || 2}
                    min={1}
                    max={4}
                    onChange={(v) => patch({ max_lines: v })}
                  />
                  <NumberField
                    label="Слов на экране"
                    value={draft.max_words || 10}
                    min={1}
                    max={50}
                    onChange={(v) => patch({ max_words: v })}
                  />
                </div>
                <Select
                  label="Анимация"
                  value={draft.animation || "none"}
                  options={[
                    ["none", "Без анимации"],
                    ["fade", "Появление"],
                    ["pop", "Масштаб"],
                    ["letters", "Буквы"],
                    ["burst", "Акцент"],
                  ]}
                  onChange={(v) => patch({ animation: v })}
                />
                <div className="fields-row">
                  <NumberField
                    label="Скорость анимации"
                    value={draft.animation_speed ?? 1}
                    min={0.25}
                    max={4}
                    step={0.25}
                    onChange={(v) => patch({ animation_speed: v })}
                  />
                  <NumberField
                    label="Интенсивность"
                    value={draft.animation_intensity ?? 1}
                    min={0}
                    max={2}
                    step={0.1}
                    onChange={(v) => patch({ animation_intensity: v })}
                  />
                </div>
              </Section>
              <div className="fields-row">
                <Field label="Название своего пресета">
                  <input
                    value={name}
                    onChange={(e) => setName(e.target.value)}
                  />
                </Field>
                <button
                  className="button subtle"
                  disabled={!name.trim() || busy}
                  onClick={async () => {
                    try {
                      await post("/subtitle-styles/custom", {
                        name: name.trim(),
                        style: draft,
                      });
                      await refresh();
                      setName("");
                    } catch (e) {
                      setError((e as Error).message);
                    }
                  }}
                >
                  Сохранить пресет
                </button>
              </div>
              <button
                className="button primary full"
                disabled={busy || !preview}
                onClick={() => {
                  onChange(draft);
                  setOpen(false);
                }}
              >
                <Check size={16} />
                Применить стиль
              </button>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
