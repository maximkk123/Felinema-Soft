import { useState } from "react";
import {
  ArrowDown,
  ArrowUp,
  ArrowUpRight,
  Clapperboard,
  FileVideo,
  Image,
  Music,
  Plus,
  Scissors,
  Trash2,
  Upload,
  WandSparkles,
} from "lucide-react";
import type { Asset, Config, Job, Mode } from "./api";
import { dimensions, duration } from "./api";
import {
  Field,
  NumberField,
  OutputSettings,
  Section,
  Select,
  Toggle,
} from "./StudioTools";
import { VideoPreview } from "./VideoPreview";
import { SubtitleGallery } from "./SubtitleGallery";
import { HookControls } from "./HookControls";
import { FilmControls } from "./FilmControls";
import { Story } from "./Story";
import { api } from "./api";
const titles: Record<string, string> = {
  edits: "Из материала — в момент",
  general: "Один кадр. Несколько взглядов",
  faceless: "От мысли до последнего кадра",
  autocut: "Длинная запись. Короткие истории",
};
export function AssetIcon({ asset }: { asset: Asset }) {
  return asset.category === "image" || asset.metadata.type === "image" ? (
    <Image size={20} />
  ) : asset.category === "audio" || asset.metadata.type === "audio" ? (
    <Music size={20} />
  ) : (
    <FileVideo size={20} />
  );
}
export function Editor({
  mode,
  config: c,
  onChange: change,
  assets,
  importFiles,
  uploading,
  job,
  onJob,
  run,
  busy,
  openLibrary,
}: {
  mode: Mode;
  config: Config;
  onChange: (patch: Config) => void;
  assets: Asset[];
  importFiles: (files: File[]) => void;
  uploading: number | null;
  job?: Job;
  onJob: (job: Job) => void;
  run: (kind: string, plan?: Config) => void;
  busy: boolean;
  openLibrary: () => void;
}) {
  const [selected, setSelected] = useState<string>();
  const [selectedClip, setSelectedClip] = useState(0);
  const [monitor, setMonitor] = useState<"source" | "result">("source");
  const [mobile, setMobile] = useState("monitor");
  const [generatedError, setGeneratedError] = useState("");
  const patch = (key: string, value: Config) =>
    change({ [key]: { ...c[key], ...value } });
  const clips: Config[] = c.clips || [];
  const source =
    assets.find((a) => a.id === selected) ||
    assets.find((a) => a.id === clips[0]?.asset_id);
  const clip = clips[selectedClip];
  const currentAsset = assets.find((a) => a.id === clip?.asset_id);
  const [w, h] = dimensions(c.resolution, c.format);
  const add = (asset: Asset) => {
    if (asset.category === "audio" || asset.metadata.type === "audio") {
      change({ music_id: asset.id });
      return;
    }
    if (
      !["video", "image"].includes(asset.category) &&
      !["video", "image"].includes(asset.metadata.type || "")
    )
      return;
    change({
      clips: [
        ...clips,
        {
          asset_id: asset.id,
          start: 0,
          end: asset.metadata.duration || 5,
          speed: 1,
        },
      ],
    });
    setSelected(asset.id);
    setSelectedClip(clips.length);
    setMonitor("source");
  };
  const editClip = (value: Config) =>
    change({
      clips: clips.map((entry, i) =>
        i === selectedClip ? { ...entry, ...value } : entry,
      ),
    });
  const move = (index: number, direction: number) => {
    const next = [...clips];
    [next[index], next[index + direction]] = [
      next[index + direction],
      next[index],
    ];
    change({ clips: next });
    setSelectedClip(index + direction);
  };
  const image =
    source?.category === "image" || source?.metadata.type === "image";
  if (mode === "faceless" && c.faceless?.source_mode === "generated")
    return (
      <div className="generated-faceless">
        <div className="generated-toolbar">
          <span className="badge sage">FACELESS · БЕЗ ИСХОДНИКОВ</span>
          <button
            className="button subtle"
            onClick={() => patch("faceless", { source_mode: "own" })}
          >
            Перейти к своим материалам
          </button>
        </div>
        {generatedError && <p className="notice error">{generatedError}</p>}
        <Story
          config={c.faceless.story_config}
          onChange={(v) =>
            patch("faceless", {
              story_config: { ...c.faceless.story_config, ...v },
            })
          }
          assets={assets}
          job={job}
          onJob={onJob}
          onError={setGeneratedError}
          onRun={() => run("automatic")}
        />
      </div>
    );
  return (
    <div className="editor-workspace">
      <div className="modebar">
        <div>
          <span className="eyebrow">{mode.toUpperCase()} / МОНТАЖНАЯ</span>
          <h1>
            {titles[mode]}
            <span className="title-dot">.</span>
          </h1>
          {mode === "faceless" && (
            <button
              className="text-button"
              onClick={async () => {
                try {
                  const defaults = await api("/story/defaults");
                  patch("faceless", {
                    source_mode: "generated",
                    story_config: { ...defaults, ...c.faceless.story_config },
                  });
                } catch (e) {
                  setGeneratedError((e as Error).message);
                }
              }}
            >
              Создавать из темы · без исходников
            </button>
          )}
        </div>
        <span className="badge sage">
          ●{" "}
          {mode === "general" ? "Экспорт без API · FFmpeg" : "Локальный движок"}
        </span>
      </div>
      <div className="compact-tabs">
        {[
          ["source", "Исходники"],
          ["monitor", "Монитор"],
          ["settings", "Параметры"],
        ].map(([id, text]) => (
          <button
            key={id}
            aria-pressed={mobile === id}
            onClick={() => setMobile(id)}
          >
            {text}
          </button>
        ))}
      </div>
      <div className="editor-grid" data-panel={mobile}>
        <section className="panel sources-panel">
          <div className="panel-heading">
            <div>
              <span className="step">01</span>
              <h2>
                {mode === "faceless"
                  ? "Сценарий и сцены"
                  : "Исходные материалы"}
              </h2>
            </div>
            <span className="count">{assets.length}</span>
          </div>
          <div className="panel-scroll">
            {mode === "faceless" ? (
              <>
                <Field label="Сценарий Faceless">
                  <textarea
                    rows={9}
                    value={c.faceless.script}
                    onChange={(e) =>
                      patch("faceless", { script: e.target.value })
                    }
                    placeholder="Каждый абзац — новая сцена. Добавьте свои изображения ниже."
                  />
                </Field>
                <button
                  className="button subtle full"
                  onClick={() =>
                    patch("faceless", {
                      scenes: c.faceless.script
                        .split(/\n\s*\n/)
                        .filter((text: string) => text.trim())
                        .map((text: string, i: number) => ({
                          id: String(i + 1),
                          text,
                          prompt: "",
                          image_id: null,
                          audio_id: null,
                          duration: 5,
                          motion: "zoom_in",
                        })),
                    })
                  }
                >
                  <Plus size={15} />
                  Разбить на сцены
                </button>
                {c.faceless.scenes.map((scene: Config, i: number) => (
                  <div className="scene-editor" key={i}>
                    <span className="eyebrow">СЦЕНА {i + 1}</span>
                    <textarea
                      rows={3}
                      value={scene.text}
                      aria-label={`Текст сцены ${i + 1}`}
                      onChange={(e) =>
                        patch("faceless", {
                          scenes: c.faceless.scenes.map(
                            (s: Config, j: number) =>
                              i === j ? { ...s, text: e.target.value } : s,
                          ),
                        })
                      }
                    />
                    <Select
                      label="Изображение сцены"
                      value={scene.image_id || ""}
                      options={[
                        ["", "Выберите изображение"],
                        ...assets
                          .filter(
                            (a) =>
                              a.category === "image" ||
                              a.metadata.type === "image",
                          )
                          .map((a) => [a.id, a.name] as [string, string]),
                      ]}
                      onChange={(v) =>
                        patch("faceless", {
                          scenes: c.faceless.scenes.map(
                            (s: Config, j: number) =>
                              i === j ? { ...s, image_id: v || null } : s,
                          ),
                        })
                      }
                    />
                  </div>
                ))}
              </>
            ) : null}
            <label
              className="dropzone"
              onDragOver={(e) => e.preventDefault()}
              onDrop={(e) => {
                e.preventDefault();
                importFiles(Array.from(e.dataTransfer.files));
              }}
            >
              <Upload size={24} />
              <strong>
                {uploading !== null
                  ? `Загрузка ${uploading}%`
                  : "Перетащите материалы"}
              </strong>
              <span>или выберите файлы</span>
              <small>Видео, изображения, музыка и субтитры</small>
              <input
                type="file"
                multiple
                aria-label="Импортировать материалы"
                disabled={uploading !== null}
                onChange={(e) => {
                  importFiles(Array.from(e.target.files || []));
                  e.target.value = "";
                }}
              />
              {uploading !== null && <progress max={100} value={uploading} />}
            </label>
            <div className="section-title">
              <span>МЕДИАТЕКА</span>
              <button className="text-button" onClick={openLibrary}>
                Все файлы ↗
              </button>
            </div>
            {!assets.length ? (
              <div className="library-empty">
                <StudioMini />
                <p>
                  Ваши материалы
                  <br />
                  останутся на компьютере
                </p>
              </div>
            ) : (
              <div className="asset-list">
                {assets.map((asset) => (
                  <div
                    className={`asset-card ${source?.id === asset.id ? "selected" : ""}`}
                    key={asset.id}
                  >
                    <button
                      className="asset-main"
                      onClick={() => {
                        setSelected(asset.id);
                        setMonitor("source");
                      }}
                    >
                      <span className="asset-symbol">
                        <AssetIcon asset={asset} />
                      </span>
                      <span>
                        <strong>{asset.name}</strong>
                        <small>
                          {asset.metadata.width
                            ? `${asset.metadata.width} × ${asset.metadata.height}`
                            : asset.category}
                          {asset.metadata.duration
                            ? ` · ${duration(asset.metadata.duration)}`
                            : ""}
                        </small>
                      </span>
                    </button>
                    <button
                      className="icon-button"
                      aria-label={`Добавить ${asset.name} в монтаж`}
                      onClick={() => add(asset)}
                    >
                      <Plus size={16} />
                    </button>
                  </div>
                ))}
              </div>
            )}
          </div>
        </section>
        <section className="center-panel">
          <div className="panel monitor-panel">
            <div className="panel-heading">
              <div>
                <span className="step">02</span>
                <h2>Посмотрим на историю</h2>
              </div>
              <div className="segmented compact">
                <button
                  aria-pressed={monitor === "source"}
                  onClick={() => setMonitor("source")}
                >
                  Исходник
                </button>
                <button
                  aria-pressed={monitor === "result"}
                  onClick={() => setMonitor("result")}
                  disabled={!job?.result?.output_url}
                >
                  Результат
                </button>
              </div>
            </div>
            <VideoPreview
              src={monitor === "result" ? job?.result?.output_url : source?.url}
              mediaId={monitor === "result" ? job?.id : source?.id}
              label={
                monitor === "result"
                  ? `${job?.kind === "preview" ? "Тестовое видео" : "Готовый MP4"} · ${job?.result?.outputs?.[0]?.width ?? "?"} × ${job?.result?.outputs?.[0]?.height ?? "?"}`
                  : source?.name || "Исходный материал"
              }
              image={monitor === "source" && image}
            />
            {job?.result?.output_url && (
              <a
                className="download-result"
                href={job.result.output_url}
                download
              >
                Скачать готовое видео <ArrowUpRight size={14} />
              </a>
            )}
          </div>
          <div className="panel timeline-panel">
            <div className="panel-heading">
              <div>
                <Clapperboard size={16} />
                <h2>Ваш монтаж</h2>
              </div>
              <span className="microcopy">
                {clips.length} фрагментов · схема исходников
              </span>
            </div>
            <div className="timeline-scroll">
              {clips.length ? (
                <>
                  <div className="clip-strip">
                    {clips.map((entry, index) => {
                      const a = assets.find((a) => a.id === entry.asset_id);
                      return (
                        <button
                          key={`${entry.asset_id}:${index}`}
                          className={`timeline-clip ${selectedClip === index ? "selected" : ""}`}
                          onClick={() => {
                            setSelectedClip(index);
                            setSelected(entry.asset_id);
                            setMonitor("source");
                          }}
                        >
                          <span>{String(index + 1).padStart(2, "0")}</span>
                          <strong>{a?.name || "Источник недоступен"}</strong>
                          <small>
                            {duration(entry.start)} →{" "}
                            {duration(entry.end || a?.metadata.duration)} ·{" "}
                            {entry.speed}×
                          </small>
                        </button>
                      );
                    })}
                  </div>
                  {clip && (
                    <div className="clip-details">
                      <div className="fields-row">
                        <NumberField
                          label="Начало, с"
                          value={clip.start}
                          min={0}
                          step={0.1}
                          onChange={(v) => editClip({ start: v })}
                        />
                        <NumberField
                          label="Конец, с"
                          value={
                            clip.end ?? currentAsset?.metadata.duration ?? 5
                          }
                          min={0.1}
                          step={0.1}
                          onChange={(v) => editClip({ end: v })}
                        />
                        <NumberField
                          label="Скорость"
                          value={clip.speed}
                          min={0.25}
                          max={4}
                          step={0.25}
                          onChange={(v) => editClip({ speed: v })}
                        />
                        <div className="clip-actions">
                          <button
                            className="icon-button"
                            aria-label="Переместить раньше"
                            disabled={selectedClip === 0}
                            onClick={() => move(selectedClip, -1)}
                          >
                            <ArrowUp size={16} />
                          </button>
                          <button
                            className="icon-button"
                            aria-label="Переместить позже"
                            disabled={selectedClip === clips.length - 1}
                            onClick={() => move(selectedClip, 1)}
                          >
                            <ArrowDown size={16} />
                          </button>
                          <button
                            className="icon-button danger"
                            aria-label="Убрать фрагмент"
                            onClick={() => {
                              change({
                                clips: clips.filter(
                                  (_, i) => i !== selectedClip,
                                ),
                              });
                              setSelectedClip(Math.max(0, selectedClip - 1));
                            }}
                          >
                            <Trash2 size={16} />
                          </button>
                        </div>
                      </div>
                    </div>
                  )}
                </>
              ) : (
                <div className="timeline-empty">
                  <Plus size={18} />
                  <p>Нажмите «+» у материала, чтобы добавить его в монтаж.</p>
                </div>
              )}
            </div>
          </div>
        </section>
        <aside className="panel parameters-panel">
          <div className="panel-heading">
            <div>
              <span className="step">03</span>
              <h2>Последние штрихи</h2>
            </div>
          </div>
          <div className="panel-scroll">
            <Section title="Формат и качество">
              <OutputSettings config={c} change={change} />
            </Section>
            {mode === "general" && (
              <Section title="Компоновка">
                <Select
                  label="Шаблон"
                  value={c.banners.template}
                  options={[
                    ["one", "Одно видео"],
                    ["simple", "Основной кадр и фон"],
                    ["reaction", "Реакция · три яруса"],
                  ]}
                  onChange={(v) => patch("banners", { template: v })}
                />
                {c.banners.template !== "one" && (
                  <>
                    <Select
                      label="Фоновое видео"
                      value={c.banners.gameplay_id || ""}
                      options={[
                        ["", "Выберите видео"],
                        ...assets
                          .filter((a) => a.category === "video")
                          .map((a) => [a.id, a.name] as [string, string]),
                      ]}
                      onChange={(v) =>
                        patch("banners", { gameplay_id: v || null })
                      }
                    />
                    {c.banners.template === "reaction" && (
                      <>
                        <Select
                          label="Запись реакции"
                          value={c.banners.webcam_id || ""}
                          options={[
                            ["", "Выберите видео"],
                            ...assets
                              .filter((a) => a.category === "video")
                              .map((a) => [a.id, a.name] as [string, string]),
                          ]}
                          onChange={(v) =>
                            patch("banners", { webcam_id: v || null })
                          }
                        />
                        <NumberField
                          label="Смещение реакции, с"
                          value={c.banners.webcam_offset}
                          step={0.1}
                          onChange={(v) =>
                            patch("banners", { webcam_offset: v })
                          }
                        />
                        <Select
                          label="Источник звука"
                          value={c.banners.audio_source}
                          options={[
                            ["main", "Основное видео"],
                            ["webcam", "Реакция"],
                            ["none", "Без звука"],
                          ]}
                          onChange={(v) =>
                            patch("banners", { audio_source: v })
                          }
                        />
                      </>
                    )}
                  </>
                )}
              </Section>
            )}
            {mode === "autocut" && (
              <Section title="Автоматическая нарезка">
                <Select
                  label="Тип отбора"
                  value={c.autocut.selection}
                  options={[
                    ["continuous", "Цельный момент"],
                    ["montage", "Сюжетная сборка"],
                  ]}
                  onChange={(v) => patch("autocut", { selection: v })}
                />
                <NumberField
                  label="Количество роликов"
                  value={c.autocut.count}
                  min={1}
                  max={20}
                  onChange={(v) => patch("autocut", { count: v })}
                />
                <div className="fields-row">
                  <NumberField
                    label="Минимум, с"
                    value={c.autocut.min_duration}
                    min={1}
                    onChange={(v) => patch("autocut", { min_duration: v })}
                  />
                  <NumberField
                    label="Максимум, с"
                    value={c.autocut.max_duration}
                    min={1}
                    onChange={(v) => patch("autocut", { max_duration: v })}
                  />
                </div>
              </Section>
            )}
            {mode === "edits" && (
              <Section title="Ритм и отбор">
                <Toggle
                  label="Удалять паузы"
                  value={c.edits.remove_pauses}
                  onChange={(v) => patch("edits", { remove_pauses: v })}
                />
                {c.edits.remove_pauses && (
                  <>
                    <NumberField
                      label="Порог тишины, dB"
                      value={c.edits.pause_silence_db ?? -42}
                      min={-80}
                      max={-15}
                      onChange={(v) => patch("edits", { pause_silence_db: v })}
                    />
                    <Toggle
                      label="Сохранять паузы между предложениями"
                      value={c.edits.preserve_sentence_pauses ?? true}
                      onChange={(v) =>
                        patch("edits", { preserve_sentence_pauses: v })
                      }
                    />
                  </>
                )}
                <Toggle
                  label="Музыкальный DROP"
                  value={c.edits.drop.enabled}
                  onChange={(v) =>
                    patch("edits", { drop: { ...c.edits.drop, enabled: v } })
                  }
                />
                {c.edits.drop.enabled && (
                  <>
                    <Select
                      label="Синхронизация"
                      value={c.edits.drop.beat_sync}
                      options={[
                        ["onsets", "Анализ атак музыки"],
                        ["grid", "Заданная BPM-сетка"],
                      ]}
                      onChange={(v) =>
                        patch("edits", {
                          drop: { ...c.edits.drop, beat_sync: v },
                        })
                      }
                    />
                    <NumberField
                      label="Темп BPM"
                      value={c.edits.drop.bpm}
                      min={20}
                      max={300}
                      onChange={(v) =>
                        patch("edits", { drop: { ...c.edits.drop, bpm: v } })
                      }
                    />
                  </>
                )}
              </Section>
            )}
            {["edits", "autocut"].includes(mode) && (
              <FilmControls config={c} mode={mode} onChange={change} />
            )}
            <HookControls
              config={c}
              mode={mode}
              onChange={(v) => patch("hook", v)}
            />
            <Section title="Переходы и цвет" open={false}>
              <Select
                label="Переход"
                value={c.transition}
                options={[
                  ["cut", "Прямая склейка"],
                  ["fade", "Растворение"],
                  ["wipeleft", "Шторка"],
                  ["smoothleft", "Плавный сдвиг"],
                ]}
                onChange={(v) => change({ transition: v })}
              />
              <NumberField
                label="Длительность перехода, с"
                value={c.transition_duration}
                min={0.01}
                max={5}
                step={0.05}
                onChange={(v) => change({ transition_duration: v })}
              />
              {[
                ["contrast", "Контраст", 0.5, 2],
                ["saturation", "Насыщенность", 0, 2],
                ["brightness", "Яркость", -0.3, 0.3],
                ["zoom", "Приближение", 0, 0.3],
                ["vignette", "Виньетка", 0, 1],
                ["grain", "Зерно", 0, 1],
              ].map(([key, text, min, max]) => (
                <Field
                  key={key}
                  label={`${text} · ${Number(c.effects[key]).toFixed(2)}`}
                >
                  <input
                    type="range"
                    min={min}
                    max={max}
                    step={0.01}
                    value={c.effects[key]}
                    onChange={(e) =>
                      patch("effects", { [key]: Number(e.target.value) })
                    }
                  />
                </Field>
              ))}
            </Section>
            <Section title="Звук" open={false}>
              <Field
                label={`Звук исходника · ${Math.round(c.source_volume * 100)}%`}
              >
                <input
                  type="range"
                  min={0}
                  max={2}
                  step={0.01}
                  value={c.source_volume}
                  onChange={(e) =>
                    change({ source_volume: Number(e.target.value) })
                  }
                />
              </Field>
              <Select
                label="Музыка"
                value={c.music_id || ""}
                options={[
                  ["", "Без музыки"],
                  ...assets
                    .filter((a) => a.category === "audio")
                    .map((a) => [a.id, a.name] as [string, string]),
                ]}
                onChange={(v) => change({ music_id: v || null })}
              />
              <Field
                label={`Громкость музыки · ${Math.round(c.music_volume * 100)}%`}
              >
                <input
                  type="range"
                  min={0}
                  max={2}
                  step={0.01}
                  value={c.music_volume}
                  onChange={(e) =>
                    change({ music_volume: Number(e.target.value) })
                  }
                />
              </Field>
              <Toggle
                label="Приглушать музыку под речь"
                value={c.ducking}
                onChange={(v) => change({ ducking: v })}
              />
              <Toggle
                label="Выравнивать громкость"
                value={c.normalize}
                onChange={(v) => change({ normalize: v })}
              />
              {mode === "faceless" && (
                <>
                  <Select
                    label="Голос Faceless"
                    value={c.faceless.voice_mode}
                    options={[
                      ["none", "Без озвучки"],
                      ["own", "Мой аудиофайл"],
                      ["flite", "Локальный голос"],
                    ]}
                    onChange={(v) => patch("faceless", { voice_mode: v })}
                  />
                  <Select
                    label="Аудиофайл озвучки"
                    value={c.faceless.audio_id || ""}
                    options={[
                      ["", "Выберите аудио"],
                      ...assets
                        .filter((a) => a.category === "audio")
                        .map((a) => [a.id, a.name] as [string, string]),
                    ]}
                    onChange={(v) => patch("faceless", { audio_id: v || null })}
                  />
                </>
              )}
            </Section>
            <Section title="Субтитры" open={false}>
              <SubtitleGallery
                assets={assets}
                value={c.subtitles}
                onChange={(v) => patch("subtitles", v)}
                videoUrl={source?.url}
                assetId={source?.id}
                format={c.format}
              />
              <Toggle
                label="Показывать субтитры"
                value={c.subtitles.enabled}
                onChange={(v) => patch("subtitles", { enabled: v })}
              />
              <Toggle
                label="Экспорт SRT / ASS"
                value={c.subtitles.export}
                onChange={(v) => patch("subtitles", { export: v })}
              />
              <Select
                label="Источник текста"
                value={c.subtitles.source}
                options={[
                  ["manual", "Ручные реплики"],
                  ["file", "Файл SRT / ASS"],
                  ["asr", "Локальное распознавание"],
                ]}
                onChange={(v) => patch("subtitles", { source: v })}
              />
              {c.subtitles.source === "file" && (
                <Select
                  label="Файл субтитров"
                  value={c.subtitles.asset_id || ""}
                  options={[
                    ["", "Выберите файл"],
                    ...assets
                      .filter((a) => /\.(srt|ass)$/i.test(a.name))
                      .map((a) => [a.id, a.name] as [string, string]),
                  ]}
                  onChange={(v) => patch("subtitles", { asset_id: v || null })}
                />
              )}
              <Select
                label="Стиль"
                value={c.subtitles.preset}
                options={[
                  "clean",
                  "yellow",
                  "word",
                  "karaoke",
                  "kinetic",
                  "box",
                ]}
                onChange={(v) => patch("subtitles", { preset: v })}
              />
              <div className="fields-row">
                <NumberField
                  label="Размер"
                  value={c.subtitles.size}
                  min={8}
                  max={200}
                  onChange={(v) => patch("subtitles", { size: v })}
                />
                <Field label="Цвет">
                  <input
                    type="color"
                    value={c.subtitles.color}
                    onChange={(e) =>
                      patch("subtitles", { color: e.target.value })
                    }
                  />
                </Field>
              </div>
              {c.subtitles.source === "manual" && (
                <>
                  {c.subtitles.cues.map((cue: Config, i: number) => (
                    <div className="cue" key={i}>
                      <div className="fields-row">
                        <NumberField
                          label="С"
                          value={cue.start}
                          min={0}
                          step={0.1}
                          onChange={(v) =>
                            patch("subtitles", {
                              cues: c.subtitles.cues.map(
                                (a: Config, j: number) =>
                                  j === i ? { ...a, start: v } : a,
                              ),
                            })
                          }
                        />
                        <NumberField
                          label="До"
                          value={cue.end}
                          min={0.1}
                          step={0.1}
                          onChange={(v) =>
                            patch("subtitles", {
                              cues: c.subtitles.cues.map(
                                (a: Config, j: number) =>
                                  j === i ? { ...a, end: v } : a,
                              ),
                            })
                          }
                        />
                        <button
                          className="icon-button"
                          aria-label={`Удалить реплику ${i + 1}`}
                          onClick={() =>
                            patch("subtitles", {
                              cues: c.subtitles.cues.filter(
                                (_: unknown, j: number) => j !== i,
                              ),
                            })
                          }
                        >
                          <Trash2 size={14} />
                        </button>
                      </div>
                      <textarea
                        aria-label={`Реплика ${i + 1}`}
                        rows={2}
                        value={cue.text}
                        onChange={(e) =>
                          patch("subtitles", {
                            cues: c.subtitles.cues.map(
                              (a: Config, j: number) =>
                                j === i ? { ...a, text: e.target.value } : a,
                            ),
                          })
                        }
                      />
                    </div>
                  ))}
                  <button
                    className="button subtle full"
                    onClick={() =>
                      patch("subtitles", {
                        cues: [
                          ...c.subtitles.cues,
                          {
                            start: c.subtitles.cues.at(-1)?.end || 0,
                            end: (c.subtitles.cues.at(-1)?.end || 0) + 3,
                            text: "Новая реплика",
                            words: [],
                            accent: false,
                          },
                        ],
                      })
                    }
                  >
                    <Plus size={14} />
                    Добавить реплику
                  </button>
                </>
              )}
              {c.subtitles.source === "asr" && (
                <Field label="Каталог установленной модели">
                  <input
                    value={c.subtitles.model_path || ""}
                    onChange={(e) =>
                      patch("subtitles", { model_path: e.target.value })
                    }
                  />
                </Field>
              )}
            </Section>
            <Section title="Надписи и наложения" open={false}>
              {c.overlays.map((overlay: Config, i: number) => (
                <div className="cue" key={i}>
                  <Field label={`Надпись ${i + 1}`}>
                    <input
                      value={overlay.text}
                      onChange={(e) =>
                        change({
                          overlays: c.overlays.map((o: Config, j: number) =>
                            i === j ? { ...o, text: e.target.value } : o,
                          ),
                        })
                      }
                    />
                  </Field>
                  <div className="fields-row">
                    <NumberField
                      label="Начало"
                      value={overlay.start}
                      min={0}
                      step={0.1}
                      onChange={(v) =>
                        change({
                          overlays: c.overlays.map((o: Config, j: number) =>
                            i === j ? { ...o, start: v } : o,
                          ),
                        })
                      }
                    />
                    <NumberField
                      label="Конец"
                      value={overlay.end}
                      min={0.1}
                      step={0.1}
                      onChange={(v) =>
                        change({
                          overlays: c.overlays.map((o: Config, j: number) =>
                            i === j ? { ...o, end: v } : o,
                          ),
                        })
                      }
                    />
                    <button
                      className="icon-button"
                      aria-label={`Удалить надпись ${i + 1}`}
                      onClick={() =>
                        change({
                          overlays: c.overlays.filter(
                            (_: unknown, j: number) => i !== j,
                          ),
                        })
                      }
                    >
                      <Trash2 size={14} />
                    </button>
                  </div>
                </div>
              ))}
              <button
                className="button subtle full"
                onClick={() =>
                  change({
                    overlays: [
                      ...c.overlays,
                      {
                        text: "Ваша надпись",
                        start: 0,
                        end: 5,
                        x: 0.05,
                        y: 0.05,
                        width: 0.5,
                        opacity: 1,
                        font_size: 40,
                        color: "#ffffff",
                        background: true,
                        background_color: "#151716",
                        asset_id: null,
                      },
                    ],
                  })
                }
              >
                <Plus size={14} />
                Добавить надпись
              </button>
            </Section>
          </div>
        </aside>
      </div>
      <div className="actionbar">
        <div>
          <span className="status-light" />
          <strong>
            {w} × {h} · {c.fps} fps
          </strong>
          <small>
            {job?.status === "running"
              ? job.stage
              : "MP4 · локальное сохранение"}
          </small>
        </div>
        <div className="action-buttons">
          {mode === "edits" && (
            <>
              <button
                className="button subtle"
                disabled={busy}
                onClick={() => run("plan")}
              >
                Создать план
              </button>
              {job?.result?.plan && (
                <button
                  className="button subtle"
                  disabled={busy}
                  onClick={() => run("export", job.result!.plan)}
                >
                  По этому плану
                </button>
              )}
            </>
          )}
          <button
            className="button subtle"
            disabled={busy}
            onClick={() => run("preview")}
          >
            <Clapperboard size={15} />
            Тест · 360p
          </button>
          <button
            className="button primary"
            disabled={busy}
            onClick={() =>
              run(
                mode === "autocut"
                  ? "autocut"
                  : mode === "edits"
                    ? "automatic"
                    : "export",
              )
            }
          >
            {mode === "autocut" ? (
              <Scissors size={16} />
            ) : (
              <WandSparkles size={16} />
            )}{" "}
            {busy
              ? "Проверяем…"
              : mode === "autocut"
                ? "Создать нарезку"
                : mode === "edits"
                  ? "Создать автоматически"
                  : "Экспортировать видео"}
            <ArrowUpRight size={15} />
          </button>
        </div>
      </div>
    </div>
  );
}
function StudioMini() {
  return <div className="mini-cat">⌁</div>;
}
