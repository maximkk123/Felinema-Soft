import type { Asset, Config } from "./api";
import { Field, Select, Toggle } from "./StudioTools";

export function VisualReferences({ value, assets, onChange }: {
  value: Config;
  assets: Asset[];
  onChange: (patch: Config) => void;
}) {
  const references: Config[] = value.visual_references || [];
  const update = (index: number, patch: Config) => onChange({
    visual_references: references.map((ref, n) => n === index
      ? { ...ref, ...patch, version: (ref.version || 1) + 1 } : ref),
  });
  return <section className="channel-card">
    <h3>Визуальные референсы</h3>
    <p className="microcopy">Изображения стиля, персонажей, мест, объектов и композиции сохраняются в этом профиле.
      Они передаются выбранной совместимой модели Nano Banana Pro или GPT Image при генерации новых сцен.
      Совпадение внешности проверяется в готовых кадрах.</p>
    <p className="microcopy">В профиле можно сохранить до 20 привязок. GPT Image принимает до 16 изображений в одном запросе: распределите референсы по блокам, если их больше. Для Nano Banana локальный предел Felinema — 20; доступность этого количества на выбранном API требует отдельной проверки.</p>
    <Select
      label="Добавить изображение-референс"
      value=""
      options={[["", "Выберите импортированное изображение"],
        ...assets.filter((asset) => asset.category === "image")
          .map((asset) => [asset.id, asset.name] as [string, string])]}
      onChange={(assetId) => {
        const asset = assets.find((item) => item.id === assetId);
        if (!asset || references.length >= 20) return;
        onChange({ visual_references: [...references, {
          asset_id: asset.id, role: "style", label: asset.name, version: 1,
          sha256: asset.hash, block_ids: [],
        }] });
      }}
    />
    {references.map((ref, index) => {
      const asset = assets.find((item) => item.id === ref.asset_id);
      return <div className="channel-card" key={`${ref.asset_id}-${index}`}>
        <strong>{asset?.name || ref.asset_id} · v{ref.version || 1}</strong>
        {asset && <img src={asset.url} alt={`Референс ${asset.name}`} width={144} />}
        <Select label={`Роль референса ${index + 1}`} value={ref.role || "style"}
          options={[["style", "Стиль"], ["character", "Персонаж"], ["location", "Место / окружение"], ["object", "Объект / предмет"], ["composition", "Композиция / ракурс"]]}
          onChange={(role) => update(index, { role })} />
        <Field label={`Описание референса ${index + 1}`}>
          <input value={ref.label || ""} onChange={(event) => update(index, { label: event.target.value })} />
        </Field>
        <Field label={`Блоки для референса ${index + 1} (пусто — все)`}>
          <input value={(ref.block_ids || []).join(", ")}
            placeholder="scene-001, scene-002 или ID ваших блоков"
            onChange={(event) => update(index, {
              block_ids: event.target.value.split(",").map((id) => id.trim()).filter(Boolean),
            })} />
        </Field>
        <button className="text-button" onClick={() => onChange({
          visual_references: references.filter((_, n) => n !== index),
        })}>Удалить референс {index + 1}</button>
      </div>;
    })}
    <Toggle label="Сохранять образ персонажей по референсам во всех сценах"
      value={value.character_lock || false} onChange={(character_lock) => onChange({ character_lock })} />
    {value.character_lock && <p className="microcopy">Для каждой сцены нужен применимый референс персонажа.
      Режим «Без персонажей» несовместим с этой настройкой.</p>}
    {references.length > 0 && value.image_provider !== "openai" && (value.image_provider !== "fal" ||
      !["fal-ai/nano-banana-pro", "fal-ai/nano-banana-pro/edit"].includes(value.image_model)) &&
      <p className="notice">Выберите Nano Banana Pro или GPT Image для применения референсов.
        Текущая модель их не принимает; запуск будет остановлен до платных операций.</p>}
  </section>;
}
