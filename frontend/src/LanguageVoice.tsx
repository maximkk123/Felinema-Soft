import { useEffect, useState } from "react";
import { api, post } from "./api";
import type { Config } from "./api";
import { Field, Select } from "./StudioTools";

export function LanguageVoice({
  config: c,
  onChange,
}: {
  config: Config;
  onChange: (patch: Config) => void;
}) {
  const [languages, setLanguages] = useState<Config[]>([]);
  const [voices, setVoices] = useState<Config[]>([]);
  const [query, setQuery] = useState("");
  const [error, setError] = useState("");
  const [sampleText, setSampleText] = useState("");
  const [sample, setSample] = useState<Config | null>(null);
  const [sampling, setSampling] = useState(false);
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
    try {
      const available = await api<Config[]>(
        `/voices?provider=${encodeURIComponent(c.tts_provider || "local")}&language=${encodeURIComponent(language)}`,
      );
      const voice =
        available[0]?.id ||
        (c.tts_provider === "local"
          ? language
          : c.tts_provider === "openai"
            ? c.voice || "alloy"
            : c.tts_provider === "elevenlabs"
              ? c.voice
              : "");
      onChange({ language, voice, paid_generation_approved: false });
    } catch (e) {
      setError((e as Error).message);
    }
  };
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
        label="Язык видео"
        value={c.language || "ru"}
        options={
          rows.length
            ? rows.map((l) => [
                l.id || l.code,
                `${l.name} · ${l.native_name} (${l.id || l.code})`,
              ])
            : [[c.language || "ru", c.language || "ru"]]
        }
        onChange={selectLanguage}
      />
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
          const available = await api<Config[]>(
            `/voices?provider=${v}&language=${encodeURIComponent(c.language || "ru")}`,
          ).catch(() => []);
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
      {c.tts_provider === "local" && (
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
              setSampling(true);
              try {
                setSample(
                  await post("/voices/preview", {
                    provider: "local",
                    language: c.language,
                    voice: c.voice,
                    text: sampleText,
                  }),
                );
                setError("");
              } catch (e) {
                setError((e as Error).message);
              } finally {
                setSampling(false);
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
      {error && <p className="microcopy">Каталог: {error}</p>}
    </>
  );
}
