import { useEffect, useState } from "react";
import { Calculator, Download } from "lucide-react";
import { api, post } from "./api";
import { AccountPlans } from "./AccountPlans";
import { AccountPricingSummary, AccountProjectionSummary } from "./AccountTariffs";
import type { Config } from "./api";
import { Modal } from "./StudioIdentity";
import { Field, NumberField, Select, Toggle, Section } from "./StudioTools";

const money = (value: unknown) =>
  typeof value === "number" && Number.isFinite(value)
    ? `$${value.toFixed(2)}`
    : "Неизвестно";
const editorialLabel: Record<string,string> = {
  autotube_research_search:"Поиск источников",autotube_researcher:"Проверка источников",
  autotube_quality:"Проверка сценария",autotube_publisher:"Название и описание",
  autotube_writer:"Написание сценария",autotube_director:"План монтажа",autotube_editor:"Редактура",
};
export function MonthlyBudget({
  channel,
  workspaceLimit,
  availableChannels = [],
  onApply,
}: {
  channel: Config;
  workspaceLimit: number;
  availableChannels?: Config[];
  onApply: (patch: Config) => void;
}) {
  const [open, setOpen] = useState(false);
  const [scenario, setScenario] = useState<Config>({});
  const [result, setResult] = useState<Config | null>(null);
  const [variants, setVariants] = useState<Config[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [selectedVariant, setSelectedVariant] = useState<Config | null>(null);
  const [savedScenarios, setSavedScenarios] = useState<Config[]>([]);
  const [savedId, setSavedId] = useState("");
  const [notice, setNotice] = useState("");
  const [marginal, setMarginal] = useState<Config | null>(null);
  const [calculatedScenario, setCalculatedScenario] = useState<Config | null>(null);
  const [workflowPlans, setWorkflowPlans] = useState<Config[]>([]);
  const [projection, setProjection] = useState<Config|null>(null);
  useEffect(() => {
    setResult(null);
    setVariants([]);
    setSelectedVariant(null);
    setMarginal(null);
    setCalculatedScenario(null);
    setWorkflowPlans([]);
    setProjection(null);
  }, [scenario]);
  const forecast = scenario.channels?.find(
    (c: Config) => c.channel_id === channel.id,
  );
  const production = forecast?.formats?.[0];
  const config = production?.config || {};
  const schedule = production?.schedule || {};
  const forecastFor = (c: Config): Config => {
    const p = c.production || {};
    return {
      channel_id: c.id,
      name: c.name,
      timezone: c.timezone || "UTC",
      monthly_budget_usd: c.budget?.monthly_limit_usd ?? 60,
      budget_scope: "api",
      billing_accounts: {},
      network_profile_id: c.network_profile_id || null,
      network_profile_version: c.network_profile_version || null,
      formats: [
        {
          id: "main",
          format: p.format || "story",
          config: structuredClone(
            ["story", "faceless"].includes(p.format || "story")
              ? p.story || {}
              : p.project_config || {},
          ),
          schedule: {
            videos_per_day: 1,
            weekdays: [
              ...new Set((c.schedule || []).map((s: Config) => s.weekday)),
            ],
            ready_stock: 0,
            test_videos: 0,
          },
        },
      ],
    };
  };
  const setup = async () => {
    setScenario({
      month: new Date().toISOString().slice(0, 7),
      channels: [forecastFor(channel)],
      accounts: [],
      workspace_monthly_limit_usd: workspaceLimit,
    });
    setResult(null);
    setVariants([]);
    setSelectedVariant(null);
    setError("");
    setNotice("");
    setSavedId("");
    setOpen(true);
    try {
      const saved = await api<Config[]>("/budget/scenarios");
      setSavedScenarios(
        saved.filter((s) =>
          s.scenario.channels.some((c: Config) => c.channel_id === channel.id),
        ),
      );
      const selected = saved.find(
        (s) =>
          s.id === channel.budget?.selected_scenario_id &&
          s.scenario.channels.some((c: Config) => c.channel_id === channel.id),
      );
      if (selected) {
        setScenario(structuredClone(selected.scenario));
        setSavedId(selected.id);
        setNotice(
          "Загружен сохранённый сценарий канала. Пересчитайте для актуальных тарифов и расходов.",
        );
      }
    } catch (e) {
      setError((e as Error).message);
    }
  };
  const patchChannel = (p: Config) =>
    setScenario((s: Config) => ({
      ...s,
      channels: s.channels.map((c: Config) =>
        c.channel_id === channel.id ? { ...c, ...p } : c,
      ),
    }));
  const patchProduction = (p: Config) =>
    patchChannel({
      formats: forecast.formats.map((f: Config) =>
        f.id === production.id ? { ...f, ...p } : f,
      ),
    });
  const prepareScenario = async (s: Config) => {
    const prepared = await post<Config>("/autotube/budget/prepare-scenario", s);
    setWorkflowPlans(prepared.plans || []);
    return prepared.scenario;
  };
  const saveScenario = async (s: Config) => {
    const prepared = await prepareScenario(s);
    const saved = await post<Config>("/budget/scenarios", {
      name: `${channel.name} · ${s.month}`,
      scenario: prepared,
    });
    setSavedScenarios((previous) => [saved, ...previous]);
    setSavedId(saved.id);
    setCalculatedScenario(saved.scenario);
    setResult(saved.calculation);
    return saved;
  };
  const saveDraft = async () => {
    setBusy(true);
    setError("");
    try {
      await saveScenario(scenario);
      setNotice(
        "Сохранена версия сметы. Рабочие профили и расписание не изменены.",
      );
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const patchSchedule = (p: Config) =>
    patchProduction({ schedule: { ...schedule, ...p } });
  const patchConfig = (p: Config) =>
    patchProduction({ config: { ...config, ...p } });
  const calculate = async (alternatives = false) => {
    setBusy(true);
    setError("");
    setProjection(null);
    try {
      const prepared = await prepareScenario(scenario);
      setCalculatedScenario(prepared);
      if (alternatives) {
        const r = await post<Config>("/budget/alternatives", prepared);
        setVariants(r.variants || []);
      } else setResult(await post("/budget/calculate", prepared));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const exportReport = () => {
    const url = URL.createObjectURL(
      new Blob([JSON.stringify({ scenario: calculatedScenario || scenario, result, variants, projection }, null, 2)], {
        type: "application/json",
      }),
    );
    const a = document.createElement("a");
    a.href = url;
    a.download = `felinema-budget-${channel.id}-${scenario.month}.json`;
    a.click();
    URL.revokeObjectURL(url);
  };
  const apply = async (s: Config) => {
    setBusy(true);
    try {
      const saved = await saveScenario(s);
      const applied = await post<Config>(
        `/autotube/channels/${channel.id}/budget/apply-scenario`,
        { scenario_id: saved.id },
      );
      const updated = applied.channel;
      onApply({
        production: updated.production,
        budget: updated.budget,
        schedule: updated.schedule,
        schedule_execution: updated.schedule_execution,
        timezone: updated.timezone,
      });
      setSelectedVariant(null);
      setOpen(false);
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  return (
    <>
      <button className="button primary" onClick={setup}>
        <Calculator size={16} />
        Рассчитать бюджет на месяц
      </button>
      {open && forecast && (
        <Modal
          title={`Бюджет на месяц · ${channel.name}`}
          wide
          onClose={() => setOpen(false)}
          error={error}
          onDismissError={() => setError("")}
        >
          <p className="microcopy">
            Режим «Что если». Расчёт не запускает генерацию, покупку подписки
            или публикацию. Рабочие настройки изменятся только после применения.
          </p>
          {notice && (
            <p className="notice" role="status">
              {notice}
            </p>
          )}
          {savedScenarios.length > 0 && (
            <div className="saved-budget-row">
              <Select
                label="Сохранённая смета"
                value={savedId}
                options={[
                  ["", "Выберите сохранённую версию"],
                  ...savedScenarios.map(
                    (s) =>
                      [
                        s.id,
                        `${s.name} · ${new Date(s.created).toLocaleString()}`,
                      ] as [string, string],
                  ),
                ]}
                onChange={setSavedId}
              />
              <button
                className="button subtle"
                disabled={!savedId}
                onClick={() => {
                  const saved = savedScenarios.find((s) => s.id === savedId);
                  if (saved) {
                    setScenario(structuredClone(saved.scenario));
                    setResult(null);
                    setVariants([]);
                    setSelectedVariant(null);
                    setNotice(
                      "Загружены параметры сметы. Пересчитайте для актуальных тарифов и расходов.",
                    );
                  }
                }}
              >
                Загрузить смету
              </button>
            </div>
          )}
          <div className="channel-two-columns budget-calculation">
            <section>
              {availableChannels.length > 1 && (
                <Section title="Каналы общего расчёта" open={false}>
                  <p className="microcopy">
                    Параметры ниже относятся к каналу «{channel.name}». Другие
                    отмеченные каналы включаются со своими настройками; общая
                    подписка распределяется по их потреблению. Применение
                    изменяет только текущий канал.
                  </p>
                  <div className="budget-channel-list">
                    {availableChannels.map((c) =>
                      c.id === channel.id ? (
                        <p key={c.id}>✓ {c.name} · текущий канал</p>
                      ) : (
                        <Toggle
                          key={c.id}
                          label={`Включить в смету · ${c.name}`}
                          value={scenario.channels.some(
                            (f: Config) => f.channel_id === c.id,
                          )}
                          onChange={(v) =>
                            setScenario({
                              ...scenario,
                              channels: v
                                ? [
                                    ...scenario.channels,
                                    {
                                      ...forecastFor(c),
                                      billing_accounts: {
                                        ...forecast.billing_accounts,
                                      },
                                    },
                                  ]
                                : scenario.channels.filter(
                                    (f: Config) => f.channel_id !== c.id,
                                  ),
                            })
                          }
                        />
                      ),
                    )}
                  </div>
                </Section>
              )}
              <div className="fields-row">
                <Field label="Календарный месяц">
                  <input
                    type="month"
                    value={scenario.month}
                    onChange={(e) =>
                      setScenario({ ...scenario, month: e.target.value })
                    }
                  />
                </Field>
                <NumberField
                  label="Новых видео в день"
                  value={schedule.videos_per_day}
                  min={0}
                  max={100}
                  onChange={(v) => patchSchedule({ videos_per_day: v })}
                />
              </div>
              <div className="inline-actions">
                <button className="button subtle" disabled={busy} onClick={async()=>{
                  setBusy(true);setError("");
                  try {
                    const prepared=await prepareScenario(scenario);
                    const value=await post<Config>("/budget/projection",{scenario:prepared,months:2});
                    setProjection(value);setCalculatedScenario(prepared);setResult(value.months[0]);
                  } catch(e) {setError((e as Error).message);} finally {setBusy(false);}
                }}>Прогноз остатков на 2 месяца</button>
                {[1, 2, 3].map((n) => (
                  <button
                    className="button subtle"
                    key={n}
                    onClick={() => patchSchedule({ videos_per_day: n })}
                  >
                    {n} в день
                  </button>
                ))}
                <button
                  className="text-button"
                  onClick={() =>
                    patchSchedule({ weekdays: [0, 1, 2, 3, 4, 5, 6] })
                  }
                >
                  Каждый день
                </button>
              </div>
              <div className="weekday-grid">
                {["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"].map((day, i) => (
                  <Toggle
                    key={i}
                    label={day}
                    value={schedule.weekdays?.includes(i)}
                    onChange={(v) =>
                      patchSchedule({
                        weekdays: v
                          ? [...schedule.weekdays, i]
                          : schedule.weekdays.filter((d: number) => d !== i),
                      })
                    }
                  />
                ))}
              </div>
              <div className="fields-row">
                <Field label="Начало работы">
                  <input
                    type="date"
                    value={schedule.start_date || ""}
                    onChange={(e) =>
                      patchSchedule({ start_date: e.target.value || null })
                    }
                  />
                </Field>
                <Field label="Окончание работы">
                  <input
                    type="date"
                    value={schedule.stop_date || ""}
                    onChange={(e) =>
                      patchSchedule({ stop_date: e.target.value || null })
                    }
                  />
                </Field>
              </div>
              {["story", "faceless"].includes(production.format) && (
                <>
                  <NumberField
                    label="Длительность каждого видео, с"
                    value={config.target_duration_seconds}
                    min={1}
                    max={7200}
                    onChange={(v) =>
                      patchConfig({ target_duration_seconds: v })
                    }
                  />
                  <div className="fields-row">
                    <NumberField
                      label="Новых изображений на выпуск"
                      value={config.generation_count}
                      min={1}
                      max={200}
                      onChange={(v) => patchConfig({ generation_count: v })}
                    />
                    <NumberField
                      label="Новый I2V-клип, с"
                      value={config.clip_seconds}
                      min={3}
                      max={10}
                      onChange={(v) => patchConfig({ clip_seconds: v })}
                    />
                  </div>
                  <Select
                    label="Режим анимации расчёта"
                    value={config.animation_mode}
                    options={[
                      ["loop", "Повтор / петли готовых клипов"],
                      ["continuous", "Новые клипы на всю длительность"],
                    ]}
                    onChange={(v) => patchConfig({ animation_mode: v })}
                  />
                </>
              )}
              <div className="fields-row">
                <NumberField
                  label="Готовый запас выпусков"
                  value={schedule.ready_stock}
                  min={0}
                  onChange={(v) => patchSchedule({ ready_stock: v })}
                />
                <NumberField
                  label="Тестовых выпусков в периоде"
                  value={schedule.test_videos}
                  min={0}
                  onChange={(v) => patchSchedule({ test_videos: v })}
                />
              </div>
              <NumberField
                label="Мой месячный бюджет, USD"
                value={forecast.monthly_budget_usd}
                min={0}
                step={1}
                onChange={(v) => patchChannel({ monthly_budget_usd: v })}
              />
              <Select
                label="Что ограничивает бюджет"
                value={forecast.budget_scope}
                options={[
                  ["api", "Внешнее потребление API"],
                  ["operational", "Полная эксплуатационная стоимость"],
                  ["cash_payment", "Предстоящий денежный платёж"],
                ]}
                onChange={(v) => patchChannel({ budget_scope: v })}
              />
              <AccountPlans scenario={scenario} onChange={setScenario} />
              <Section
                title="Локальные ресурсы и дополнительные расходы"
                open={false}
              >
                <NumberField
                  label="Измеренное время производства, мин/видео"
                  value={production.production_minutes_per_video ?? 0}
                  min={0}
                  step={0.1}
                  hint="Не задано — производительность неизвестна"
                  onChange={(v) =>
                    patchProduction({ production_minutes_per_video: v || null })
                  }
                />
                <div className="fields-row">
                  <NumberField
                    label="Потребление ПК, Вт"
                    value={production.power_watts ?? 0}
                    min={0}
                    onChange={(v) =>
                      patchProduction({ power_watts: v || null })
                    }
                  />
                  <NumberField
                    label="Электричество, USD/кВт·ч"
                    value={production.electricity_usd_per_kwh ?? 0}
                    min={0}
                    step={0.01}
                    onChange={(v) =>
                      patchProduction({ electricity_usd_per_kwh: v || null })
                    }
                  />
                </div>
                <NumberField
                  label="Прочие фиксированные расходы в месяц, USD"
                  value={forecast.fixed_monthly_usd || 0}
                  min={0}
                  step={0.1}
                  onChange={(v) => patchChannel({ fixed_monthly_usd: v })}
                />
                <p className="microcopy">Подписка назначенной сети учитывается отдельно один раз на общий аккаунт. Не включайте её повторно в прочие расходы.</p>
                <div className="fields-row">
                  <Field label="Прокси: ГБ на видео">
                    <input type="number" min={0} max={1000} step="0.01" value={production.proxy_gb_per_video ?? ""}
                      onChange={e=>patchProduction({proxy_gb_per_video:e.target.value===""?null:Number(e.target.value)})} />
                  </Field>
                  <Field label="Прокси: USD/ГБ">
                    <input type="number" min={0} max={1000} step="0.01" value={production.proxy_usd_per_gb ?? ""}
                      onChange={e=>patchProduction({proxy_usd_per_gb:e.target.value===""?null:Number(e.target.value)})} />
                  </Field>
                </div>
                <p className="microcopy">Если допущения не заданы, используются поля выбранного сетевого профиля. Неизвестный трафик не считается бесплатным.</p>
                <NumberField
                  label="Ожидаемые платные повторы, доля"
                  value={production.expected_paid_retries || 0}
                  min={0}
                  max={3}
                  step={0.05}
                  onChange={(v) =>
                    patchProduction({ expected_paid_retries: v })
                  }
                />
                <NumberField
                  label="Разовая настройка / бренд, USD"
                  value={forecast.setup_cost_usd || 0}
                  min={0}
                  step={0.1}
                  onChange={(v) => patchChannel({ setup_cost_usd: v })}
                />
                <Toggle
                  label="Включить настройку в этот месяц"
                  value={forecast.include_setup || false}
                  onChange={(v) => patchChannel({ include_setup: v })}
                />
              </Section>
              <div className="inline-actions">
                <button
                  className="button primary"
                  disabled={busy}
                  onClick={() => calculate()}
                >
                  Рассчитать
                </button>
                <button
                  className="button subtle"
                  disabled={busy}
                  onClick={() => calculate(true)}
                >
                  Подобрать варианты
                </button>
                <button
                  className="button subtle"
                  disabled={busy}
                  onClick={saveDraft}
                >
                  Сохранить смету без применения
                </button>
                <button className="button subtle" disabled={busy} onClick={async()=>{
                  setBusy(true);setError("");
                  try{const prepared=await prepareScenario(scenario);setMarginal(await post<Config>("/budget/marginal",{scenario:prepared,channel_id:channel.id}));}
                  catch(e){setError((e as Error).message);}finally{setBusy(false);}
                }}>Стоимость добавления канала</button>
              </div>
            </section>
            <section className="budget-result-panel">
              {workflowPlans.length > 0 && <section aria-label="Этапы AutoTube в смете" className="notice">
                <h4>Этапы AutoTube учтены в смете</h4>
                {workflowPlans.map((plan:Config)=><div key={`${plan.channel_id}:${plan.plan_id}`}>
                  <p>{plan.channel_name}: {money(plan.editorial_reservation_usd)} на выпуск</p>
                  {(plan.editorial_stages || []).map((stage:Config)=><p className="microcopy" key={stage.stage}>{editorialLabel[stage.stage] || stage.stage} · {stage.provider} · {stage.model}: {money(stage.estimated_usd)}</p>)}
                  {(plan.readiness_errors || []).map((message:string,index:number)=><p role="alert" key={index}>{message}</p>)}
                </div>)}
                <p className="microcopy">Проверка источников и редакционные модели берутся из сохранённых настроек канала. Подключение моделей и генерация этим расчётом не запускаются.</p>
              </section>}
              <h3>Потребление, стоимость и оплата</h3>
              {marginal && <section aria-label="Стоимость добавления канала" className="notice">
                <h4>Дополнительно к остальной группе</h4>
                <p>API: {money(marginal.additional?.api_usage_usd)} · Эксплуатация: {money(marginal.additional?.operational_usd)} · К оплате: {money(marginal.additional?.cash_payment_usd)}</p>
                {(marginal.assumptions || []).map((text:string,index:number)=><p className="microcopy" key={index}>{text}</p>)}
              </section>}
              {result ? (
                <>
                  <div className="budget-results">
                    <div>
                      <span>API с резервом</span>
                      <strong>
                        {money(result.total?.conservative_api_usd)}
                      </strong>
                    </div>
                    <div>
                      <span>Эксплуатация</span>
                      <strong>{money(result.total?.operational_usd)}</strong>
                    </div>
                    <div>
                      <span>К оплате</span>
                      <strong>{money(result.total?.cash_payment_usd)}</strong>
                    </div>
                  </div>
                  <p>
                    {result.total?.new_productions} новых выпусков ·{" "}
                    {result.total?.new_images} изображений ·{" "}
                    {result.total?.new_animation_seconds} с новых анимаций
                  </p>
                  {result.reconciliation && (
                    <section
                      className="notice budget-reconciliation"
                      aria-label="Сверка фактических расходов"
                    >
                      <h4>Факт и прогноз API до конца месяца</h4>
                      {result.reconciliation.as_of && (
                        <small>
                          Сверка на {String(result.reconciliation.as_of)}
                        </small>
                      )}
                      {result.reconciliation.available ? (
                        <>
                          <dl>
                            <div>
                              <dt>Учтено по API</dt>
                              <dd>
                                {money(
                                  result.reconciliation.actual
                                    ?.total_accounted_usd,
                                )}
                              </dd>
                            </div>
                            <div>
                              <dt>Из них настройка и брендинг</dt>
                              <dd>{money(result.reconciliation.actual?.categories?.setup?.total_accounted_usd)}</dd>
                            </div>
                            <div>
                              <dt>Осталось новых выпусков</dt>
                              <dd>
                                {typeof result.reconciliation
                                  .remaining_productions === "number" &&
                                Number.isFinite(
                                  result.reconciliation.remaining_productions,
                                )
                                  ? result.reconciliation.remaining_productions
                                  : "Неизвестно"}
                              </dd>
                            </div>
                            <div>
                              <dt>Обязательства незавершённых выпусков</dt>
                              <dd>
                                {money(
                                  result.reconciliation
                                    .remaining_episode_commitments_usd,
                                )}
                              </dd>
                            </div>
                            <div>
                              <dt>Прогноз API на конец месяца</dt>
                              <dd>
                                {money(
                                  result.reconciliation
                                    .end_of_month_accounted_api_usd,
                                )}
                              </dd>
                            </div>
                          </dl>
                          <p>
                            {typeof result.reconciliation
                              .end_of_month_accounted_api_usd !== "number" ||
                            !Number.isFinite(
                              result.reconciliation
                                .end_of_month_accounted_api_usd,
                            )
                              ? "Данных недостаточно для сравнения с общим лимитом API."
                              : result.reconciliation
                                    .within_workspace_api_limit === true
                                ? "Прогноз укладывается в общий лимит API."
                                : result.reconciliation
                                      .within_workspace_api_limit === false
                                  ? "Прогноз превышает общий лимит API."
                                  : "Данных недостаточно для сравнения с общим лимитом API."}
                          </p>
                        </>
                      ) : (
                        <p>Сверка с фактическими расходами пока недоступна.</p>
                      )}
                      <p className="microcopy">
                        Выше сохранён исходный расчёт полного месяца. Здесь
                        учтены данные журнала API и оставшееся производство.
                        Платежи за подписки и фактические списания со счёта
                        здесь не сверяются.
                      </p>
                    </section>
                  )}
                  <AccountProjectionSummary value={projection}/>
                  {(result.warnings || []).map((w: string, i: number) => (
                    <p className="notice" key={i}>
                      {w}
                    </p>
                  ))}
                  {(result.accounts || []).length > 0 && (
                    <details open>
                      <summary>Общие аккаунты · один платёж на группу</summary>
                      {result.accounts.map((a: Config) => (
                        <article className="account-summary" key={a.account_id}>
                          <h4>{a.name || a.account_id}</h4>
                          <dl>
                            <div>
                              <dt>Подписка в пересчёте на месяц</dt>
                              <dd>
                                {money(a.subscription_monthly_equivalent_usd)}
                              </dd>
                            </div>
                            <div>
                              <dt>Использовано включённой квоты</dt>
                              <dd>{money(a.included_used_usd)}</dd>
                            </div>
                            <div>
                              <dt>Использовано оплаченного баланса</dt>
                              <dd>{money(a.prepaid_used_usd)}</dd>
                            </div>
                            <div>
                              <dt>Предстоящий платёж</dt>
                              <dd>{money(a.cash_payment_usd)}</dd>
                            </div>
                          </dl>
                          <AccountPricingSummary value={a.plan_pricing}/>
                        </article>
                      ))}
                    </details>
                  )}
                  <details open>
                    <summary>Статьи сметы текущего канала</summary>
                    {(
                      result.channels?.find(
                        (c: Config) => c.channel_id === channel.id,
                      )?.formats?.[0]?.monthly_stages || []
                    ).map((s: Config, i: number) => (
                      <div className="budget-stage" key={i}>
                        <span>
                          {s.stage} · {s.model || s.provider}
                        </span>
                        <strong>{money(s.monthly_expected_usd)}</strong>
                      </div>
                    ))}
                  </details>
                  <button className="text-button" onClick={exportReport}>
                    <Download size={14} />
                    Экспорт сметы JSON
                  </button>
                  <button
                    className="button subtle"
                    onClick={() =>
                      setSelectedVariant({
                        name: "Текущий расчёт",
                        scenario,
                        calculation: result,
                        changes: [],
                      })
                    }
                  >
                    Просмотреть применение сценария
                  </button>
                  <details>
                    <summary>Методика, счета и ресурсы</summary>
                    <pre className="json-readout">
                      {JSON.stringify(result, null, 2)}
                    </pre>
                  </details>
                </>
              ) : (
                <p className="microcopy">
                  Выберите период и параметры. Неизвестный тариф или стоимость
                  электричества не будут показаны как ноль.
                </p>
              )}
              {variants.map((v, i) => (
                <article className="budget-variant" key={i}>
                  <h4>{v.name}</h4>
                  <p>
                    {money(v.calculation?.total?.conservative_api_usd)} API /
                    месяц ·{" "}
                    {v.within_budget ? "В лимите" : "Требует проверки лимита"}
                  </p>
                  {(v.changes || []).map((change: unknown, j: number) => (
                    <small key={j}>
                      {typeof change === "string"
                        ? change
                        : JSON.stringify(change)}
                    </small>
                  ))}
                  {(v.limitations || []).map((text: string, j: number) => (
                    <small key={j}>{text}</small>
                  ))}
                  <button
                    className="button subtle"
                    disabled={!v.applicable}
                    onClick={() => setSelectedVariant(v)}
                  >
                    Просмотреть и применить
                  </button>
                </article>
              ))}
              {selectedVariant && (
                <div className="notice">
                  <h4>Применить «{selectedVariant.name}»</h4>
                  <p>
                    Сохранит сценарий, исполнителей, лимит и даты расписания
                    текущего канала. Общие аккаунты останутся в смете группы;
                    другие профили не изменятся. Исходная смета принимается
                    отдельно после проверки. Расписание и публикация не
                    запускаются.
                  </p>
                  <pre className="json-readout">
                    {JSON.stringify(selectedVariant.changes, null, 2)}
                  </pre>
                  <button
                    className="button primary"
                    onClick={() => apply(selectedVariant.scenario)}
                  >
                    Применить к каналу
                  </button>
                  <button
                    className="text-button"
                    onClick={() => setSelectedVariant(null)}
                  >
                    Отмена
                  </button>
                </div>
              )}
            </section>
          </div>
        </Modal>
      )}
    </>
  );
}
