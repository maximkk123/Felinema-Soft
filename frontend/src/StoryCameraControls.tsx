import { useState } from "react";
import type { Asset, Config } from "./api";
import { NumberField, Select, Toggle } from "./StudioTools";

export function StoryCameraControls({ config: c, change, assets = [] }: { config: Config; change: (value: Config) => void; assets?: Asset[] }) {
  const [scene, setScene] = useState("all");
  const [point, setPoint] = useState("center_end");
  const camera = (scene === "all" ? c.camera : c.scene_camera?.[scene]) || c.camera || {};
  const update = (patch: Config) => scene === "all" ? change({ camera: { ...camera, ...patch } }) : change({ scene_camera: { ...(c.scene_camera || {}), [scene]: { ...camera, ...patch } } });
  const start = camera.center_start || [.5, .5], end = camera.center_end || [.5, .5];
  const sceneIndex = scene === "all" ? 0 : Math.max(0, (c.story_blocks || []).findIndex((block: Config) => block.block_id === scene), Number(scene.replace("scene-", "")) - 1 || 0);
  const source = assets.find(asset => asset.id === c.image_asset_ids?.[sceneIndex]);
  const box = (center: number[], zoom: number) => ({ x: Math.max(0, Math.min(200 - 200 / zoom, center[0] * 200 - 100 / zoom)), y: Math.max(0, Math.min(112 - 112 / zoom, center[1] * 112 - 56 / zoom)), width: 200 / zoom, height: 112 / zoom });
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
    <Select label="Редактируемая рамка" value={point} options={[["center_start", "Начало"], ["center_end", "Конец"]]} onChange={setPoint} />
    <svg viewBox="0 0 200 112" role="img" aria-label="Редактор траектории камеры: нажмите, чтобы выбрать центр кадра" style={{ width: "100%", background: "#202737", cursor: "crosshair", borderRadius: 8 }} onClick={e => {
      const rect = e.currentTarget.getBoundingClientRect();
      update({ [point]: [Math.max(0, Math.min(1, (e.clientX - rect.left) / rect.width)), Math.max(0, Math.min(1, (e.clientY - rect.top) / rect.height))], preset: "custom", enabled: true });
    }}>
      {source?.url && <image href={source.url} x="0" y="0" width="200" height="112" preserveAspectRatio="xMidYMid meet" />}
      <rect {...box(start, camera.zoom_start || 1)} fill="none" stroke="#65d9ad" strokeWidth="1" />
      <rect {...box(end, camera.zoom_end || 1.12)} fill="none" stroke="#f3b755" strokeWidth="1" />
      <line x1={start[0] * 200} y1={start[1] * 112} x2={end[0] * 200} y2={end[1] * 112} stroke="#b99aff" strokeWidth="2" />
      <circle cx={start[0] * 200} cy={start[1] * 112} r="4" fill="#65d9ad" /><circle cx={end[0] * 200} cy={end[1] * 112} r="4" fill="#f3b755" />
      <text x="8" y="15" fill="white" fontSize="8">Зелёный — начало, жёлтый — конец</text>
    </svg>
    <div className="fields-row">
      <NumberField label="Пауза в начале, доля сцены" value={camera.hold_start ?? 0} min={0} max={.45} step={.05} onChange={v => update({ hold_start: v })} />
      <NumberField label="Пауза в конце, доля сцены" value={camera.hold_end ?? 0} min={0} max={.45} step={.05} onChange={v => update({ hold_end: v })} />
    </div>
    {scene !== "all" && <button type="button" onClick={() => { const next = { ...(c.scene_camera || {}) }; delete next[scene]; change({ scene_camera: next }); }}>Вернуть общий профиль сцены</button>}
    <p className="microcopy">Траектория рассчитана на всю сцену. Субтитры сохраняют положение в готовом кадре. Авто без данных о важных объектах сохраняет неподвижный полный кадр. Локальная камера не создаёт новых деталей или движения предметов.</p>
  </>;
}
