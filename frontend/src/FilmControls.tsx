import { useEffect, useState } from "react";
import { api, post } from "./api";
import type { Config, Job } from "./api";
import { Field, NumberField, Select, Toggle, Section } from "./StudioTools";

export function FilmControls({
  config: c,
  mode,
  onChange: change,
}: {
  config: Config;
  mode: string;
  onChange: (patch: Config) => void;
}) {
  const [styles, setStyles] = useState<Config[]>([]);
  const [error, setError] = useState("");
  const [action, setAction] = useState<Job | null>(null);
  const [ae, setAe] = useState<Config | null>(null);
  const group = mode === "edits" ? "edits" : "autocut";
  const v = c[group] || {};
  const a = c.automation || {};
  const patch = (values: Config) => change({ [group]: { ...v, ...values } });
  const automation = (values: Config) =>
    change({ automation: { ...a, ...values } });
  useEffect(() => {
    api<Config[]>("/style-profiles")
      .then(setStyles)
      .catch(() => {});
  }, []);
  useEffect(() => {
    if (!action || ["completed", "failed", "cancelled"].includes(action.status))
      return;
    const timer = setInterval(
      () =>
        api<Job>(`/jobs/${action.id}`)
          .then(setAction)
          .catch((e) => setError(e.message)),
      1000,
    );
    return () => clearInterval(timer);
  }, [action?.id, action?.status]);
  const runIndex = async (route: string) => {
    try {
      setError("");
      setAction(await post<Job>(route, c));
    } catch (e) {
      setError((e as Error).message);
    }
  };
  return (
    <>
      <Section
        title={mode === "edits" ? "Партия сюжетных эдитов" : "Смысловой отбор"}
      >
        {mode === "edits" && (
          <NumberField
            label="Количество эдитов"
            value={v.count || 1}
            min={1}
            max={20}
            onChange={(n) => patch({ count: n })}
          />
        )}
        {mode === "edits" && <NumberField
          label="Целевая длительность, с"
          value={v.target_duration || a.target_duration || 30}
          min={1}
          max={14400}
          onChange={(n) => patch({ target_duration: n })}
        />}
        {mode === "edits" && (
          <div className="fields-row">
            <NumberField
              label="Минимум партии, с"
              value={v.min_duration || 15}
              min={1}
              max={14400}
              onChange={(n) => patch({ min_duration: n })}
            />
            <NumberField
              label="Максимум партии, с"
              value={v.max_duration || 60}
              min={1}
              max={14400}
              onChange={(n) => patch({ max_duration: n })}
            />
          </div>
        )}
        {mode === "edits" && <Select
          label="Приоритет длительности"
          value={v.duration_priority || "completion"}
          options={[
            ["completion", "Приоритет завершённости"],
            ["strict", "Строго по длительности"],
          ]}
          onChange={(n) => patch({ duration_priority: n })}
        />}
        {mode === "autocut" && <p className="microcopy">
          Длительность определяется полными фразами или сценами в выбранном диапазоне.
          Видео без речи можно нарезать по сменам кадров без расшифровки.
          Для отбора по речи выберите в разделе «Субтитры» файл SRT / ASS с исходными
          таймкодами или локальное распознавание с установленной моделью. Показ субтитров
          можно выключить. Без расшифровки и смысловой модели доступны только измеренные
          границы сцен; завершённость истории требует просмотра.
        </p>}
        {[
          ["topic", "Тема"],
          ["character", "Персонаж"],
          ["storyline", "Сюжетная линия"],
        ].map(([key, label]) => (
          <Field key={key} label={label}>
            <input
              value={v[key] || ""}
              onChange={(e) => patch({ [key]: e.target.value })}
              placeholder="Автовыбор, если пусто"
            />
          </Field>
        ))}
        {mode === "edits" && (
          <Field label="Концепции · одна на строку">
            <textarea
              rows={3}
              value={(v.concepts || []).join("\n")}
              onChange={(e) =>
                patch({ concepts: e.target.value.split("\n").filter(Boolean) })
              }
            />
          </Field>
        )}
        <Toggle
          label="Разрешить повторное использование кадров"
          value={v.allow_reuse || false}
          onChange={(n) => patch({ allow_reuse: n })}
        />
        <NumberField
          label="Допустимое пересечение интервалов"
          value={v.max_overlap ?? 0.15}
          min={0}
          max={1}
          step={0.05}
          onChange={(n) => patch({ max_overlap: n })}
        />
        <p className="microcopy">
          Если связных моментов меньше заданного количества, получите найденные
          варианты и причину ограничения.
        </p>
      </Section>
      <Section title="Индекс фильма и исполнители" open={false}>
        <Select
          label="Смысловой планировщик"
          value={a.planner || "local"}
          options={[
            ["local", "Лёгкий локальный · правила"],
            ["local_model", "Локальная LLM / VLM"],
            ["cloud", "API · выбор по локальному индексу"],
          ]}
          onChange={(n) =>
            automation({
              planner: n,
              execution_mode: n === "cloud" ? "hybrid" : "local",
              approved: false,
            })
          }
        />
        {a.planner === "local_model" && (
          <>
            <Field label="Локальный endpoint">
              <input
                value={a.local_endpoint || "http://127.0.0.1:11434"}
                onChange={(e) => automation({ local_endpoint: e.target.value })}
              />
            </Field>
            <Field label="Установленная модель">
              <input
                value={a.model || ""}
                onChange={(e) => automation({ model: e.target.value })}
                placeholder="ID модели из вашего локального сервера"
              />
            </Field>
            <p className="microcopy">
              Требования RAM/VRAM зависят от установленных весов. FFmpeg не
              заменяет смысловую модель.
            </p>
          </>
        )}
        {a.planner === "cloud" && (
          <>
            <Select
              label="Провайдер анализа"
              value={a.provider || "openai"}
              options={["openai", "openrouter", "deepseek"]}
              onChange={(n) => automation({ provider: n })}
            />
            <Field label="Модель анализа">
              <input
                value={a.model || ""}
                onChange={(e) => automation({ model: e.target.value })}
              />
            </Field>
            <NumberField
              label="Бюджет анализа, USD"
              value={a.budget_usd || 0}
              min={0}
              step={0.1}
              onChange={(n) => automation({ budget_usd: n })}
            />
            <Toggle
              label="Разрешить API-анализ в лимите"
              value={a.approved || false}
              onChange={(n) => automation({ approved: n })}
            />
          </>
        )}
        <Select
          label="Понимание изображения"
          value={a.visual_analyzer || "none"}
          options={[
            ["none", "Без VLM · сцены, речь и измерения"],
            ["local_model", "Локальная VLM"],
            ["api", "API · выборочные кадры"],
          ]}
          onChange={(v) => automation({ visual_analyzer: v, approved: false })}
        />
        {a.visual_analyzer && a.visual_analyzer !== "none" && (
          <>
            <Field label="Модель понимания кадров">
              <input
                value={a.visual_model || ""}
                onChange={(e) => automation({ visual_model: e.target.value })}
              />
            </Field>
            {a.visual_analyzer === "local_model" ? (
              <Field label="Endpoint VLM">
                <input
                  value={a.visual_endpoint || "http://127.0.0.1:11435/v1"}
                  onChange={(e) =>
                    automation({ visual_endpoint: e.target.value })
                  }
                />
              </Field>
            ) : (
              <Select
                label="Провайдер VLM"
                value={a.visual_provider || "openai"}
                options={["openai", "openrouter"]}
                onChange={(v) =>
                  automation({ visual_provider: v, approved: false })
                }
              />
            )}
            <p className="microcopy">
              Анализирует только выборочные кадры индекса. Для API нужны ключ,
              проверенная ставка и разрешённый бюджет.
            </p>
          </>
        )}
        <Toggle
          label="Сохранять и повторно использовать индекс"
          value={a.reuse_analysis ?? true}
          onChange={(n) => automation({ reuse_analysis: n, index_enabled: n })}
        />
        <div className="fields-row">
          <NumberField
            label="Порог смены кадров"
            value={a.scene_threshold ?? 0.12}
            min={0.02}
            max={0.8}
            step={0.01}
            onChange={(v) => automation({ scene_threshold: v })}
          />
          <NumberField
            label="Минимальная сцена, с"
            value={a.minimum_scene_seconds ?? 0.2}
            min={0.04}
            max={5}
            step={0.01}
            onChange={(v) => automation({ minimum_scene_seconds: v })}
          />
        </div>
        <p className="microcopy">
          Меньший порог повышает чувствительность: находится больше смен кадров,
          включая тёмные сцены. Слишком низкое значение может разделять движение
          внутри кадра.
        </p>
        <NumberField
          label="Выборочных кадров максимум"
          value={a.max_index_frames ?? 24}
          min={0}
          max={120}
          onChange={(n) => automation({ max_index_frames: n })}
        />
        <NumberField
          label="Дополнительных кадров для углубления (0 — выключено)"
          value={a.max_refinement_frames ?? 0}
          min={0}
          max={24}
          step={2}
          onChange={(n) => automation({ max_refinement_frames: n === 1 ? 2 : n, approved: false })}
        />
        {!!a.max_refinement_frames && (
          <>
            <div className="fields-row">
              <NumberField label="Сцен для углубления максимум"
                value={a.max_refinement_scenes ?? 3} min={1} max={6}
                onChange={(n) => automation({ max_refinement_scenes: n, approved: false })} />
              <NumberField label="Желаемый шаг наблюдения, с"
                value={a.refinement_sample_interval ?? 1} min={0.25} max={10} step={0.25}
                onChange={(n) => automation({ refinement_sample_interval: n, approved: false })} />
            </div>
            <p className="microcopy">
              Программа сама выбирает сцены. Не более {a.max_refinement_frames} дополнительных
              запросов выбранной VLM; для API действует разрешённый бюджет. Лимит кадров
              может увеличить фактический шаг. Промежутки между наблюдениями остаются
              неизвестными. Совпадение описаний персонажей не подтверждает личность.
            </p>
          </>
        )}
        <div className="inline-actions">
          <button
            className="button subtle"
            disabled={
              !c.clips?.length ||
              (!!action && ["queued", "running"].includes(action.status))
            }
            onClick={() => runIndex("/film/index")}
          >
            Индексировать фильм
          </button>
          <button
            className="button subtle"
            disabled={!c.clips?.length}
            onClick={() => runIndex("/film/candidates")}
          >
            Найти кандидатов
          </button>
        </div>
        {action && (
          <div className="notice">
            <span>
              {action.stage} · {action.status} ·{" "}
              {Math.round((action.progress || 0) * 100)}%
            </span>
            {action.error && <p>{action.error}</p>}
            {action.result && (
              <details>
                <summary>Индекс и кандидаты</summary>
                <pre className="json-readout">
                  {JSON.stringify(action.result, null, 2)}
                </pre>
              </details>
            )}
          </div>
        )}
      </Section>
      {mode === "edits" && (
        <Section title="Стиль и рендер" open={false}>
          <Select
            label="Референс / профиль стиля"
            value={a.style_id || ""}
            options={[
              ["", "Собственные параметры"],
              ...styles.map((s) => [s.id, s.name] as [string, string]),
            ]}
            onChange={async (id) => {
              if (!id) return automation({ style_id: "" });
              try {
                change(
                  await post(
                    `/style-profiles/${encodeURIComponent(id)}/apply`,
                    c,
                  ),
                );
              } catch (e) {
                setError((e as Error).message);
              }
            }}
          />
          {styles.find((s) => s.id === a.style_id)?.description && (
            <p className="microcopy">
              {styles.find((s) => s.id === a.style_id)?.description}
            </p>
          )}
          <NumberField
            label="Интенсивность эффектов эдита"
            value={v.effect_intensity ?? 1}
            min={0}
            max={2}
            step={0.1}
            onChange={(n) => patch({ effect_intensity: n })}
          />
          <Toggle
            label="Haar: ближайшее лицо (без выбора личности)"
            value={v.face_tracking || false}
            onChange={(n) => patch({ face_tracking: n, subject_tracking: false })}
          />
          <Toggle
            label="По наблюдаемому персонажу"
            value={v.subject_tracking || false}
            onChange={(n) => change({ edits: { ...v, subject_tracking: n, face_tracking: false }, automation: { ...a, approved: false, approved_estimate_usd: 0 } })}
          />
          {v.subject_tracking && <p className="microcopy">Поле «Персонаж» выбирает единственное видимое описание в кадре VLM. Это локальная геометрия одного появления, без распознавания личности: до 30 с / 600 кадров. Потеря, неизвестная область или склейка сохраняют весь исходный ROI с полями. Для нового выбора нужен новый план; экспорт модели не вызывает. Native, без zoom/shake.</p>}
          <Select
            label="Рендерер"
            value={c.renderer?.engine || "native"}
            options={[
              ["native", "Native · локальный FFmpeg"],
              ["after_effects", "Настоящий After Effects"],
            ]}
            onChange={(n) => change({ renderer: { ...c.renderer, engine: n } })}
          />
          {c.renderer?.engine === "after_effects" && (
            <>
              {[
                ["afterfx", "Путь AfterFX"],
                ["aerender", "Путь aerender"],
                ["template", "Шаблон AEP (необязательно)"],
                ["template_comp", "Композиция"],
              ].map(([key, label]) => (
                <Field label={label} key={key}>
                  <input
                    value={c.renderer?.[key] || ""}
                    onChange={(e) =>
                      change({
                        renderer: { ...c.renderer, [key]: e.target.value },
                      })
                    }
                  />
                </Field>
              ))}
              <button
                className="button subtle"
                onClick={async () => {
                  try {
                    setAe(
                      await post("/after-effects/diagnose", {
                        settings: c.renderer,
                      }),
                    );
                  } catch (e) {
                    setError((e as Error).message);
                  }
                }}
              >
                Проверить After Effects
              </button>
              {ae && (
                <pre className="json-readout">
                  {JSON.stringify(ae, null, 2)}
                </pre>
              )}
              <p className="microcopy">
                Требуется установленный Adobe. Оставьте AEP пустым, чтобы собрать
                композицию из исходных слоёв; указанный шаблон использует готовый
                Native-слой. Неподдерживаемые операции показываются до запуска.
              </p>
            </>
          )}
        </Section>
      )}
      {error && (
        <p role="alert" className="notice error">
          {error}
        </p>
      )}
    </>
  );
}
