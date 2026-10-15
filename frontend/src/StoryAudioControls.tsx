import type { Asset, Config } from "./api";
import { Field, NumberField, Section, Select } from "./StudioTools";

export function StoryAudioControls({ config, onChange, assets }: { config: Config; onChange: (patch: Config) => void; assets: Asset[] }) {
  const audio = { music_asset_id: null, music_volume: .18, ducking: true, commentary: [], ...config.audio };
  const save = (patch: Config) => onChange({ audio: { ...audio, ...patch }, paid_generation_approved: false });
  const blocks = config.story_blocks?.length ? config.story_blocks : Array.from({ length: config.generation_count || 1 }, (_, index) => ({ block_id: `scene-${String(index + 1).padStart(3, "0")}`, heading: `Блок ${index + 1}` }));
  const comments: Config[] = audio.commentary;
  const update = (id: string, patch: Config) => save({ commentary: comments.map(item => item.id === id ? { ...item, ...patch } : item) });
  return <Section title="Музыка и авторский комментарий" open={false}>
    <Select label="Музыка из медиатеки" value={audio.music_asset_id || ""} onChange={value => save({ music_asset_id: value || null })} options={[["", "Без музыки"], ...assets.filter(asset => asset.category === "audio" || asset.metadata?.has_audio).map(asset => [asset.id, asset.name] as [string,string])]} />
    <NumberField label="Громкость музыки" value={audio.music_volume} min={0} max={1} step={.01} onChange={value => save({ music_volume: value })} />
    <label><input type="checkbox" checked={audio.ducking} onChange={event => save({ ducking: event.target.checked })} /> Приглушать музыку во время речи</label>
    <p className="microcopy">Музыка повторяется локально до конца выпуска. Её смена не перегенерирует картинки, движение и голос.</p>
    {comments.map((item, index) => <article className="story-scene-card" key={item.id}>
      <strong>Комментарий {index + 1}</strong>
      <Select label="После блока" value={item.after_block_id} onChange={value => update(item.id, { after_block_id: value })} options={blocks.map((block: Config) => [block.block_id, block.heading || block.block_id] as [string,string])} />
      <Field label="Текст авторского комментария"><textarea value={item.text} onChange={event => update(item.id, { text: event.target.value })} /></Field>
      <button type="button" onClick={() => save({ commentary: comments.filter(value => value.id !== item.id) })}>Удалить комментарий {index + 1}</button>
    </article>)}
    <button type="button" onClick={() => save({ commentary: [...comments, { id: `comment-${crypto.randomUUID()}`, after_block_id: blocks[0].block_id, text: "", heading: "" }] })}>Добавить авторский комментарий</button>
    <p className="microcopy">Комментарий произносится после полного текста выбранного блока тем же голосом. Его анимация продолжается, следующий блок начинается после комментария. Текст входит в смету озвучки; пустой комментарий нужно заполнить или удалить.</p>
  </Section>;
}
