import { useEffect, useRef, useState } from "react";
import { api, post } from "./api";
import type { Config } from "./api";

const read = (config: Config, path: string) => path.split(".").reduce((value, part) => value?.[part], config);
const serialized = (value: any) => JSON.stringify(value, null, 2);

export function CreativePolicyControls({ config, onChange, course }: {
  config: Config; onChange: (patch: Config) => void; course?: Config;
}) {
  const [fields, setFields] = useState<Config[]>([]), [selected, setSelected] = useState("visual_style");
  const [minimum, setMinimum] = useState(""), [maximum, setMaximum] = useState(""), [choices, setChoices] = useState("[]");
  const [error, setError] = useState(""), [preview, setPreview] = useState<Config | null>(null), [busy, setBusy] = useState(false);
  const current = useRef(""); current.current = JSON.stringify({ config, course });
  useEffect(() => { setBusy(false); setPreview(null); }, [current.current]);
  useEffect(() => { let active = true; api<Config>("/story/creative-policies").then(result => { if (active) setFields(result.fields); }).catch(e => { if (active) setError(String(e)); }); return () => { active = false; }; }, []);
  const field = fields.find(item => item.path === selected), policies = config.creative_selection?.policies || {};
  const rule = policies[selected], mode = rule?.mode || "inherited";
  const value = read(config, selected) ?? field?.value;
  useEffect(() => {
    setMinimum(String(rule?.minimum ?? (typeof value === "number" ? value : 0)));
    setMaximum(String(rule?.maximum ?? (typeof value === "number" ? value : 0)));
    setChoices(serialized(rule?.choices || [value]));
  }, [selected, JSON.stringify(rule), JSON.stringify(value)]);
  const save = (next: Config | null) => {
    const updated = { ...policies }; if (next) updated[selected] = next; else delete updated[selected];
    onChange({ creative_selection: { version: 1, policies: updated, snapshot: null } }); setPreview(null); setError("");
  };
  const previewProfile = async () => {
    const identity = current.current; setBusy(true); setError("");
    try {
      const response = await post<Config>("/story/creative-policies/preview", { config, ...(course ? { course } : {}) });
      if (current.current === identity) setPreview({ ...response, identity });
    } catch (e) { if (current.current === identity) setError(String(e)); }
    finally { if (current.current === identity) setBusy(false); }
  };
  const visible = preview?.identity === current.current ? preview : null;
  return <details className="settings-panel" data-testid="creative-policies">
    <summary>Авто, закрепления и разрешённые диапазоны</summary>
    <p className="muted">Унаследованное значение сохраняет прежние правила профиля. Закрепление важнее предложения курса или модели. Диапазон разрешает выбор только внутри заданных границ. Настройки расходов, ключей и публикации здесь не изменяются.</p>
    <label>Творческое свойство<select aria-label="Творческое свойство" value={selected} onChange={e => setSelected(e.target.value)}>{fields.map(item => <option key={item.path} value={item.path}>{item.label}</option>)}</select></label>
    <label>Правило выбора<select aria-label="Правило выбора" value={mode} onChange={e => {
      if (e.target.value === "inherited") save(null);
      else if (e.target.value === "auto") save({ mode: "auto" });
      else if (e.target.value === "pinned") save({ mode: "pinned", value });
      else save(field?.numeric && typeof value === "number" ? { mode: "range", minimum: value, maximum: value } : { mode: "range", choices: [value] });
    }}>
      <option value="inherited">Унаследовано</option><option value="auto">Авто</option><option value="pinned">Закреплено</option><option value="range">Разрешённый диапазон</option>
    </select></label>
    <p>Текущее значение: <code data-testid="creative-current">{serialized(value)}</code></p>
    {mode === "pinned" && <><p>Закреплено: <code>{serialized(rule.value)}</code></p><button type="button" className="secondary" onClick={() => save({ mode: "pinned", value })}>Обновить закрепление текущим значением</button></>}
    {mode === "range" && <>
      {field?.numeric && !rule.choices ? <div className="grid two"><label>Минимум<input aria-label="Минимум" type="number" value={minimum} onChange={e => setMinimum(e.target.value)} /></label><label>Максимум<input aria-label="Максимум" type="number" value={maximum} onChange={e => setMaximum(e.target.value)} /></label></div> :
        <label>Разрешённые значения JSON<textarea aria-label="Разрешённые значения JSON" rows={4} value={choices} onChange={e => setChoices(e.target.value)} /></label>}
      <button type="button" className="secondary" onClick={() => {
        try {
          if (field?.numeric && !rule.choices) {
            if (!minimum.trim() || !maximum.trim() || !Number.isFinite(Number(minimum)) || !Number.isFinite(Number(maximum)) || Number(minimum) > Number(maximum)) throw new Error("Укажите согласованные числовые границы.");
            save({ mode: "range", minimum: Number(minimum), maximum: Number(maximum) });
          } else { const parsed = JSON.parse(choices); if (!Array.isArray(parsed) || !parsed.length) throw new Error("Нужен непустой JSON-массив."); save({ mode: "range", choices: parsed }); }
        } catch (e) { setError(String(e)); }
      }}>Сохранить границы</button>
    </>}
    {Object.keys(policies).length > 0 && <p className="muted">Явных правил: {Object.keys(policies).length}. Для остальных свойств сохранено наследование.</p>}
    <button type="button" className="secondary" disabled={busy} onClick={() => void previewProfile()}>Показать эффективный творческий профиль</button>
    {error && <p role="alert">{error}</p>}
    {visible && <div data-testid="creative-preview"><p>Предварительное разрешение настроек. Генерация и платные запросы не запускались.</p>
      <table><thead><tr><th>Свойство</th><th>Значение</th><th>Происхождение и причина</th></tr></thead><tbody>
        {visible.profile.decisions.filter((item: Config) => policies[item.path] || item.proposed !== undefined).map((item: Config) => <tr key={item.path}><td>{fields.find(f => f.path === item.path)?.label || item.path}</td><td>{serialized(item.effective)}</td><td>{item.source}: {item.reason}</td></tr>)}
      </tbody></table>
      <button type="button" className="secondary" onClick={() => { if (visible.identity === current.current) { onChange(visible.config); setPreview(null); } }}>Применить эффективный профиль</button>
    </div>}
    {config.creative_selection?.snapshot && <p className="muted">Сохранён снимок эффективных решений. При запуске сервер проверяет ограничения и замораживает актуальные настройки задания.</p>}
  </details>;
}
