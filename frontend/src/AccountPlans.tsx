import { useEffect, useState } from "react";
import { api } from "./api";
import type { Config } from "./api";
import { Field, NumberField, Select, Toggle, Section } from "./StudioTools";
import { AccountTariffs } from "./AccountTariffs";
import { UnitRolloverTerms } from "./UnitCreditControls";

export function AccountPlans({
  scenario,
  onChange,
}: {
  scenario: Config;
  onChange: (v: Config) => void;
}) {
  const [services, setServices] = useState<Config[]>([]);
  const [error, setError] = useState("");
  useEffect(() => {
    api<Config[]>("/provider-services")
      .then(setServices)
      .catch((e) => setError(e.message));
  }, []);
  const accounts: Config[] = scenario.accounts || [];
  const remove = (id: string) =>
    onChange({
      ...scenario,
      accounts: accounts.filter((a) => a.account_id !== id),
      channels: scenario.channels.map((c: Config) => ({
        ...c,
        billing_accounts: Object.fromEntries(
          Object.entries(c.billing_accounts || {}).filter(
            ([, value]) => value !== id,
          ),
        ),
      })),
    });
  const add = () => {
    const account = {
      account_id: crypto.randomUUID(),
      provider: "fal",
      name: `Общий аккаунт ${accounts.length + 1}`,
      api_access: true,
      request_limits: { requests_per_minute: null, max_parallel: null },
      monthly_fee_usd: 0,
      annual_upfront_usd: null,
      annual_payment_due: false,
      included_credit_usd: 0,
      included_units: {},
      included_model_units: [],
      eligible_models: [],
      included_expires: null,
      prepaid_balance_usd: 0,
      prepaid_expires: null,
      minimum_topup_usd: 0,
      topup_increment_usd: 0,
      overage_allowed: true,
      source: "",
      checked_at: null,
      user_estimate: true,
    };
    onChange({
      ...scenario,
      accounts: [...accounts, account],
      channels: scenario.channels.map((c: Config) => ({
        ...c,
        billing_accounts: {
          ...c.billing_accounts,
          fal: c.billing_accounts?.fal || account.account_id,
        },
      })),
    });
  };
  return (
    <Section title="Общие подписки, балансы и квоты" open={false}>
      <p className="microcopy">
        Один аккаунт учитывается один раз для всех включённых каналов. Здесь
        задаются условия расчёта. После применения сценария к каналу лимиты
        запросов и одновременных операций действуют при генерации. Покупок,
        пополнений и проверки личного кабинета не происходит.
      </p>
      {accounts.map((account) => (
        <AccountCard
          key={account.account_id}
          value={account}
          month={scenario.month}
          services={services}
          onChange={(next) => {
            const channels =
              next.provider === account.provider
                ? scenario.channels
                : scenario.channels.map((c: Config) => {
                    const bindings = { ...c.billing_accounts };
                    if (bindings[account.provider] === account.account_id) {
                      delete bindings[account.provider];
                      bindings[next.provider] = account.account_id;
                    }
                    return { ...c, billing_accounts: bindings };
                  });
            onChange({
              ...scenario,
              channels,
              accounts: accounts.map((a) =>
                a.account_id === next.account_id ? next : a,
              ),
            });
          }}
          onRemove={() => remove(account.account_id)}
        />
      ))}
      <button
        className="button subtle"
        disabled={accounts.length >= 100}
        onClick={add}
      >
        Добавить общий аккаунт
      </button>
      {accounts.length > 0 && (
        <div className="account-bindings">
          <h4>К каким аккаунтам относится потребление</h4>
          {scenario.channels.map((channel: Config) => (
            <div key={channel.channel_id} className="account-binding">
              <strong>{channel.name || channel.channel_id}</strong>
              {[...new Set(accounts.map((a) => a.provider))].map((provider) => (
                <Select
                  key={provider}
                  label={`${channel.name || channel.channel_id} · аккаунт ${provider}`}
                  value={channel.billing_accounts?.[provider] || ""}
                  options={[
                    ["", "Без общего тарифа · оплата по использованию"],
                    ...accounts
                      .filter((a) => a.provider === provider)
                      .map((a) => [a.account_id, a.name] as [string, string]),
                  ]}
                  onChange={(value) =>
                    onChange({
                      ...scenario,
                      channels: scenario.channels.map((c: Config) =>
                        c.channel_id !== channel.channel_id
                          ? c
                          : {
                              ...c,
                              billing_accounts: value
                                ? { ...c.billing_accounts, [provider]: value }
                                : Object.fromEntries(
                                    Object.entries(
                                      c.billing_accounts || {},
                                    ).filter(([key]) => key !== provider),
                                  ),
                            },
                      ),
                    })
                  }
                />
              ))}
            </div>
          ))}
        </div>
      )}
      {error && (
        <p role="alert" className="notice error">
          {error}
        </p>
      )}
    </Section>
  );
}

