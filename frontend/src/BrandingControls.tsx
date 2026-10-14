import type { Config } from "./api";
import { Field, NumberField, Select, Toggle, Section } from "./StudioTools";

export function BrandingControls({
  value,
  onChange,
  kit = false,
}: {
  value: Config;
  onChange: (v: Config) => void;
  kit?: boolean;
}) {
  const b: Config = {
    enabled: false,
    channel_name: "",
    template: "watermark",
    background_color: "#14241F",
    accent_color: "#E9AE94",
    text_color: "#F2F4EE",
    font: "DejaVu Sans",
    opacity: 0.7,
    position: "top_right",
    scale: 0.23,
    margin: 0.045,
    frame_width: 4,
    start: 0,
    end: null,
    show_play_symbol: false,
    tagline: "",
    ...value,
  };
  const patch = (p: Config) => onChange({ ...b, ...p });
  return (
    <Section
      title={kit ? "Свои цвета и подпись шапки" : "Оформление в кадре"}
      open={false}
    >
      {!kit && (
        <>
          <Toggle
            label="Добавлять оформление в видео"
            value={b.enabled}
            onChange={(v) => patch({ enabled: v })}
          />
          <Field label="Текст знака канала">
            <input
              maxLength={100}
              value={b.channel_name}
              onChange={(e) => patch({ channel_name: e.target.value })}
            />
          </Field>
          <Select
            label="Вид оформления"
            value={b.template}
            options={[
              ["watermark", "Текстовый знак"],
              ["frame", "Рамка и текстовый знак"],
              ["lower_third", "Нижняя текстовая плашка"],
              ["none", "Без оформления"],
            ]}
            onChange={(v) => patch({ template: v })}
          />
        </>
      )}
      {kit && (
        <Field label="Подзаголовок шапки">
          <input
            maxLength={200}
            value={b.tagline}
            onChange={(e) => patch({ tagline: e.target.value })}
          />
        </Field>
      )}
      <div className="branding-colors">
        {[
          ["background_color", "Фон бренда"],
          ["accent_color", "Акцент бренда"],
          ["text_color", "Текст бренда"],
        ].map(([key, label]) => (
          <Field key={key} label={label}>
            <input
              type="color"
              value={b[key]}
              onChange={(e) => patch({ [key]: e.target.value })}
            />
          </Field>
        ))}
      </div>
      <Field label="Шрифт бренда">
        <input
          maxLength={100}
          value={b.font}
          onChange={(e) => patch({ font: e.target.value })}
        />
      </Field>
      <p className="microcopy">
        Используется установленный шрифт; для отсутствующих символов рендер
        выбирает доступную замену.
      </p>
      {!kit && (
        <>
          {b.template !== "lower_third" && (
            <Select
              label="Положение текстового знака"
              value={b.position}
              options={[
                ["top_left", "Слева сверху"],
                ["top_right", "Справа сверху"],
                ["bottom_left", "Слева снизу"],
                ["bottom_right", "Справа снизу"],
              ]}
              onChange={(v) => patch({ position: v })}
            />
          )}
          {b.template === "lower_third" && (
            <p className="microcopy">
              Плашка занимает нижнюю часть кадра: её вертикальное положение и
              ширина заданы шаблоном.
            </p>
          )}
          <div className="fields-row">
            <NumberField
              label="Непрозрачность бренда"
              value={b.opacity}
              min={0}
              max={1}
              step={0.05}
              onChange={(v) => patch({ opacity: v })}
            />
            {b.template !== "lower_third" && (
              <NumberField
                label="Ширина знака, доля кадра"
                value={b.scale}
                min={0.1}
                max={0.45}
                step={0.01}
                onChange={(v) => patch({ scale: v })}
              />
            )}
          </div>
          <NumberField
            label="Отступ бренда, доля кадра"
            value={b.margin}
            min={0.01}
            max={0.2}
            step={0.005}
            onChange={(v) => patch({ margin: v })}
          />
          {b.template === "frame" && (
            <NumberField
              label="Толщина рамки при 1080p"
              value={b.frame_width}
              min={1}
              max={30}
              onChange={(v) => patch({ frame_width: v })}
            />
          )}
          <Toggle
            label="Значок воспроизведения рядом с текстом"
            value={b.show_play_symbol}
            onChange={(v) => patch({ show_play_symbol: v })}
          />
          <NumberField
            label="Показать бренд с секунды"
            value={b.start}
            min={0}
            step={0.1}
            onChange={(v) =>
              patch({
                start: v,
                ...(b.end !== null && b.end <= v ? { end: v + 1 } : {}),
              })
            }
          />
          <Toggle
            label="Показывать бренд до конца видео"
            value={b.end === null}
            onChange={(v) => patch({ end: v ? null : b.start + 3 })}
          />
          {b.end !== null && (
            <NumberField
              label="Скрыть бренд на секунде"
              value={b.end}
              min={b.start + 0.01}
              step={0.1}
              onChange={(v) => patch({ end: Math.max(b.start + 0.01, v) })}
            />
          )}
        </>
      )}
    </Section>
  );
}
