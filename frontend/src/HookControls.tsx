import { useState } from "react";
import { Sparkles, Check, X } from "lucide-react";
import { post } from "./api";
import type { Config } from "./api";
import { Field, NumberField, Select, Toggle, Section } from "./StudioTools";

export function HookControls({
  config,
  mode,
  onChange,
}: {
  config: Config;
  mode: string;
  onChange: (hook: Config) => void;
}) {
  const h: Config = {
    mode: "off",
    type: "quote",
    duration: 3,
    variants: 3,
    executor: "rules",
    format: "text_overlay",
    duration_mode: "within",
    candidates: [],
    ...config.hook,
  };
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [warnings, setWarnings] = useState<string[]>([]);
  const patch = (v: Config) => onChange({ ...h, ...v });
  const propose = async () => {
    setBusy(true);
    setError("");
    try {
      const r = await post<Config>("/hooks/propose", {
        config: {
          ...config,
          hook: { ...h, mode: h.mode === "off" ? "manual" : h.mode },
        },
        mode,
      });
      patch({
        mode: h.mode === "off" ? "manual" : h.mode,
        candidates: r.candidates,
      });
      setWarnings(r.warnings || []);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <Section title="Хук в начале" open={false}>
      <Select
        label="Режим хука"
        value={h.mode}
        options={[
          ["off", "Выключен"],
          ["auto", "Автоматически"],
          ["manual", "Настроить вручную"],
        ]}
        onChange={(v) => patch({ mode: v })}
      />
      <Select
        label="Тип хука"
        value={h.type}
        options={[
          ["intrigue", "Интрига"],
          ["question", "Вопрос"],
          ["conflict", "Конфликт"],
          ["quote", "Сильная реплика"],
          ["teaser", "Короткий тизер"],
          ["promise", "Обещание истории"],
          ["visual", "Визуальное начало"],
          ["text", "Текстовый акцент"],
        ]}
        onChange={(v) => patch({ type: v })}
      />
      <div className="fields-row">
        <NumberField
          label="Длительность хука, с"
          value={h.duration}
          min={0.5}
          max={30}
          step={0.5}
          onChange={(v) => patch({ duration: v })}
        />
        <NumberField
          label="Вариантов хука"
          value={h.variants}
          min={1}
          max={10}
          onChange={(v) => patch({ variants: v })}
        />
      </div>
      <Select
        label="Исполнитель хука"
        value={h.executor}
        options={[
          ["rules", "Бесплатно · локальные правила"],
          ["local_model", "Локальная модель"],
          ["api", "API"],
          ["hybrid", "Гибрид"],
        ]}
        onChange={(v) => patch({ executor: v, approved: false })}
      />
      <Select
        label="Формат хука"
        value={h.format}
        options={[
          ["text_overlay", "Текст поверх сцены"],
          ["scene_text", "Сцена + текст"],
          ["voice_scene", "Голос + сцена"],
          ["montage", "Монтажный тизер"],
        ]}
        onChange={(v) => patch({ format: v })}
      />
      {mode === "autocut" && config.autocut?.selection === "continuous" && (
        <p className="microcopy">
          Цельный момент сохраняет один исходный интервал. Монтажный тизер
          требует режима «Сюжетная сборка».
        </p>
      )}
      <Select
        label="Время хука"
        value={h.duration_mode}
        options={[
          ["within", "В пределах общей длительности"],
          ["extend", "Увеличить общую длительность"],
        ]}
        onChange={(v) => patch({ duration_mode: v })}
      />
      <Field label="Свой текст хука">
        <textarea
          rows={2}
          value={h.text || ""}
          onChange={(e) => patch({ text: e.target.value, selected_id: null })}
          placeholder="Используйте факты и события вашего видео"
        />
      </Field>
      <Toggle
        label="Разрешить спойлеры"
        value={h.allow_spoilers || false}
        onChange={(v) => patch({ allow_spoilers: v })}
      />
      {h.executor !== "rules" && (
        <>
          <Field label="Модель хука">
            <input
              value={h.model || ""}
              onChange={(e) => patch({ model: e.target.value })}
            />
          </Field>
          {h.executor === "local_model" ? (
            <Field label="Адрес локальной модели">
              <input
                value={h.local_endpoint || "http://127.0.0.1:11434/v1"}
                onChange={(e) => patch({ local_endpoint: e.target.value })}
              />
            </Field>
          ) : (
            <>
              <Select
                label="API хука"
                value={h.provider || "openai"}
                options={["openai", "openrouter", "deepseek", "fal"]}
                onChange={(v) => patch({ provider: v, approved: false })}
              />
              <NumberField
                label="Лимит хука, USD"
                value={h.budget_usd ?? 2}
                min={0}
                step={0.1}
                onChange={(v) => patch({ budget_usd: v })}
              />
              <NumberField
                label="Оценка запроса, USD"
                value={h.request_estimate ?? 0}
                min={0}
                step={0.01}
                onChange={(v) => patch({ request_estimate: v })}
              />
              <Toggle
                label="Разрешить платное предложение в этом лимите"
                value={h.approved || false}
                onChange={(v) => patch({ approved: v })}
              />
            </>
          )}
        </>
      )}
      <button
        className="button subtle full"
        disabled={
          busy || (["api", "hybrid"].includes(h.executor) && !h.approved)
        }
        onClick={propose}
      >
        <Sparkles size={15} />
        {busy
          ? "Создаём варианты…"
          : h.candidates?.length
            ? "Пересоздать хук"
            : "Создать хук"}
      </button>
      {h.executor === "rules" && (
        <p className="microcopy">
          $0 внешних API. Использует ваш текст и доступный транскрипт, без
          скрытого распознавания речи.
        </p>
      )}
      {error && (
        <p className="notice error" role="alert">
          {error}
        </p>
      )}
      {warnings.map((w, i) => (
        <p className="microcopy" key={i}>
          {w}
        </p>
      ))}
      <div className="hook-candidates">
        {(h.candidates || []).map((candidate: Config, i: number) => (
          <article
            className={candidate.id === h.selected_id ? "selected" : ""}
            key={candidate.id}
          >
            <span className="eyebrow">ВАРИАНТ {i + 1}</span>
            <h4>{candidate.title || candidate.text}</h4>
            {candidate.title && <p>{candidate.text}</p>}
            <small>{candidate.reason}</small>
            {candidate.clips?.length > 0 && (
              <small>
                Исходные интервалы:{" "}
                {candidate.clips
                  .map(
                    (c: Config) =>
                      `${Number(c.start).toFixed(1)}–${Number(c.end).toFixed(1)} c`,
                  )
                  .join(", ")}
              </small>
            )}
            <button
              className="button subtle"
              aria-pressed={candidate.id === h.selected_id}
              onClick={() =>
                patch({
                  mode: "manual",
                  selected_id: candidate.id,
                  text: candidate.text,
                })
              }
            >
              <Check size={14} />
              {candidate.id === h.selected_id ? "Выбран" : "Применить вариант"}
            </button>
          </article>
        ))}
      </div>
      {h.mode !== "off" && (
        <button
          className="text-button"
          onClick={() => patch({ mode: "off", selected_id: null })}
        >
          <X size={14} />
          Убрать хук из видео
        </button>
      )}
    </Section>
  );
}
