import type {Config} from "./api";
import {Field,Toggle} from "./StudioTools";

export function UnitRolloverTerms({value,month,index,onChange}:{value:Config;month:string;index:number;onChange:(v:Config)=>void}) {
  const terms:Config|null=value.rollover||null;
  const patch=(change:Config)=>onChange({...value,rollover:{...terms,...change}});
  const label=(text:string)=>`Квота ${index} · ${text}`;
  return <section aria-label={`Перенос точной квоты ${index}`}>
    <Toggle label={label("переносить остаток по условиям тарифа")} value={!!terms}
      onChange={enabled=>onChange({...value,rollover:enabled?{effective_from:`${month}-01`,effective_through:null,ongoing:false,
        expires_after_months:null,max_per_grant_units:null,no_carry_cap:false,source:""}:null})}/>
    {terms&&<fieldset className="account-plan"><legend>{value.model_id||"Модель"} · {value.unit||"Единица"}: новые начисления</legend>
      <Field label={label("право переноса с даты")}><input type="date" value={terms.effective_from||""}
        onChange={e=>patch({effective_from:e.target.value||null})}/></Field>
      <Toggle label={label("условия без даты окончания")} value={terms.ongoing||false}
        onChange={ongoing=>patch({ongoing,effective_through:null})}/>
      {!terms.ongoing&&<Field label={label("последняя дата начисления с переносом")}><input type="date" value={terms.effective_through||""}
        onChange={e=>patch({effective_through:e.target.value||null})}/></Field>}
      <Field label={label("срок после месяца начисления")}><input type="number" min={1} max={24} step={1} placeholder="Неизвестно"
        value={terms.expires_after_months??""} onChange={e=>patch({expires_after_months:e.target.value===""?null:Number(e.target.value)})}/></Field>
      <Toggle label={label("нет лимита нового переноса")} value={terms.no_carry_cap||false}
        onChange={no_carry_cap=>patch({no_carry_cap,max_per_grant_units:null})}/>
      {!terms.no_carry_cap&&<Field label={label("максимум остатка одного начисления, единиц")}><input type="number" min={0} step="any"
        placeholder="Неизвестно" value={terms.max_per_grant_units??""} onChange={e=>patch({max_per_grant_units:e.target.value||null})}/></Field>}
      <Field label={label("источник условий переноса")}><input maxLength={2000} value={terms.source||""}
        onChange={e=>patch({source:e.target.value})}/></Field>
      <p className="microcopy">Право проверяется на первое число месяца аккаунта. Срок 1 месяц у октябрьского начисления заканчивается 30 ноября.
        Лимит относится к одному новому начислению в этой единице, не к сумме старых остатков. Модель, единица и срок старого гранта сохраняются.
        Пустые условия неизвестны; прогноз не подтверждает доступный баланс провайдера.</p>
    </fieldset>}
  </section>;
}

export function UnitOpeningBalances({value,month,onChange}:{value:Config;month:string;onChange:(v:Config)=>void}) {
  const credits:Config[]=value.carryover_unit_credits||[];
  const patch=(index:number,change:Config)=>onChange({...value,carryover_unit_credits:credits.map((c,i)=>i===index?{...c,...change}:c)});
  return <section aria-label="Открывающие остатки точных единиц">
    <p className="microcopy">Ранее заработанные единицы вводятся отдельно от новых месячных квот. Не дублируйте одно начисление.
      Остатки разных моделей и единиц не обмениваются на деньги или друг на друга.</p>
    {credits.map((c,i)=>{
      const label=(text:string)=>`Остаток единиц ${i+1} · ${text}`;
      return <fieldset key={c.id} className="account-plan"><legend>Остаток единиц {i+1}</legend>
        <p className="microcopy">{c.basis==="forecast_projection"?"Прогнозный остаток; не подтверждён провайдером.":"Открывающий остаток, введённый пользователем."}</p>
        <Field label={label("модель")}><input value={c.model_id} maxLength={200} onChange={e=>patch(i,{model_id:e.target.value})}/></Field>
        <Field label={label("единица")}><input value={c.unit} maxLength={100} onChange={e=>patch(i,{unit:e.target.value})}/></Field>
        <Field label={label("количество")}><input type="number" min={0} step="any" value={c.units} onChange={e=>patch(i,{units:e.target.value})}/></Field>
        <Field label={label("начальный месяц")}><input type="month" value={c.opening_month} onChange={e=>patch(i,{opening_month:e.target.value})}/></Field>
        <Field label={label("доступен с")}><input type="date" value={c.available_on} onChange={e=>patch(i,{available_on:e.target.value})}/></Field>
        <Toggle label={label("по условиям не сгорает")} value={c.never_expires||false}
          onChange={never_expires=>patch(i,{never_expires,expires_on:null})}/>
        {!c.never_expires&&<Field label={label("последний день действия")}><input type="date" value={c.expires_on||""}
          onChange={e=>patch(i,{expires_on:e.target.value||null})}/></Field>}
        <Field label={label("источник условий")}><input maxLength={2000} value={c.source} onChange={e=>patch(i,{source:e.target.value})}/></Field>
        <button className="text-button" onClick={()=>onChange({...value,carryover_unit_credits:credits.filter((_,k)=>k!==i)})}>Удалить остаток единиц {i+1}</button>
      </fieldset>;
    })}
    <button className="button subtle" disabled={credits.length>=200} onClick={()=>onChange({...value,carryover_unit_credits:[...credits,
      {id:crypto.randomUUID(),model_id:"",unit:"",units:"",opening_month:month,available_on:`${month}-01`,expires_on:null,
        never_expires:false,source:"",basis:"user_opening_balance"}]})}>Добавить остаток единиц</button>
  </section>;
}

export function UnitCreditSummary({monthly,opening}:{monthly:Config[];opening:Config[]}) {
  const table=(rows:Config[],label:string)=><table aria-label={label}><thead><tr><th>Модель · единица · срок</th><th>В начале</th><th>Использовано</th><th>Истекло</th><th>Осталось</th></tr></thead>
    <tbody>{rows.map((row:Config)=><tr key={row.id||`${row.model_id}:${row.unit}`}><td>{row.model_id} · {row.unit}<small> · до {row.expires_on||"не задано"}</small>
      {row.rollover_declared&&<small>{row.rollover_eligible===true?" · перенос разрешён для начисления":row.rollover_eligible===null?" · условия неизвестны":" · начисление без переноса"}</small>}
      {Number(row.cap_forfeited_units)>0&&<small> · из-за лимита истекло {row.cap_forfeited_units}</small>}</td>
      <td>{row.opening_units}</td><td>{row.used_units??"Неизвестно"}</td><td>{row.expired_units??"Неизвестно"}</td><td>{row.remaining_units??"Неизвестно"}</td></tr>)}</tbody></table>;
  return <>{monthly?.length>0&&table(monthly,"Квоты по точным единицам")}
    {opening?.length>0&&table(opening,"Движение перенесённых единиц")}</>;
}
