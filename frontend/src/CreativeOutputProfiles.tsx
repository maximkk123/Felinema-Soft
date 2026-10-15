import { useEffect, useRef, useState } from "react";
import { api, post } from "./api";
import type { Config } from "./api";

const valueAt = (config: Config, path: string) => path.split(".").reduce((value, part) => value?.[part], config);

export function CreativeOutputProfiles({ config, profiles, onChange }: {
  config: Config; profiles: Config; onChange: (profiles: Config) => void;
}) {
  const [fields, setFields] = useState<Config[]>([]), [kind, setKind] = useState("short"), [path, setPath] = useState("target_duration_seconds");
  const [value, setValue] = useState(""), [mode, setMode] = useState("auto"), [minimum, setMinimum] = useState(""), [maximum, setMaximum] = useState("");
  const [error, setError] = useState(""), [report, setReport] = useState<Config | null>(null);
  const field = fields.find(row => row.path === path), layer = profiles[kind] || { values: {}, policies: {} };
  const original = valueAt(config, path) ?? field?.value, active = layer.values?.[path] ?? original;
  const identity = JSON.stringify({ config, profiles, kind }), current = useRef(identity); current.current = identity;
  useEffect(() => { let alive = true; api<Config>("/story/creative-policies").then(result => { if (alive) setFields(result.fields); }).catch(e => { if (alive) setError(String(e)); }); return () => { alive = false; }; }, []);
  useEffect(() => {
    setValue(typeof active === "string" ? active : JSON.stringify(active));
    const policy = layer.policies?.[path]; setMode(policy?.mode || "auto");
    setMinimum(String(policy?.minimum ?? (typeof active === "number" ? active : 0))); setMaximum(String(policy?.maximum ?? (typeof active === "number" ? active : 0)));
    setReport(null);
  }, [kind, path, JSON.stringify(active), JSON.stringify(layer.policies?.[path])]);
  const save = (remove = false) => {
    try {
      const values = { ...layer.values }, policies = { ...layer.policies };
      if (remove) { delete values[path]; delete policies[path]; }
      else {
        const chosen = typeof original === "string" ? value : JSON.parse(value);
        values[path] = chosen;
        if (mode === "range" && !field?.numeric) throw new Error("Для этого свойства используйте явное значение или закрепление; конечные семейства доступны в основном творческом профиле.");
        policies[path] = mode === "pinned" ? { mode, value: chosen } : mode === "range" ? { mode, minimum: Number(minimum), maximum: Number(maximum) } : { mode };
      }
      onChange({ ...profiles, [kind]: { values, policies } }); setError(""); setReport(null);
    } catch (e) { setError(String(e)); }
  };
  return <details className="settings-panel" data-testid="creative-output-profiles"><summary>Отдельные творческие настройки Shorts и long</summary>
    <p className="muted">Профиль типа выпуска применяется после канала, перед решениями курса. Родительские закрепления сохраняются, диапазоны пересекаются. Полный авторский текст не сокращается ради длительности.</p>
    <label>Тип выпуска<select aria-label="Тип выпуска" value={kind} onChange={e => setKind(e.target.value)}><option value="short">Shorts</option><option value="long">Long</option></select></label>
    <label>Свойство выпуска<select aria-label="Свойство выпуска" value={path} onChange={e => setPath(e.target.value)}>{fields.map(row => <option key={row.path} value={row.path}>{row.label}</option>)}</select></label>
    <label>Значение для типа выпуска<textarea aria-label="Значение для типа выпуска" rows={typeof original === "object" ? 4 : 2} value={value ?? ""} onChange={e => setValue(e.target.value)} /></label>
    {typeof original === "object" && <p className="muted">Составное значение задаётся в JSON; сервер проверяет структуру перед сохранением и запуском.</p>}
    <label>Правило типа выпуска<select aria-label="Правило типа выпуска" value={mode} onChange={e => setMode(e.target.value)}><option value="auto">Авто внутри рамок канала</option><option value="pinned">Закреплено</option>{field?.numeric && <option value="range">Разрешённый диапазон</option>}</select></label>
    {mode === "range" && <div className="grid two"><label>Минимум типа выпуска<input aria-label="Минимум типа выпуска" type="number" value={minimum} onChange={e => setMinimum(e.target.value)} /></label><label>Максимум типа выпуска<input aria-label="Максимум типа выпуска" type="number" value={maximum} onChange={e => setMaximum(e.target.value)} /></label></div>}
    <div className="inline-actions"><button type="button" className="secondary" onClick={() => save()}>Сохранить свойство типа выпуска</button><button type="button" className="secondary" onClick={() => save(true)}>Наследовать это свойство канала</button></div>
    <p>Явных значений: {Object.keys(layer.values || {}).length}. Эти настройки используются заданиями соответствующего типа из календаря.</p>
    <button type="button" className="secondary" onClick={async () => {
      const stamp = current.current; setError("");
      try { const result = await post<Config>("/story/creative-policies/preview", { config, layers: [{ source: "output_profile:" + kind, settings: layer }] }); if (current.current === stamp) setReport({ ...result, identity: stamp }); }
      catch (e) { if (current.current === stamp) setError(String(e)); }
    }}>Проверить профиль типа выпуска</button>
    {error && <p role="alert">{error}</p>}
    {report?.identity === identity && <div data-testid="output-profile-preview"><p>Проверка пройдена без генерации. Эффективные значения:</p><dl>{Object.keys(layer.values || {}).map(key => <div key={key}><dt>{fields.find(f => f.path === key)?.label || key}</dt><dd>{JSON.stringify(valueAt(report.config, key))}</dd></div>)}</dl></div>}
  </details>;
}
