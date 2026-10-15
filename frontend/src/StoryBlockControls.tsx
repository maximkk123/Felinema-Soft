import { useEffect, useState } from "react";
import { api } from "./api";
import type { Asset, Config, Job } from "./api";
import { Field, NumberField, Section, Select } from "./StudioTools";
import { StoryImageVariants } from "./StoryImageVariants";
import { isStoryJob } from "./storyJobs";
import { StoryVisualReview } from "./StoryVisualReview";

const motionLabels: Record<string, string> = {
  local_motion_observed: "Измерено движение внутри кадра; художественная проверка отдельно",
  procedural_demo: "Процедурное демо",
  explicit_camera: "Движение камеры",
  rejected: "Движение не прошло проверку",
  pending: "Проверка движения ожидается",
};
const money = (value: number) => `$${Number(value || 0).toFixed(4)}`;

function SceneEvidence({ scene }: { scene: Config }) {
  return <div className="story-scene-evidence">
    {scene.image?.url && <a href={scene.image.url} target="_blank" rel="noreferrer"><img src={scene.image.url} alt={`Исходная картинка: ${scene.heading || scene.block_id}`} loading="lazy" /></a>}
    {scene.clips?.map((clip: Config, index: number) => <video key={clip.sha256 || index} src={clip.url} controls preload="metadata" aria-label={`Клип ${index + 1}: ${scene.heading || scene.block_id}`} />)}
    {scene.voice?.url && <audio src={scene.voice.url} controls preload="metadata" aria-label={`Полная озвучка: ${scene.heading || scene.block_id}`} />}
    <p className="microcopy">
      {scene.duration != null ? `${Number(scene.duration).toFixed(2)} сек. полной озвучки` : "Длительность ещё не измерена"}
      {scene.image?.width ? ` · картинка ${scene.image.width} × ${scene.image.height}` : ""}
      {` · ${scene.status === "rendered" ? "Сцена собрана" : "Подготовка сцены"}`}
    </p>
    <p className="microcopy">{scene.requested_motion_mode === "asset" ? "Импортированный клип; AI-оживление не подтверждено" : motionLabels[scene.motion_validation_status] || (scene.requested_motion_mode === "camera" ? "Движение камеры" : "Результат движения ещё не проверен")}</p>
    {["new_material_unreviewed", "retained_material_unreviewed"].includes(scene.visual_review_saved?.status) && <p role="alert" className="notice error">{scene.visual_review_saved.reason}</p>}
    {scene.visual_review_saved?.status === "user_confirmed" && <p className="microcopy">Сохранённый результат: соответствие текста этим исходным файлам подтверждено человеком. Смысловая AI-оценка не выполнялась.</p>}
    {scene.clips?.filter((clip: Config) => clip.motion_check?.reason).map((clip: Config, index: number) => <p key={index} className="notice error">{clip.motion_check.reason}</p>)}
    {!!scene.visual_references?.length && <p className="microcopy">Референсы: {scene.visual_references.map((ref: Config) => `${({ style: "стиль", character: "персонаж", location: "локация", object: "предмет", composition: "композиция" } as Record<string, string>)[ref.role] || ref.role} — ${ref.label || ref.asset_id} (версия ${ref.version || 1})`).join("; ")}</p>}
    <p className="microcopy">{(scene.cost?.operation_count || scene.cost?.batch_reserved_usd) ? `По журналу задания: подтверждено ${money(scene.cost.confirmed_usd)}, неподтверждённый резерв ${money(scene.cost.unconfirmed_reserved_usd)}` : "Новых записей платного API для этой сцены в задании нет. Ранее оплаченный кэш учитывается в исходном задании."}</p>
  </div>;
}

