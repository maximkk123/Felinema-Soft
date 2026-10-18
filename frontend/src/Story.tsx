import { useEffect, useRef, useState } from "react";
import {
  ArrowUpRight,
  Film,
  Layers3,
  Sparkles,
  WandSparkles,
} from "lucide-react";
import { api, post, dimensions } from "./api";
import type { Asset, Config, Job } from "./api";
import { Empty } from "./StudioIdentity";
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
import { BrandingControls } from "./BrandingControls";
import { LanguageVoice } from "./LanguageVoice";
import { ThumbnailGallery } from "./ThumbnailGallery";
import { StoryProviderControls } from "./StoryProviderControls";
import { StoryCameraControls } from "./StoryCameraControls";
import { StoryBlockControls } from "./StoryBlockControls";
import { VisualReferences } from "./VisualReferences";
import { StoryVideoReferences } from "./StoryVideoReferences";
import { StoryWorldExtractionControls } from "./StoryWorldExtractionControls";
import { StoryWorldControls } from "./StoryWorldControls";
import { OpenAIImageControls } from "./OpenAIImageControls";
import { StoryCaptionEditor } from "./StoryCaptionEditor";
import { isStoryJob } from "./storyJobs";
import { ContentLanguages, voiceLanguageConfig, voiceLanguagePatch } from "./ContentLanguages";
import { LocalImageControls } from "./LocalImageControls";
import { StoryAudioControls } from "./StoryAudioControls";
import { StoryJobControls } from "./StoryJobControls";
import { StoryPipelineControls } from "./StoryPipelineControls";
import { CreativePolicyControls } from "./CreativePolicyControls";
import { ProviderPacksButton } from "./ProviderPacks";
export interface StoryProps {
  config: Config;
  onChange: (patch: Config) => void;
  onJob: (job: Job) => void;
  onError: (message: string) => void;
  job?: Job;
  assets: Asset[];
  nested?: boolean;
  allowNaturalDuration?: boolean;
  onRun?: () => void;
}
export function Story({
  config: c,
  onChange: change,
  onJob,
  onError,
  job,
  assets,
  nested = false,
  allowNaturalDuration = true,
  onRun,
}: StoryProps) {
  const [catalog, setCatalog] = useState<Config[]>([]);
  useEffect(() => {
    let alive = true;
    api<Config[]>("/provider-capabilities")
      .then((value) => {
        if (alive)
          setCatalog(value);
      })
      .catch(() => {});
    return () => {
      alive = false;
    };
  }, []);
  const [estimate, setEstimate] = useState<Config | null>(null);
  const [estimating, setEstimating] = useState(false);
  const [busy, setBusy] = useState(false);
  const [mobile, setMobile] = useState("script");
  const durationMode = !allowNaturalDuration && c.duration_mode === "natural" ? "minimum" : c.duration_mode || "minimum";
  const revision = useRef(0);
  useEffect(() => {
    const token = ++revision.current;
    setEstimate(null);
    const controller = new AbortController();
    const timer = setTimeout(() => {
      setEstimating(true);
      api("/story/estimate", {
        method: "POST",
        body: JSON.stringify(c),
        signal: controller.signal,
      })
        .then((value) => {
          if (token === revision.current) setEstimate(value);
        })
        .catch((error) => {
          if (error.name !== "AbortError" && token === revision.current)
            setEstimate({ error: error.message });
        })
        .finally(() => {
          if (token === revision.current) setEstimating(false);
        });
    }, 450);
    return () => {
      clearTimeout(timer);
      controller.abort();
    };
  }, [c]);
  const run = async (policy: "allow" | "cache_only" = "allow") => {
    if (onRun && policy === "allow") {
      onRun();
      return;
    }
    setBusy(true);
    try {
      if (policy === "cache_only" && !isStoryJob(job)) throw new Error("Выберите исходное задание Story для пересборки его материалов.");
      const created = policy === "cache_only"
        ? await post<Job>(`/story/jobs/${encodeURIComponent(job!.id)}/rebuild`, { config: c, request_id: crypto.randomUUID() })
        : await post<Job>(nested ? "/autotube/story/start" : "/story/run",
          nested ? { config: { ...c, generation_policy: "allow" } } : { ...c, generation_policy: "allow" });
      onJob(created);
    } catch (error) {
      onError((error as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const demo = async () => {
    setBusy(true);
    try {
      const value = await api("/story/demo");
      change(value);
    } catch (error) {
      onError((error as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const words = (c.script_text || "")
    .trim()
    .split(/\s+/)
    .filter(Boolean).length;
  const seconds = Math.round(words / 2.4);
  const isDemo = c.animation_provider === "demo";
  const isFree = !!estimate?.prices_verified && estimate?.total === 0;
  const remoteText = ["gemini", "openai", "fal"].includes(c.text_provider);
  const needsPaidApproval = (estimate?.stages || []).some((stage: Config) => Number(stage.estimated_usd || 0) > 0);
  const aspect = (
    { landscape: "16:9", portrait: "9:16", square: "1:1" } as Record<
      string,
      string
    >
  )[c.orientation];
  const [w, h] = dimensions(c.output_resolution, aspect);
  return (
    <div className={`story-workspace ${nested ? "nested" : ""}`}>
      <div className="modebar">
        <div>
          <span className="eyebrow">
            {nested ? "AUTOTUBE / ПРОИЗВОДСТВО" : "STORY / ИСТОРИИ"}
          </span>
          <h1>
            Из слов — в целый мир<span className="title-dot">.</span>
          </h1>
        </div>
        <div className="inline-actions"><ProviderPacksButton mode={c.mode === "faceless" ? "faceless" : "story"} /><span className={`badge ${isDemo ? "sage" : "coral"}`}>
          {isFree ? (remoteText ? "● Подтверждённый бесплатный текст · $0 API" : "● Локальный рендер · $0 API") : "● Генеративная история"}
        </span></div>
      </div>
      <div className="compact-tabs">
        <button
          onClick={() => setMobile("script")}
          aria-pressed={mobile === "script"}
        >
          Сценарий
        </button>
        <button
          onClick={() => setMobile("monitor")}
          aria-pressed={mobile === "monitor"}
        >
          Монитор
        </button>
        <button
          onClick={() => setMobile("settings")}
          aria-pressed={mobile === "settings"}
        >
          Параметры
        </button>
      </div>
      <div className="story-grid" data-panel={mobile}>
        <section className="panel story-script" aria-label="Сценарий Story">
          <div className="panel-heading">
            <div>
              <span className="step">01</span>
              <h2>Начните с истории</h2>
            </div>
            <Sparkles size={17} />
          </div>
          <div className="panel-scroll">
            <div className="segmented">
              <button
                aria-pressed={c.input_mode === "script"}
                onClick={() => change({ input_mode: "script" })}
              >
                Мой сценарий
              </button>
              <button
                aria-pressed={c.input_mode === "idea"}
                onClick={() => change({ input_mode: "idea" })}
              >
                По идее
              </button>
            </div>
            {c.input_mode === "script" ? (
              <Field
                label="Исходный сценарий"
                hint={`${words} слов · около ${seconds} сек. речи до измерения голоса`}
              >
                <textarea
                  className="story-text"
                  value={c.script_text || ""}
                  placeholder="У каждой истории есть начало. Напишите своё…"
                  onChange={(e) => change({ script_text: e.target.value, script_source: "user" })}
                />
              </Field>
            ) : (
              <Field label="Идея истории">
                <textarea
                  className="story-text"
                  value={c.idea || ""}
                  placeholder="Герои, место действия и то, что меняет их жизнь…"
                  onChange={(e) => change({ idea: e.target.value })}
                />
              </Field>
            )}
            {(c.input_mode === "idea" || c.adapt_script) && (
              <>
                <Select
                  label="Исполнитель сценария"
                  value={c.text_provider || "auto"}
                  options={[
                    ["auto", "Автовыбор исполнителя"],
                    ["local_rules", "Готовый сценарий · без генерации идей"],
                    ["local_model", "Установленная локальная модель"],
                    ["fal", "fal.ai · LLM API"],
                    ["openai", "OpenAI · прямой текстовый API"],
                    ["gemini", "Gemini · свой проект и тариф"],
                  ]}
                  onChange={(v) =>
                    change({
                      text_provider: v,
                      paid_generation_approved: false,
                    })
                  }
                />
                <StoryProviderControls config={c} change={change} projectLimits={estimate?.text_project_limits} />
                {c.text_provider === "local_model" && (
                  <>
                    <Field label="Адрес локальной LLM">
                      <input
                        value={
                          c.local_text_endpoint || "http://127.0.0.1:11434/v1"
                        }
                        onChange={(e) =>
                          change({ local_text_endpoint: e.target.value })
                        }
                      />
                    </Field>
                    <Field label="Модель сценария">
                      <input
                        value={c.local_text_model || ""}
                        onChange={(e) =>
                          change({ local_text_model: e.target.value })
                        }
                      />
                    </Field>
                  </>
                )}
              </>
            )}
            <StoryBlockControls config={c} change={change} assets={assets} job={job} onError={onError} />
            <StoryJobControls config={c} change={change} job={job} onJob={onJob} onError={onError} />
            <Toggle
              label="Подогнать текст под длительность"
              value={c.adapt_script}
              onChange={(v) => change({ adapt_script: v })}
              hint="Исходный текст сохраняется. Для адаптации нужен настроенный генератор."
            />
            <div className="fields-row">
              <NumberField
                label={durationMode === "minimum" ? "Минимальная длительность, сек."
                  : durationMode === "natural" ? "Ориентир для сценария, сек." : "Целевая длительность, сек."}
                value={durationMode === "minimum" ? c.duration_min_seconds ?? c.target_duration_seconds : c.target_duration_seconds}
                min={1}
                max={7200}
                onChange={(v) => change({ target_duration_seconds: v,
                  ...(durationMode === "minimum" ? { duration_mode: "minimum", duration_min_seconds: v } : {}) })}
              />
              <Select
                label="Длительность"
                value={durationMode}
                options={[
                  ["minimum", "Не короче указанного"],
                  ...(allowNaturalDuration ? [["natural", "По готовому тексту"] as [string, string]] : []),
                  ["exact", "Точная · с допуском"],
                  ["range", "В заданном диапазоне"],
                ]}
                onChange={(v) => change({ duration_mode: v,
                  ...(v === "minimum" ? { duration_min_seconds: c.target_duration_seconds } : {}) })}
              />
            </div>
            {durationMode === "minimum" && <p className="microcopy">
              Выпуск не короче указанного значения и может быть длиннее: полный текст
              и завершение сохраняются. Пустые паузы и обрезка ради длительности не
              добавляются. Если готового текста недостаточно, его нужно дополнить.
            </p>}
            {durationMode === "natural" && <p className="microcopy">
              Длительность определяется полным готовым текстом. Ориентир используется
              при подготовке сценария и не ограничивает время озвучки.
            </p>}
            {c.duration_mode === "range" && <div className="fields-row">
              <NumberField label="Минимальная длительность, сек." value={c.duration_min_seconds ?? 1} min={1} max={7200} onChange={v => change({ duration_min_seconds: v })} />
              <NumberField label="Максимальная длительность, сек." value={c.duration_max_seconds ?? 7200} min={1} max={7200} onChange={v => change({ duration_max_seconds: v })} />
            </div>}
            {c.duration_mode === "exact" && <NumberField label="Допуск точной длительности, сек." value={c.duration_tolerance_seconds ?? 0} min={0} max={600} step={.1} onChange={v => change({ duration_tolerance_seconds: v })} />}
            <Field label="Визуальный стиль">
              <textarea
                rows={2}
                value={c.visual_style || ""}
                onChange={(e) => change({ visual_style: e.target.value })}
                placeholder="Кинематографичная анимация, мягкий свет…"
              />
            </Field>
            <Select
              label="Персонажи"
              value={c.character_mode || "auto"}
              options={[
                ["auto", "Автоматически по сюжету"],
                ["new_per_story", "Новые персонажи"],
                ["recurring", "Повторяющиеся персонажи / серия"],
                ["none", "Без персонажей"],
              ]}
              onChange={(v) => change({ character_mode: v })}
            />
            <Field label="Персонажи и постоянные детали">
              <textarea
                rows={3}
                value={c.characters || ""}
                onChange={(e) => change({ characters: e.target.value })}
                placeholder="Внешность, одежда, характер. Эти детали получит каждая сцена."
              />
            </Field>
            <button
              className="button subtle full"
              onClick={demo}
              disabled={busy}
            >
              <WandSparkles size={15} />
              Загрузить бесплатный пример
            </button>
            <p className="microcopy">
              Пример заменяет текст и настройки этой вкладки. Процедурные
              иллюстрации, движение объектов и локальный голос — без AI API.
            </p>
          </div>
        </section>
        <section className="panel story-monitor">
          <div className="panel-heading">
            <div>
              <span className="step">02</span>
              <h2>История в кадре</h2>
            </div>
            <span className="microcopy">{aspect}</span>
          </div>
          <div className="panel-scroll monitor-scroll">
            <VideoPreview
              src={job?.result?.output_url}
              mediaId={job?.id}
              label={
                job?.result?.output_url
                  ? `Готовый MP4 · ${job.result.outputs?.[0]?.width ?? "?"} × ${job.result.outputs?.[0]?.height ?? "?"}`
                  : "Предпросмотр появится после создания"
              }
            />
            <div className="story-metrics">
              <div>
                <Layers3 size={17} />
                <strong>{c.generation_count}</strong>
                <span>визуальных сцен</span>
              </div>
              <div>
                <Film size={17} />
                <strong>
                  {c.animation_mode === "loop"
                    ? `${Math.round((c.animation_provider === "camera" ? 0 : (c.animated_scene_count ?? c.generation_count)) * c.clip_seconds)} с`
                    : "По озвучке"}
                </strong>
                <span>
                  {isDemo ? "процедурного движения" : "новой анимации"}
                </span>
              </div>
            </div>
            <div className="notice">
              <strong>
                {isDemo
                  ? "Бесплатная проверка конвейера"
                  : "Генерация и экспорт — разные настройки"}
              </strong>
              <p>
                {isDemo
                  ? "Демо проверяет сценарий, локальную озвучку, субтитры и настоящий MP4. Это процедурная анимация, а не AI-оживление персонажей."
                  : `Анимация ${c.animation_resolution} → экспорт ${w} × ${h}. При увеличении размера используется локальное масштабирование.`}
              </p>
            </div>
            {job && (
              <div className="job-inline">
                <span className="eyebrow">{job.stage || job.status}</span>
                <progress max={1} value={job.progress || 0} />
                <p>
                  {job.error ||
                    job.events?.at(-1)?.message ||
                    "Задание сохранено в очереди"}
                </p>
              </div>
            )}
            {job?.result?.files && (
              <div className="artifact-links">
                {job.result.files
                  .filter((name: string) =>
                    /\.(mp4|srt|vtt|ass|json|jpg)$/.test(name),
                  )
                  .sort((a: string,b: string) => Number(/^(output\.mp4|captions-|subtitle-delivery\.json)/.test(b))-Number(/^(output\.mp4|captions-|subtitle-delivery\.json)/.test(a)))
                  .slice(0, 16)
                  .map((name: string) => (
                    <a
                      key={name}
                      href={`/api/jobs/${job.id}/files/${encodeURIComponent(name)}`}
                      target="_blank"
                      rel="noreferrer"
                    >
                      {name}
                      <ArrowUpRight size={12} />
                    </a>
                  ))}
              </div>
            )}
          </div>
        </section>
        <aside className="panel story-settings">
          <div className="panel-heading">
            <div>
              <span className="step">03</span>
              <h2>Режиссура и качество</h2>
            </div>
          </div>
          <div className="panel-scroll">
            <Section title="Финальный экспорт">
              <OutputSettings config={c} change={change} story />
            </Section>
            <StoryPipelineControls config={c} onChange={change} />
            <StoryVideoReferences value={c} assets={assets} onChange={change} />
            <StoryWorldExtractionControls value={c} onChange={change} job={job} onJob={onJob} />
            <StoryWorldControls value={c} assets={assets} onChange={change} />
            <CreativePolicyControls config={c} onChange={change} />
            <VisualReferences value={c} assets={assets} onChange={change} />
            <Section title="Локальная камера" open={false}>
              <StoryCameraControls config={c} change={change} assets={assets} job={job} />
            </Section>
            <Section title="Сцены и анимация">
              <Select
                label="Способ анимации"
                value={c.animation_provider}
                options={[
                  ["demo", "Локальное процедурное демо"],
                  ["fal", "fal.ai · AI image-to-video"],
                  ["local", "LTX-Video · NVIDIA"],
                  ["camera", "Локальное движение камеры · без I2V"],
                ]}
                onChange={(v) =>
                  change({
                    animation_provider: v,
                    ...(v === "camera"
                      ? { paid_generation_approved: false }
                      : v === "local"
                        ? {
                            animation_model: "Lightricks/LTX-Video-0.9.5",
                            animation_resolution: "480p",
                            paid_generation_approved: false,
                          }
                        : v === "demo"
                          ? {
                              image_provider: "demo",
                              tts_provider: "local",
                              voice: c.language,
                              paid_generation_approved: false,
                            }
                          : {
                              image_provider: "fal",
                              tts_provider: "fal",
                              voice:
                                c.language === "ru"
                                  ? "Dmitry (ru)"
                                  : "Craig (en)",
                              animation_resolution: "480p",
                              animation_model:
                                v === "fal"
                                  ? "fal-ai/longcat-video/distilled/image-to-video/480p"
                                  : "Lightricks/LTX-Video-0.9.5",
                            }),
                  })
                }
              />
              {c.animation_provider === "fal" && <Select
                label="Модель оживления"
                value={c.animation_model}
                options={catalog.some(model => model.role === "animation") ? catalog.filter(model => model.role === "animation" && (!model.provider || model.provider === "fal")).map(model => [model.id, model.name]) : [[c.animation_model, c.animation_model]]}
                onChange={v => {
                  const selected = catalog.find(model => model.id === v);
                  change({ animation_model: v, animation_resolution: selected?.native_resolution || (v.endsWith("720p") ? "720p" : "480p"), ...(selected?.model_family === "veo3.1" ? { clip_seconds: 8 } : {}) });
                }}
              />}
              <div className="fields-row">
                <NumberField
                  label="Количество сцен"
                  min={1}
                  max={200}
                  value={c.generation_count}
                  onChange={(v) => change({ generation_count: Math.round(v) })}
                />
                <NumberField
                  label="Клип, секунд"
                  min={3}
                  max={10}
                  step={0.5}
                  value={c.clip_seconds}
                  onChange={(v) => change({ clip_seconds: v })}
                />
              </div>
              <NumberField
                label="Сцен с новым I2V-клипом"
                value={
                  c.animation_provider === "camera"
                    ? 0
                    : (c.animated_scene_count ?? c.generation_count)
                }
                min={0}
                max={c.generation_count}
                onChange={(v) => change({ animated_scene_count: v })}
                hint="Остальные сцены используют локальное движение. Число изображений сохраняется."
              />
              <Select
                label="Покрытие озвучки"
                value={c.animation_mode}
                options={[
                  ["loop", "Повторять короткий клип"],
                  ["continuous", "Новая анимация целиком"],
                ]}
                onChange={(v) => change({ animation_mode: v })}
              />
              <Select
                label="Нативная анимация"
                value={c.animation_resolution}
                options={
                  c.animation_provider === "local"
                    ? [
                        ["160p", "160p · CPU-проба"],
                        ["480p", "480p · нативно"],
                      ]
                    : c.animation_provider === "fal"
                      ? c.animation_model?.includes("veo3.1") ? [c.animation_resolution] : ["480p", "720p"]
                      : ["480p", "720p", "1080p"]
                }
                onChange={(v) =>
                  change({
                    animation_resolution: v,
                    ...(c.animation_provider === "fal" && c.animation_model?.includes("longcat-video")
                      ? {
                          animation_model: `fal-ai/longcat-video/distilled/image-to-video/${v}`,
                        }
                      : {}),
                  })
                }
              />
              <p className="microcopy">
                {c.animation_mode === "loop"
                  ? `При ${c.target_duration_seconds} сек. в среднем ${(c.target_duration_seconds / Math.max(c.generation_count, 1)).toFixed(1)} сек. на сцену. Короткий клип повторяется.`
                  : "Непрерывная генерация покрывает всю речь и увеличивает стоимость."}
              </p>
              {c.animation_provider === "local" && (
                <>
                  <Select
                    label="Устройство локального LTX"
                    value={c.local_device || "auto"}
                    options={[
                      ["auto", "Автоматически"],
                      ["cuda", "NVIDIA CUDA"],
                      ["cpu", "CPU · экспериментально, медленно"],
                    ]}
                    onChange={(v) => change({ local_device: v })}
                  />
                  <Field label="Python локального LTX">
                    <input
                      value={c.local_python || ""}
                      onChange={(e) => change({ local_python: e.target.value })}
                    />
                  </Field>
                  <Field label="Каталог модели LTX">
                    <input
                      value={c.local_model_dir || ""}
                      onChange={(e) =>
                        change({ local_model_dir: e.target.value })
                      }
                    />
                  </Field>
                  <p className="microcopy">
                    Нужны установленные совместимые веса. NVIDIA
                    предпочтительна; CPU — экспериментальный медленный путь.
                    Проверка не скачивает модель.
                  </p>
                </>
              )}
            </Section>
            <Section title="Исходные изображения" open={false}>
              <Select
                label="Источник изображений"
                value={c.image_provider}
                options={[
                  ["demo", "Процедурные иллюстрации"],
                  ["fal", "fal.ai"],
                  ["openai", "OpenAI · GPT Image"],
                  ["local", "Локальная модель изображений"],
                  ["assets", "Мои изображения"],
                ]}
                onChange={(v) => change({ image_provider: v })}
              />
              {c.image_provider === "openai" && <OpenAIImageControls value={c.openai_image || {}} story={c} onChange={patch => change({ openai_image: { ...(c.openai_image || {}), ...patch } })} />}
              {c.image_provider === "local" && <LocalImageControls config={c} onChange={change} />}
              {c.image_provider === "fal" && (
                <>
                  <Select
                    label="Модель изображения"
                    value={c.image_model}
                    options={
                      catalog.some(model => model.role === "image" && !model.id.endsWith("/edit"))
                        ? catalog.filter(model => model.role === "image" && !model.id.endsWith("/edit")).map((model) => [model.id, model.name])
                        : [[c.image_model, c.image_model]]
                    }
                    onChange={(v) => change({ image_model: v })}
                  />
                  {catalog
                    .filter((model) => model.id === c.image_model)
                    .map((model) => (
                      <p key={model.id} className="microcopy">
                        {model.pricing_verified
                          ? "Тариф проверен"
                          : "Актуальный тариф не подтверждён"}{" "}
                        · ${model.price?.usd} / {model.price?.unit}.{" "}
                        <a href={model.source} target="_blank" rel="noreferrer">
                          Документация ↗
                        </a>
                      </p>
                    ))}
                </>
              )}
              <Select
                label="Размер изображения"
                value={c.image_size_mode}
                options={[
                  ["auto", "Автоматически"],
                  ["preset", "Настроенный размер"],
                  ["custom", "Свой размер"],
                ]}
                onChange={(v) => change({ image_size_mode: v })}
              />
              {c.image_size_mode !== "auto" && (
                <div className="fields-row">
                  <NumberField
                    label="Ширина"
                    value={c.image_width}
                    min={256}
                    max={4096}
                    step={2}
                    onChange={(v) => change({ image_width: v })}
                  />
                  <NumberField
                    label="Высота"
                    value={c.image_height}
                    min={256}
                    max={4096}
                    step={2}
                    onChange={(v) => change({ image_height: v })}
                  />
                </div>
              )}
              {c.image_provider === "assets" &&
                assets
                  .filter(
                    (a) =>
                      a.category === "image" || a.metadata.type === "image",
                  )
                  .map((a) => (
                    <Toggle
                      key={a.id}
                      label={a.name}
                      value={(c.image_asset_ids || []).includes(a.id)}
                      onChange={(v) =>
                        change({
                          image_asset_ids: v
                            ? [...(c.image_asset_ids || []), a.id]
                            : c.image_asset_ids.filter(
                                (id: string) => id !== a.id,
                              ),
                        })
                      }
                    />
                  ))}
            </Section>
            <Section title="Озвучка и субтитры" open={false}>
              <ContentLanguages value={c} onChange={change} jobId={job?.id} />
              <LanguageVoice config={voiceLanguageConfig(c)} onChange={v => change(voiceLanguagePatch(c, v))} languageLabel="Язык голоса" />
              <StoryAudioControls config={c} onChange={change} assets={assets} />
              <Toggle
                label="Субтитры из озвученного сценария"
                value={c.subtitles}
                onChange={(v) => change({ subtitles: v })}
              />
              <NumberField
                label="Размер субтитров при 1080p"
                min={20}
                max={100}
                value={c.subtitle_font_size}
                onChange={(v) => change({ subtitle_font_size: v })}
              />
              <SubtitleGallery
                showCueEditor={false}
                storyJobId={job?.id}
                assets={assets}
                value={
                  c.subtitle_style || {
                    size: c.subtitle_font_size,
                    color: c.subtitle_color,
                    position: c.subtitle_position,
                  }
                }
                onChange={(v) => change({ subtitle_style: v })}
                videoUrl={job?.result?.output_url}
                format={aspect}
              />
              <StoryCaptionEditor config={c} change={change} job={job} onError={onError} />
              <Toggle
                label="Создать обложку из сцены"
                value={c.thumbnail}
                onChange={(v) => change({ thumbnail: v })}
              />
            </Section>
            <Section title="Обложка" open={false}>
              <ThumbnailGallery
                value={c.thumbnail_style || {}}
                onChange={(v) => change({ thumbnail_style: v })}
                script={c.script_text || ""}
                assets={assets}
              />
            </Section>
            <HookControls
              config={c}
              mode="story"
              onChange={(v) => change({ hook: v })}
            />
            <BrandingControls
              value={c.branding || {}}
              onChange={(v) => change({ branding: v })}
            />
            <Section title="Бюджет выпуска">
              <Toggle label="Разрешить собственный лимит выше стандартных $2" value={!!c.budget_override_approved} onChange={v => change({ budget_override_approved: v, ...(!v && c.max_video_budget_usd > 2 ? { max_video_budget_usd: 2 } : {}) })} hint="Изменяет только предел; разрешение платной генерации задаётся отдельно." />
              <NumberField
                label="Лимит API, USD"
                value={c.max_video_budget_usd}
                min={0}
                max={c.budget_override_approved ? 10000 : 2}
                step={0.1}
                onChange={(v) => change({ max_video_budget_usd: v })}
              />
              {estimating ? (
                <p className="microcopy">Пересчитываем смету…</p>
              ) : estimate?.error ? (
                <p className="notice error">{estimate.error}</p>
              ) : (
                estimate && (
                  <div className="estimate">
                    <div>
                      <span>Оценка с резервом</span>
                      <strong>
                        {estimate.total == null || estimate.prices_verified === false
                          ? "Не определена"
                          : `$${Number(estimate.total).toFixed(3)}`}
                      </strong>
                    </div>
                    <small>
                      Лимит ${c.max_video_budget_usd} ·{" "}
                      {estimate.within_budget
                        ? "в пределах сметы"
                        : "запуск ограничен"}
                    </small>
                    {(estimate.warnings || []).map(
                      (warning: string, i: number) => (
                        <p key={i} className="microcopy">
                          {warning}
                        </p>
                      ),
                    )}
                  </div>
                )
              )}
              {needsPaidApproval && (
                <Toggle
                  label="Разрешить платную генерацию"
                  value={c.paid_generation_approved}
                  onChange={(v) => change({ paid_generation_approved: v })}
                  hint="Только в пределах выбранного лимита. Подключите ключ в настройках."
                />
              )}
            </Section>
          </div>
        </aside>
      </div>
      <div className="actionbar">
        <div>
          <span className="status-light" />
          <strong>
            {isFree && !remoteText ? "Без ключей и подписки" : "Story · полный конвейер"}
          </strong>
          <small>
            {w} × {h} · {c.fps} fps ·{" "}
            {isDemo
              ? "локальная озвучка"
              : `анимация ${c.animation_resolution}`}
          </small>
        </div>
        <button
          className="button subtle"
          onClick={() => run("cache_only")}
          disabled={busy || !isStoryJob(job) || ["queued", "running"].includes(job.status)}
          title="Использовать только сохранённые сценарий, голос, изображения и клипы. При отсутствии материала задание остановится без генерации и оплаты."
        >Пересобрать из готовых материалов</button>
        <button
          className="button primary"
          onClick={() => run("allow")}
          disabled={busy || !estimate?.within_budget || (needsPaidApproval && !c.paid_generation_approved)}
        >
          <Sparkles size={16} />
          {busy
            ? "Добавляем в очередь…"
            : isFree
              ? "Создать Story бесплатно"
              : "Создать Story"}
          <ArrowUpRight size={16} />
        </button>
      </div>
    </div>
  );
}
export function StoryLoading() {
  return (
    <Empty title="Открываем Story…" state="waiting">
      Загружаем настройки локальной студии.
    </Empty>
  );
}
