import { useEffect, useRef, useState } from "react";
import { api, post } from "./api";
import type { Config } from "./api";
import { Field, Section, Select, Toggle } from "./StudioTools";

const defaultPolicy = { profile_id: "P6", mode: "manual", allowed_profiles: ["P6"], constraints: { allowed_motion: [], locked_stages: ["text", "image", "animation", "tts"], preserve_i2v_count: true, require_live_access_evidence: false } };
const stageNames: Record<string, string> = { text: "Сценарий", image: "Картинки", animation: "Движение", tts: "Озвучка" };
const motionNames: Record<string, string> = { i2v_all: "I2V всех сцен", mixed: "I2V выбранных сцен и камера", camera: "Только камера", procedural: "Процедурная демонстрация" };
const fieldNames: Record<string, string> = { text_provider: "Сценарист", image_provider: "Источник картинок", animation_provider: "Источник движения", tts_provider: "Озвучка", image_model: "Модель картинок", animation_model: "Модель I2V", animation_resolution: "Исходное разрешение I2V", animation_mode: "Продление клипа", animated_scene_count: "Сцен с I2V", animation_block_ids: "Блоки с I2V", camera: "Камера", clip_seconds: "Длина I2V-клипа", voice: "Голос" };
const money = (quote?: Config) => { const value = quote?.estimated_usd ?? quote?.total; return value === null || value === undefined ? "цена неизвестна" : `$${Number(value).toFixed(4)}`; };
const text = (value: unknown) => value === undefined || value === null ? "—" : typeof value === "object" ? JSON.stringify(value) : String(value);

function Assessment({ value }: { value?: Config }) {
  if (!value) return null;
  return <div className="notice" data-testid="pipeline-assessment">
    <p>{money(value.quote)} · {value.admissible ? "Готов к разрешённой попытке" : "Есть ограничения или непроверенные ресурсы"}</p>
    {[...(value.reasons || []), ...(value.unknowns || [])].map((reason, index) => <p key={index}>{reason}</p>)}
    <details><summary>Исполнители и доказательства доступности</summary>
      {(value.stages || []).map((stage: Config) => <p key={stage.stage}>{stageNames[stage.stage]}: {stage.provider} · {stage.model || "без модели"} · {stage.active ? stage.runtime_ready === true ? "предварительная проверка пройдена" : "готовность не подтверждена" : "используются сохранённые материалы"}. Доступ аккаунта: {stage.account_access_verified ? "подтверждён" : "не проверен"}; качество живой генерации: {stage.live_quality_verified ? "подтверждено" : "не проверено"}.</p>)}
    </details>
  </div>;
}

