import { useState } from "react";
import { Calculator, Download } from "lucide-react";
import { post } from "./api";
import type { Config } from "./api";
import { Modal } from "./StudioIdentity";
import { Field, NumberField, Select, Toggle, Section } from "./StudioTools";

const money = (value: unknown) =>
  typeof value === "number" && Number.isFinite(value)
    ? `$${value.toFixed(2)}`
    : "Неизвестно";
export function MonthlyBudget({
  channel,
  workspaceLimit,
  onApply,
}: {
  channel: Config;
  workspaceLimit: number;
  onApply: (patch: Config) => void;
}) {
  const [open, setOpen] = useState(false);
  const [scenario, setScenario] = useState<Config>({});
  const [result, setResult] = useState<Config | null>(null);
  const [variants, setVariants] = useState<Config[]>([]);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [selectedVariant, setSelectedVariant] = useState<Config | null>(null);
  const forecast = scenario.channels?.[0];
  const production = forecast?.formats?.[0];
  const config = production?.config || {};
  const schedule = production?.schedule || {};
  const setup = () => {
    const p = channel.production || {};
    setScenario({
      month: new Date().toISOString().slice(0, 7),
      channels: [
        {
          channel_id: channel.id,
          name: channel.name,
          timezone: channel.timezone || "UTC",
          monthly_budget_usd: channel.budget?.monthly_limit_usd ?? 60,
          budget_scope: "api",
          formats: [
            {
              id: "main",
              format: p.format || "story",
              config: structuredClone(
                ["story", "faceless"].includes(p.format)
                  ? p.story
                  : p.project_config,
              ),
              schedule: {
                videos_per_day: 1,
                weekdays: [
                  ...new Set(
                    (channel.schedule || []).map((s: Config) => s.weekday),
                  ),
                ],
                ready_stock: 0,
                test_videos: 0,
              },
            },
          ],
        },
      ],
      accounts: [],
      workspace_monthly_limit_usd: workspaceLimit,
    });
    setResult(null);
    setVariants([]);
    setError("");
    setOpen(true);
  };
  const patchChannel = (p: Config) =>
    setScenario((s: Config) => ({
      ...s,
      channels: [{ ...s.channels[0], ...p }],
    }));
  const patchProduction = (p: Config) =>
    patchChannel({ formats: [{ ...production, ...p }] });
  const patchSchedule = (p: Config) =>
    patchProduction({ schedule: { ...schedule, ...p } });
  const patchConfig = (p: Config) =>
    patchProduction({ config: { ...config, ...p } });
  const calculate = async (alternatives = false) => {
    setBusy(true);
    setError("");
    try {
      if (alternatives) {
        const r = await post<Config>("/budget/alternatives", scenario);
        setVariants(r.variants || []);
      } else setResult(await post("/budget/calculate", scenario));
    } catch (e) {
      setError((e as Error).message);
    } finally {
      setBusy(false);
    }
  };
  const exportReport = () => {
    const url = URL.createObjectURL(
      new Blob([JSON.stringify({ scenario, result, variants }, null, 2)], {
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
      const saved = await post<Config>("/budget/scenarios", {
        name: `${channel.name} · ${s.month}`,
        scenario: s,
      });
      const f = s.channels[0];
      const p = f.formats[0];
      onApply({
        production: {
          ...channel.production,
          ...(["story", "faceless"].includes(p.format)
            ? { story: p.config }
            : { project_config: p.config }),
        },
        budget: {
          ...channel.budget,
          monthly_limit_usd: f.monthly_budget_usd,
          limit_scope: (
            {
              api: "api",
              operational: "operating",
              cash_payment: "payments",
            } as Record<string, string>
          )[f.budget_scope],
          selected_scenario_id: saved.id,
        },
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
          <div className="channel-two-columns budget-calculation">
            <section>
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
                  label="Прокси / сервисы в месяц, USD"
                  value={forecast.fixed_monthly_usd || 0}
                  min={0}
                  step={0.1}
                  onChange={(v) => patchChannel({ fixed_monthly_usd: v })}
                />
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
              </div>
            </section>
            <section className="budget-result-panel">
              <h3>Потребление, стоимость и оплата</h3>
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
                            {result.reconciliation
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
                  {(result.warnings || []).map((w: string, i: number) => (
                    <p className="notice" key={i}>
                      {w}
                    </p>
                  ))}
                  <details open>
                    <summary>Статьи сметы</summary>
                    {(
                      result.channels?.[0]?.formats?.[0]?.monthly_stages || []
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
                    Сохранить бюджетный сценарий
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
                    Сохранит бюджетный сценарий, исполнителей и месячный лимит
                    этого канала. Исходная смета рабочего расписания принимается
                    отдельно после проверки. Расписание и публикация не
                    включаются.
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
