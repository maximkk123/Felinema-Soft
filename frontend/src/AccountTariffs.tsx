import type {Config} from "./api";
import {useState} from "react";
import {Field,Select,Toggle,Section} from "./StudioTools";

export function AccountTariffs({value:a,month,onChange}:{value:Config;month:string;onChange:(v:Config)=>void}) {
  const rates:Config[]=a.graduated_rates||[],credits:Config[]=a.carryover_credits||[];
  const rollover:Config|null=a.monthly_credit_rollover||null;
  const [expiryModes,setExpiryModes]=useState<Record<string,string>>({});
  const patch=(change:Config)=>onChange({...a,...change});
  const rate=(index:number,change:Config)=>patch({graduated_rates:rates.map((r,i)=>i===index?{...r,...change}:r)});
  const credit=(index:number,change:Config)=>patch({carryover_credits:credits.map((r,i)=>i===index?{...r,...change}:r)});
  return <Section title="Ступенчатые ставки и переносимые остатки" open={false}>
    <p className="microcopy">Условия вводятся по вашему тарифу. Ступени применяются к объёму сверх включённой квоты;
      сумма и остатки рассчитываются для общего аккаунта. Неизвестная ставка или срок не считаются нулём.
      Прогноз не подтверждает списание у провайдера и не разрешает оплату.</p>
    <p className="microcopy">Денежные лимиты учитывают расход без кредитных скидок и повышаются при более дорогом плане.
      Для платного запуска ставка должна помещаться в проверенный тариф модели или согласованную сумму одного запроса;
      неизвестная единица и недостаточный резерв останавливают отправку.</p>
    <Field label="Часовой пояс платёжного аккаунта"><input value={a.billing_timezone||"UTC"} maxLength={100}
      placeholder="Europe/Moscow" onChange={e=>patch({billing_timezone:e.target.value})}/></Field>
    {!Object.keys(a.included_units||{}).length&&!(a.included_model_units||[]).length&&<>
      <Toggle label="Тариф разрешает перенос месячной квоты USD" value={!!rollover}
        onChange={v=>patch({monthly_credit_rollover:v?{effective_from:`${month}-01`,effective_through:null,ongoing:false,expires_after_months:null,max_per_grant_usd:null,no_carry_cap:false,source:""}:null})}/>
      {rollover&&<fieldset className="account-plan"><legend>Условия нового месячного переноса</legend>
        <Field label="Право переноса действует для начислений с даты"><input type="date" value={rollover.effective_from||""}
          onChange={e=>patch({monthly_credit_rollover:{...rollover,effective_from:e.target.value||null}})}/></Field>
        <Toggle label="Условия переноса действуют без даты окончания" value={rollover.ongoing||false}
          onChange={v=>patch({monthly_credit_rollover:{...rollover,ongoing:v,effective_through:null}})}/>
        {!rollover.ongoing&&<Field label="Последняя дата начисления с правом переноса"><input type="date" value={rollover.effective_through||""}
          onChange={e=>patch({monthly_credit_rollover:{...rollover,effective_through:e.target.value||null}})}/></Field>}
        <p className="microcopy">Право на перенос определяется на дату начисления: первое число месяца платёжного аккаунта. Отсутствующая дата окончания сама по себе не означает бессрочные условия.</p>
        <Field label="Срок переноса после месяца начисления"><input type="number" min={1} max={24} step={1}
          placeholder="Неизвестно" value={rollover.expires_after_months??""} onChange={e=>patch({monthly_credit_rollover:{...rollover,expires_after_months:e.target.value===""?null:Number(e.target.value)}})}/></Field>
        <Toggle label="По условиям нет лимита на новый переносимый остаток" value={rollover.no_carry_cap||false}
          onChange={v=>patch({monthly_credit_rollover:{...rollover,no_carry_cap:v,max_per_grant_usd:null}})}/>
        {!rollover.no_carry_cap&&<Field label="Максимум нового переноса за месяц, USD"><input type="number" min={0} step="any"
          placeholder="Неизвестно" value={rollover.max_per_grant_usd??""} onChange={e=>patch({monthly_credit_rollover:{...rollover,max_per_grant_usd:e.target.value||null}})}/></Field>}
        <Field label="Источник условий месячного переноса"><input maxLength={2000} value={rollover.source||""}
          onChange={e=>patch({monthly_credit_rollover:{...rollover,source:e.target.value}})}/></Field>
        <p className="microcopy">Срок отсчитывается от месяца начисления. Например, один месяц для октябрьской квоты означает действие до конца ноября.
          Лимит ограничивает только новый остаток этого начисления; прежние остатки не продлеваются. Совместимые модели сохраняются от исходной квоты.
          Это прогноз по введённым условиям, не подтверждённый баланс провайдера.</p>
      </fieldset>}
    </>}
    {rates.map((r,i)=><fieldset key={i} className="account-plan"><legend>Ступенчатый тариф {i+1}</legend>
      <Field label={`Модель ступенчатого тарифа ${i+1}`}><input value={r.model_id} maxLength={200}
        onChange={e=>rate(i,{model_id:e.target.value})}/></Field>
      <Field label={`Единица ступенчатого тарифа ${i+1}`}><input value={r.unit} maxLength={100}
        placeholder="image" onChange={e=>rate(i,{unit:e.target.value})}/></Field>
      <Field label={`Единиц в цене тарифа ${i+1}`}><input type="number" min="0.000001" step="any" value={r.quantity}
        onChange={e=>rate(i,{quantity:e.target.value})}/></Field>
      <p className="microcopy">ID модели и единица должны совпадать со статьёй сметы. Для цены за миллион токенов укажите 1000000 единиц.
        Границы считаются от начала оплачиваемого объёма за месяц; каждая ступень оплачивает только свою часть.</p>
      {r.bands.map((b:Config,j:number)=><div key={j} className="fields-row">
        <Field label={`Граница ступени ${i+1}.${j+1}`}><input type="number" min="0.000001" step="any"
          placeholder="Без верхней границы" value={b.up_to??""} onChange={e=>rate(i,{bands:r.bands.map((v:Config,k:number)=>k===j?{...v,up_to:e.target.value||null}:v)})}/></Field>
        <Field label={`Цена ступени ${i+1}.${j+1}, USD`}><input type="number" min={0} step="any" value={b.price_usd}
          onChange={e=>rate(i,{bands:r.bands.map((v:Config,k:number)=>k===j?{...v,price_usd:e.target.value}:v)})}/></Field>
        {r.bands.length>1&&<button className="text-button" onClick={()=>rate(i,{bands:r.bands.filter((_:Config,k:number)=>k!==j)})}>Удалить ступень {i+1}.{j+1}</button>}
      </div>)}
      <button className="button subtle" disabled={r.bands.length>=100||r.bands.at(-1)?.up_to==null}
        onClick={()=>rate(i,{bands:[...r.bands,{up_to:null,price_usd:""}]})}>Добавить следующую ступень {i+1}</button>
      <p className="microcopy">Перед добавлением следующей ступени задайте границу предыдущей. Пустая последняя граница означает неограниченный объём.</p>
      <button className="text-button" onClick={()=>patch({graduated_rates:rates.filter((_,k)=>k!==i)})}>Удалить тариф {i+1}</button>
    </fieldset>)}
    <button className="button subtle" disabled={rates.length>=100} onClick={()=>patch({graduated_rates:[...rates,
      {model_id:"",unit:"image",quantity:"1",bands:[{up_to:null,price_usd:""}]}]})}>Добавить ступенчатый тариф</button>
    {credits.map((c,i)=><fieldset key={c.id} className="account-plan"><legend>Переносимый остаток {i+1}</legend>
      <p className="microcopy">{c.basis==="forecast_projection"?"Остаток из прогноза. Провайдер его не подтверждал.":"Открывающий остаток, введённый пользователем."}</p>
      <Field label={`Кредит ${i+1} · сумма, USD`}><input type="number" min={0} step="any" value={c.amount_usd}
        onChange={e=>credit(i,{amount_usd:e.target.value})}/></Field>
      <Field label={`Кредит ${i+1} · начальный месяц`}><input type="month" value={c.opening_month}
        onChange={e=>credit(i,{opening_month:e.target.value})}/></Field>
      <Field label={`Кредит ${i+1} · доступен с`}><input type="date" value={c.available_on}
        onChange={e=>credit(i,{available_on:e.target.value})}/></Field>
      <Select label={`Кредит ${i+1} · источник`} value={c.origin} options={[["included","Включён в подписку"],["prepaid","Уже оплачен отдельно"]]}
        onChange={v=>credit(i,{origin:v})}/>
      <Select label={`Кредит ${i+1} · срок`} value={expiryModes[c.id]||(c.never_expires?"never":c.expires_on?"date":"unknown")}
        options={[["unknown","Неизвестно"],["date","Действует до даты"],["never","По условиям не сгорает"]]}
        onChange={v=>{setExpiryModes(previous=>({...previous,[c.id]:v}));credit(i,{never_expires:v==="never",expires_on:v==="date"?c.expires_on:null});}}/>
      {(c.expires_on||expiryModes[c.id]==="date")&&<Field label={`Кредит ${i+1} · последний день`}><input type="date" value={c.expires_on||""}
        onChange={e=>credit(i,{expires_on:e.target.value||null})}/></Field>}
      <Field label={`Кредит ${i+1} · совместимые модели`}><input value={(c.eligible_models||[]).join(", ")}
        placeholder="Пусто — все модели этого аккаунта" onChange={e=>credit(i,{eligible_models:e.target.value.split(",").map(v=>v.trim()).filter(Boolean)})}/></Field>
      <Field label={`Кредит ${i+1} · источник условий`}><input maxLength={2000} value={c.source}
        onChange={e=>credit(i,{source:e.target.value})}/></Field>
      <button className="text-button" onClick={()=>patch({carryover_credits:credits.filter((_,k)=>k!==i)})}>Удалить остаток {i+1}</button>
    </fieldset>)}
    <button className="button subtle" disabled={credits.length>=200} onClick={()=>patch({carryover_credits:[...credits,
      {id:crypto.randomUUID(),amount_usd:"",opening_month:month,available_on:`${month}-01`,expires_on:null,never_expires:false,
        origin:"included",eligible_models:[],source:"",basis:"user_opening_balance"}]})}>Добавить переносимый остаток</button>
    <Toggle label="Оплаченный баланс и новые пополнения по условиям не сгорают" value={a.prepaid_never_expires||false}
      onChange={v=>patch({prepaid_never_expires:v,...(v?{prepaid_expires:null}:{})})}/>
    <p className="microcopy">Один остаток не включайте одновременно в обычный баланс и в список переносимых кредитов.
      Остатки расходуются по сроку сгорания, затем по доступности и ID. При одинаковой дате порядок каналов задаётся их постоянными ID.
      Для следующего месяца используйте последовательный прогноз, чтобы не начислить исходную сумму повторно.</p>
  </Section>;
}

