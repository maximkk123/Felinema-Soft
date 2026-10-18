import { useEffect, useState } from "react";
import { Layers3, RefreshCw } from "lucide-react";
import { api } from "./api";
import type { Config } from "./api";
import { Modal } from "./StudioIdentity";
import { Select } from "./StudioTools";
import { ProviderCatalog } from "./ProviderCatalog";
import "./provider-packs.css";

const modes: [string, string][] = [
  ["all", "Все форматы"], ["general", "General"], ["edits", "Edits"],
  ["autocut", "AutoCut"], ["story", "Story"], ["faceless", "Faceless"],
];
const tiers: Record<string, string> = { local: "Без оплаты API", economy: "Экономный API", quality: "Расширенная генерация" };

function Price({ value }: { value: Config }) {
  const amount = value.amount;
  const units: Record<string, string> = {
    API: "внешний API", megapixel_rounded_up: "1 Мп с округлением вверх",
    reserved_call: "резерв на один запрос", image: "изображение",
    image_1k_2k: "изображение 1K / 2K", image_4k: "изображение 4K",
    second: "секунду видео", minute: "минуту аудио", "1000_characters": "1000 символов",
    "input/output tokens": "входящие и исходящие токены",
    "input/output million tokens": "миллион входящих / исходящих токенов",
    "YouTube quota units": "единицы квоты YouTube", "search credits": "поисковые кредиты",
  };
  const bases: Record<string, string> = {
    no_external_api: "Внешний API не используется.",
    official_visible_billing_paragraph: "Цена указана на официальной странице провайдера.",
    user_reviewed_official_source: "Ставка подтверждена пользователем по официальному источнику.",
  };
  if (value.unit === "не тариф") return <div className="pack-price"><strong>Настройка лимита</strong><span>Подтвердите смету и допустимые расходы перед запуском.</span></div>;
  const unit = units[value.unit] || value.unit || "единица не указана";
  const price = amount == null ? "Ставка неизвестна" : value.unit === "reserved_call"
    ? `Резерв $${amount} на один запрос` : `$${amount} / ${unit}`;
  return <div className="pack-price">
    <strong>{price}</strong>
    {amount == null && <span>Единица: {unit}</span>}
    <span>{value.verified ? "Ставка подтверждена" : "Требует проверки"}{value.observed_at ? ` · ${value.observed_at}` : value.status === "local" ? "" : " · дата не подтверждена"}</span>
    {value.unknown_reason && <span>{value.unknown_reason}</span>}
    {bases[value.basis] && <span>{bases[value.basis]}</span>}
    {value.source_url && <a href={value.source_url} target="_blank" rel="noreferrer">Источник тарифа ↗</a>}
  </div>;
}

function Requirement({ value }: { value: Config }) {
  const labels: Record<string, string> = { configured: "Настроено", missing: "Нужно настроить", unknown: "Нужна проверка" };
  return <li className="pack-requirement">
    <div className="pack-requirement-heading">
      <div><strong>{value.name}</strong><small>{value.role}{value.model ? ` · ${value.model}` : ""}</small></div>
      <span className={`badge ${value.readiness === "configured" ? "sage" : ""}`}>{labels[value.readiness] || "Нужна проверка"}</span>
    </div>
    <p>{value.required ? "Обязательный этап" : "Дополнительно"}{value.when ? ` · ${value.when}` : ""}</p>
    <p className="microcopy">{value.readiness_note}</p>
    <Price value={value.price || {}} />
    {value.setup?.length > 0 && <ul className="pack-steps">{value.setup.map((step: string, index: number) => <li key={index}>{step}</li>)}</ul>}
    {value.links?.length > 0 && <div className="provider-links">{value.links.map((link: Config, index: number) =>
      <a key={index} href={link.url} target="_blank" rel="noreferrer">{link.label} ↗</a>)}</div>}
  </li>;
}

export function ProviderPacksButton({ mode = "all", channelId, label = "Наборы API и тарифы", className = "button subtle" }: {
  mode?: string;
  channelId?: string;
  label?: string;
  className?: string;
}) {
  const [open, setOpen] = useState(false);
  return <>
    <button className={className} onClick={() => setOpen(true)}><Layers3 size={15} />{label}</button>
    {open && <ProviderPacks initialMode={mode} channelId={channelId} onClose={() => setOpen(false)} />}
  </>;
}

