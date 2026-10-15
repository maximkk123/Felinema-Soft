import { useEffect, useRef, useState } from "react";
import { api, post } from "./api";
import type { Config } from "./api";
import { Field, Select } from "./StudioTools";
import { PronunciationControls } from "./PronunciationControls";
import { VoiceSampleControls } from "./VoiceSampleControls";
import { VoicePreferences } from "./VoicePreferences";

const PREFERENCES_KEY = "felinema.video-language-preferences.v1";
const PREFERENCES_EVENT = "felinema:video-language-preferences";
type LanguagePreferences = { favorites: string[]; recent: string[] };

function languagePreferences(): LanguagePreferences {
  try {
    const value = JSON.parse(localStorage.getItem(PREFERENCES_KEY) || "{}");
    const codes = (items: unknown, limit: number): string[] =>
      Array.isArray(items)
        ? [...new Set(items.filter((item): item is string =>
            typeof item === "string" && /^[a-z]{2,3}(?:-[A-Za-z0-9]{2,8}){0,3}$/.test(item),
          ))].slice(0, limit)
        : [];
    return { favorites: codes(value.favorites, 100), recent: codes(value.recent, 12) };
  } catch {
    return { favorites: [], recent: [] };
  }
}

export function LanguageVoice({
  config: c,
  onChange,
  languageLabel = "Язык видео",
}: {
  config: Config;
  onChange: (patch: Config) => void;
  languageLabel?: string;
}) {
  const [languages, setLanguages] = useState<Config[]>([]);
  const [voices, setVoices] = useState<Config[]>([]);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [sampleText, setSampleText] = useState("");
  const [sample, setSample] = useState<Config | null>(null);
  const [sampling, setSampling] = useState(false);
  const [preferences, setPreferences] = useState(languagePreferences);
  const selectionRequest = useRef(0);
  const selectionController = useRef<AbortController | null>(null);
  const sampleRequest = useRef(0);
  const identity = JSON.stringify([c.language || "ru",c.tts_provider || "local",c.voice || "",c.tts_model,c.pronunciation]);
  const currentIdentity = useRef(identity);
  currentIdentity.current = identity;
  const persistPreferences = (change: (value: LanguagePreferences) => LanguagePreferences) => {
    const value = change(languagePreferences());
    setPreferences(value);
    try {
      localStorage.setItem(PREFERENCES_KEY, JSON.stringify(value));
      window.dispatchEvent(new Event(PREFERENCES_EVENT));
    } catch {
      setError("Предпочтения языков доступны до закрытия окна: сохранение настроек браузером недоступно.");
    }
  };
  useEffect(() => {
    const update = () => setPreferences(languagePreferences());
    window.addEventListener(PREFERENCES_EVENT, update);
    window.addEventListener("storage", update);
    return () => {
      window.removeEventListener(PREFERENCES_EVENT, update);
      window.removeEventListener("storage", update);
      selectionRequest.current++;
      sampleRequest.current++;
      selectionController.current?.abort();
    };
  }, []);
  useEffect(() => {
    sampleRequest.current++;
    setSample(null);
    setSampling(false);
  }, [identity]);
  useEffect(() => {
    let alive = true;
    api<Config[]>("/languages")
      .then((v) => {
        if (alive) setLanguages(v);
      })
      .catch((e) => {
        if (alive) setError(e.message);
      });
    return () => {
      alive = false;
    };
  }, []);
  useEffect(() => {
    const ac = new AbortController();
    api<Config[]>(
      `/voices?provider=${encodeURIComponent(c.tts_provider || "local")}&language=${encodeURIComponent(c.language || "ru")}`,
      { signal: ac.signal },
    )
      .then(setVoices)
      .catch((e) => {
        if (e.name !== "AbortError") setVoices([]);
      });
    return () => ac.abort();
  }, [c.tts_provider, c.language]);
  const rows = languages.filter((l) =>
    `${l.id} ${l.name} ${l.native_name} ${l.english_name}`
      .toLowerCase()
      .includes(query.toLowerCase()),
  );
  const selected = languages.find((l) => (l.id || l.code) === c.language);
  const selectLanguage = async (language: string) => {
    const request = ++selectionRequest.current;
    const originalIdentity = currentIdentity.current;
    selectionController.current?.abort();
    const controller = new AbortController();
    selectionController.current = controller;
    try {
      const available = await api<Config[]>(
        `/voices?provider=${encodeURIComponent(c.tts_provider || "local")}&language=${encodeURIComponent(language)}`,
        { signal: controller.signal },
      );
      if (request !== selectionRequest.current || originalIdentity !== currentIdentity.current) return;
      const voice =
        available.find(item => String(item.locale || item.language).toLowerCase() === language.toLowerCase())?.id ||
        available[0]?.id ||
        (c.tts_provider === "local"
          ? language
          : c.tts_provider === "openai"
            ? c.voice || "alloy"
            : c.tts_provider === "elevenlabs"
              ? c.voice
              : "");
      onChange({ language, voice, paid_generation_approved: false });
      persistPreferences((value) => ({
        ...value,
        recent: [language, ...value.recent.filter((code) => code !== language)].slice(0, 12),
      }));
      setError("");
    } catch (e) {
      if ((e as Error).name !== "AbortError" && request === selectionRequest.current)
        setError((e as Error).message);
    }
  };
  const languageName = (code: string) => languages.find((l) => (l.id || l.code) === code)?.name || code;
  const currentLanguage = c.language || "ru";
  const visibleLanguages = rows.some((l) => (l.id || l.code) === currentLanguage)
    ? rows : selected ? [selected, ...rows] : rows;
  const voiceOptions = voices.map(
    (v) =>
      [
        v.id,
        `${v.name} · ${v.locale || v.language}${v.available === false ? " · требуется подключение" : ""}`,
      ] as [string, string],
  );
  if (c.voice && !voices.some((v) => v.id === c.voice))
    voiceOptions.unshift([c.voice, `${c.voice} · проверьте совместимость`]);
  return (
    <>
      <Field label="Поиск языка">
        <input
          value={query}
          onChange={(e) => setQuery(e.target.value)}
          placeholder="Русский, English, العربية…"
        />
      </Field>
      <Select
        label={languageLabel}
        value={c.language || "ru"}
        options={
          visibleLanguages.length
            ? visibleLanguages.map((l) => [
                l.id || l.code,
                `${l.name} · ${l.native_name} (${l.id || l.code})`,
              ])
            : [[c.language || "ru", c.language || "ru"]]
        }
        onChange={selectLanguage}
      />
      <div className="inline-actions">
        <button
          className="button subtle"
          aria-pressed={preferences.favorites.includes(currentLanguage)}
          onClick={() => persistPreferences((value) => ({
            ...value,
            favorites: value.favorites.includes(currentLanguage)
              ? value.favorites.filter((code) => code !== currentLanguage)
              : [...value.favorites, currentLanguage].slice(-100),
          }))}
        >
          {preferences.favorites.includes(currentLanguage) ? "Убрать язык из избранного" : "Добавить язык в избранное"}
        </button>
      </div>
      {preferences.favorites.length > 0 && (
        <div role="group" aria-label="Избранные языки" className="inline-actions">
          <span className="microcopy">Избранные:</span>
          {preferences.favorites.map((code) => (
            <button key={code} className="text-button" aria-pressed={code === currentLanguage} onClick={() => void selectLanguage(code)}>
              {languageName(code)} ({code})
            </button>
          ))}
        </div>
      )}
      {preferences.recent.length > 0 && (
        <div role="group" aria-label="Недавние языки" className="inline-actions">
          <span className="microcopy">Недавние:</span>
          {preferences.recent.map((code) => (
            <button key={code} className="text-button" aria-pressed={code === currentLanguage} onClick={() => void selectLanguage(code)}>
              {languageName(code)} ({code})
            </button>
          ))}
        </div>
      )}
      <Select
        label="Озвучка"
        value={c.tts_provider || "local"}
        options={[
          ["local", "Локальный голос · без API"],
          ["fal", "fal.ai · Inworld"],
          ["elevenlabs", "ElevenLabs"],
          ["openai", "OpenAI TTS"],
        ]}
        onChange={async (v) => {
          const request = ++selectionRequest.current;
          const originalIdentity = currentIdentity.current;
          selectionController.current?.abort();
          const controller = new AbortController();
          selectionController.current = controller;
          let available: Config[];
          try {
            available = await api<Config[]>(
              `/voices?provider=${v}&language=${encodeURIComponent(c.language || "ru")}`,
              { signal: controller.signal },
            );
          } catch (e) {
            if ((e as Error).name === "AbortError") return;
            if (request === selectionRequest.current) setError((e as Error).message);
            return;
          }
          if (request !== selectionRequest.current || originalIdentity !== currentIdentity.current) return;
          onChange({
            tts_provider: v,
            tts_model:
              v === "elevenlabs"
                ? "eleven_multilingual_v2"
                : v === "openai"
                  ? "tts-1"
                  : "fal-ai/inworld-tts",
            voice:
              available[0]?.id ||
              (v === "local" ? c.language : v === "openai" ? "alloy" : ""),
            paid_generation_approved: false,
          });
        }}
      />
      {["elevenlabs", "openai"].includes(c.tts_provider) && (
        <Select
          label="Модель голоса"
          value={c.tts_model || ""}
          options={
            c.tts_provider === "elevenlabs"
              ? ["eleven_multilingual_v2", "eleven_flash_v2_5"]
              : ["tts-1", "tts-1-hd"]
          }
          onChange={(v) =>
            onChange({ tts_model: v, paid_generation_approved: false })
          }
        />
      )}
      {voiceOptions.length > 0 ? (
        <Select
          label="Голос"
          value={c.voice || ""}
          options={[["", "Выберите совместимый голос"], ...voiceOptions]}
          onChange={(v) => onChange({ voice: v })}
        />
      ) : (
        <Field label="ID голоса">
          <input
            value={c.voice || ""}
            onChange={(e) => onChange({ voice: e.target.value })}
          />
        </Field>
      )}
      {selected && (
        <small className="microcopy">
          {selected.direction === "rtl" ? "Письмо справа налево. " : ""}
          {c.tts_provider === "local" && !selected.capabilities?.local_tts
            ? "Для этого языка нужен совместимый голос: локальный путь недоступен."
            : "Поддержка и цена зависят от выбранного исполнителя. Проверка совместимости выполняется до генерации."}
        </small>
      )}
      {c.tts_provider === "local" && !c.pronunciation?.entries?.length && !c.pronunciation_inherited && (
        <>
          <Field label="Текст образца голоса">
            <input
              maxLength={400}
              value={sampleText}
              onChange={(e) => setSampleText(e.target.value)}
              placeholder="Короткая фраза на выбранном языке"
            />
          </Field>
          <button
            className="button subtle"
            disabled={sampling || !sampleText.trim()}
            onClick={async () => {
              const request = ++sampleRequest.current;
              const originalIdentity = currentIdentity.current;
              setSampling(true);
              try {
                const result = await post<Config>("/voices/preview", {
                    provider: "local",
                    language: c.language,
                    voice: c.voice,
                    text: sampleText,
                  });
                if (request !== sampleRequest.current || originalIdentity !== currentIdentity.current) return;
                setSample(result);
                setError("");
              } catch (e) {
                if (request === sampleRequest.current) setError((e as Error).message);
              } finally {
                if (request === sampleRequest.current) setSampling(false);
              }
            }}
          >
            Прослушать голос · $0 API
          </button>
          {sample && (
            <>
              <audio
                controls
                src={sample.audio_url}
                aria-label="Локальный образец голоса"
              />
              <small className="microcopy">
                {sample.language} · {Number(sample.duration).toFixed(1)} с ·{" "}
                {sample.cached ? "из кэша" : "локальный синтез"}
              </small>
            </>
          )}
        </>
      )}
      <VoicePreferences config={c} onChange={onChange}/>
      <PronunciationControls value={c.pronunciation} inherited={Boolean(c.channel_id)} onChange={pronunciation=>onChange({pronunciation,paid_generation_approved:false})}/>
      {(c.tts_provider !== "local" || c.pronunciation?.entries?.length || c.pronunciation_inherited) && <VoiceSampleControls config={c}/>}
      {error && <p className="microcopy">Каталог: {error}</p>}
    </>
  );
}
