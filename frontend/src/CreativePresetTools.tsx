import { useEffect, useRef, useState } from "react";
import { api, post, put } from "./api";
import type { Config } from "./api";
import { Field, Select } from "./StudioTools";

export function CreativePresetTools({ channelId, course, beforeWrite, onChange }: {
  channelId: string;
  course: Config;
  beforeWrite: () => Promise<void>;
  onChange: (value: Config) => void;
}) {
  const [items, setItems] = useState<Config[]>([]);
  const [selected, setSelected] = useState("");
  const [name, setName] = useState("");
  const [rename, setRename] = useState("");
  const [incoming, setIncoming] = useState<Config | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [message, setMessage] = useState("");
  const alive = useRef(true);
  const current = items.find((item) => item.id === selected);
  const profile = course.candidate?.profile || course.active?.profile;
  const refresh = async (id?: string) => {
    const values = await api<Config[]>("/autotube/creative-presets");
    setItems(values);
    if (id) setSelected(id);
  };
  useEffect(() => { refresh().catch((e) => setError(e.message)); }, []);
  useEffect(() => { alive.current = true; return () => { alive.current = false; }; }, []);
  useEffect(() => { setRename(current?.name || ""); }, [current?.id, current?.revision]);
  useEffect(() => { setMessage(""); setError(""); }, [channelId]);
  const run = async (fn: () => Promise<void>) => {
    setBusy(true); setError(""); setMessage("");
    try { await fn(); } catch (e) { setError((e as Error).message); }
    finally { setBusy(false); }
  };
  return <details className="creative-presets">
    <summary>Библиотека творческих пресетов</summary>
    <p className="microcopy">Сохраните нишу, подачу и визуальный стиль. Применение создаёт редактируемую версию курса; закрепление выполняется кнопкой «Одобрить нишу и стиль» в этом же разделе. Начатые выпуски сохраняют свою версию.</p>
    {error && <p role="alert">{error}</p>}
    {message && <p role="status">{message}</p>}
    <Field label="Название творческого пресета"><input maxLength={120} value={name} onChange={(e) => setName(e.target.value)} /></Field>
    <button className="button subtle" disabled={busy || !profile || !name.trim()} onClick={() => run(async () => {
      const value = await post<Config>("/autotube/creative-presets", { name, profile });
      await refresh(value.id); setName(""); setMessage("Текущий курс сохранён в библиотеке.");
    })}>Сохранить курс как пресет</button>
    {!profile && <p className="microcopy">Сначала создайте предложение курса и при необходимости измените его выше.</p>}
    <Select label="Творческий пресет" value={selected} options={[["", "Выберите пресет"], ...items.map((item) => [item.id, `${item.favorite ? "★ " : ""}${item.name}`] as [string, string])]} onChange={setSelected} />
    {current && <>
      <p>{current.profile.niche} · {current.profile.language} · {current.profile.visual_style.name}</p>
      <details><summary>Содержимое выбранного пресета</summary><pre className="json-readout">{JSON.stringify(current.profile, null, 2)}</pre></details>
      <Field label="Новое название творческого пресета"><input maxLength={120} value={rename} onChange={(e) => setRename(e.target.value)} /></Field>
      <div className="inline-actions">
        <button className="button subtle" disabled={busy || !rename.trim()} onClick={() => run(async () => {
          await put(`/autotube/creative-presets/${current.id}`, { name: rename, revision: current.revision, favorite: current.favorite }); await refresh(current.id);
        })}>Переименовать пресет</button>
        <button className="button subtle" disabled={busy} onClick={() => run(async () => {
          const copied = await post<Config>(`/autotube/creative-presets/${current.id}/copy`, {}); await refresh(copied.id);
        })}>Копировать пресет</button>
        <button className="button subtle" aria-pressed={current.favorite} disabled={busy} onClick={() => run(async () => {
          await put(`/autotube/creative-presets/${current.id}`, { name: current.name, revision: current.revision, favorite: !current.favorite }); await refresh(current.id);
        })}>{current.favorite ? "Убрать пресет из избранного" : "Пресет в избранное"}</button>
        <button className="button subtle" disabled={busy} onClick={() => run(async () => {
          const value = await api<Config>(`/autotube/creative-presets/${current.id}/export`);
          const url = URL.createObjectURL(new Blob([JSON.stringify(value, null, 2)], { type: "application/json" }));
          const link = document.createElement("a"); link.href = url; link.download = "felinema-creative-preset.json"; link.click(); setTimeout(() => URL.revokeObjectURL(url), 1000);
        })}>Экспортировать творческий пресет</button>
        <button className="button primary" disabled={busy} onClick={() => run(async () => {
          await beforeWrite();
          const latest = course.history?.[0];
          const value = await post<Config>(`/autotube/creative-presets/${current.id}/apply`, { channel_id: channelId, expected_latest_id: latest?.id || null, expected_latest_state: latest?.state || null });
          if (alive.current) { onChange(value); setMessage("Создана новая версия курса. Проверьте её выше и закрепите, когда готовы."); }
        })}>Применить как новую версию курса</button>
      </div>
    </>}
    <Field label="Импорт творческого пресета JSON"><input type="file" accept="application/json,.json" disabled={busy} onChange={(e) => {
      const file = e.target.files?.[0]; if (!file) return;
      setIncoming(null);
      void run(async () => {
        if (file.size > 131072) throw new Error("Размер пресета не может превышать 128 КиБ");
        const value = JSON.parse(await file.text());
        setIncoming(await post<Config>("/autotube/creative-presets/validate-import", value));
      });
      e.target.value = "";
    }} /></Field>
    {incoming && <div>
      <p>Импорт: {incoming.name} · {incoming.profile.niche} · {incoming.profile.visual_style.name}</p>
      <details><summary>Проверить импортируемые настройки</summary><pre className="json-readout">{JSON.stringify(incoming.profile, null, 2)}</pre></details>
      <button className="button subtle" disabled={busy} onClick={() => run(async () => {
        const value = await post<Config>("/autotube/creative-presets/import", incoming);
        await refresh(value.id); setIncoming(null); setMessage("Пресет импортирован в библиотеку. Выберите применение для изменения курса.");
      })}>Импортировать в библиотеку</button>
    </div>}
  </details>;
}
