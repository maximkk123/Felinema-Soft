import { useEffect, useRef, useState } from "react";
import { api, post, put, type Config } from "./api";
import { Field, NumberField, Select } from "./StudioTools";
import { BrandArtControls, BrandKitPreview } from "./BrandArtControls";
import { LocalImageControls } from "./LocalImageControls";
import { OpenAIImageControls } from "./OpenAIImageControls";

const steps: Record<string, string> = { draft: "Проект оформления", brand_ready: "Файлы подготовлены", awaiting_youtube_creation: "Ожидает официального шага YouTube", awaiting_oauth: "Ожидает OAuth", connected: "Подключён проверенный канал", branding_applied: "Поддерживаемые поля подтверждены", configured: "Настроен" };
const formats: [string, string][] = [["story", "Story"], ["faceless", "Faceless"], ["edits", "Edits"], ["autocut", "AutoCut"], ["general", "General"]];
function cleanDocument(value: Config): Config {
  const result = { ...value };
  for (const field of ["first_topics", "restrictions", "keywords"]) {
    if (Array.isArray(result[field])) result[field] = result[field].map((text: string) => text.trim()).filter(Boolean);
  }
  return result;
}
export function BrandProjects({ onOpenChannel, onClose }: { onOpenChannel: (id: string, section?: "publishing" | "history") => Promise<void>; onClose: () => void }) {
  const [projects, setProjects] = useState<Config[]>([]);
  const [record, setRecord] = useState<Config | null>(null);
  const [document, setDocument] = useState<Config>({});
  const [quote, setQuote] = useState<Config | null>(null);
  const [batches, setBatches] = useState<Config[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [dirty, setDirty] = useState(false);
  const [requestId, setRequestId] = useState("");
  const [referenceHash, setReferenceHash] = useState<string | undefined>();
  useEffect(() => { let live = true; setReferenceHash(undefined); if (document.art?.background_asset_id) void api<Config[]>("/assets").then(values => { if (live) setReferenceHash(values.find(value => value.id === document.art.background_asset_id)?.hash); }); return () => { live = false; }; }, [document.art?.background_asset_id]);
  const alive = useRef(true);
  useEffect(() => { alive.current = true; void api<Config>("/autotube/onboarding-projects").then(value => { if (alive.current) setProjects(value.projects); }).catch(e => { if (alive.current) setError(e.message); }); return () => { alive.current = false; }; }, []);
  const refreshList = async () => { const value = await api<Config>("/autotube/onboarding-projects"); if (alive.current) setProjects(value.projects); };
  const accept = (value: Config) => { if (!alive.current) return; setRecord(value); setDocument(value.document); setDirty(false); };
  const change = (patch: Config) => { setDocument(value => ({ ...value, ...patch })); setDirty(true); setQuote(null); setRequestId(""); };
  const run = async (action: () => Promise<void>) => { setBusy(true); setError(""); try { await action(); } catch (e) { if (alive.current) setError((e as Error).message); } finally { if (alive.current) setBusy(false); } };
  const load = async (id: string) => { const value = await api<Config>(`/autotube/onboarding-projects/${id}`); const history = await api<Config>(`/autotube/onboarding-projects/${id}/generations`); if (!alive.current) return; accept(value); setBatches(history.batches); setQuote(null); setRequestId(""); };
  const save = async () => { if (!record) throw new Error("Сначала создайте проект."); if (!dirty) return record; const value = await put(`/autotube/onboarding-projects/${record.id}`, { document: cleanDocument(document), expected_revision: record.revision }); accept(value); await refreshList(); return value; };
  const generate = async (id?: string) => {
    if (!record) return;
    const saved = await save();
    const current = quote || await post(`/autotube/onboarding-projects/${record.id}/generation-quote`, { probe_runtime: true });
    if (!current) throw new Error("Смета недоступна.");
    if (alive.current) setQuote(current);
    const request = id || requestId || crypto.randomUUID(); setRequestId(request);
    await post(`/autotube/onboarding-projects/${record.id}/generations`, { request_id: request, expected_revision: saved.revision, expected_quote: current.input_sha256 });
    const history = await api<Config>(`/autotube/onboarding-projects/${record.id}/generations`); if (alive.current) { setBatches(history.batches); setRequestId(""); }
  };
  const generator: Config = document.generator || {};
  const starterStory: Config = document.starter_production?.story || {};
  return <section className="brand-projects" data-testid="brand-projects" aria-labelledby="brand-projects-title" tabIndex={0}>
    <header className="channel-page-header"><div><span className="eyebrow">ПРОЕКТЫ КАНАЛОВ</span><h2 id="brand-projects-title">Идея, оформление и первый план</h2><p>Черновики не занимают лимит 100 подключённых YouTube-каналов. Шаблоны работают без API.</p></div><button className="button subtle" disabled={busy} onClick={() => run(async () => { if (record && dirty) await save(); onClose(); })}>К профилям каналов</button></header>
    <div className="inline-actions"><button className="button primary" disabled={busy} onClick={() => run(async () => { if (record && dirty) await save(); accept(await post("/autotube/onboarding-projects", {})); setRequestId(""); setBatches([]); setQuote(null); await refreshList(); })}>Новый независимый проект</button>
      <Select label="Сохранённый проект оформления" value={record?.id || ""} options={[["", "Выберите проект"], ...projects.map(value => [value.id, `${value.document.name} · v${value.revision}`] as [string, string])]} onChange={value => { if (value && !busy) void run(async () => { if (record && dirty) await save(); await load(value); }); }} /></div>
    {record && <fieldset disabled={busy} className="brand-project-editor">
      <p className="notice">{steps[record.state] || record.state} · версия {record.revision}{dirty ? " · есть несохранённые изменения" : ""}. YouTube-канал ещё не считается созданным по наличию этих файлов.</p>
      <div className="channel-two-columns"><section className="channel-card">
        <h3>Направление и варианты</h3>
        <Field label="Идея канала · необязательно"><textarea value={document.idea || ""} onChange={e => change({ idea: e.target.value })} /></Field>
        <Field label="Ниша · можно оставить пустой"><input value={document.niche || ""} onChange={e => change({ niche: e.target.value })} /></Field>
        <Field label="Аудитория проекта"><input value={document.audience || ""} onChange={e => change({ audience: e.target.value })} /></Field>
        <Field label="Настроение проекта"><input value={document.mood || ""} onChange={e => change({ mood: e.target.value })} /></Field>
        <Field label="Язык проекта"><input value={document.language || "ru"} onChange={e => change({ language: e.target.value })} /></Field>
        <Select label="Будущий формат" value={document.format || "story"} options={formats} onChange={value => change({ format: value })} />
        <Field label="Ограничения проекта · по одному на строку"><textarea value={(document.restrictions || []).join("\n")} onChange={e => change({ restrictions: e.target.value.split("\n") })} /></Field>
        <button className="button subtle" onClick={() => run(async () => { const value = await post("/autotube/onboarding-projects/propose", { document: cleanDocument(document) }); if (alive.current) change(value.document); })}>Предложить названия и первые темы · $0 API</button>
        <p className="microcopy">Готовый локальный текстовый шаблон: одинаковые исходные данные дают те же названия и темы. Для анализа по данным YouTube откройте «Настроить и проверить контент», затем «Ниша и контент» в профиле канала. Здесь спрос и доступность имени не проверяются.</p>
        {!!document.name_options?.length && <Select label="Варианты названия" value={document.name_options.includes(document.name) ? document.name : ""} options={[["", "Собственное название"], ...document.name_options.map((name: string) => [name, name] as [string, string])]} onChange={value => { if (value) change({ name: value }); }} />}
        <Field label="Название проекта канала"><input value={document.name || ""} maxLength={100} onChange={e => change({ name: e.target.value })} /></Field>
        {!!document.handle_options?.length && <Select label="Варианты handle" value={document.handle_options.includes(document.desired_handle) ? document.desired_handle : ""} options={[["", "Собственный handle"], ...document.handle_options.map((name: string) => [name, name] as [string, string])]} onChange={value => { if (value) change({ desired_handle: value }); }} />}
        <Field label="Желаемый handle проекта" hint="Доступность подтверждает YouTube."><input value={document.desired_handle || ""} onChange={e => change({ desired_handle: e.target.value })} /></Field>
        <Field label="Описание проекта канала"><textarea rows={4} value={document.description || ""} onChange={e => change({ description: e.target.value })} /></Field>
        <Field label="Краткая тема проекта"><input value={document.summary || ""} onChange={e => change({ summary: e.target.value })} /></Field>
        <Field label="Ключевые слова проекта"><input value={(document.keywords || []).join(", ")} onChange={e => change({ keywords: e.target.value.split(",").map(value => value.trim()) })} /></Field>
      </section><section className="channel-card">
        <h3>Первый план работы</h3>
        <Field label="Темы первых выпусков · по одной на строку"><textarea rows={5} value={(document.first_topics || []).join("\n")} onChange={e => change({ first_topics: e.target.value.split("\n") })} /></Field>
        <Field label="Концепция трейлера · необязательно"><textarea value={document.trailer_concept || ""} onChange={e => change({ trailer_concept: e.target.value })} /></Field><p className="microcopy">Это текстовый план. Генерация трейлера не запускается и требует отдельной сметы выпуска.</p>
        <Select label="Будущий режим проекта" value={document.operating_mode || "manual"} options={[["manual", "Ручная работа"], ["autotube", "AutoTube после отдельного включения"]]} onChange={value => change({ operating_mode: value })} />
        <Field label="Часовой пояс проекта"><input value={document.timezone || "Europe/Minsk"} onChange={e => change({ timezone: e.target.value })} /></Field>
        {(document.schedule || []).map((rule: Config, index: number) => <div className="inline-actions" key={index}>
          <Select label={`День выпуска ${index + 1}`} value={String(rule.weekday)} options={["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"].map((day, n) => [String(n), day])} onChange={value => change({ schedule: document.schedule.map((row: Config, n: number) => n === index ? { ...row, weekday: Number(value) } : row) })} />
          <Field label={`Время выпуска ${index + 1}`}><input type="time" value={rule.time} onChange={e => change({ schedule: document.schedule.map((row: Config, n: number) => n === index ? { ...row, time: e.target.value } : row) })} /></Field>
          {document.schedule.length > 1 && <button className="text-button" onClick={() => change({ schedule: document.schedule.filter((_: Config, n: number) => n !== index) })}>Удалить слот {index + 1}</button>}
        </div>)}
        <button className="text-button" disabled={(document.schedule || []).length >= 28} onClick={() => change({ schedule: [...document.schedule, { weekday: (document.schedule.length + 1) % 7, time: "18:00", kind: "long" }] })}>Добавить время</button>
        <p className="notice">Расписание сохраняется выключенным. Темы, Story, голос, субтитры, API, сеть и пробный выпуск доступны после действия «Настроить и проверить контент» в собственном локальном профиле.</p>
        {!record.channel_id && ["story", "faceless"].includes(document.format) && <details>
          <summary>Исходный сценарий и локальная проба</summary>
          <Field label="Сценарий пробного выпуска проекта"><textarea rows={5} value={starterStory.script_text || ""} onChange={e => change({ starter_production: { ...(document.starter_production || {}), format: document.format, story: { ...starterStory, script_text: e.target.value, input_mode: "script", script_source: "user", adapt_script: false, story_blocks: [] } } })} /></Field>
          <p className="microcopy">Сохранённый текст используется целиком; он не заменяется новым сценарием. Свои API и остальные параметры можно настроить в профиле канала перед сметой.</p>
          <button className="button subtle" disabled={!starterStory.script_text?.trim()} onClick={() => run(async () => {
            const sample = await api<Config>("/story/demo");
            const text = starterStory.script_text;
            const blocks = text.trim().split(/\n\s*\n/).filter(Boolean);
            change({ starter_production: { ...(document.starter_production || {}), format: document.format, mode: "prompt", master_prompt: "", resolution: "480p", story: { ...sample, title: document.name, script_text: text, input_mode: "script", script_source: "user", adapt_script: false, story_blocks: [], generation_count: Math.min(4, Math.max(1, blocks.length)), output_resolution: "480p", duration_mode: "natural", characters: "" } } });
          })}>Выбрать локальную пробу · без API</button>
          <p className="microcopy">Этот выбор задаёт процедурные изображения и движение, локальный голос и экспорт 480p. Это проверка сборки с вашим текстом; качество нейросетевой генерации проверяется отдельно. Настроенный профиль меняется только по этой кнопке.</p>
        </details>}
      </section></div>
      <section className="channel-card"><BrandArtControls key={record.id} branding={document.branding || {}} art={document.art || {}} onChange={change} /></section>
      <div className="inline-actions"><button className="button subtle" onClick={() => run(async () => { await save(); })}>Сохранить черновик оформления</button><button className="button primary" onClick={() => run(async () => { const value = await save(); accept(await post(`/autotube/onboarding-projects/${value.id}/prepare`, { expected_revision: value.revision })); await refreshList(); })}>Подготовить файлы шаблона · $0 API</button></div>
      {record.kit && <>{(dirty || !record.kit_current) && <p className="notice">Показаны сохранённые файлы предыдущих настроек. Подготовьте новую версию после изменений.</p>}<BrandKitPreview kit={record.kit} /></>}
      <details className="channel-card"><summary>Локальная модель, API или гибридный фон</summary>
        <p>Генерируется только фон; название и слоган накладываются локально. Плата относится к настройке бренда, не к каждому выпуску.</p>
        <Select label="Способ подготовки фона" value={generator.mode || "template"} options={[["template", "Готовый шаблон · $0 API"], ["local", "Локальная обученная модель"], ["api", "API-фон + локальная типографика"], ["hybrid", "Своё изображение + AI + локальная типографика"]]} onChange={value => change({ generator: { ...generator, mode: value } })} />
        {generator.mode !== "template" && <>
          <Field label="Промпт фона"><textarea value={generator.prompt || ""} onChange={e => change({ generator: { ...generator, prompt: e.target.value } })} /></Field>
          {generator.mode !== "local" && <><Select label="API фонового изображения" value={generator.provider || "fal"} options={[["fal", "fal"], ["openai", "OpenAI Images"]]} onChange={value => change({ generator: { ...generator, provider: value } })} />
            {generator.provider !== "openai" ? <Select label="Модель фона fal" value={generator.image_model || "fal-ai/flux/schnell"} options={[["fal-ai/flux/schnell", "FLUX Schnell"], ["fal-ai/nano-banana-pro", "Nano Banana Pro"]]} onChange={value => change({ generator: { ...generator, image_model: value } })} /> : <OpenAIImageControls value={generator.openai_image || {}} story={{ image_size_mode: "custom", image_width: generator.width, image_height: generator.height, generation_count: 1, visual_references: generator.mode === "hybrid" ? [{ asset_id: document.art?.background_asset_id, sha256: referenceHash }] : [] }} onChange={patch => change({ generator: { ...generator, openai_image: { ...generator.openai_image, ...patch } } })} />}</>}
          {generator.mode === "local" && <LocalImageControls config={generator} onChange={patch => change({ generator: { ...generator, ...patch } })} />}
          <div className="form-grid"><NumberField label="Нативная ширина фона" value={generator.width || 1280} min={256} max={2560} onChange={value => change({ generator: { ...generator, width: value } })} /><NumberField label="Нативная высота фона" value={generator.height || 720} min={256} max={2560} onChange={value => change({ generator: { ...generator, height: value } })} /><NumberField label="Число вариантов фона" value={generator.count || 1} min={1} max={4} onChange={value => change({ generator: { ...generator, count: value } })} /><NumberField label="Общий лимит настройки этого бренда, USD" value={generator.setup_budget_usd ?? 2} min={.01} max={1000} step={.1} onChange={value => change({ generator: { ...generator, setup_budget_usd: value } })} /></div>
          <button className="button subtle" onClick={() => run(async () => { const value = await save(); const result = await post(`/autotube/onboarding-projects/${value.id}/generation-quote`, { probe_runtime: true }); if (alive.current) setQuote(result); })}>Рассчитать и проверить фон</button>
          {quote && <div className="notice"><p>{quote.provider} · {quote.model} · {quote.count} вариантов · {quote.total_allowance_usd == null ? "Стоимость неизвестна" : `резерв до $${quote.total_allowance_usd}`}</p><p>Нативный фон {quote.native_width}×{quote.native_height}; экспорт шапки 2560×1440. Это не подтверждает нативную детализацию 4K.</p>{[...(quote.errors || []), ...(quote.warnings || [])].map((text: string, n: number) => <p key={n}>{text}</p>)}{!quote.paid_permission_present && quote.provider !== "local" && <p>Платные операции workspace не разрешены. Включите разрешение в существующих настройках бюджета перед платной генерацией.</p>}<button className="button primary" disabled={!!quote.errors?.length || (quote.provider !== "local" && !quote.paid_permission_present)} onClick={() => run(() => generate())}>Создать указанные варианты фона</button></div>}
        </>}
        <button className="text-button" onClick={() => run(async () => { const history = await api<Config>(`/autotube/onboarding-projects/${record.id}/generations`); if (alive.current) setBatches(history.batches); })}>Обновить сохранённые варианты</button>
        {batches.map(batch => <section className="channel-card" key={batch.request_id}><p>Партия {batch.request_id} · {batch.status} · {batch.quote?.provider}</p>{batch.error && <p className="notice error">{batch.error}</p>}<div className="brand-device-grid">{batch.variants?.map((variant: Config) => <figure key={variant.index}><img src={variant.url} alt={`Сохранённый фон ${variant.index + 1}`} /><figcaption>{variant.provider} · {variant.status}</figcaption><button className="text-button" disabled={variant.status !== "ready"} onClick={() => change({ art: { ...document.art, background_asset_id: variant.asset_id } })}>Выбрать фон {variant.index + 1} без генерации</button></figure>)}</div>{["interrupted", "outcome_unknown", "generating"].includes(batch.status) && <div className="inline-actions"><button className="text-button" onClick={() => run(() => generate(batch.request_id))}>Восстановить эту партию</button><button className="text-button" onClick={() => run(async () => { await post(`/autotube/onboarding-projects/${record.id}/generations/${batch.request_id}/cancel`); await load(record.id); })}>Остановить оставшиеся варианты</button></div>}</section>)}
      </details>
      <section className="channel-card"><h3>Официальный канал и пробный контент</h3><p>Подготовка файлов не создаёт канал на YouTube. Имя, handle и аватар переносятся в официальный интерфейс; OAuth подтвердит точный channelId.</p>
        <div className="inline-actions"><button className="button subtle" onClick={() => run(async () => { const value = await save(); accept(await post(`/autotube/onboarding-projects/${value.id}/step`, { expected_revision: value.revision, step: "awaiting_youtube_creation" })); })}>Сохранить шаг: ожидаю создания YouTube</button><a className="button subtle" href="https://www.youtube.com/channel_switcher" target="_blank" rel="noreferrer">Открыть официальный YouTube</a>
          <button className="button primary" onClick={() => run(async () => { const value = await save(); const result = await post(`/autotube/onboarding-projects/${value.id}/promote`, { expected_revision: value.revision }); if (alive.current) { accept(result.project); await onOpenChannel(result.channel.id); } })}>Настроить и проверить контент</button></div>
        <button className="button subtle" onClick={() => run(async () => { const value = await save(); const result = await post(`/autotube/onboarding-projects/${value.id}/promote`, { expected_revision: value.revision }); if (alive.current) { accept(result.project); await onOpenChannel(result.channel.id, "history"); } })}>Открыть смету и пробный выпуск</button>
        <p className="microcopy">Создаётся только локальный профиль с выключенными производством и публикацией. Отдельный тест можно выполнить до OAuth; регулярная работа включается в планировщике.</p>
      </section>
    </fieldset>}
    {busy && <p role="status">Сохраняем или готовим материалы. Принятый запрос сохраняет свой идентификатор.</p>}
    {busy && requestId && record && <button className="button subtle" onClick={async () => {
      try { await post(`/autotube/onboarding-projects/${record.id}/generations/${requestId}/cancel`); }
      catch (e) { if (alive.current) setError((e as Error).message); }
    }}>Остановить оставшиеся варианты текущей партии</button>}
    {error && <p role="alert" className="notice error">{error}</p>}
  </section>;
}