function AccountCard({
  value: a,
  month,
  services,
  onChange,
  onRemove,
}: {
  value: Config;
  month: string;
  services: Config[];
  onChange: (v: Config) => void;
  onRemove: () => void;
}) {
  const [quotaMode, setQuotaMode] = useState(
    a.included_model_units?.length ? "scoped_units" : Object.keys(a.included_units || {}).length ? "units" : "credit",
  );
  const patch = (p: Config) => onChange({ ...a, ...p });
  const service = services.find((s) => s.provider === a.provider);
  const models: Config[] = service?.models || [];
  const unitEntries = Object.entries(a.included_units || {});
  const modelOptions: [string, string][] = models.map((m) => [
    m.id,
    `${m.name} · ${m.price?.unit || "единица модели"}`,
  ]);
  const allModels = [
    ...modelOptions,
    ...unitEntries
      .filter(([id]) => !models.some((m) => m.id === id))
      .map(([id]) => [id, id] as [string, string]),
  ];
  const firstUnused = models.find(
    (m) => !Object.hasOwn(a.included_units || {}, m.id),
  );
  const providerOptions: [string, string][] = services
    .filter((s) => s.authentication !== "none" && s.provider !== "youtube")
    .map((s) => [s.provider, s.name]);
  if (!providerOptions.some(([id]) => id === a.provider))
    providerOptions.unshift([a.provider, a.provider]);
  return (
    <article className="account-plan" aria-label={a.name}>
      <Field label="Название общего аккаунта">
        <input
          maxLength={200}
          value={a.name}
          onChange={(e) => patch({ name: e.target.value })}
        />
      </Field>
      <Select
        label="Провайдер общего аккаунта"
        value={a.provider}
        options={providerOptions}
        onChange={(v) =>
          patch({
            provider: v,
            eligible_models: [],
            included_units: {},
            included_model_units: [],
            included_credit_usd: 0,
            graduated_rates: [],
            carryover_credits: [],
            carryover_unit_credits: [],
            carry_balance_caps: [],
            monthly_credit_rollover: null,
            user_estimate: true,
          })
        }
      />
      <Select
        label="Этот тариф включает доступ к API"
        value={a.api_access === true ? "yes" : a.api_access === false ? "no" : "unknown"}
        options={[["yes", "Да"], ["no", "Нет — запуск запрещён"], ["unknown", "Неизвестно"]]}
        onChange={(v) => patch({ api_access: v === "yes" ? true : v === "no" ? false : null })}
      />
      {!a.api_access && (
        <p className="notice">
          Веб-подписка не даёт API-доступ автоматически. Её квоты нельзя
          использовать как подтверждение доступности генерации.
        </p>
      )}
      <p className="microcopy">
        Общие пределы аккаунта задаются по условиям вашего тарифа. Пустое поле
        означает неизвестный предел. Ожидание квоты сохраняет этап; неизвестный
        исход отправки удерживает слот до сверки. Эти значения не подтверждают
        остаток квоты у провайдера.
      </p>
      {([
        ["requests_per_minute", "Запросов в минуту на общий аккаунт", 1000000],
        ["max_parallel", "Одновременных операций общего аккаунта", 1000],
      ] as const).map(([key, label, max]) => (
        <Field key={key} label={label}>
          <input type="number" min={1} max={max} step={1}
            placeholder="Неизвестно" value={a.request_limits?.[key] ?? ""}
            onChange={(e) => patch({ request_limits: { ...a.request_limits,
              [key]: e.target.value === "" ? null : Number(e.target.value) } })} />
        </Field>
      ))}
      <Select
        label="Период оплаты подписки"
        value={a.annual_upfront_usd == null ? "monthly" : "annual"}
        options={[
          ["monthly", "Ежемесячно / без подписки"],
          ["annual", "Годовая предоплата"],
        ]}
        onChange={(v) =>
          patch(
            v === "annual"
              ? { annual_upfront_usd: 0, monthly_fee_usd: 0 }
              : { annual_upfront_usd: null, annual_payment_due: false },
          )
        }
      />
      {a.annual_upfront_usd == null ? (
        <NumberField
          label="Подписка за месяц, USD"
          value={a.monthly_fee_usd || 0}
          min={0}
          step={0.01}
          onChange={(v) => patch({ monthly_fee_usd: v })}
        />
      ) : (
        <>
          <NumberField
            label="Годовая предоплата, USD"
            value={a.annual_upfront_usd}
            min={0}
            step={1}
            onChange={(v) => patch({ annual_upfront_usd: v })}
          />
          <Toggle
            label="Годовой платёж предстоит в выбранном месяце"
            value={a.annual_payment_due || false}
            onChange={(v) => patch({ annual_payment_due: v })}
          />
          <p className="microcopy">
            Для эксплуатации используется 1/12 годовой суммы; денежный платёж
            зависит от отметки выше.
          </p>
        </>
      )}
      <Select
        label="Включённая квота"
        value={quotaMode}
        options={[
          ["credit", "Кредиты в USD"],
          ["units", "Единицы отдельных моделей"],
          ["scoped_units", "Точные единицы модели и квоты"],
        ]}
        onChange={(v) => {
          setQuotaMode(v);
          patch({ included_credit_usd: 0, included_units: {},included_model_units:[],monthly_credit_rollover:v==="credit"?a.monthly_credit_rollover:null });
        }}
      />
      {quotaMode === "credit" ? (
        <NumberField
          label="Включено кредитов, USD"
          value={a.included_credit_usd || 0}
          min={0}
          step={0.01}
          onChange={(v) => patch({ included_credit_usd: v })}
        />
      ) : quotaMode==="scoped_units" ? <>
        {(a.included_model_units||[]).map((quota:Config,index:number)=><div key={index} className="quota-row">
          <Field label={`Модель точной квоты ${index+1}`}><input value={quota.model_id} maxLength={200}
            onChange={event=>patch({included_model_units:a.included_model_units.map((q:Config,i:number)=>i===index?{...q,model_id:event.target.value}:q)})}/></Field>
          <Field label={`Единица точной квоты ${index+1}`}><input value={quota.unit} maxLength={100} placeholder="input_token"
            onChange={event=>patch({included_model_units:a.included_model_units.map((q:Config,i:number)=>i===index?{...q,unit:event.target.value}:q)})}/></Field>
          <Field label={`Количество точной квоты ${index+1}`}><input type="number" min={0} step="any" value={quota.units}
            onChange={event=>patch({included_model_units:a.included_model_units.map((q:Config,i:number)=>i===index?{...q,units:event.target.value}:q)})}/></Field>
          <UnitRolloverTerms value={quota} month={month} index={index+1}
            onChange={next=>patch({included_model_units:a.included_model_units.map((q:Config,i:number)=>i===index?next:q)})}/>
          <button className="text-button" onClick={()=>patch({included_model_units:a.included_model_units.filter((_:Config,i:number)=>i!==index)})}>Удалить точную квоту {index+1}</button>
        </div>)}
        <button className="text-button" disabled={(a.included_model_units||[]).length>=100}
          onClick={()=>patch({included_model_units:[...(a.included_model_units||[]),{model_id:"",unit:"",units:""}]})}>Добавить точную квоту</button>
        <p className="microcopy">Укажите единицу из сметы: входные токены, выходные токены, изображения и секунды не взаимозаменяемы.
          Каждая квота расходуется один раз общим аккаунтом.</p>
      </> : (
        <>
          {unitEntries.map(([id, units], i) => (
            <div className="quota-row" key={i}>
              <Select
                label={`Модель квоты ${i + 1}`}
                value={id}
                options={allModels.filter(
                  ([key]) =>
                    key === id || !Object.hasOwn(a.included_units, key),
                )}
                onChange={(key) =>
                  patch({
                    included_units: Object.fromEntries(
                      unitEntries.map(([old, q]) => [
                        old === id ? key : old,
                        q,
                      ]),
                    ),
                  })
                }
              />
              <NumberField
                label={`Количество единиц квоты ${i + 1}`}
                value={Number(units)}
                min={0}
                step={0.001}
                onChange={(v) =>
                  patch({ included_units: { ...a.included_units, [id]: v } })
                }
              />
              <button
                className="text-button"
                onClick={() =>
                  patch({
                    included_units: Object.fromEntries(
                      unitEntries.filter(([key]) => key !== id),
                    ),
                  })
                }
              >
                Удалить квоту {i + 1}
              </button>
            </div>
          ))}
          <button
            className="text-button"
            disabled={!firstUnused}
            onClick={() => {
              if (firstUnused)
                patch({
                  included_units: { ...a.included_units, [firstUnused.id]: 0 },
                });
            }}
          >
            Добавить квоту модели
          </button>
          <p className="microcopy">
            Количество соответствует единицам расхода модели в смете. Квоты
            разных моделей не складываются в одну взаимозаменяемую сумму.
            Если модель использует несколько единиц, выберите точную квоту с явной единицей.
          </p>
        </>
      )}
      <Field label="Квота действует до">
        <input
          type="date"
          value={a.included_expires || ""}
          onChange={(e) => patch({ included_expires: e.target.value || null })}
        />
      </Field>
      <details>
        <summary>Ограничить квоту выбранными моделями</summary>
        <p className="microcopy">
          Пустой список означает все модели этого аккаунта.
        </p>
        <div className="account-models">
          {models.map((m) => (
            <Toggle
              key={m.id}
              label={m.name}
              value={(a.eligible_models || []).includes(m.id)}
              onChange={(v) =>
                patch({
                  eligible_models: v
                    ? [...a.eligible_models, m.id]
                    : a.eligible_models.filter((id: string) => id !== m.id),
                })
              }
            />
          ))}
        </div>
      </details>
      <div className="fields-row">
        <NumberField
          label="Уже оплаченный баланс, USD"
          value={a.prepaid_balance_usd || 0}
          min={0}
          step={0.01}
          onChange={(v) => patch({ prepaid_balance_usd: v })}
        />
        <Field label="Баланс действует до">
          <input
            type="date"
            value={a.prepaid_expires || ""}
            onChange={(e) => patch({ prepaid_expires: e.target.value || null,...(e.target.value?{prepaid_never_expires:false}:{}) })}
          />
        </Field>
      </div>
      <div className="fields-row">
        <NumberField
          label="Минимальное пополнение, USD"
          value={a.minimum_topup_usd || 0}
          min={0}
          step={0.01}
          onChange={(v) => patch({ minimum_topup_usd: v })}
        />
        <NumberField
          label="Шаг пополнения, USD"
          value={a.topup_increment_usd || 0}
          min={0}
          step={0.01}
          onChange={(v) => patch({ topup_increment_usd: v })}
        />
      </div>
      <Toggle
        label="Тариф разрешает доплату сверх квоты"
        value={a.overage_allowed ?? true}
        onChange={(v) => patch({ overage_allowed: v })}
      />
      <AccountTariffs value={a} month={month} onChange={onChange}/>
      <Field label="Источник условий тарифа">
        <input
          maxLength={2000}
          value={a.source || ""}
          placeholder="Ссылка или описание условий вашего аккаунта"
          onChange={(e) => patch({ source: e.target.value })}
        />
      </Field>
      <Field label="Дата проверки условий">
        <input
          type="date"
          value={a.checked_at || ""}
          onChange={(e) => patch({ checked_at: e.target.value || null })}
        />
      </Field>
      <Toggle
        label="Пользовательская оценка условий"
        value={a.user_estimate ?? true}
        onChange={(v) => patch({ user_estimate: v })}
      />
      <button className="text-button" onClick={onRemove}>
        Удалить общий аккаунт
      </button>
    </article>
  );
}