function ProviderPacks({ initialMode, channelId, onClose }: {
  initialMode: string;
  channelId?: string;
  onClose: () => void;
}) {
  const [mode, setMode] = useState(modes.some(([id]) => id === initialMode) ? initialMode : "all");
  const [tier, setTier] = useState("all");
  const [view, setView] = useState("packs");
  const [data, setData] = useState<Config | null>(null);
  const [error, setError] = useState("");
  const [revision, setRevision] = useState(0);
  useEffect(() => {
    let alive = true;
    setError(""); setData(null);
    const query = new URLSearchParams({ mode, ...(channelId ? { channel_id: channelId } : {}) });
    api<Config>(`/provider-packs?${query}`).then(value => { if (alive) setData(value); })
      .catch(reason => { if (alive) setError(reason.message); });
    return () => { alive = false; };
  }, [mode, channelId, revision]);
  const configure = (target: string) => {
    onClose();
    window.dispatchEvent(new CustomEvent("felinema-open-configuration", { detail: { target } }));
  };
  const packs = (data?.packs || []).filter((pack: Config) => tier === "all" || pack.cost_tier === tier);
  return <Modal title="Наборы API и тарифы" wide onClose={onClose} error={error} onDismissError={() => setError("")}>
    <div className="provider-packs" data-testid="provider-packs">
      <p>Выберите полный набор исполнителей для своего формата: сценарий, изображения, голос и монтаж. Для AutoTube отдельно показаны подключение канала и дополнительные этапы.</p>
      <p className="microcopy">Это инструкции по настройке. Просмотр не меняет проект, не покупает услуги и не запускает генерацию. Наличие ключа или модели ещё не подтверждает доступ и качество результата.</p>
      <div className="inline-actions pack-actions">
        <button className="button subtle" onClick={() => configure("settings")}>Подключения и ключи</button>
        <button className="button subtle" onClick={() => configure("processing")}>Локальные модели</button>
        <button className="button subtle" onClick={() => setView(view === "packs" ? "prices" : "packs")}>{view === "packs" ? "Тарифы по моделям" : "К наборам"}</button>
        <button className="text-button" aria-label="Обновить готовность наборов" onClick={() => setRevision(value => value + 1)}><RefreshCw size={14} />Обновить готовность</button>
      </div>
      {view === "prices" ? <ProviderCatalog /> : <>
        <div className="fields-row">
          <Select label="Формат для набора" value={mode} options={modes} onChange={setMode} />
          <Select label="Стоимость набора" value={tier} options={[["all", "Все варианты"], ...Object.entries(tiers)]} onChange={setTier} />
        </div>
        {!data && !error && <p role="status">Загружаем состав и сохранённые настройки…</p>}
        {data && <>
          <p className="microcopy">{data.pricing_note}</p>
          {data.channel_warning && <p className="notice">{data.channel_warning}</p>}
          <div className="pack-grid">
            {packs.map((pack: Config) => <article className="panel pack-card" key={pack.id} data-pack-id={pack.id}>
              <div className="pack-card-heading"><span className="eyebrow">{tiers[pack.cost_tier] || pack.cost_tier}</span><span className="badge">{pack.readiness?.status === "missing" ? "Есть что настроить" : "Проверьте перед запуском"}</span></div>
              <h3>{pack.name}</h3>
              <p>{pack.summary}</p>
              <p className="microcopy">{(pack.modes || []).map((item: string) => modes.find(([id]) => id === item)?.[1] || item).join(" · ")}{pack.text_input === "manual" ? " · Для готового сценария" : pack.text_input === "generated" ? " · С генерацией сценария" : ""}</p>
              <details open className="pack-composition"><summary>Полный состав: {pack.dependencies?.length || 0} этапов</summary>
                <ul className="pack-requirements">{(pack.dependencies || []).map((dependency: Config) => <Requirement key={dependency.id} value={dependency} />)}</ul>
              </details>
              {pack.setup?.length > 0 && <div><h4>Как настроить</h4><ol className="pack-steps">{pack.setup.map((step: string, index: number) => <li key={index}>{step}</li>)}</ol></div>}
              {pack.limitations?.length > 0 && <div><h4>Условия работы</h4><ul className="pack-steps">{pack.limitations.map((item: string, index: number) => <li key={index}>{item}</li>)}</ul></div>}
              <p className="microcopy">Стоимость выпуска зависит от текста, числа изображений и секунд видео. Перед запуском рассчитайте смету в выбранном режиме и задайте свой лимит.</p>
            </article>)}
          </div>
          {packs.length === 0 && <p className="notice">Для выбранного сочетания пока нет готового набора. Выберите другой фильтр или откройте тарифы по моделям.</p>}
          {data.addons?.length > 0 && <section className="pack-addons"><h3>Дополнительные этапы и AutoTube</h3><p>Добавляйте этапы по задаче. Для готового локального ролика публикация в YouTube не обязательна.</p>
            <ul className="pack-requirements">{data.addons.map((dependency: Config) => <Requirement key={dependency.id} value={dependency} />)}</ul>
          </section>}
        </>}
      </>}
    </div>
  </Modal>;
}
