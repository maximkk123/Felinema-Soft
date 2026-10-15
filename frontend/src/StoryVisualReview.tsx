import { useEffect, useRef, useState } from "react";
import { api, post } from "./api";
import type { Config } from "./api";

/** A human declaration bound by the backend to actual retained source hashes. */
export function StoryVisualReview({ config, block, onChange }: { config: Config; block: Config; onChange: (patch: Config) => void }) {
  const [state, setState] = useState<Config | null>(null), [error, setError] = useState(""), [busy, setBusy] = useState(false);
  const fingerprint = JSON.stringify(config), binding = useRef(fingerprint), revision = useRef(0);
  binding.current = fingerprint;
  useEffect(() => {
    const token = ++revision.current, controller = new AbortController(); setState(null); setError(""); setBusy(false);
    if (!block.visual_review) return;
    const timer = setTimeout(() => {
      api("/story/visual-review", { method: "POST", body: JSON.stringify({ config, block_id: block.block_id }), signal: controller.signal })
        .then(value => { if (token === revision.current) setState(value.block); })
        .catch(failure => { if (failure.name !== "AbortError" && token === revision.current) setError(failure.message); });
    }, 250);
    return () => { clearTimeout(timer); controller.abort(); };
  }, [fingerprint, block.block_id]);
  const confirm = async () => {
    const token = ++revision.current, base = fingerprint; setBusy(true); setError("");
    try {
      const value = await post("/story/visual-review", { config, block_id: block.block_id, confirm: true });
      if (token === revision.current && binding.current === base) onChange({ visual_review: value.binding });
    } catch (failure) { if (token === revision.current && binding.current === base) setError((failure as Error).message); }
    finally { if (token === revision.current) setBusy(false); }
  };
  if (!block.visual_review) return null;
  return <div data-testid={`visual-review-${block.block_id}`} className={state?.status === "requires_review" || error ? "notice error" : "notice"}>
    {error ? <p role="alert">{error}</p> : <p>{state?.reason || state?.error || "Проверяем актуальность сохранённых материалов…"}</p>}
    {state?.status === "requires_review" && <>
      <p>Сравните новый текст с показанными исходными картинкой и клипом. Если они подходят, подтвердите повторное использование. Иначе измените картинку/клип или промпт и запланируйте новую версию.</p>
      <button type="button" disabled={busy} onClick={confirm}>Я проверил: материалы подходят тексту блока</button>
    </>}
    {state?.status === "user_confirmed" && <p>Ручное подтверждение сохранено для этой версии текста и этих файлов.</p>}
    <p className="microcopy">Проверка человеком; смысловая AI-оценка не выполнялась. API-генерация и оплата этой кнопкой не запускаются. Новый автоматический перевод оценивается отдельно.</p>
  </div>;
}
