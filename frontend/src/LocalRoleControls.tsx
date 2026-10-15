import { useEffect, useRef, useState } from "react";
import { post, type Config } from "./api";
import { Field, NumberField } from "./StudioTools";

export function localRoleSelection(provider: string, previous: Config): Config {
  if (!provider) return { provider: null };
  if (provider === "local_model") return { provider, base_url: "http://127.0.0.1:11434/v1", model: "", reservation_usd_per_call: 0, max_output_tokens: 2000, json_mode: true };
  if (previous.provider === "local_model") return { provider, base_url: "https://openrouter.ai/api/v1", model: "", reservation_usd_per_call: .05, max_output_tokens: 2000 };
  return { provider };
}

/** A GET /models probe only. No completion, model download or cloud fallback. */
export function LocalRoleControls({ value, onChange, label }: { value: Config; onChange: (patch: Config) => void; label: string }) {
  const [result, setResult] = useState<Config | null>(null);
  const [busy, setBusy] = useState(false);
  const request = useRef(0);
  useEffect(() => {
    request.current += 1; setResult(null); setBusy(false);
    return () => { request.current += 1; };
  }, [value.base_url, value.model]);
  const check = async () => {
    const id = ++request.current; setBusy(true); setResult(null);
    try {
      const response = await post("/local-llm/test", { endpoint: value.base_url, model: value.model });
      if (request.current === id) setResult(response);
    } catch (error) {
      if (request.current === id) setResult({ ready: false, reason: error instanceof Error ? error.message : String(error) });
    } finally { if (request.current === id) setBusy(false); }
  };
  return <div data-testid="local-role-controls">
    <Field label={`Локальная модель: ${label}`}><input value={value.model || ""} placeholder="Точный alias установленной модели" onChange={e => onChange({ model: e.target.value })} /></Field>
    <Field label={`Локальный адрес: ${label}`} hint="Только loopback этого компьютера; модель загружается вами в Ollama, LM Studio или llama.cpp."><input aria-label={`Локальный адрес: ${label}`} value={value.base_url || ""} placeholder="http://127.0.0.1:11434/v1" onChange={e => onChange({ base_url: e.target.value })} /></Field>
    <NumberField label={`Лимит токенов: ${label}`} value={value.max_output_tokens ?? 2000} min={64} max={8192} onChange={v => onChange({ max_output_tokens: v })} />
    <NumberField label={`Таймаут локальной роли: ${label}`} value={value.timeout_seconds ?? 90} min={5} max={600} onChange={v => onChange({ timeout_seconds: v })} />
    <p className="microcopy">Внешние API: $0. RAM, время и электричество не оценены. Роль возвращает JSON и использует общую очередь локальных моделей. При ошибке облачная замена не запускается.</p>
    <button type="button" className="button subtle" disabled={busy || !value.model || !value.base_url} onClick={check}>{busy ? "Проверка локальной модели…" : "Проверить локальную роль"}</button>
    {result && <p role="status">{result.ready ? "Модель указана в локальном каталоге. Качество сценария и полноценный инференс ещё не проверены." : result.reason || "Локальная модель недоступна."}</p>}
  </div>;
}
