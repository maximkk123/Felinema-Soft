import type { ReactNode } from "react";
import { ChevronDown } from "lucide-react";
import { dimensions } from "./api";
import type { Config } from "./api";
export function Field({
  label,
  children,
  hint,
}: {
  label: string;
  children: ReactNode;
  hint?: string;
}) {
  return (
    <label className="field">
      <span>{label}</span>
      {children}
      {hint && <small>{hint}</small>}
    </label>
  );
}
export function Select({
  label,
  value,
  onChange,
  options,
  hint,
}: {
  label: string;
  value: string | number;
  onChange: (value: string) => void;
  options: (string | [string | number, string])[];
  hint?: string;
}) {
  return (
    <Field label={label} hint={hint}>
      <select
        aria-label={label}
        value={value ?? ""}
        onChange={(e) => onChange(e.target.value)}
      >
        {options.map((option) => {
          const [v, t] = Array.isArray(option) ? option : [option, option];
          return (
            <option key={v} value={v}>
              {t}
            </option>
          );
        })}
      </select>
    </Field>
  );
}
export function NumberField({
  label,
  value,
  onChange,
  min,
  max,
  step = 1,
  hint,
}: {
  label: string;
  value: number;
  onChange: (value: number) => void;
  min?: number;
  max?: number;
  step?: number;
  hint?: string;
}) {
  return (
    <Field label={label} hint={hint}>
      <input
        aria-label={label}
        type="number"
        value={value ?? 0}
        min={min}
        max={max}
        step={step}
        onChange={(e) => {
          const n = e.target.valueAsNumber;
          if (Number.isFinite(n)) onChange(n);
        }}
      />
    </Field>
  );
}
export function Toggle({
  label,
  value,
  onChange,
  hint,
}: {
  label: string;
  value: boolean;
  onChange: (value: boolean) => void;
  hint?: string;
}) {
  return (
    <label className="toggle-row">
      <span>
        {label}
        {hint && <small>{hint}</small>}
      </span>
      <input
        type="checkbox"
        checked={!!value}
        onChange={(e) => onChange(e.target.checked)}
      />
      <span className="switch" aria-hidden="true" />
    </label>
  );
}
export function Section({
  title,
  children,
  open = true,
}: {
  title: string;
  children: ReactNode;
  open?: boolean;
}) {
  return (
    <details className="settings-section" open={open}>
      <summary>
        {title}
        <ChevronDown size={15} />
      </summary>
      <div className="section-body">{children}</div>
    </details>
  );
}
export const qualityOptions: [number, string][] = [
  [480, "480p · быстрый"],
  [720, "720p · HD"],
  [1080, "1080p · Full HD"],
  [1440, "1440p · QHD"],
  [2160, "2160p · UHD 4K"],
];
export function OutputSettings({
  config,
  change,
  story = false,
}: {
  config: Config;
  change: (patch: Config) => void;
  story?: boolean;
}) {
  const aspect = story
    ? (
        { portrait: "9:16", landscape: "16:9", square: "1:1" } as Record<
          string,
          string
        >
      )[config.orientation]
    : config.format;
  const quality = story ? config.output_resolution : config.resolution;
  const [w, h] = dimensions(quality, aspect);
  return (
    <>
      <div className="quality-summary">
        <span>ИТОГОВЫЙ MP4</span>
        <strong>
          {w} <i>×</i> {h}
        </strong>
        <small>
          H.264 · {config.fps} кадров/с{aspect === "1:1" ? " · квадрат" : ""}
        </small>
      </div>
      <Select
        label="Качество экспорта"
        value={quality}
        options={qualityOptions.map(([v, t]) => [
          story ? `${v}p` : v,
          aspect === "1:1" && v === 2160 ? "2160 × 2160 · квадрат" : t,
        ])}
        onChange={(v) =>
          change(story ? { output_resolution: v } : { resolution: Number(v) })
        }
      />
      <div className="fields-row">
        <Select
          label="Формат кадра"
          value={story ? config.orientation : config.format}
          options={
            story
              ? [
                  ["portrait", "9:16 · вертикаль"],
                  ["landscape", "16:9 · горизонталь"],
                  ["square", "1:1 · квадрат"],
                ]
              : [
                  ["9:16", "9:16 · вертикаль"],
                  ["16:9", "16:9 · горизонталь"],
                  ["1:1", "1:1 · квадрат"],
                ]
          }
          onChange={(v) => change(story ? { orientation: v } : { format: v })}
        />
        <Select
          label="Частота кадров"
          value={config.fps}
          options={[24, 25, 30, ...(story ? [] : [60])].map((v) => [
            v,
            `${v} fps`,
          ])}
          onChange={(v) => change({ fps: Number(v) })}
        />
      </div>
      {!story && (
        <div className="fields-row">
          <Select
            label="Кадрирование"
            value={config.fit}
            options={[
              ["fill", "Заполнить кадр"],
              ["fit", "Вписать с полями"],
            ]}
            onChange={(v) => change({ fit: v })}
          />
          <Select
            label="Кодирование"
            value={config.quality}
            options={[
              ["draft", "Быстро"],
              ["standard", "Стандарт"],
              ["high", "Высокое"],
            ]}
            onChange={(v) => change({ quality: v })}
          />
        </div>
      )}
    </>
  );
}
