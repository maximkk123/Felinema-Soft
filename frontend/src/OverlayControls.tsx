import { Plus, Trash2 } from "lucide-react";
import type { Asset, Config } from "./api";
import { Field, NumberField, Select } from "./StudioTools";

const defaults = { asset_id: null, text: "", start: 0, end: 5, x: .05, y: .05, width: .3, opacity: 1, font_size: 40, animation: "none", color: "#ffffff", background: true, background_color: "#151716", role: "decoration", compositing: "before_subtitles", keyframes: [] };
const fields = [["x", "X"], ["y", "Y"], ["width", "Ширина"], ["opacity", "Непрозрачность"]];

export function OverlayControls({ overlays, assets, onChange }: { overlays: Config[]; assets: Asset[]; onChange: (overlays: Config[]) => void }) {
  const patch = (index: number, value: Config) => onChange(overlays.map((o, i) => i === index ? { ...o, ...value } : o));
  const visual = assets.filter(a => ["image", "video"].includes(a.category) || ["image", "video"].includes(a.metadata.type || ""));
  return <>
    <p className="muted">PNG с прозрачностью может перекрывать текст. Это ваша готовая маска; автоматическое выделение силуэта и tracking здесь не выполняются.</p>
    {overlays.map((o, i) => {
      const keys: Config[] = o.keyframes || [];
      const keyPatch = (index: number, value: Config) => patch(i, { keyframes: keys.map((key, n) => n === index ? { ...key, ...value } : key) });
      const point = (at: number) => ({ at, x: o.x, y: o.y, width: o.width, opacity: o.opacity, easing: "linear" });
      return <div className="cue" key={i} data-testid={`overlay-${i}`}>
        <strong>Слой {i + 1}</strong>
        <Select label="Материал слоя" value={o.asset_id || ""} options={[["", "Текст"], ...visual.map(a => [a.id, a.name] as [string, string])]} onChange={id => patch(i, { asset_id: id || null, ...(id ? { text: "" } : { role: "decoration", keyframes: [] }) })} />
        {!o.asset_id && <Field label={`Надпись ${i + 1}`}><input value={o.text} onChange={e => patch(i, { text: e.target.value })} /></Field>}
        <div className="fields-row">
          <NumberField label="Начало" value={o.start} min={0} step={.1} onChange={start => patch(i, { start })} />
          <NumberField label="Конец" value={o.end} min={.01} step={.1} onChange={end => patch(i, { end })} />
          <button className="icon-button" aria-label={`Удалить надпись ${i + 1}`} onClick={() => onChange(overlays.filter((_, j) => i !== j))}><Trash2 size={14} /></button>
        </div>
        <Select label="Положение относительно субтитров" value={o.compositing || "before_subtitles"} options={[["before_subtitles", "Под субтитрами"], ["after_subtitles", "Поверх субтитров"]]} onChange={compositing => patch(i, { compositing })} />
        {o.asset_id && <Select label="Роль изображения" value={o.role || "decoration"} options={[["decoration", "Обычное наложение"], ["author_cutout", "Авторская PNG-маска с alpha"]]} onChange={role => patch(i, { role })} />}
        {!keys.length && <div className="fields-row">{fields.map(([name, title]) => <NumberField key={name} label={title} value={o[name]} min={name === "width" ? .001 : 0} max={1} step={.01} onChange={value => patch(i, { [name]: value })} />)}</div>}
        {o.asset_id && !keys.length && <button className="button subtle" onClick={() => patch(i, { keyframes: [point(0), point(o.end - o.start)], animation: "none" })}>Добавить движение по ключам</button>}
        {!!keys.length && <>
          <p className="muted">Время ключа — секунды от начала слоя. Первый ключ: 0; последний: {(o.end - o.start).toFixed(3)}. Координаты и ширина — доли кадра, X/Y задают верхний левый угол. Кривая действует до следующего ключа. Поддерживаются только статические изображения.</p>
          {keys.map((key, k) => <fieldset key={k} data-testid={`overlay-key-${k}`}>
            <legend>Ключ {k + 1}</legend>
            <NumberField label="Время ключа" value={key.at} min={0} max={o.end - o.start} step={.01} onChange={at => keyPatch(k, { at })} />
            <div className="fields-row">{fields.map(([name, title]) => <NumberField key={name} label={title} value={key[name]} min={name === "width" ? .001 : 0} max={1} step={.01} onChange={value => keyPatch(k, { [name]: value })} />)}</div>
            {k < keys.length - 1 && <Select label="Кривая к следующему ключу" value={key.easing} options={[["linear", "Линейная"], ["smoothstep", "Плавный разгон и остановка"], ["hold", "Удержание до следующего ключа"]]} onChange={easing => keyPatch(k, { easing })} />}
            {k > 0 && k < keys.length - 1 && <button className="button subtle" onClick={() => patch(i, { keyframes: keys.filter((_, n) => n !== k) })}>Удалить ключ {k + 1}</button>}
          </fieldset>)}
          <button className="button subtle" disabled={keys.length >= 16} onClick={() => {
            let gap = 0;
            for (let k = 1; k < keys.length - 1; k++) if (keys[k + 1].at - keys[k].at > keys[gap + 1].at - keys[gap].at) gap = k;
            const key: Config = { easing: "linear" };
            for (const name of ["at", "x", "y", "width", "opacity"]) key[name] = (keys[gap][name] + keys[gap + 1][name]) / 2;
            patch(i, { keyframes: [...keys.slice(0, gap + 1), key, ...keys.slice(gap + 1)] });
          }}>Добавить промежуточный ключ</button>
          <button className="button subtle" onClick={() => patch(i, { keyframes: [] })}>Убрать движение</button>
        </>}
      </div>;
    })}
    <button className="button subtle full" onClick={() => onChange([...overlays, { ...defaults, text: "Ваша надпись", width: .5 }])}><Plus size={14} />Добавить надпись</button>
    <button className="button subtle full" onClick={() => onChange([...overlays, { ...defaults, asset_id: visual[0]?.id || null }])}><Plus size={14} />Добавить изображение или видео</button>
  </>;
}
