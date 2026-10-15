import { useEffect, useRef, useState } from "react";
import { api, type Config } from "./api";
import { Field, NumberField, Select } from "./StudioTools";

export function LocalImageControls({ config, onChange }: { config: Config; onChange: (patch: Config) => void }) {
  const value = config.local_image || {};
  const [source, setSource] = useState("");
  const [revision, setRevision] = useState("");
  const [license, setLicense] = useState("");
  const [busy, setBusy] = useState(false);
  const [result, setResult] = useState<Config | null>(null);
  const [error, setError] = useState("");
  const sequence = useRef(0);
  const identity = JSON.stringify([value.python, value.model_dir, value.device]);
  useEffect(() => { sequence.current++; setResult(null); setBusy(false); return () => { sequence.current++; }; }, [identity]);
  const change = (patch: Config, reconnect = false) => {
    sequence.current++;
    setBusy(false);
    setResult(null);
    onChange({ local_image: { ...value, ...patch, ...(reconnect ? { model_fingerprint: "", runtime_fingerprint: "" } : {}) } });
  };
  const run = async (connect: boolean) => {
    const current = ++sequence.current;
    setBusy(true); setError("");
    try {
      const payload = connect ? { settings: value, source, revision, license_note: license }
        : { settings: value, width: config.image_size_mode === "custom" ? config.image_width : config.orientation === "portrait" ? 720 : config.orientation === "square" ? 1024 : 1280,
            height: config.image_size_mode === "custom" ? config.image_height : config.orientation === "portrait" ? 1280 : config.orientation === "square" ? 1024 : 720 };
      const report = await api<Config>(`/local-images/${connect ? "import" : "probe"}`, { method: "POST", body: JSON.stringify(payload) });
      if (sequence.current !== current) return;
      setResult(report);
      if (connect) onChange({ local_image: report.settings });
    } catch (reason) { if (sequence.current === current) setError(String(reason)); }
    finally { if (sequence.current === current) setBusy(false); }
  };
  return <section className="channel-card" aria-label="Локальные изображения">
    <h3>Локальный Stable Diffusion 1.x</h3>
    <p className="microcopy">Подключите существующую папку Diffusers с весами safetensors и отдельный Python с torch, diffusers, transformers, safetensors. Файлы не загружаются из интернета; облачной подмены нет.</p>
    <Field label="Python локального генератора"><input value={value.python || ""} placeholder="/путь/к/venv/bin/python" onChange={event => change({ python: event.target.value }, true)} /></Field>
    <Field label="Папка модели изображений"><input value={value.model_dir || ""} placeholder="/путь/к/sd15-snapshot" onChange={event => change({ model_dir: event.target.value }, true)} /></Field>
    <Select label="Устройство генератора изображений" value={value.device || "cpu"} options={[["cpu", "CPU · медленный режим"], ["cuda", "CUDA · требуется совместимая GPU"]]} onChange={device => change({ device }, true)} />
    <Field label="Источник локальных весов"><input value={source} onChange={event => setSource(event.target.value)} placeholder="Официальный URL или описание своего файла" /></Field>
    <Field label="Версия или ревизия модели"><input value={revision} onChange={event => setRevision(event.target.value)} /></Field>
    <Field label="Лицензия и основание использования"><input value={license} onChange={event => setLicense(event.target.value)} /></Field>
    <div className="actions"><button type="button" disabled={busy || !value.model_dir || !value.python || !source.trim() || !revision.trim() || !license.trim()} onClick={() => run(true)}>Подключить и проверить файлы</button>
      <button type="button" disabled={busy || !value.model_fingerprint} onClick={() => run(false)}>Проверить среду изображения</button></div>
    {busy && <p role="status">Проверяются файлы модели и Python. Большие веса требуют времени для SHA-256.</p>}
    {error && <p role="alert" className="notice">{error}</p>}
    {result && <div role="status"><p>{result.ready ? "Файлы и среда подключены. Реальный инференс ещё не проверен." : "Подключение не готово к генерации."}</p>{result.errors?.map((item: string) => <p className="notice" key={item}>{item}</p>)}</div>}
    {value.model_fingerprint && <p className="microcopy">Manifest SHA-256: <code>{value.model_fingerprint}</code>. Эти хеши фиксируют локальные файлы; происхождение и лицензию указывает пользователь.</p>}
    <div className="fields-row"><NumberField label="Шаги локального изображения" value={value.steps ?? 20} min={1} max={100} onChange={steps => change({ steps })} />
      <NumberField label="Guidance локального изображения" value={value.guidance_scale ?? 7.5} min={0} max={30} step={.5} onChange={guidance_scale => change({ guidance_scale })} />
      <NumberField label="Потоки CPU изображений" value={value.cpu_threads ?? 4} min={1} max={32} onChange={cpu_threads => change({ cpu_threads })} />
      <NumberField label="Лимит времени изображения, секунд" value={value.timeout_seconds ?? 3600} min={30} max={14400} onChange={timeout_seconds => change({ timeout_seconds })} /></div>
    <Field label="Негативный промпт локальной модели"><textarea value={value.negative_prompt || ""} onChange={event => change({ negative_prompt: event.target.value })} /></Field>
    <p className="microcopy">Нативный размер: стороны 256–768, кратные 8. SD 1.x ограничивает каждый промпт 77 CLIP-токенами. Референсы пока не поддерживаются. Внешняя стоимость API — $0; скорость, RAM и качество зависят от модели и компьютера.</p>
    <button type="button" onClick={() => onChange({ image_size_mode: "custom", image_width: 512, image_height: 512 })}>Установить нативные 512×512</button>
  </section>;
}