const amount=(v:unknown)=>{
  if(v==null||!Number.isFinite(Number(v)))return "Неизвестно";
  const n=Number(v);return n>0&&n<.000001?"< $0.000001":`$${n.toLocaleString("ru-RU",{maximumFractionDigits:6})}`;
};

export function AccountPricingSummary({value}:{value:Config}) {
  if(!value)return null;
  return <section aria-label="Ступенчатая цена и перенос кредитов">
    <p className="microcopy">Прогноз условий аккаунта · {value.billing_timezone}. Это не выписка провайдера.
      Цена после квоты единиц: {amount(value.priced_after_unit_quota_usd)}.</p>
    {value.monthly_credit_flow&&(Number(value.monthly_credit_flow.opening_usd)>0||value.monthly_credit_flow.rollover_declared)&&<section aria-label="Остаток месячной квоты USD">
      <p className="microcopy">Месячное начисление · до {value.monthly_credit_flow.expires_on||"Неизвестно"}. {value.monthly_credit_flow.rollover_eligible===true?"Начисление имеет право на перенос.":value.monthly_credit_flow.rollover_eligible===null?"Право переноса неизвестно.":"Это начисление не переносится."}</p>
      <table aria-label="Движение месячной квоты"><thead><tr><th>Начислено</th><th>Использовано</th><th>Истекло</th><th>Осталось</th></tr></thead>
        <tbody><tr><td>{amount(value.monthly_credit_flow.opening_usd)}</td><td>{amount(value.monthly_credit_flow.used_usd)}</td><td>{amount(value.monthly_credit_flow.expired_usd)}</td><td>{amount(value.monthly_credit_flow.remaining_usd)}</td></tr></tbody></table>
      <p className="microcopy">В истёкшей сумме потеря из-за лимита: {amount(value.monthly_credit_flow.cap_forfeited_usd)}. Это часть списания, не дополнительный расход.</p>
    </section>}
    {value.unit_quota_flow?.length>0&&<table aria-label="Квоты по точным единицам"><thead><tr><th>Модель · единица</th><th>Включено</th><th>Использовано</th><th>Не использовано</th></tr></thead>
      <tbody>{value.unit_quota_flow.map((q:Config)=><tr key={`${q.model_id}:${q.unit}`}><td>{q.model_id} · {q.unit}<small> · до {q.expires_on}</small></td>
        <td>{q.opening_units}</td><td>{q.used_units??"Неизвестно"}</td><td>{q.unused_units??"Неизвестно"}</td></tr>)}</tbody></table>}
    {value.credit_flow?.length>0&&<table><thead><tr><th>Остаток</th><th>В начале</th><th>Использовано</th><th>Истекло</th><th>Осталось</th></tr></thead>
      <tbody>{value.credit_flow.map((c:Config)=><tr key={c.id}><td>{c.source}<small>{c.basis==="forecast_projection"?" · прогнозный":" · введённый"}</small></td>
        <td>{amount(c.opening_usd)}</td><td>{amount(c.used_usd)}</td><td>{amount(c.expired_usd)}</td><td>{amount(c.remaining_usd)}</td></tr>)}</tbody></table>}
    <details><summary>Порядок расходования и ступени</summary><p className="microcopy">Дата платёжного календаря → дата канала → постоянный ID канала → формат → этап → модель → единица.
      Суммы распределяются в микродолларах после однократного округления общего счёта.</p>
      {value.allocation_order?.map((e:Config,i:number)=><p key={i} className="microcopy">{e.date} · {e.channel_id} · {e.model} · {e.stage}: {amount(e.metered_usd)}</p>)||<p>Точный порядок списаний с неизвестными условиями не рассчитан.</p>}
    </details>
  </section>;
}

export function AccountProjectionSummary({value}:{value:Config|null}) {
  if(!value)return null;
  return <section aria-label="Последовательный прогноз остатков" className="notice">
    <h4>Остатки по месяцам</h4><p>Это прогноз календаря. Исходный баланс сохранён, пополнения и списания у провайдера не выполнялись.</p>
    {value.months.map((m:Config)=><div key={m.month}><strong>{m.month}</strong>
      {m.accounts.map((a:Config)=><div key={a.account_id}><p>{a.name}: к оплате {amount(a.cash_payment_usd)}</p><AccountPricingSummary value={a.plan_pricing}/></div>)}</div>)}
    {value.blockers?.map((v:string,i:number)=><p key={i} role="alert">{v}</p>)}
  </section>;
}
