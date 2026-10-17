import { useEffect, useState } from "react";
import { Heart, Search, Captions, Check } from "lucide-react";
import { api, post, put } from "./api";
import type { Asset, Config } from "./api";
import { Modal } from "./StudioIdentity";
import { Field, NumberField, Select, Toggle, Section } from "./StudioTools";
import { SubtitleCueEditor } from "./SubtitleCueEditor";

export function SubtitleGallery({
  value,
  onChange,
  videoUrl,
  assetId,
  assets = [],
  format = "9:16",
  selectionContext,
  showCueEditor = true,
  storyJobId,
}: {
  value: Config;
  onChange: (style: Config) => void;
  videoUrl?: string;
  assetId?: string;
  assets?: Asset[];
  format?: string;
  selectionContext?: Config;
  showCueEditor?: boolean;
  storyJobId?: string;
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
  const [animatedUrl, setAnimatedUrl] = useState("");
  const [animatedBusy, setAnimatedBusy] = useState(false);
  const [playingPreview, setPlayingPreview] = useState<string | null>(null);
  const [resolvedStyle, setResolvedStyle] = useState<Config | null>(null);
  const [selectionReport, setSelectionReport] = useState<Config | null>(null);
  const [archiveFont, setArchiveFont] = useState<Config | null>(null);
  const contextKey = JSON.stringify(selectionContext || {});
  const policyKeys = new Set(["selection_mode", "allowed_families", "auto_keywords", "style_locks", "cues"]);
  const patch = (v: Config) => setDraft((d) => {
    if (d.selection_mode === "auto" && Object.keys(v).some((key) => !policyKeys.has(key))) {
      const chosen = { ...d };
      for (const key of Object.keys(styles[0]?.style || {}))
        if (!policyKeys.has(key) && resolvedStyle && key in resolvedStyle) chosen[key] = resolvedStyle[key];
      return { ...chosen, ...v, selection_mode: "pinned" };
    }
    return { ...d, ...v };
  });
  const styling = draft?.selection_mode === "auto" && resolvedStyle ? resolvedStyle : draft;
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
    setArchiveFont(null);
    if (!open || !storyJobId) return;
    const controller = new AbortController();
    api<Config | null>(`/story/jobs/${encodeURIComponent(storyJobId)}/archive-font`, { signal: controller.signal })
      .then(setArchiveFont).catch(e => { if (e.name !== 'AbortError') setError(e.message); });
    return () => controller.abort();
  }, [open, storyJobId]);
  useEffect(() => {
    if (!open || !draft) return;
    const controller = new AbortController();
    const timer = setTimeout(async () => {
      try {
      const resolved = draft.selection_mode === "auto"
        ? await api<Config>("/subtitle-styles/resolve", { method: "POST", body: JSON.stringify({ style: draft, text, format, context: JSON.parse(contextKey) }), signal: controller.signal })
        : { style: draft, decision: null };
      if (controller.signal.aborted) return;
      setResolvedStyle(resolved.style); setSelectionReport(resolved.decision);
      const r = await api<Config>("/subtitles/preview", {
        method: "POST",
        body: JSON.stringify({
          config: { ...resolved.style, enabled: true },
          text,
          time,
          format,
          resolution: 360,
          ...(storyJobId ? { story_job_id: storyJobId } : {}),
          ...(assetId ? { asset_id: assetId, source_time: 0 } : {}),
        }),
        signal: controller.signal,
      });
      setPreview(r.image); setError("");
      } catch (e) { if ((e as Error).name !== "AbortError") setError((e as Error).message); }
    }, 250);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [open, draft, text, time, format, assetId, contextKey, storyJobId]);
  useEffect(() => {
    if (!open || !animated) return;
    const controller = new AbortController();
    setAnimatedUrl("");
    const timer = setTimeout(async () => {
      setAnimatedBusy(true);
      try {
      const resolved = draft.selection_mode === "auto"
        ? await api<Config>("/subtitle-styles/resolve", { method: "POST", body: JSON.stringify({ style: draft, text, format, context: JSON.parse(contextKey) }), signal: controller.signal })
        : { style: draft };
      const result = await api<Config>("/subtitle-styles/preview", {
        method: "POST",
        body: JSON.stringify({ style: resolved.style, text, format, language: "ru", ...(storyJobId ? { story_job_id: storyJobId } : {}) }),
        signal: controller.signal,
      });
      setAnimatedUrl(result.video_url);
      } catch (e) { if ((e as Error).name !== "AbortError") setError((e as Error).message); }
      finally { if (!controller.signal.aborted) setAnimatedBusy(false); }
    }, 350);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [open, animated, draft, text, format, contextKey, storyJobId]);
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
          setPlayingPreview(null);
          setOpen(true);
        }}
      >
        <Captions size={16} />
        Галерея субтитров · {value?.selection_mode === "auto" ? "Авто" : value?.preset || "Clean"}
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
                    className={`template-card ${(draft.selection_mode === "auto" ? resolvedStyle?.template_id : draft.template_id) === s.id ? "selected" : ""}`}
                    key={s.id}
                  >
                    {playingPreview === s.id ? <video
                      className="subtitle-template-image"
                      src={`${s.preview_url.split("?")[0]}?format=mp4&language=ru`}
                      poster={`${s.preview_url.split("?")[0]}?format=png&language=ru`}
                      aria-label={`Видеопредпросмотр ${s.name}`}
                      controls
                      muted
                      autoPlay
                      playsInline
                    /> : <button className="text-button" style={{ padding: 0, width: "100%" }} aria-label={`Воспроизвести образец ${s.name}`} onClick={() => setPlayingPreview(s.id)}>
                      <img className="subtitle-template-image" src={`${s.preview_url.split("?")[0]}?format=png&language=ru`} alt={`Кадр ${s.name}`} loading="lazy" />
                      <span>▶ Видеопредпросмотр</span>
                    </button>}
                    <button
                      className="template-select"
                      disabled={busy}
                      onClick={() => select(s)}
                    >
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
              <Select label="Выбор шаблона субтитров" value={draft.selection_mode || "pinned"} options={[["pinned", "Закрепить выбранный шаблон"], ["auto", "Автоматически для выпуска"]]} onChange={(v) => patch({ selection_mode: v })} />
              {draft.selection_mode === "auto" && <>
                <p className="microcopy">Один стиль на весь выпуск по курсу канала и плотности окончательной речи. Ручная правка оформления закрепляет показанный шаблон.</p>
                <Select label="Разрешённое семейство субтитров" value={(draft.allowed_families || []).join(",")} options={[["", "Все семейства"], ["readable", "Читаемые / документальные"], ["cinematic", "Кинематографические"], ["story", "Повествовательные / диалоги"], ["shorts", "Короткие динамичные"], ["animated", "Анимация фраз и слов"], ...((draft.allowed_families || []).length > 1 ? [[draft.allowed_families.join(","), "Сохранённый набор семейств"] as [string, string]] : [])]} onChange={(v) => patch({ allowed_families: v ? v.split(",") : [] })} />
                <Toggle label="Автоматически выделять ключевые слова" value={draft.auto_keywords || false} onChange={(v) => patch({ auto_keywords: v })} />
                <p className="microcopy">Ключевые слова выбираются из самой речи по совпадению с курсом и частоте; текст реплик сохраняется.</p>
                <div className="fields-row">{[["font", "Сохранить свой шрифт"], ["colors", "Сохранить свои цвета"], ["position", "Сохранить своё положение"], ["size", "Сохранить свой размер"]].map(([key, label]) => <Toggle key={key} label={label} value={(draft.style_locks || []).includes(key)} onChange={(v) => patch({ style_locks: v ? [...(draft.style_locks || []), key] : (draft.style_locks || []).filter((item: string) => item !== key) })} />)}</div>
                {selectionReport && <p className="microcopy" role="status" aria-label="Решение выбора субтитров">Образец: {selectionReport.template_id}. {selectionReport.reason} {selectionReport.keywords?.length ? `Акценты: ${selectionReport.keywords.join(", ")}.` : ""} Это выбор для текста образца; итоговый темп определяется после озвучки.</p>}
              </>}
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
                onClick={() => setAnimated(!animated)}
              >
                {animated ? "Скрыть видеообразец" : "Видеопредпросмотр текущих настроек"}
              </button>
              {animated && animatedBusy && <p className="microcopy">Рендерим видеообразец…</p>}
              {animated && animatedUrl && (
                <video
                  className="subtitle-animation"
                  controls
                  src={animatedUrl}
                  aria-label="Реальный анимированный образец субтитров"
                />
              )}
              {animated && <p className="microcopy">Время слов в образце иллюстративное; при экспорте используются метки фактической речи.</p>}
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
                  aria-label="Текст для проверки"
                  rows={2}
                  value={text}
                  onChange={(e) => setText(e.target.value)}
                />
              </Field>
              <Section title="Оформление текста">
                <Field label="Шрифт">
                  <input
                    value={styling.font || "DejaVu Sans"}
                    onChange={(e) => patch({ font: e.target.value })}
                  />
                </Field>
                <Select
                  label="Импортированный шрифт"
                  value={styling.font_asset || ""}
                  options={[
                    ["", "Системный шрифт"],
                    ...(archiveFont ? [[archiveFont.original_asset_id, `${archiveFont.name} · из Story ZIP`] as [string, string]] : []),
                    ...assets
                      .filter((a) => a.category === "font" && (!archiveFont || ![archiveFont.original_asset_id,archiveFont.local_asset_id].includes(a.id)))
                      .map((a) => [a.id, a.name] as [string, string]),
                  ]}
                  onChange={(v) => patch({ font_asset: v || null })}
                  hint="Добавьте TTF/OTF через медиатеку. Недостающие символы показываются резервным шрифтом. Предпросмотр и экспорт используют одинаковые шрифты; к ASS прилагается комплект шрифтов."
                />
                <div className="fields-row">
                  <NumberField
                    label="Размер при 1080p"
                    value={styling.size || 42}
                    min={8}
                    max={200}
                    onChange={(v) => patch({ size: v })}
                  />
                  <NumberField
                    label="Интервал букв"
                    value={styling.spacing || 0}
                    min={-5}
                    max={20}
                    step={0.1}
                    onChange={(v) => patch({ spacing: v })}
                  />
                  <NumberField label="Межстрочный интервал" value={styling.line_spacing ?? 1.15} min={0.7} max={2} step={0.05} onChange={(v) => patch({ line_spacing: v })} />
                </div>
                <NumberField label="Свечение" value={styling.glow ?? 0} min={0} max={10} step={0.5} onChange={(v) => patch({ glow: v })} />
                <div className="fields-row">
                  <Toggle
                    label="Жирный"
                    value={styling.bold ?? true}
                    onChange={(v) =>
                      patch({ bold: v, font_weight: v ? 700 : 400 })
                    }
                  />
                  <Toggle
                    label="ПРОПИСНЫЕ"
                    value={styling.uppercase || false}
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
                        value={styling[key] || "#ffffff"}
                        onChange={(e) => patch({ [key]: e.target.value })}
                      />
                    </Field>
                  ))}
                </div>
                <div className="fields-row">
                  <NumberField
                    label="Обводка"
                    value={styling.outline ?? 2}
                    min={0}
                    max={10}
                    step={0.5}
                    onChange={(v) => patch({ outline: v })}
                  />
                  <NumberField
                    label="Тень"
                    value={styling.shadow ?? 1}
                    min={0}
                    max={10}
                    step={0.5}
                    onChange={(v) => patch({ shadow: v })}
                  />
                </div>
                <Toggle
                  label="Плашка под текстом"
                  value={styling.background || false}
                  onChange={(v) => patch({ background: v })}
                />
                <NumberField
                  label="Непрозрачность плашки"
                  value={styling.background_opacity ?? 0.6}
                  min={0}
                  max={1}
                  step={0.05}
                  onChange={(v) => patch({ background_opacity: v })}
                />
              </Section>
              <Section title="Расположение и анимация" open={false}>
                <Select
                  label="Положение"
                  value={styling.position || "bottom"}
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
                    value={styling.margin ?? 55}
                    min={0}
                    max={500}
                    onChange={(v) => patch({ margin: v })}
                  />
                  <NumberField
                    label="Боковые поля"
                    value={styling.margin_horizontal ?? 55}
                    min={0}
                    max={500}
                    onChange={(v) => patch({ margin_horizontal: v })}
                  />
                </div>
                <div className="fields-row">
                  <NumberField
                    label="Строк на экране"
                    value={styling.max_lines || 2}
                    min={1}
                    max={4}
                    onChange={(v) => patch({ max_lines: v })}
                  />
                  <NumberField
                    label="Слов на экране"
                    value={styling.max_words || 10}
                    min={1}
                    max={50}
                    onChange={(v) => patch({ max_words: v })}
                  />
                </div>
                <Select
                  label="Анимация"
                  value={styling.animation || "none"}
                  options={[
                    ["none", "Без анимации"],
                    ["fade", "Появление"],
                    ["pop", "Масштаб"],
                    ["letters", "Буквы"],
                    ["burst", "Акцент"],
                    ["bounce", "Упругий масштаб"],
                    ["slide_left", "Въезд слева"],
                    ["slide_right", "Въезд справа"],
                    ["rise", "Подъём"],
                    ["drop", "Спуск"],
                    ["wipe", "Раскрытие фразы"],
                    ["stretch", "Растяжение"],
                    ["blur_reveal", "Из расфокуса"],
                    ["pulse", "Пульс"],
                    ["tilt", "Наклон"],
                  ]}
                  onChange={(v) => patch({ animation: v })}
                />
                <Select label="Исчезновение" value={styling.exit_animation || "none"} onChange={(v) => patch({ exit_animation: v })}
                  options={[["none", "Без анимации"], ["fade", "Затухание"], ["slide", "Выезд"], ["shrink", "Уменьшение"]]} />
                <Select label="Работа со словами" value={styling.word_mode || "phrase"} onChange={(v) => patch({ word_mode: v })}
                  options={[["phrase", "Целая фраза"], ["single", "По одному слову"], ["karaoke", "Караоке"], ["highlight", "Выделение слова"], ["focus", "Фокус слова"]]} />
                <Field label="Ключевые слова через запятую"><input value={(styling.keywords || []).join(", ")} onChange={(e) => patch({ keywords: e.target.value.split(",").map((v) => v.trim()).filter(Boolean) })} /></Field>
                <Toggle label="Показывать имя говорящего" value={styling.show_speaker || false} onChange={(v) => patch({ show_speaker: v })} />
                <div className="fields-row">
                  <NumberField
                    label="Скорость анимации"
                    value={styling.animation_speed ?? 1}
                    min={0.25}
                    max={4}
                    step={0.25}
                    onChange={(v) => patch({ animation_speed: v })}
                  />
                  <NumberField
                    label="Интенсивность"
                    value={styling.animation_intensity ?? 1}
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
              {showCueEditor && <SubtitleCueEditor cues={draft.cues || []} onChange={(cues) => patch({ cues })} videoUrl={videoUrl} />}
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
              <p className="microcopy">SRT/VTT сохраняют текст и время. Для оформления и движения используются ASS и настройки проекта JSON.</p>
            </div>
          </div>
        </Modal>
      )}
    </>
  );
}
