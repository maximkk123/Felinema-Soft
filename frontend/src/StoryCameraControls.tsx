import { useEffect, useRef, useState } from "react";
import { api } from "./api";
import type { Asset, Config, Job } from "./api";
import { NumberField, Select, Toggle } from "./StudioTools";

export function StoryCameraControls({ config: c, change, assets = [], job }: { config: Config; change: (value: Config) => void; assets?: Asset[]; job?: Job }) {
  const [scene, setScene] = useState("all");
  const [point, setPoint] = useState("center_end");
  const [cards, setCards] = useState<Config[]>([]);
  const [analysis, setAnalysis] = useState<Config | null>(null);
  const [available, setAvailable] = useState<Config | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [corner, setCorner] = useState<number[] | null>(null);
  const [resolvedAsset, setResolvedAsset] = useState<Asset | null>(null);
  const version = useRef(0);
  useEffect(() => { const abort = new AbortController(); api("/camera/capabilities", { signal: abort.signal }).then(setAvailable).catch(() => {}); return () => abort.abort(); }, []);
  useEffect(() => {
    setCards([]);
    if (!job || !["story", "faceless"].includes(job.mode)) return;
    const abort = new AbortController();
    api(`/story/jobs/${encodeURIComponent(job.id)}/scenes`, { signal: abort.signal }).then(value => setCards(value.scenes || [])).catch(() => {});
    return () => abort.abort();
  }, [job?.id, job?.updated, job?.status]);
  const camera = (scene === "all" ? c.camera : c.scene_camera?.[scene]) || c.camera || {};
  const update = (patch: Config) => scene === "all" ? change({ camera: { ...camera, ...patch } }) : change({ scene_camera: { ...(c.scene_camera || {}), [scene]: { ...camera, ...patch } } });
  const displayedCamera = analysis?.resolved_camera || camera;
  const start = displayedCamera.center_start || [.5, .5], end = displayedCamera.center_end || [.5, .5];
  const sceneIndex = scene === "all" ? 0 : Math.max(0, (c.story_blocks || []).findIndex((block: Config) => block.block_id === scene), Number(scene.replace("scene-", "")) - 1 || 0);
  const block = c.story_blocks?.[sceneIndex];
  const saved = cards.find(value => value.block_id === (block?.block_id || `scene-${String(sceneIndex + 1).padStart(3, "0")}`)) || (!block ? cards[sceneIndex] : undefined);
  const selectedAssetId = block?.image_asset_id || (c.image_provider === "assets" ? c.image_asset_ids?.[sceneIndex] : undefined);
  const listedAsset = assets.find(asset => asset.id === selectedAssetId);
  useEffect(() => {
    setResolvedAsset(null);
    if (!selectedAssetId || listedAsset) return;
    const abort = new AbortController();
    api<Asset>(`/camera/assets/${encodeURIComponent(selectedAssetId)}`, { signal: abort.signal }).then(setResolvedAsset).catch(() => {});
    return () => abort.abort();
  }, [selectedAssetId, listedAsset?.id]);
  const source = listedAsset || (resolvedAsset?.id === selectedAssetId ? resolvedAsset : undefined);
  const media = selectedAssetId ? source : saved?.image;
  const sourceHash = selectedAssetId ? source?.hash : saved?.image?.sha256;
  const viewHeight = c.orientation === "portrait" ? 200 * 16 / 9 : c.orientation === "square" ? 200 : 200 * 9 / 16;
  const box = (center: number[], zoom: number) => ({ x: Math.max(0, Math.min(200 - 200 / zoom, center[0] * 200 - 100 / zoom)), y: Math.max(0, Math.min(viewHeight - viewHeight / zoom, center[1] * viewHeight - viewHeight / zoom / 2)), width: 200 / zoom, height: viewHeight / zoom });
  const binding = JSON.stringify({ hash: sourceHash, id: selectedAssetId, job: job?.id, block: saved?.block_id, scene, camera, orientation: c.orientation, fit: c.fit, duration: c.target_duration_seconds, blockDuration: block?.target_duration_seconds, actualDuration: saved?.duration, animation: c.animation_provider, count: c.animated_scene_count, animationBlocks: c.animation_block_ids });
  useEffect(() => { ++version.current; setAnalysis(null); setError(""); setBusy(false); setCorner(null); }, [binding]);
  const analyze = async () => {
    const token = ++version.current; setBusy(true); setError("");
    const count = c.animated_scene_count ?? c.generation_count;
    const animated = new Set(c.animation_block_ids ? c.animation_block_ids.map((id: string) => (c.story_blocks?.length ? c.story_blocks.map((item: Config) => item.block_id) : Array.from({ length: c.generation_count || 1 }, (_, n) => `scene-${String(n + 1).padStart(3, "0")}`)).indexOf(id)) : Array.from({ length: count || 0 }, (_, n) => Math.floor(n * c.generation_count / count)));
    try {
      const value = await api("/camera/analyze", { method: "POST", body: JSON.stringify({
        ...(source ? { asset_id: source.id } : { job_id: job?.id, block_id: saved?.block_id }), expected_sha256: sourceHash,
        camera: { ...camera, enabled: true, preset: "auto" }, width: c.orientation === "portrait" ? 900 : 1600, height: viewHeight < 200 ? 900 : 1600, fit: c.fit || "pad",
        duration: saved?.duration || block?.target_duration_seconds || Math.max(1, (c.target_duration_seconds || 10) / (c.generation_count || 1)),
        scene_index: sceneIndex, previous_path: cards[sceneIndex - 1]?.camera,
        is_video: !!block?.clip_asset_id || (c.animation_provider !== "camera" && !!camera.apply_to_animation && animated.has(sceneIndex)),
      }) });
      if (token === version.current) setAnalysis(value);
    } catch (failure) { if (token === version.current) setError((failure as Error).message); }
    finally { if (token === version.current) setBusy(false); }
  };
  return <>
    <Select label="Камера для сцен" value={scene} options={[["all", "Все сцены · общий профиль"], ...Array.from({ length: c.generation_count || 1 }, (_, n) => [c.story_blocks?.[n]?.block_id || `scene-${String(n + 1).padStart(3, "0")}`, `Сцена ${n + 1}`] as [string, string])]} onChange={setScene} />
    <Select label="Движение картинки" value={camera.preset || "auto"} options={[["auto", "Авто · сохранить важные области"], ["zoom_in", "Медленное приближение"], ["zoom_out", "Плавное отдаление"], ["pan_left", "Панорама влево"], ["pan_right", "Панорама вправо"], ["pan_up", "Панорама вверх"], ["pan_down", "Панорама вниз"], ["diagonal", "Диагональное движение"], ["focus", "Приближение к объекту"], ["reveal", "Отъезд к общему плану"], ["static", "Неподвижная картинка"], ["custom", "Своя траектория"]]} onChange={v => update({ preset: v, enabled: true })} />
    {c.animation_provider !== "camera" && <Toggle label="Добавить локальную камеру поверх I2V" value={!!camera.enabled && !!camera.apply_to_animation} onChange={v => update({ enabled: v, apply_to_animation: v })} hint="Существующий I2V-клип переиспользуется; движение объектов остаётся отдельным этапом." />}
    <Select label="Плавность камеры" value={camera.easing || "smooth"} options={[["smooth", "Плавный старт и остановка"], ["linear", "Равномерно"], ["ease_in", "Ускорение"], ["ease_out", "Замедление"]]} onChange={v => update({ easing: v })} />
    <NumberField label="Интенсивность камеры" value={camera.intensity ?? 1} min={0} max={1} step={.05} onChange={v => update({ intensity: v })} />
    <div className="fields-row">
      <NumberField label="Начальный масштаб" value={camera.zoom_start ?? 1} min={1} max={2} step={.01} onChange={v => update({ zoom_start: v, preset: "custom" })} />
      <NumberField label="Конечный масштаб" value={camera.zoom_end ?? 1.12} min={1} max={2} step={.01} onChange={v => update({ zoom_end: v, preset: "custom" })} />
    </div>
    <Select label="Редактируемая рамка" value={point} options={[["center_start", "Начало"], ["center_end", "Конец"], ["protected", "Защитить область · два угла"]]} onChange={value => { setPoint(value); setCorner(null); }} />
    <svg viewBox={`0 0 200 ${viewHeight}`} role="img" aria-label="Редактор траектории камеры: нажмите, чтобы выбрать центр кадра" data-testid="camera-composition-preview" style={{ width: "100%", maxHeight: 380, background: "#202737", cursor: "crosshair", borderRadius: 8 }} onClick={e => {
      const rect = e.currentTarget.getBoundingClientRect();
      const scale = Math.min(rect.width / 200, rect.height / viewHeight);
      const offsetX = (rect.width - 200 * scale) / 2, offsetY = (rect.height - viewHeight * scale) / 2;
      const selected = [Math.max(0, Math.min(1, (e.clientX - rect.left - offsetX) / (200 * scale))), Math.max(0, Math.min(1, (e.clientY - rect.top - offsetY) / (viewHeight * scale)))];
      if (point === "protected") {
        if (!corner) setCorner(selected);
        else {
          const region = [Math.min(corner[0], selected[0]), Math.min(corner[1], selected[1]), Math.max(corner[0], selected[0]), Math.max(corner[1], selected[1])];
          if (region[2] - region[0] > .005 && region[3] - region[1] > .005) update({ protected_regions: [...(camera.protected_regions || []).slice(0, 29), region] });
          setCorner(null);
        }
      } else update({ [point]: selected, preset: "custom", enabled: true });
    }}>
      {media?.url && <image href={media.url} x="0" y="0" width="200" height={viewHeight} preserveAspectRatio={c.fit === "crop" ? "xMidYMid slice" : "xMidYMid meet"} />}
      <rect {...box(start, displayedCamera.zoom_start || 1)} fill="none" stroke="#65d9ad" strokeWidth="1" />
      <rect {...box(end, displayedCamera.zoom_end || 1.12)} fill="none" stroke="#f3b755" strokeWidth="1" />
      <line x1={start[0] * 200} y1={start[1] * viewHeight} x2={end[0] * 200} y2={end[1] * viewHeight} stroke="#b99aff" strokeWidth="2" />
      <circle cx={start[0] * 200} cy={start[1] * viewHeight} r="4" fill="#65d9ad" /><circle cx={end[0] * 200} cy={end[1] * viewHeight} r="4" fill="#f3b755" />
      {(analysis?.regions || []).map((r: Config, i: number) => <rect key={`auto-${i}`} x={r.bbox[0] * 200} y={r.bbox[1] * viewHeight} width={(r.bbox[2] - r.bbox[0]) * 200} height={(r.bbox[3] - r.bbox[1]) * viewHeight} fill="none" stroke="#ff9c68" strokeWidth="1" strokeDasharray="3 2"><title>{r.kind} · {r.confidence}</title></rect>)}
      {(camera.protected_regions || []).map((r: number[], i: number) => <rect key={`manual-${i}`} x={r[0] * 200} y={r[1] * viewHeight} width={(r[2] - r[0]) * 200} height={(r[3] - r[1]) * viewHeight} fill="none" stroke="#66e3ed" strokeWidth="1.5" />)}
      {corner && <circle cx={corner[0] * 200} cy={corner[1] * viewHeight} r="3" fill="#66e3ed" />}
    </svg>
    <p className="microcopy">Зелёный — начало, жёлтый — конец; пунктир — найденные области, голубой — ручная защита.</p>
    {!!camera.protected_regions?.length && <button type="button" onClick={() => update({ protected_regions: [] })}>Очистить ручные защищённые области</button>}
    <button type="button" disabled={busy || !sourceHash || (camera.preset && camera.preset !== "auto")} onClick={analyze}>{busy ? "Локальный анализ…" : "Проверить композицию · $0 API"}</button>
    {camera.preset && camera.preset !== "auto" && <p className="microcopy">Для локального предложения траектории выберите движение «Авто». Ручная траектория сохраняется до вашего выбора.</p>}
    {!sourceHash && <p className="microcopy">Выберите изображение блока или откройте сохранённый результат для анализа реального кадра.</p>}
    {available && <p className="microcopy">CPU: лица {available.face.available ? "Haar" : "не доступны"}; OCR {available.ocr.available ? "English" : "не доступен"}. Стилизованные лица и другие письменности могут быть пропущены. Классы объектов не распознаются.</p>}
    {error && <p role="alert" className="notice error">{error}</p>}
    {analysis && <div data-testid="camera-composition-result" className={analysis.fit_blocked ? "notice error" : "notice"}>
      <p>{analysis.reason}</p><p>{analysis.status === "motion" ? `Выбран путь: ${analysis.choice}` : "Полный неподвижный кадр"}{analysis.analysis?.cache_hit ? " · сохранённый анализ" : ""}</p>
    </div>}
    <div className="fields-row">
      <NumberField label="Пауза в начале, доля сцены" value={camera.hold_start ?? 0} min={0} max={.45} step={.05} onChange={v => update({ hold_start: v })} />
      <NumberField label="Пауза в конце, доля сцены" value={camera.hold_end ?? 0} min={0} max={.45} step={.05} onChange={v => update({ hold_end: v })} />
    </div>
    {scene !== "all" && <button type="button" onClick={() => { const next = { ...(c.scene_camera || {}) }; delete next[scene]; change({ scene_camera: next }); }}>Вернуть общий профиль сцены</button>}
    <p className="microcopy">Траектория рассчитана на всю сцену. Авто использует локальные области внимания и учитывает предыдущий план; при неопределённости сохраняет полный кадр. Анализ отдельной картинки не подтверждает безопасность обрезки движущегося видео. Субтитры сохраняют положение в готовом кадре. Камера не создаёт новых деталей или движения предметов.</p>
  </>;
}
