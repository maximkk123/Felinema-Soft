import "./branding-projects.css";
import { useEffect, useState } from "react";
import { api, importAssets, type Asset, type Config } from "./api";
import { Field, NumberField, Select } from "./StudioTools";
import { BrandingControls } from "./BrandingControls";

export function BrandArtControls({ branding, art, onChange }: { branding: Config; art: Config; onChange: (value: Config) => void }) {
  const [catalog, setCatalog] = useState<Config[]>([]);
  const [images, setImages] = useState<Asset[]>([]);
  const [error, setError] = useState("");
  const [uploading, setUploading] = useState(false);
  const refresh = () => api<Asset[]>("/assets").then(values => setImages(values.filter(value => value.category === "image")));
  useEffect(() => { let live = true; void api<Config>("/thumbnail-templates/brand-concepts").then(value => { if (live) setCatalog(value.concepts); }).catch(e => { if (live) setError(e.message); }); void refresh().catch(() => {}); return () => { live = false; }; }, []);
  return <section className="brand-art-controls">
    <h4>Композиция бренд-комплекта</h4>
    <div className="brand-concept-grid">{catalog.map(concept => <button type="button" key={concept.id} className="brand-concept" aria-pressed={(art.concept || "botanical") === concept.id} onClick={() => onChange({ art: { ...art, concept: concept.id }, branding: { ...branding, ...concept.defaults } })}>
      <img src={concept.preview_url} alt={concept.name} loading="lazy" /><strong>{concept.name}</strong><span>{concept.description}</span>
    </button>)}</div>
    <BrandingControls value={branding} kit onChange={value => onChange({ branding: value })} />
    <Select label="Выравнивание названия" value={art.title_alignment || "concept"} options={[["concept", "По выбранной композиции"], ["left", "Слева"], ["center", "По центру"]]} onChange={value => onChange({ art: { ...art, title_alignment: value } })} />
    <Select label="Собственное изображение для композиции" value={art.background_asset_id || ""} options={[["", "Только рисунок шаблона"], ...images.map(image => [image.id, image.name] as [string, string])]} onChange={value => onChange({ art: { ...art, background_asset_id: value || null } })} />
    <Select label="Собственный аватар" value={art.avatar_asset_id || ""} options={[["", "Монограмма и композиция шаблона"], ...images.map(image => [image.id, image.name] as [string, string])]} onChange={value => onChange({ art: { ...art, avatar_asset_id: value || null } })} />
    <Field label="Загрузить своё изображение"><input type="file" accept="image/*" disabled={uploading} onChange={async e => { const files = Array.from(e.target.files || []); e.target.value = ""; if (!files.length) return; setUploading(true); try { const result = await importAssets(files, () => {}); await refresh(); if (result.errors.length) throw new Error(result.errors.map(item => `${item.name}: ${item.error}`).join("; ")); setError(""); } catch (error) { setError((error as Error).message); } finally { setUploading(false); } }} /></Field>
    {art.background_asset_id && <div className="form-grid">
      <NumberField label="Доля собственного изображения" value={art.image_strength ?? .64} min={0} max={1} step={.05} onChange={value => onChange({ art: { ...art, image_strength: value } })} />
      <NumberField label="Центр кадрирования X" value={art.image_focus_x ?? .5} min={0} max={1} step={.05} onChange={value => onChange({ art: { ...art, image_focus_x: value } })} />
      <NumberField label="Центр кадрирования Y" value={art.image_focus_y ?? .5} min={0} max={1} step={.05} onChange={value => onChange({ art: { ...art, image_focus_y: value } })} />
    </div>}
    {error && <p role="alert" className="notice error">{error}</p>}
  </section>;
}

export function BrandKitPreview({ kit }: { kit: Config }) {
  return <section className="brand-kit-preview">
    <h4>Готовые файлы и кадрирование</h4>
    <div className="brand-device-grid">
      <figure><img src={kit.urls?.["avatar-circle.png"]} alt="Аватар в круглом кадрировании" /><figcaption>Аватар · круг</figcaption></figure>
      <figure><img src={kit.urls?.["preview-tv.jpg"]} alt="Шапка на телевизоре" /><figcaption>Телевизор</figcaption></figure>
      <figure><img src={kit.urls?.["preview-desktop.jpg"]} alt="Шапка на компьютере" /><figcaption>Компьютер</figcaption></figure>
      <figure><img src={kit.urls?.["preview-mobile.jpg"]} alt="Шапка на телефоне" /><figcaption>Телефон · безопасная область</figcaption></figure>
    </div>
    <p className="microcopy">Текст измерен внутри безопасной области. Предпросмотр устройства приблизительный. Загружается оригинал без направляющих.</p>
    <details><summary>Связанные шаблоны и версия без текста</summary><div className="brand-device-grid">
      {[["banner-no-text.png", "Шапка без текста"], ["thumbnail-example.jpg", "Пример обложки"], ["subtitle-example.png", "Пример субтитров"], ["hook-example.jpg", "Пример вступления"]].map(([file, label]) => <figure key={file}><img src={kit.urls?.[file]} alt={label} /><figcaption>{label}</figcaption></figure>)}
    </div></details>
    <div className="inline-actions">{Object.entries(kit.urls || {}).map(([name, url]) => <a href={String(url)} key={name} download className="text-button">{name}</a>)}</div>
  </section>;
}
