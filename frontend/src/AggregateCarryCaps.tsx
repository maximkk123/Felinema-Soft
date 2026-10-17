import type {Config} from "./api";
import {Field,Select,Toggle} from "./StudioTools";

export function AggregateCarryCaps({value,month,onChange}:{value:Config;month:string;onChange:(v:Config)=>void}) {
  const caps:Config[]=value.carry_balance_caps||[];
  const patch=(index:number,change:Config)=>onChange({...value,carry_balance_caps:caps.map((c,i)=>i===index?{...c,...change}:c)});
  return <section aria-label="Совокупные пределы переносимых остатков">
    <p className="microcopy">Общий предел проверяется в конце месяца аккаунта после обычного сгорания и лимита одного начисления.
      Он ограничивает сумму уже доступных переносимых грантов. Будущие начисления и отдельно оплаченный денежный баланс не списываются.</p>
    {caps.map((cap,i)=>{
      const label=(text:string)=>`Общий предел ${i+1} · ${text}`;
      return <fieldset key={i} className="account-plan"><legend>Общий предел переноса {i+1}</legend>
        <Select label={label("вид остатка")} value={cap.kind} options={[["included_usd","USD-кредиты подписки"],["unit","Точная модель и единица"]]}
          onChange={kind=>patch(i,{kind,model_id:kind==="unit"?"":null,unit:kind==="unit"?"":null,maximum:null})}/>
        {cap.kind==="unit"&&<>
          <Field label={label("модель")}><input maxLength={200} value={cap.model_id||""} onChange={e=>patch(i,{model_id:e.target.value})}/></Field>
          <Field label={label("единица")}><input maxLength={100} value={cap.unit||""} onChange={e=>patch(i,{unit:e.target.value})}/></Field>
        </>}
        <Field label={label(cap.kind==="unit"?"максимум единиц":"максимум USD")}><input type="number" min={0} step="any" placeholder="Неизвестно"
          value={cap.maximum??""} onChange={e=>patch(i,{maximum:e.target.value||null})}/></Field>
        <Field label={label("действует на даты закрытия с")}><input type="date" value={cap.effective_from||""}
          onChange={e=>patch(i,{effective_from:e.target.value||null})}/></Field>
        <Toggle label={label("без даты окончания")} value={cap.ongoing||false} onChange={ongoing=>patch(i,{ongoing,effective_through:null})}/>
        {!cap.ongoing&&<Field label={label("последняя дата закрытия")}><input type="date" value={cap.effective_through||""}
          onChange={e=>patch(i,{effective_through:e.target.value||null})}/></Field>}
        <Select label={label("какие остатки теряются первыми")} value={cap.overflow_order||""}
          options={[["","Неизвестно"],["newest_grant_first","Самые новые начисления"],["earliest_expiry_first","Ближайший срок сгорания"]]}
          onChange={overflow_order=>patch(i,{overflow_order:overflow_order||null})}/>
        <Field label={label("источник условий")}><input maxLength={2000} value={cap.source||""} onChange={e=>patch(i,{source:e.target.value})}/></Field>
        <p className="microcopy">Порядок потерь берётся из условий тарифа. Приложение не выбирает его за провайдера.
          Истечение и потеря от общего предела учитываются один раз; сроки и модели оставшихся грантов не изменяются.</p>
        <button className="text-button" onClick={()=>onChange({...value,carry_balance_caps:caps.filter((_,k)=>k!==i)})}>Удалить общий предел {i+1}</button>
      </fieldset>;
    })}
    <button className="button subtle" disabled={caps.length>=101} onClick={()=>onChange({...value,carry_balance_caps:[...caps,
      {kind:"included_usd",maximum:null,model_id:null,unit:null,effective_from:`${month}-01`,effective_through:null,ongoing:false,
        overflow_order:null,source:""}]})}>Добавить общий предел переноса</button>
  </section>;
}

export function AggregateCarrySummary({value}:{value:Config[]}) {
  if(!value?.length)return null;
  return <section aria-label="Применение общих пределов переноса">
    <h5>Совокупный остаток после закрытия месяца</h5>
    {value.map((cap,i)=><div key={i} className="notice">
      <p>{cap.kind==="unit"?`${cap.model_id} · ${cap.unit}`:"USD-кредиты подписки"} · {cap.assessment_date}
        {cap.applied===true?" · предел применён":cap.applied===false?" · вне периода действия":" · расчёт неизвестен"}</p>
      <table aria-label={`Общий остаток ${i+1}`}><thead><tr><th>До предела</th><th>Потеря</th><th>После предела</th></tr></thead>
        <tbody><tr><td>{cap.balance_before??"Неизвестно"}</td><td>{cap.forfeited??"Неизвестно"}</td><td>{cap.balance_after??"Неизвестно"}</td></tr></tbody></table>
      <p className="microcopy">Источник: {cap.source||"Не указан"}. Порядок: {cap.overflow_order==="newest_grant_first"?"новые начисления первыми":cap.overflow_order==="earliest_expiry_first"?"ближайший срок сгорания первым":"неизвестен"}.
        Потеря уже включена в истёкшие остатки. Это прогноз, не списание у провайдера.</p>
      {cap.grant_losses?.length>0&&<details><summary>Потери по грантам</summary>{cap.grant_losses.map((row:Config)=><p className="microcopy" key={row.grant_id}>
        {row.grant_id} · доступен {row.available_on} · истекает {row.expires_on||"без даты"} · потеря {row.forfeited}</p>)}</details>}
    </div>)}
  </section>;
}