export function StoryPipelineControls({ config: c, onChange }: { config: Config; onChange: (patch: Config) => void }) {
  const policy = { ...defaultPolicy, ...c.pipeline, constraints: { ...defaultPolicy.constraints, ...c.pipeline?.constraints } };
  const [catalog, setCatalog] = useState<Config[]>([]), [templates, setTemplates] = useState<Config[]>([]);
  const [profile, setProfile] = useState(policy.profile_id), [template, setTemplate] = useState("");
  const [name, setName] = useState("");
  const [pending, setPending] = useState<Config | null>(null), [comparison, setComparison] = useState<Config | null>(null), [durations, setDurations] = useState<Config | null>(null);
  const [busy, setBusy] = useState(""), [error, setError] = useState(""), [message, setMessage] = useState("");
  const fingerprint = JSON.stringify(c), binding = useRef(fingerprint), revision = useRef(0);
  binding.current = fingerprint;
  useEffect(() => { const abort = new AbortController();
    Promise.all([api("/story/pipelines", { signal: abort.signal }), api<Config[]>("/story/pipeline-templates", { signal: abort.signal })])
      .then(([list, saved]) => { setCatalog(list.profiles); setTemplates(saved); })
      .catch(failure => { if (failure.name !== "AbortError") setError(failure.message); });
    return () => abort.abort();
  }, []);
  useEffect(() => { ++revision.current; setPending(null); setComparison(null); setDurations(null); setBusy(""); setError(""); }, [fingerprint]);
  useEffect(() => setProfile(policy.profile_id), [policy.profile_id]);
  const updatePolicy = (patch: Config) => onChange({ pipeline: { ...policy, ...patch, snapshot: null } });
  const updateConstraints = (patch: Config) => updatePolicy({ constraints: { ...policy.constraints, ...patch } });
  const toggle = (items: string[], item: string, enabled: boolean) => enabled ? [...items, item] : items.filter(value => value !== item);
  const invalidate = () => { ++revision.current; setPending(null); setBusy(""); setError(""); };
  const operation = async (kind: string, work: () => Promise<Config>, receive: (value: Config) => void) => {
    const token = ++revision.current, base = fingerprint;
    setBusy(kind); setError(""); setMessage(""); setPending(null);
    try { const value = await work(); if (token === revision.current && base === binding.current) receive(value); }
    catch (failure) { if (token === revision.current && base === binding.current) setError((failure as Error).message); }
    finally { if (token === revision.current) setBusy(""); }
  };
  const propose = () => operation("preview", () => post("/story/pipelines/preview", { config: c, profile_id: profile, probe_runtime: true }), value => setPending({ ...value, base: fingerprint, title: profile }));
  const compare = () => operation("compare", () => post("/story/pipelines/compare", { config: c, profiles: policy.allowed_profiles, probe_runtime: true }), setComparison);
  const resolve = () => operation("resolve", () => post("/story/pipelines/resolve", { config: c }), value => {
    setComparison(value.comparison);
    setPending({ ...value, assessment: value.comparison.candidates.find((item: Config) => item.id === value.comparison.selected_id), base: fingerprint, title: value.comparison.selected_id,
      changes: Object.fromEntries(Object.entries(value.config).filter(([key, value]) => key !== "pipeline" && JSON.stringify(c[key]) !== JSON.stringify(value)).map(([key, value]) => [key, { before: c[key], after: value }])) });
  });
  const prepareTemplate = () => operation("template", async () => {
    const selected = templates.find(item => `${item.id}:${item.version}` === template);
    const loaded = await post(`/story/pipeline-templates/${encodeURIComponent(selected!.id)}/${selected!.version}/apply`, { config: c });
    const assessed = await post("/story/pipelines/preview", { config: loaded.config, profile_id: "P6", probe_runtime: true });
    return { ...assessed, title: `${selected!.name} · v${selected!.version}`, changes: Object.fromEntries(Object.entries(loaded.config).filter(([key, value]) => key !== "pipeline" && JSON.stringify(c[key]) !== JSON.stringify(value)).map(([key, value]) => [key, { before: c[key], after: value }])) };
  }, value => setPending({ ...value, base: fingerprint }));
  const saveTemplate = (nextVersion: boolean) => operation("save", async () => {
    const selected = templates.find(item => `${item.id}:${item.version}` === template);
    const saved = await post("/story/pipeline-templates", { config: c, name: name.trim(), ...(nextVersion && selected ? { template_id: selected.id, expected_version: selected.version } : {}) });
    const all = await api<Config[]>("/story/pipeline-templates"); return { saved, all };
  }, value => { setTemplates(value.all); setTemplate(`${value.saved.id}:${value.saved.version}`); setMessage(`Сохранён шаблон «${value.saved.name}», версия ${value.saved.version}.`); });
  const identifiers: string[] = c.story_blocks?.length ? c.story_blocks.map((block: Config) => block.block_id) : Array.from({ length: c.generation_count || 1 }, (_, i) => `scene-${String(i + 1).padStart(3, "0")}`);
  const selectedBlocks: string[] = c.animation_block_ids || [];
  return <Section title="Конвейер производства · P1–P8" open={false}>
    <div data-testid="story-pipeline-controls">
      <p>Сохранён: <strong>{policy.profile_id}</strong>{policy.template_id ? ` · шаблон v${policy.template_version}` : ""}. Профиль задаёт стадии. Смета и доступность проверяются отдельно.</p>
      <p className="microcopy">Если вручную изменили исполнителей и схема больше не соответствует профилю, примените P6 «Мой конвейер» либо заново выбранный профиль. Несовместимая метка блокирует запуск.</p>
      <Select label="Предложить профиль конвейера" value={profile} options={catalog.map(item => [item.id, `${item.id} · ${item.name}`])} onChange={value => { invalidate(); setProfile(value); }} />
      <p className="microcopy">{catalog.find(item => item.id === profile)?.description}</p>
      <button type="button" disabled={!!busy || !catalog.length} onClick={propose}>Предпросмотр профиля</button>
      <Select label="Выбор конвейера при запуске" value={policy.mode} options={[["manual", "Мои сохранённые стадии"], ["cheapest", "Самый дешёвый из разрешённых"]]} onChange={mode => updatePolicy({ mode })} />
      <p className="microcopy">Автовыбор сравнивает только отмеченные профили в заданных границах и сохраняет результат в задании. Неразрешённая стадия или неизвестная цена блокируют выбор. Разрешение платных операций и лимиты не меняются.</p>
      <details><summary>Допустимые кандидаты и ограничения</summary>
        {catalog.map(item => <Toggle key={item.id} label={`Разрешить ${item.id} · ${item.name}`} value={policy.allowed_profiles.includes(item.id)} onChange={enabled => { const selected = toggle(policy.allowed_profiles, item.id, enabled); if (selected.length) updatePolicy({ allowed_profiles: selected }); }} />)}
        {Object.entries(stageNames).map(([stage, label]) => <Toggle key={stage} label={`Закрепить исполнителя: ${label}`} value={policy.constraints.locked_stages.includes(stage)} onChange={enabled => updateConstraints({ locked_stages: toggle(policy.constraints.locked_stages, stage, enabled) })} />)}
        <p className="microcopy">Если виды движения не отмечены, сохраняется текущий вид.</p>
        {Object.entries(motionNames).map(([motion, label]) => <Toggle key={motion} label={`Допустить: ${label}`} value={policy.constraints.allowed_motion.includes(motion)} onChange={enabled => updateConstraints({ allowed_motion: toggle(policy.constraints.allowed_motion, motion, enabled) })} />)}
        <Toggle label="Сохранить число и ID сцен I2V" value={policy.constraints.preserve_i2v_count} onChange={value => updateConstraints({ preserve_i2v_count: value })} />
        <Toggle label="Требовать доказанный живой доступ аккаунта" value={policy.constraints.require_live_access_evidence} onChange={value => updateConstraints({ require_live_access_evidence: value })} />
        {[["min_image_pixels", "Минимум пикселей картинки"], ["min_animation_pixels", "Минимум пикселей исходного I2V"], ["min_export_pixels", "Минимум пикселей экспорта"]].map(([key, label]) => <Field key={key} label={label} hint="Пусто — сохранять текущий размер. 1920×1080 = 2073600 пикселей."><input type="number" min={1} max={16777216} value={policy.constraints[key] ?? ""} onChange={event => { const value = event.target.valueAsNumber; if (!event.target.value || Number.isFinite(value)) updateConstraints({ [key]: event.target.value ? value : null }); }} /></Field>)}
      </details>
      {policy.profile_id === "P8" && <fieldset><legend>I2V выбранных блоков</legend>
        <p className="microcopy">Оставьте хотя бы один блок с I2V и один с камерой. Для двух сцен выбор другого блока переносит I2V на него. Остальные используют локальную камеру; импортированный клип сохраняет своё происхождение.</p>
        {identifiers.map((id, index) => <Toggle key={id} label={`I2V: ${id} · сцена ${index + 1}`} value={selectedBlocks.includes(id)} onChange={enabled => { const ids = identifiers.length === 2 && enabled ? [id] : toggle(selectedBlocks, id, enabled); if (ids.length > 0 && ids.length < identifiers.length) onChange({ animation_block_ids: ids, animated_scene_count: ids.length, pipeline: { ...policy, snapshot: null } }); }} />)}
      </fieldset>}
      <button type="button" disabled={!!busy} onClick={compare}>Сравнить разрешённые конвейеры</button>
      {policy.mode === "cheapest" && <button type="button" disabled={!!busy} onClick={resolve}>Предложить самый дешёвый допустимый</button>}
      {comparison && <div data-testid="pipeline-comparison"><p>{comparison.selected_id ? `Минимальная допустимая смета: ${comparison.selected_id}` : "Допустимых вариантов среди выбранных нет."}</p>
        {comparison.candidates.map((item: Config) => <details key={item.id}><summary>{item.id} · {money(item.quote)} · {item.admissible ? "допустим" : "ограничен"}</summary><Assessment value={item} />{item.source_quality && <p>Исходные пиксели: картинка {item.source_quality.image_pixels}; I2V {item.source_quality.animation_pixels ?? "нет"}; экспорт {item.source_quality.export_pixels}.</p>}</details>)}
        <p className="microcopy">Минимум только среди перечисленных допустимых вариантов. Время локальной генерации и качество нового видео не подтверждены расчётом.</p>
      </div>}
      <details><summary>Сравнение длительности: 5 / 10 / 20 / 30 минут</summary>
        <button type="button" disabled={!!busy} onClick={() => operation("durations", () => post("/story/pipelines/durations", { config: c, profiles: policy.allowed_profiles }), setDurations)}>Рассчитать 20 и 30 сцен</button>
        <p className="microcopy">Плановая смета нового сценария. Текущий текст и блоки не изменяются; готовность длинного ролика не доказана прогнозом.</p>
        {durations?.scenarios?.map((scenario: Config) => <details key={`${scenario.target_duration_seconds}-${scenario.scene_count}`}><summary>{scenario.target_duration_seconds / 60} мин · {scenario.scene_count} сцен</summary>{scenario.report.candidates.map((candidate: Config) => <p key={candidate.id}>{candidate.id}: {money(candidate.quote)} · {[...(candidate.reasons || []), ...(candidate.unknowns || [])].join("; ") || "по расчёту допустим"}</p>)}</details>)}
      </details>
      <details><summary>Мои шаблоны конвейера</summary>
        <Field label="Название шаблона"><input value={name} maxLength={120} onChange={event => setName(event.target.value)} /></Field>
        <button type="button" disabled={!!busy || !name.trim()} onClick={() => saveTemplate(false)}>Сохранить новый шаблон</button>
        <Select label="Сохранённая версия шаблона" value={template} options={[["", "Выберите версию"], ...templates.map(item => [`${item.id}:${item.version}`, `${item.name} · v${item.version}`] as [string, string])]} onChange={value => { invalidate(); setTemplate(value); }} />
        <button type="button" disabled={!!busy || !template} onClick={prepareTemplate}>Предпросмотр шаблона</button>
        <button type="button" disabled={!!busy || !template || !name.trim()} onClick={() => saveTemplate(true)}>Сохранить следующую версию</button>
        <p className="microcopy">Сохраняются только стадии и параметры производства. Чужие ID блоков, бюджетное разрешение, публикация и расписание не копируются. Применение шаблона переводит профиль в P6.</p>
      </details>
      {pending && <div data-testid="pipeline-proposal" className="notice"><h4>Предложение: {pending.title}</h4>
        {Object.entries(pending.changes || {}).map(([key, raw]) => { const value = raw as Config; return <p key={key} style={{ overflowWrap: "anywhere" }}><strong>{fieldNames[key] || key}</strong>: {text(value.before)} → {text(value.after)}</p>; })}
        {!Object.keys(pending.changes || {}).length && <p>Стадии совпадают. Будет сохранён выбранный профиль.</p>}
        <Assessment value={pending.assessment} />
        <button type="button" disabled={!!busy || pending.base !== fingerprint} onClick={() => { if (pending.base !== binding.current) return; onChange(pending.config); setPending(null); setMessage("Предложение применено к настройкам. Генерация не запускалась."); }}>Применить предложение к настройкам</button>
        <p className="microcopy">Можно сохранить настройки с указанными ограничениями. Запуск проверит ресурсы и разрешения заново.</p>
      </div>}
      {busy && <p role="status">Проверка локальных настроек…</p>}
      {message && <p role="status">{message}</p>}{error && <p role="alert" className="notice error">{error}</p>}
    </div>
  </Section>;
}
