import type { Config } from "./api";
import { Field, NumberField, Select, Toggle } from "./StudioTools";
import { StoryProviderControls } from "./StoryProviderControls";
import { LocalRoleControls, localRoleSelection } from "./LocalRoleControls";

const providers: [string, string][] = [
  ["openai_compatible", "OpenAI-совместимый API"],
  ["fal", "fal.ai"],
  ["gemini", "Google Gemini · прямой API"],
  ["local_model", "Локальная модель · без внешнего API"],
];
const roles = [
  ["editor", "Редактор"], ["researcher", "Исследователь"],
  ["writer", "Сценарист"], ["director", "Режиссёр"],
  ["quality", "Контроль качества"], ["publisher", "Публикация"],
  ["analyst", "Аналитик"],
];

/** Explicit channel bindings; Story's independent text profile is never copied. */
export function ChannelAgentProviders({ channel, globalConfig, onChange }: {
  channel: Config; globalConfig: Config; onChange: (patch: Config) => void;
}) {
  const base = channel.llm || globalConfig.llm || {};
  const updateBase = (patch: Config) => onChange({ llm: { ...base, ...patch } });
  const updateRole = (role: string, profile: Config | null) => {
    const profiles = { ...channel.agent_profiles };
    if (profile === null) delete profiles[role];
    else profiles[role] = profile;
    onChange({ agent_profiles: Object.keys(profiles).length ? profiles : null });
  };
  return <section className="channel-card" data-testid="channel-agent-providers">
    <h3>Текстовые агенты канала</h3>
    <p className="microcopy">Канал наследует общие подключения, пока вы не зададите собственные. Отдельный профиль роли действует только в этом канале. Поиск источников, изображения, видео и голос настраиваются отдельно.</p>
    <Toggle label="Собственное текстовое подключение канала" value={channel.llm != null}
      onChange={enabled => onChange({ llm: enabled ? structuredClone(base) : null })} />
    {channel.llm != null ? <>
      <Select label="Провайдер текста канала" value={base.provider || "openai_compatible"} options={providers} onChange={provider => updateBase(localRoleSelection(provider, base))} />
      {base.provider === "local_model" ? <LocalRoleControls value={base} onChange={updateBase} label="Канал" /> : base.provider === "gemini" ? <StoryProviderControls config={{ text_provider: "gemini", gemini: base.gemini }} change={updateBase} /> : <>
        <Field label="Модель текста канала"><input value={base.model || ""} onChange={e => updateBase({ model: e.target.value })} /></Field>
        {base.provider !== "fal" && <Field label="Адрес текстового API канала"><input value={base.base_url || ""} onChange={e => updateBase({ base_url: e.target.value })} /></Field>}
        <Field label="Переменная ключа текста канала"><input value={base.api_key_env || "FELINEMA_AUTOTUBE_LLM_KEY"} onChange={e => updateBase({ api_key_env: e.target.value })} /></Field>
        <NumberField label="Резерв на текстовый вызов канала, USD" value={base.reservation_usd_per_call ?? .05} min={.001} max={100} step={.01} onChange={v => updateBase({ reservation_usd_per_call: v })} />
        <NumberField label="Лимит выходных токенов канала" value={base.max_output_tokens ?? 2000} min={64} max={32768} onChange={v => updateBase({ max_output_tokens: v })} />
      </>}
    </> : <p className="microcopy">Общее подключение: {base.provider || "openai_compatible"} · {base.provider === "gemini" ? base.gemini?.model || "модель не указана" : base.model || "модель не указана"}.</p>}
    {roles.map(([role, title]) => {
      const own = channel.agent_profiles?.[role];
      const profile = own || globalConfig.agent_profiles?.[role] || {};
      const selected = own == null ? "inherit" : own.enabled ? "custom" : "channel";
      const provider = profile.provider || base.provider || "openai_compatible";
      const patch = (value: Config) => updateRole(role, { ...profile, enabled: true, ...value });
      return <details key={role} data-testid={`agent-${role}`}>
        <summary>{title} · {selected === "inherit" ? "общие настройки роли" : selected === "channel" ? "подключение канала" : provider}</summary>
        <Select label={`Подключение: ${title}`} value={selected} options={[["inherit", "Наследовать общие настройки роли"], ["channel", "Использовать подключение канала"], ["custom", "Собственный профиль этой роли"]]}
          onChange={value => updateRole(role, value === "inherit" ? null : value === "channel" ? { enabled: false } : { ...structuredClone(profile), enabled: true })} />
        {selected === "custom" && <>
          <Select label={`Провайдер: ${title}`} value={profile.provider || ""} options={[["", `Как у канала (${base.provider || "openai_compatible"})`], ...providers]}
            onChange={value => patch({ ...localRoleSelection(value, { ...base, ...profile, provider }), provider: value || null, ...(value === "gemini" ? { model: null, max_output_tokens: null, timeout_seconds: null } : {}) })} />
          {provider !== "local_model" && <Select label={`Ключ: ${title}`} value={profile.key_ref || "shared"} options={[["shared", "Ключ выбранного профиля / канала"], ["role", `Отдельный ключ ${role}`]]} onChange={key_ref => patch({ key_ref })} />}
          {provider !== "local_model" && profile.key_ref === "role" && <p className="microcopy">Используется переменная FELINEMA_AUTOTUBE_{role.toUpperCase()}_KEY.</p>}
          {provider === "local_model" ? <LocalRoleControls value={{ ...base, ...Object.fromEntries(Object.entries(profile).filter(([, v]) => v != null)), model: profile.model || base.model, base_url: profile.base_url || base.base_url }} onChange={patch} label={title} /> : provider === "gemini" ? <>
            <StoryProviderControls config={{ text_provider: "gemini", gemini: profile.gemini || base.gemini }} change={value => patch({ ...value, model: null, max_output_tokens: null, timeout_seconds: null })} />
            {profile.key_ref === "role" && <p className="microcopy">Отдельная переменная роли заменяет поле ключа в профиле Gemini. Google project ID должен соответствовать проекту этого ключа.</p>}
          </> : <>
            <Field label={`Модель: ${title}`} hint="Пустое поле наследует модель канала."><input value={profile.model || ""} placeholder={base.model || "Точный ID модели"} onChange={e => patch({ model: e.target.value || null })} /></Field>
            {provider !== "fal" && <Field label={`Адрес API: ${title}`} hint="Пустое поле наследует адрес канала."><input value={profile.base_url || ""} placeholder={base.base_url || "https://…"} onChange={e => patch({ base_url: e.target.value || null })} /></Field>}
            <Field label={`Резерв USD: ${title}`} hint="Пустое поле наследует резерв канала."><input type="number" min={.001} max={100} step={.01} value={profile.reservation_usd_per_call ?? ""} placeholder={String(base.reservation_usd_per_call ?? .05)} onChange={e => patch({ reservation_usd_per_call: e.target.value === "" ? null : e.target.valueAsNumber })} /></Field>
            <Field label={`Лимит токенов: ${title}`} hint="Пустое поле наследует лимит канала."><input type="number" min={64} max={32768} value={profile.max_output_tokens ?? ""} placeholder={String(base.max_output_tokens ?? 2000)} onChange={e => patch({ max_output_tokens: e.target.value === "" ? null : e.target.valueAsNumber })} /></Field>
          </>}
        </>}
      </details>;
    })}
  </section>;
}