export function StoryBlockControls({ config: c, change, assets = [], job, onError }: {
  config: Config; change: (patch: Config) => void; assets?: Asset[]; job?: Job; onError?: (message: string) => void;
}) {
  const [report, setReport] = useState<Config | null>(null);
  const [loadError, setLoadError] = useState("");
  const [selectedAssets, setSelectedAssets] = useState<Asset[]>([]);
  useEffect(() => {
    setLoadError("");
    if (!isStoryJob(job)) { setReport(null); return; }
    setReport(previous => previous?.job_id === job.id ? previous : null);
    const controller = new AbortController();
    api(`/story/jobs/${encodeURIComponent(job.id)}/scenes`, { signal: controller.signal })
      .then(setReport)
      .catch(error => { if (error.name !== "AbortError") setLoadError(error.message); });
    return () => controller.abort();
  }, [job?.id, job?.updated, job?.status]);
  const blocks: Config[] = c.story_blocks || [];
  const save = (next: Config[], provenance: Config = {}) => change({ story_blocks: next, generation_count: next.length || c.generation_count,
    paid_generation_approved: false,
    ...(c.animated_scene_count != null ? { animated_scene_count: Math.min(c.animated_scene_count, next.length || c.generation_count) } : {}),
    ...(next.length ? { script_text: next.map(b => b.text).join("\n\n"), input_mode: "script", adapt_script: false } : {}), ...provenance });
  const update = (index: number, patch: Config) => save(blocks.map((b, n) => {
    if (n !== index) return b;
    const previous = report?.authored_blocks?.find((saved: Config) => saved.block_id === b.block_id)?.visual_review;
    return { ...b, ...(!b.visual_review && previous ? { visual_review: previous } : {}), ...patch };
  }), "text" in patch ? { script_source: "user" } : {});
  const scenes: Config[] = report?.scenes || [];
  const matching = (blockId: string) => scenes.find(scene => scene.block_id === blockId);
  const availableAssets = [...new Map([...assets, ...selectedAssets].map(asset => [asset.id, asset])).values()];
  const images = availableAssets.filter(asset => asset.category === "image" || asset.metadata.type === "image");
  const videos = assets.filter(asset => asset.category === "video" || asset.metadata.type === "video");
  return <Section title="Сюжетные блоки и ручная раскадровка" open={false}>
    <p className="microcopy">Карточки показывают сохранённые материалы выбранного задания. Правки сохраняются в проекте; результат обновится после нового запуска. Текст, картинка и клип имеют отдельный кэш.</p>
    {loadError && <p role="alert" className="notice error">{loadError}</p>}
    {report?.error && <p role="alert" className="notice error">Последнее задание остановлено: {report.error}. Готовые материалы сохранены.</p>}
    {!!scenes.length && <>
      <p className="microcopy" data-story-job-id={report?.job_id} data-story-job-status={report?.job_status}>Состояние сохранённого задания: {report?.job_status === "completed" ? "готово" : report?.job_status === "failed" ? "остановлено с ошибкой" : report?.job_status === "running" ? "выполняется" : report?.job_status}.</p>
      <p className="microcopy">{report?.cost_scope}</p>
      <button type="button" onClick={() => save(report!.authored_blocks)}>Взять сцены результата для редактирования</button>
      {!blocks.length && scenes.map(scene => <article key={scene.block_id} className="story-scene-card" aria-label={`Готовая сцена ${scene.heading || scene.block_id}`}>
        <strong>{scene.heading || scene.block_id}</strong>
        <SceneEvidence scene={scene} />
        <p>{scene.narration}</p>
      </article>)}
    </>}
    <button type="button" disabled={!c.script_text?.trim()} onClick={() => {
      const paragraphs = c.script_text.split(/\n\s*\n/).map((s: string) => s.trim()).filter(Boolean);
      if (paragraphs.length > 200) { onError?.("Раскадровка поддерживает до 200 сюжетных блоков. Объедините соседние абзацы."); return; }
      save(paragraphs.map((text: string, n: number) => ({ block_id: `block-${n + 1}`, heading: `Блок ${n + 1}`, text,
        visual_prompt: "", motion_prompt: "", target_duration_seconds: null,
        image_seed: (c.seed || 0) + n, motion_seed: (c.seed || 0) + n * 1000 })));
    }}>Разметить текущие абзацы как блоки</button>
    {blocks.map((block, index) => {
      const scene = matching(block.block_id);
      const savedBlock = report?.authored_blocks?.find((saved: Config) => saved.block_id === block.block_id);
      return <details key={block.block_id} className="story-scene-card" open={blocks.length < 3}>
        <summary>{index + 1}. {block.heading || block.block_id}</summary>
        {scene && <><SceneEvidence scene={scene} />{block.text !== (savedBlock?.text ?? scene.narration) && <p className="microcopy">Текст изменён. Показанные озвучка и видео относятся к предыдущей версии.</p>}</>}
        <Field label={`Название блока ${index + 1}`}><input value={block.heading || ""} onChange={e => update(index, { heading: e.target.value })} /></Field>
        <Field label={`Полный текст блока ${index + 1}`}><textarea value={block.text} onChange={e => update(index, { text: e.target.value })} /></Field>
        <StoryVisualReview config={c} block={block} onChange={patch => update(index, patch)} />
        <Field label={`Кадр блока ${index + 1}`}><textarea value={block.visual_prompt || ""} onChange={e => update(index, { visual_prompt: e.target.value })} /></Field>
        <Field label={`Движение объектов блока ${index + 1}`}><textarea value={block.motion_prompt || ""} onChange={e => update(index, { motion_prompt: e.target.value })} /></Field>
        <NumberField label={`Цель блока ${index + 1}, секунд (0 = по речи)`} value={block.target_duration_seconds || 0} min={0} max={7200} step={.1} onChange={v => update(index, { target_duration_seconds: v || null })} />
        <Select label={`Картинка блока ${index + 1}`} value={block.image_asset_id || ""} options={[["", "По настройкам генерации"], ...images.map(asset => [asset.id, asset.name] as [string, string])]} onChange={id => update(index, { image_asset_id: id || null })} />
        {scene && job && <StoryImageVariants jobId={job.id} jobStatus={job.status} scene={scene}
          disabled={["queued", "running"].includes(job.status) || !savedBlock || block.text !== savedBlock.text || block.visual_prompt !== savedBlock.visual_prompt}
          onSelect={asset => { setSelectedAssets(previous => [...previous.filter(item => item.id !== asset.id), asset]); update(index, { image_asset_id: asset.id }); }} />}
        <Select label={`Клип блока ${index + 1}`} value={block.clip_asset_id || ""} options={[["", "По настройкам движения"], ...videos.map(asset => [asset.id, asset.name] as [string, string])]} onChange={id => update(index, { clip_asset_id: id || null })} />
        {block.clip_asset_id && <p className="microcopy">Выбран ваш готовый клип. Он заменит генерацию движения этой сцены; AI-оживление не подтверждается. Короткий готовый клип повторяется целиком до конца полной озвучки.</p>}
        <p className="microcopy">Версия картинки: {block.image_revision || 0} · версия клипа: {block.motion_revision || 0}. Версия голоса: {block.voice_revision || 0}. Новую версию создаёт обычный запуск «Создать Story» с актуальной сметой и разрешением оплаты. Пересборка из готовых материалов не генерирует отсутствующее.</p>
        <div className="story-scene-actions">
          <button type="button" disabled={!!block.image_asset_id} onClick={() => update(index, { image_revision: (block.image_revision || 0) + 1 })}>Запланировать новую картинку блока {index + 1}</button>
          <button type="button" disabled={!!block.clip_asset_id || c.animation_provider === "camera"} onClick={() => update(index, { motion_revision: (block.motion_revision || 0) + 1 })}>Запланировать новый клип блока {index + 1}</button>
          <button type="button" onClick={() => update(index, { voice_revision: (block.voice_revision || 0) + 1, voice_revision_scope: crypto.randomUUID() })}>Запланировать новую озвучку блока {index + 1}</button>
          <button type="button" disabled={index === 0} onClick={() => { const next = [...blocks]; [next[index - 1], next[index]] = [next[index], next[index - 1]]; save(next); }}>Выше</button>
          <button type="button" disabled={index + 1 === blocks.length} onClick={() => { const next = [...blocks]; [next[index + 1], next[index]] = [next[index], next[index + 1]]; save(next); }}>Ниже</button>
        </div>
      </details>;
    })}
    {c.subtitle_cues != null && <button type="button" onClick={() => change({ subtitle_cues: null })}>Пересчитать тайминги субтитров по озвучке</button>}
    {!!blocks.length && <button type="button" onClick={() => change({ story_blocks: [] })}>Убрать разметку, сохранить полный текст</button>}
  </Section>;
}
