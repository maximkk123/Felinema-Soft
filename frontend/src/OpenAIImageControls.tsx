import type { Config } from "./api";
import { useEffect } from "react";
import { Field, Select, Toggle } from "./StudioTools";

export function OpenAIImageControls({ value, story, onChange }: {
  value: Config;
  story?: Config;
  onChange: (patch: Config) => void;
}) {
  const v = value || {};
  const refs: Config[] = story?.visual_references || [];
  const ids: string[] = story?.story_blocks?.length ? story.story_blocks.map((block: Config) => block.block_id) : Array.from({ length: story?.generation_count || 1 }, (_, index) => `scene-${String(index + 1).padStart(3, "0")}`);
  const count = Math.max(0, ...ids.map(id => refs.filter(ref => !ref.block_ids?.length || ref.block_ids.includes(id)).length));
  const hashes = [...new Set(refs.map(ref => ref.sha256))].sort();
  const [width, height] = !story || story.image_size_mode === "auto" || !story.image_size_mode
    ? story?.orientation === "portrait" ? [720, 1280] : story?.orientation === "square" ? [1024, 1024] : [1280, 720]
    : [story.image_width, story.image_height];
  const scope = { model: v.model || "gpt-image-2.5-sunburst-2026-09-08", quality: v.quality || "high", background: v.background || "opaque", output_format: v.output_format || "png", width, height, reference_sha256: hashes, max_reference_count: count, max_prompt_characters: 32000, images_per_request: 1 };
  const canConfirm = !!story && count <= 16 && hashes.every(hash => typeof hash === "string" && /^[a-f0-9]{64}$/.test(hash)) && [width, height].every(size => Number.isInteger(size) && size >= 16 && size <= 3840 && size % 16 === 0) && width * height <= 3840 * 2160 && width / height >= 1 / 3 && width / height <= 3;
  const saved = v.allowance_scope || {};
  const matches = canConfirm && ["model", "quality", "background", "output_format", "width", "height", "images_per_request"].every(key => saved[key] === (scope as Config)[key]) && saved.max_reference_count >= count && hashes.every(hash => saved.reference_sha256?.includes(hash)) && saved.max_prompt_characters >= 32000;
  const scopeKey = JSON.stringify(scope);
  useEffect(() => {
    if (v.full_cost_allowance_confirmed && !matches) onChange({ full_cost_allowance_confirmed: false, allowance_scope: null });
  }, [scopeKey, matches, v.full_cost_allowance_confirmed]);
  const selection = (patch: Config) => onChange({ ...patch, full_cost_allowance_confirmed: false, allowance_scope: null });
  return <section className="channel-card">
    <h3>OpenAI GPT Image</h3>
    <Select label="Модель GPT Image" value={v.model || "gpt-image-2.5-sunburst-2026-09-08"}
      options={[
        ["gpt-image-2.5-sunburst-2026-09-08", "Sunburst · 2026-09-08"],
        ["gpt-image-2.5-sunburst", "Sunburst · актуальная"],
        ["gpt-image-2.5-flare-2026-09-08", "Flare · 2026-09-08"],
        ["gpt-image-2.5-flare", "Flare · актуальная"],
      ]} onChange={(model) => selection({ model })} />
    <Select label="Качество GPT Image" value={v.quality || "high"}
      options={[["auto", "Автоматически"], ["low", "Низкое"], ["medium", "Среднее"],
        ["high", "Высокое"], ["xhigh", "Очень высокое · xhigh"], ["max", "Максимальное · max"]]}
      onChange={(quality) => selection({ quality })} />
    <Select label="Формат изображения GPT Image" value={v.output_format || "png"}
      options={[["png", "PNG"], ["webp", "WebP"], ["jpeg", "JPEG"]]}
      onChange={(output_format) => selection({ output_format,
        ...(output_format === "jpeg" && v.background === "transparent" ? { background: "opaque" } : {}) })} />
    <Select label="Фон GPT Image" value={v.background || "opaque"}
      options={[["opaque", "Непрозрачный"], ["auto", "Автоматически"],
        ...(v.output_format !== "jpeg" ? [["transparent", "Прозрачный"] as [string, string]] : [])]}
      onChange={(background) => selection({ background })} />
    <Field label="Переменная ключа OpenAI"><input value={v.key_env || "OPENAI_API_KEY"}
      onChange={(event) => onChange({ key_env: event.target.value })} /></Field>
    <Field label="Консервативный резерв полной стоимости изображения, USD">
      <input type="number" min={0.001} max={100} step={0.01} placeholder="Цена неизвестна"
        value={v.request_cost_usd ?? ""}
        onChange={(event) => selection({ request_cost_usd: event.target.value === "" ? null : Number(event.target.value) })} />
    </Field>
    <p className="microcopy">{v.request_cost_usd == null ? "Цена пока неизвестна. " : ""}
      Укажите проверенный резерв для выбранных модели, качества, размера, текста и входных референсов.
      Это оценка полного запроса; фактический счёт провайдера учитывается отдельно.</p>
    <Field label="Дата проверки тарифа GPT Image"><input type="date"
      value={(v.price_verified_at || "").slice(0, 10)}
      onChange={(event) => selection({ price_verified_at: event.target.value })} /></Field>
    <Field label="Официальный источник тарифа"><input
      value={v.price_source || "https://developers.openai.com/api/docs/pricing"}
      onChange={(event) => selection({ price_source: event.target.value })} /></Field>
    <Toggle label="Проверен резерв полной стоимости для текущих настроек"
      value={!!v.full_cost_allowance_confirmed && matches}
      onChange={(confirmed) => onChange({ full_cost_allowance_confirmed: confirmed && canConfirm, allowance_scope: confirmed && canConfirm ? scope : null })} />
    <p className="microcopy">Резерв подтверждается для {scope.model}, {width}×{height}, {scope.quality}, {scope.background}/{scope.output_format}: одно изображение, до {count} референсов в запросе из {hashes.length} выбранных файлов и до 32 000 символов инструкции. Расходы входных изображений и текста входят в этот резерв.</p>
    {!canConfirm && <p className="notice">Проверьте допустимый размер и число референсов. Для каждого референса нужен SHA-256: выберите изображение заново из медиатеки, если старая привязка не содержит хеш.</p>}
    <p className="microcopy">Нативные размеры делятся на 16. Доступны изображения до 3840×2160;
      размеры выше 2560×1440 обозначены провайдером как экспериментальные.
      Референсы: до 16 PNG, JPEG или WebP меньше 50 MB каждый.</p>
  </section>;
}
