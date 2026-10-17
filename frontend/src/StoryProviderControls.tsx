import type { Config } from "./api";
import { Field, NumberField, Select, Toggle } from "./StudioTools";
import { GeminiProjectPolicy } from "./GeminiProjectPolicy";

export function StoryProviderControls({ config: c, change }: { config: Config; change: (value: Config) => void; projectLimits?: Config }) {
  const g = c.gemini || {};
  const update = (value: Config) => change({ gemini: { ...g, ...value } });
  if (c.text_provider === "openai") {
    const value = c.openai_text || {};
    const set = (patch: Config) => change({ openai_text: { ...value, ...patch } });
    return <>
      <Field label="Точная модель OpenAI"><input value={value.model || ""} onChange={e => set({ model: e.target.value })} placeholder="ID доступной вашему API-проекту текстовой модели" /></Field>
      <Field label="Переменная ключа OpenAI"><input value={value.key_env || "OPENAI_API_KEY"} onChange={e => set({ key_env: e.target.value })} /></Field>
      <NumberField label="Резерв на текстовый вызов, USD" value={value.reservation_usd_per_call ?? .2} min={.001} max={100} step={.01} onChange={v => set({ reservation_usd_per_call: v })} />
      <NumberField label="Максимум выходных токенов OpenAI" value={value.max_output_tokens ?? 8192} min={128} max={32768} onChange={v => set({ max_output_tokens: v })} />
      <p className="microcopy">Прямой OpenAI API. Резерв ограничивает запросы отдельно от изображений и голоса; подписка ChatGPT не оплачивает API.</p>
    </>;
  }
  if (c.text_provider !== "gemini") return null;
  return <>
    <Field label="Профиль ключа Gemini"><input value={g.profile_id || "default"} onChange={e => update({ profile_id: e.target.value, tier_confirmed_at: "" })} /></Field>
    <Field label="Переменная выбранного ключа"><input value={g.key_env || "GEMINI_API_KEY"} onChange={e => update({ key_env: e.target.value, tier_confirmed_at: "" })} /></Field>
    <Field label="Google project ID" hint="Один Google-проект использует общую очередь всех его ключей и каналов."><input aria-label="Google project ID" value={g.project_id || ""} onChange={e => update({ project_id: e.target.value, billing_tier: "unknown", tier_confirmed_at: "" })} /></Field>
    <Field label="Точная модель Gemini"><input value={g.model || ""} onChange={e => update({ model: e.target.value, model_free_tier_confirmed: false, price_confirmed_at: "", count_tokens_price_confirmed_at: "", thinking_budget: null })} placeholder="Проверенный ID из каталога Google" /></Field>
    <Select label="Оплата текста" value={g.spend_policy || "free_only"} options={[["free_only", "Только бесплатно"], ["free_first", "Сначала бесплатно"], ["paid_allowed", "Платные разрешены в бюджете"]]} onChange={v => update({ spend_policy: v })} />
    <Select label="Тариф выбранного Google-проекта" value={g.billing_tier || "unknown"} options={[["unknown", "Не проверен · запросы заблокированы"], ["free", "Free Tier"], ["paid", "Paid Tier"]]} onChange={v => update({ billing_tier: v, tier_confirmed_at: "" })} />
    <p className="microcopy"><a href="https://aistudio.google.com/" target="_blank" rel="noreferrer">Свой ключ и тариф проекта в AI Studio</a> · <a href="https://ai.google.dev/gemini-api/docs/pricing" target="_blank" rel="noreferrer">Официальный прайс моделей</a>. Наличие ключа не подтверждает тариф.</p>
    <Toggle label="Я сверил тариф именно этого проекта в AI Studio" value={!!g.tier_confirmed_at} onChange={v => update({ tier_confirmed_at: v ? new Date().toISOString() : "", tier_source: "https://aistudio.google.com/" })} />
    <Toggle label="Я сверил текущий тариф этой текстовой модели" value={!!g.price_confirmed_at} onChange={v => update({ price_confirmed_at: v ? new Date().toISOString() : "", price_source: "https://ai.google.dev/gemini-api/docs/pricing", model_free_tier_confirmed: v && g.billing_tier === "free" })} />
    {g.billing_tier === "paid" && <>
      <NumberField label="Вход, USD за миллион токенов" value={g.input_usd_per_million ?? 0} min={0} step={.01} onChange={v => update({ input_usd_per_million: v })} />
      <NumberField label="Выход, USD за миллион токенов" value={g.output_usd_per_million ?? 0} min={0} step={.01} onChange={v => update({ output_usd_per_million: v })} />
      <NumberField label="Предел входных токенов для проверенных ставок" value={g.input_token_limit ?? 0} min={1} max={1048576} onChange={v => update({ input_token_limit: v })} />
      <NumberField label="Предел thinking tokens" value={g.thinking_budget ?? -1} min={0} max={32768} onChange={v => update({ thinking_budget: v })} />
      <p className="microcopy">Платный текст: поддержаны документированные пределы Gemini 2.5 Flash (0–24576) и Pro (128–32768). Неуказанный предел останавливает отправку. Вход проверяется по полному запросу через CountTokens, выход включает candidate и thinking. Обе ставки должны покрывать весь выбранный входной диапазон.</p>
      <NumberField label="Консервативный резерв CountTokens, USD" value={g.count_tokens_reservation_usd ?? 0} min={0} max={100} step={.001} onChange={v => update({ count_tokens_reservation_usd: v, count_tokens_price_confirmed_at: "" })} />
      <Toggle label="Я отдельно сверил цену CountTokens для этой модели и проекта" value={!!g.count_tokens_price_confirmed_at} onChange={v => update({ count_tokens_reservation_usd: g.count_tokens_reservation_usd ?? 0, count_tokens_price_confirmed_at: v ? new Date().toISOString() : "", count_tokens_price_source: "https://ai.google.dev/gemini-api/docs/pricing" })} />
      <p className="microcopy">Ноль разрешён только после явной проверки бесплатности. CountTokens проходит общие денежные лимиты и очередь; полученные счётчики не заменяют счёт провайдера.</p>
      {g.spend_policy === "free_first" && <Toggle label="Отдельно разрешаю платный вариант текста в бюджете" value={!!g.paid_fallback_approved} onChange={v => update({ paid_fallback_approved: v })} />}
    </>}
    <Toggle label="Материалы разрешено передавать с учётом условий обработки Google" value={!!g.data_use_accepted} onChange={v => update({ data_use_accepted: v })} hint="Бесплатный сервис может использовать данные для улучшения продуктов; проверьте условия для вашего региона и материала." />
    <div className="fields-row">
      <NumberField label="Локальный предел запросов/мин" value={g.requests_per_minute ?? 5} min={1} max={10000} onChange={v => update({ requests_per_minute: v })} />
      <NumberField label="Одновременные запросы Gemini" value={g.max_parallel ?? 1} min={1} max={16} onChange={v => update({ max_parallel: v })} />
      <NumberField label="Максимум выходных токенов" value={g.max_output_tokens ?? 8192} min={128} max={32768} onChange={v => update({ max_output_tokens: v })} />
    </div>
    <p className="microcopy">Без явной общей политики очередь сохраняет наименьшие использованные пределы. Для изменения общего предела откройте настройки проекта ниже. Увеличение числа в профиле само по себе общую политику не повышает.</p>
    <GeminiProjectPolicy key={g.project_id || ""} projectId={g.project_id || ""} rpm={g.requests_per_minute ?? 5} parallel={g.max_parallel ?? 1} />
    <p className="microcopy">Точный остаток квоты Google неизвестен. При исчерпании квоты стадия сохраняется для повторного запуска; платной подмены нет. Изображения, видео и голос используют свои настройки.</p>
  </>;
}
