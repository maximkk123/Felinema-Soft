import { useRef, useState } from "react";
import type { Config } from "./api";
import { post } from "./api";
import { Field, NumberField, Section } from "./StudioTools";

// All changes go back into the same persisted project model as the style.
// This editor never starts speech/media generation or changes recorded audio.
export function SubtitleCueEditor({ cues, onChange, videoUrl }: {
  cues: Config[]; onChange: (value: Config[]) => void; videoUrl?: string;
}) {
  const [past, setPast] = useState<Config[][]>([]);
  const [future, setFuture] = useState<Config[][]>([]);
  const [message, setMessage] = useState("");
  const [importText, setImportText] = useState("");
  const [importOffset, setImportOffset] = useState(0);
  const [importCandidate, setImportCandidate] = useState<Config | null>(null);
  const [importError, setImportError] = useState("");
  const [importBusy, setImportBusy] = useState(false);
  const importRevision = useRef(0);
  const audio = useRef<HTMLAudioElement>(null);
  const stopAt = useRef<number | null>(null);
  const commit = (value: Config[]) => {
    setPast((items) => [...items, structuredClone(cues)].slice(-50));
    setFuture([]); onChange(value);
  };
  const edit = (index: number, patch: Config) => commit(cues.map((cue, i) => i === index ? { ...cue, ...patch } : cue));
  const split = (index: number) => {
    const cue = cues[index];
    const words = cue.words || [];
    let first: Config, second: Config;
    if (words.length > 1) {
      const middle = (cue.start + cue.end) / 2;
      const splits = words.slice(0, -1).map((word: Config, i: number) => ({ i: i + 1, at: (word.end + words[i + 1].start) / 2 }));
      const nearest = splits.sort((a: Config, b: Config) => Math.abs(a.at - middle) - Math.abs(b.at - middle))[0];
      const left = words.slice(0, nearest.i), right = words.slice(nearest.i);
      first = { ...cue, end: nearest.at, words: left, text: left.map((w: Config) => w.text).join(" ") };
      second = { ...cue, start: nearest.at, words: right, text: right.map((w: Config) => w.text).join(" ") };
      setMessage("Реплика разделена по ближайшей границе словесных меток; озвучка сохранена.");
    } else {
      const tokens = String(cue.text).trim().split(/\s+/);
      if (tokens.length < 2) { setMessage("Для разделения нужны хотя бы два слова."); return; }
      const index = Math.ceil(tokens.length / 2), at = (cue.start + cue.end) / 2;
      first = { ...cue, end: at, words: [], text: tokens.slice(0, index).join(" ") };
      second = { ...cue, start: at, words: [], text: tokens.slice(index).join(" ") };
      setMessage("Без словесных меток выбрана середина интервала. Прослушайте и уточните время вручную; точное выравнивание не заявляется.");
    }
    commit([...cues.slice(0, index), first, second, ...cues.slice(index + 1)]);
  };
  const merge = (index: number) => {
    const a = cues[index], b = cues[index + 1];
    if (!b) return;
    const sameSpeaker = (a.speaker || "") === (b.speaker || "");
    const combined = sameSpeaker && a.words?.length && b.words?.length ? [...a.words, ...b.words] : [];
    const words = combined.every((word: Config, i: number) => !i || word.start >= combined[i - 1].end) ? combined : [];
    const text = sameSpeaker ? `${a.text}\n${b.text}` : `${a.speaker ? `${a.speaker}: ` : ""}${a.text}\n${b.speaker ? `${b.speaker}: ` : ""}${b.text}`;
    commit([...cues.slice(0, index), { ...a, start: Math.min(a.start, b.start), end: Math.max(a.end, b.end), text, words, speaker: sameSpeaker ? a.speaker : "" }, ...cues.slice(index + 2)]);
    setMessage("Реплики объединены; звук и остальные сцены сохранены.");
  };
  const editWord = (index: number, wordIndex: number, patch: Config) => {
    const cue = cues[index];
    const words = cue.words.map((word: Config, i: number) => i === wordIndex ? { ...word, ...patch } : word);
    if (words.some((word: Config, i: number) => word.start < cue.start || word.end > cue.end || word.end <= word.start || (i && word.start < words[i - 1].end))) {
      setMessage("Время слова должно находиться внутри реплики; слова не должны пересекаться."); return;
    }
    edit(index, { words, text: words.map((word: Config) => word.text).join(" ") });
    setMessage("Словесная метка изменена вручную. Озвучка не менялась.");
  };
  return <Section title="Редактор реплик и слов" open={false}>
    <p className="microcopy">Правки текста меняют только субтитры. При изменении текста прежние словесные метки сбрасываются; для новой синхронизации нужна отдельная расшифровка. Озвучка не перегенерируется.</p>
    <details><summary>Импорт реплик и словесных меток JSON</summary>
      <p className="microcopy">Принимается массив реплик, captions.json с полем cues или Whisper JSON с segments. Каждая реплика содержит start, end, text и необязательные words с start, end, text. Время — секунды относительно выбранной дорожки. Слова не получают выдуманные метки: проверьте импорт прослушиванием.</p>
      <Field label="Файл JSON реплик"><input aria-label="Файл JSON реплик" type="file" accept=".json,application/json" onChange={async (event) => {
        const file = event.target.files?.[0]; if (!file) return;
        const revision = ++importRevision.current; setImportCandidate(null); setImportError("");
        if (file.size > 2_000_000) { setImportError("JSON превышает 2 МБ."); return; }
        try { const text = await file.text(); if (revision === importRevision.current) setImportText(text); }
        catch { setImportError("Не удалось прочитать JSON."); }
      }} /></Field>
      <Field label="JSON реплик и слов"><textarea aria-label="JSON реплик и слов" rows={5} value={importText} onChange={(event) => {
        ++importRevision.current; setImportCandidate(null); setImportError(""); setImportText(event.target.value);
      }} /></Field>
      <NumberField label="Смещение импортируемых меток, с" value={importOffset} min={-86400} max={86400} step={.01} onChange={(value) => {
        ++importRevision.current; setImportCandidate(null); setImportOffset(value);
      }} />
      <button className="button subtle" disabled={!importText.trim() || importBusy} onClick={async () => {
        const revision = ++importRevision.current; setImportBusy(true); setImportError(""); setImportCandidate(null);
        try {
          const duration = audio.current?.duration;
          const candidate = await post<Config>("/subtitle-styles/cues/validate", { document: importText, offset_seconds: importOffset,
            ...(duration && Number.isFinite(duration) ? { audio_duration: duration } : {}) });
          if (revision === importRevision.current) setImportCandidate(candidate);
        } catch (error) { if (revision === importRevision.current) setImportError((error as Error).message); }
        finally { setImportBusy(false); }
      }}>Проверить импорт меток</button>
      {importError && <p role="alert">{importError}</p>}
      {importCandidate && <div>
        <p role="status">Проверено реплик: {importCandidate.report.cue_count}; словесных меток: {importCandidate.report.word_count}. Интервал: {importCandidate.report.start.toFixed(3)}–{importCandidate.report.end.toFixed(3)} с.</p>
        {importCandidate.report.warnings.map((warning: string) => <p className="microcopy" key={warning}>{warning}</p>)}
        {importCandidate.cues.slice(0, 3).map((cue: Config, i: number) => <p className="microcopy" key={i}>{cue.start.toFixed(3)}–{cue.end.toFixed(3)} · {cue.text} · {cue.words.length} меток</p>)}
        <button className="button primary" onClick={() => {
          commit(importCandidate.cues); setImportCandidate(null);
          setMessage("Проверенные реплики импортированы. Озвучка сохранена; прослушайте совпадение со словами. Импорт можно отменить.");
        }}>Применить импортированные реплики</button>
      </div>}
    </details>
    <div className="fields-row">
      <button className="button subtle" disabled={!past.length} onClick={() => {
        const previous = past.at(-1)!; setPast((items) => items.slice(0, -1)); setFuture((items) => [structuredClone(cues), ...items]); onChange(previous);
      }}>Отменить правку реплик</button>
      <button className="button subtle" disabled={!future.length} onClick={() => {
        const next = future[0]; setFuture((items) => items.slice(1)); setPast((items) => [...items, structuredClone(cues)]); onChange(next);
      }}>Повторить правку реплик</button>
    </div>
    {videoUrl && <audio ref={audio} controls src={videoUrl} aria-label="Прослушивание речи" onTimeUpdate={() => {
      if (audio.current && stopAt.current !== null && audio.current.currentTime >= stopAt.current) { audio.current.pause(); stopAt.current = null; }
    }} />}
    {message && <p className="microcopy" role="status">{message}</p>}
    {!cues.length && <p className="microcopy">В текущих настройках нет реплик. Импортируйте JSON с проверенными метками или загрузите результат расшифровки в проекте.</p>}
    {cues.map((cue, index) => <div className="cue" key={index}>
      <Field label={`Текст реплики ${index + 1}`}><textarea aria-label={`Текст реплики ${index + 1}`} rows={2} value={cue.text} onChange={(event) => {
        edit(index, { text: event.target.value, words: [] }); setMessage("Текст изменён; старые словесные метки сброшены, озвучка сохранена.");
      }} /></Field>
      <Field label={`Говорящий ${index + 1}`}><input aria-label={`Говорящий ${index + 1}`} value={cue.speaker || ""} onChange={(event) => edit(index, { speaker: event.target.value })} /></Field>
      <div className="fields-row">
        <NumberField label={`Начало реплики ${index + 1}`} value={cue.start} min={0} max={cue.end - .01} step={.01} onChange={(value) => edit(index, { start: Math.max(0, Math.min(value, cue.end - .01)), words: [] })} />
        <NumberField label={`Конец реплики ${index + 1}`} value={cue.end} min={cue.start + .01} step={.01} onChange={(value) => edit(index, { end: Math.max(cue.start + .01, value), words: [] })} />
      </div>
      <div className="fields-row">
        <button className="button subtle" onClick={() => split(index)}>Разделить реплику {index + 1}</button>
        <button className="button subtle" disabled={index === cues.length - 1} onClick={() => merge(index)}>Объединить реплику {index + 1} со следующей</button>
        {videoUrl && <button className="button subtle" onClick={() => {
          if (audio.current) { audio.current.currentTime = cue.start; stopAt.current = cue.end; audio.current.play().catch(() => setMessage("Не удалось воспроизвести исходную дорожку.")); }
        }}>Прослушать реплику {index + 1}</button>}
      </div>
      {!!cue.words?.length && <details><summary>Словесные метки · реплика {index + 1}</summary>
        {cue.words.map((word: Config, wordIndex: number) => <div className="fields-row" key={wordIndex}>
          <Field label={`Слово ${wordIndex + 1} реплики ${index + 1}`}><input aria-label={`Слово ${wordIndex + 1} реплики ${index + 1}`} value={word.text} onChange={(event) => editWord(index, wordIndex, { text: event.target.value })} /></Field>
          <NumberField label={`Начало слова ${wordIndex + 1} реплики ${index + 1}`} value={word.start} min={cue.start} max={word.end - .01} step={.01} onChange={(value) => editWord(index, wordIndex, { start: value })} />
          <NumberField label={`Конец слова ${wordIndex + 1} реплики ${index + 1}`} value={word.end} min={word.start + .01} max={cue.end} step={.01} onChange={(value) => editWord(index, wordIndex, { end: value })} />
        </div>)}
      </details>}
    </div>)}
  </Section>;
}
