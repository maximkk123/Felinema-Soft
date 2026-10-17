import {test,expect} from "@playwright/test";
import {readFileSync,mkdirSync,writeFileSync} from "node:fs";
import {resolve} from "node:path";

test("dimensional rollover and dated opening units survive real save reload without spending",async({page,request})=>{
  const headers={"X-Felinema":"1"};const original=await(await request.get("/api/autotube/config")).json();
  const story=JSON.parse(readFileSync(resolve("../docs/demo/v7/content-languages/config.json"),"utf8"));
  const config=structuredClone(original);config.editorial_review={...config.editorial_review,enabled:false};
  config.llm={...config.llm,model:""};config.agent_profiles={};const channel=config.channels[0];channel.llm=null;channel.agent_profiles=null;
  channel.production={...config.production,format:"story",story};
  const configured=await request.put("/api/autotube/config",{headers,data:{config}});expect(configured.ok(),await configured.text()).toBeTruthy();
  const model="gemini-synthetic-units";
  const scenario={month:"2026-10",channels:[{channel_id:channel.id,name:channel.name,billing_accounts:{gemini:"shared"},formats:[{
    id:"main",config:story,schedule:{start_date:"2026-10-31"},production_minutes_per_video:0,power_watts:0,electricity_usd_per_kwh:0,
    supplementary_stages:[["input_token",.1],["output_token",.2]].map(([unit,cost])=>({stage:`fixture_${unit}`,provider:"gemini",model,unit,
      units:1,estimated_usd:cost,price_verified:true,price_status:"synthetic_fixture",source:"Synthetic arithmetic; not official quote"}))}]}],
    accounts:[{account_id:"shared",provider:"gemini",name:"Синтетический перенос единиц",source:"Synthetic plan",
      included_model_units:[["input_token","10"],["output_token","3"]].map(([unit,units])=>({model_id:model,unit,units})),
      graduated_rates:[["input_token",".1"],["output_token",".2"]].map(([unit,price])=>({model_id:model,unit,bands:[{price_usd:price}]}))}]};
  const seeded=await request.post("/api/budget/scenarios",{headers,data:{name:"Unit entitlement fixture",scenario}});
  expect(seeded.ok(),await seeded.text()).toBeTruthy();const fixture=await seeded.json();const actions:string[]=[];
  page.on("request",r=>{if(r.method()==="POST"&&/\/api\/(jobs$|.*\/test$|.*\/start$|.*\/uploads$)/.test(r.url()))actions.push(r.url());});
  const open=async()=>{
    await page.getByRole("button",{name:"AutoTube",exact:true}).click();await page.getByRole("tab",{name:"Каналы и календарь",exact:true}).click();
    await page.getByRole("button",{name:"API и бюджет",exact:true}).click();await page.getByRole("button",{name:"Рассчитать бюджет на месяц",exact:true}).click();return page.getByRole("dialog");
  };
  try{
    await page.goto("/");let dialog=await open();await dialog.getByLabel("Сохранённая смета").selectOption(fixture.id);
    await dialog.getByRole("button",{name:"Загрузить смету",exact:true}).click();
    await dialog.getByText("Общие подписки, балансы и квоты",{exact:true}).click();
    await dialog.getByLabel("Квота 1 · переносить остаток по условиям тарифа",{exact:true}).check();
    const calculate=async()=>{
      const pending=page.waitForResponse(r=>r.url().endsWith("/api/budget/calculate")&&r.request().method()==="POST");
      await dialog.getByRole("button",{name:"Рассчитать",exact:true}).click();const response=await pending;
      expect(response.ok(),await response.text()).toBeTruthy();return response.json();
    };
    const unknown=await calculate();expect(unknown.accounts[0].cash_payment_usd).toBeNull();
    for(const index of [1,2]){
      if(index===2)await dialog.getByLabel(`Квота ${index} · переносить остаток по условиям тарифа`,{exact:true}).check();
      await dialog.getByLabel(`Квота ${index} · условия без даты окончания`,{exact:true}).check();
      await dialog.getByLabel(`Квота ${index} · срок после месяца начисления`,{exact:true}).fill("1");
      await dialog.getByLabel(`Квота ${index} · нет лимита нового переноса`,{exact:true}).check();
      await dialog.getByLabel(`Квота ${index} · источник условий переноса`,{exact:true}).fill("Synthetic explicit unit terms; not provider confirmed");
    }
    const project=async()=>{
      const pending=page.waitForResponse(r=>r.url().endsWith("/api/budget/projection")&&r.request().method()==="POST");
      await dialog.getByRole("button",{name:"Прогноз остатков на 2 месяца",exact:true}).click();const response=await pending;
      expect(response.ok(),await response.text()).toBeTruthy();return response.json();
    };
    const uncapped=await project();expect(uncapped.complete).toBe(true);expect(uncapped.months.map((m:any)=>m.accounts[0].cash_payment_usd)).toEqual([0,6.1]);
    expect(uncapped.months[1].total.conservative_api_usd).toBe(9);
    await dialog.getByLabel("Квота 1 · нет лимита нового переноса",{exact:true}).uncheck();
    await dialog.getByLabel("Квота 1 · максимум остатка одного начисления, единиц",{exact:true}).fill("5");
    await dialog.getByText("Ступенчатые ставки и переносимые остатки",{exact:true}).click();
    await dialog.getByRole("button",{name:"Добавить остаток единиц",exact:true}).click();
    await dialog.getByLabel("Остаток единиц 1 · модель",{exact:true}).fill(model);
    await dialog.getByLabel("Остаток единиц 1 · единица",{exact:true}).fill("input_token");
    await dialog.getByLabel("Остаток единиц 1 · количество",{exact:true}).fill("0.25");
    await dialog.getByLabel("Остаток единиц 1 · последний день действия",{exact:true}).fill("2026-10-31");
    await dialog.getByLabel("Остаток единиц 1 · источник условий",{exact:true}).fill("Synthetic opening quarter token; user entered");
    const capped=await project();expect(capped.complete).toBe(true);expect(capped.months[1].accounts[0].cash_payment_usd).toBe(6.5);
    const first=capped.months[0].accounts[0].plan_pricing;
    expect(Number(first.unit_credit_flow[0].used_units)).toBe(.25);expect(Number(first.unit_credit_flow[0].remaining_units)).toBe(0);
    expect(Number(first.unit_quota_flow[0].cap_forfeited_units)).toBe(4.25);
    const saving=page.waitForResponse(r=>r.url().endsWith("/api/budget/scenarios")&&r.request().method()==="POST");
    await dialog.getByRole("button",{name:"Сохранить смету без применения",exact:true}).click();const saved=await(await saving).json();
    const output=resolve("../docs/demo/v7/unit-rollover-browser");mkdirSync(output,{recursive:true});
    await dialog.getByRole("region",{name:"Последовательный прогноз остатков"}).scrollIntoViewIfNeeded();
    await page.screenshot({path:resolve(output,"projection.png"),fullPage:true});
    await dialog.getByRole("button",{name:"Закрыть",exact:true}).click();await page.reload();dialog=await open();
    await dialog.getByLabel("Сохранённая смета").selectOption(saved.id);await dialog.getByRole("button",{name:"Загрузить смету",exact:true}).click();
    await dialog.getByText("Общие подписки, балансы и квоты",{exact:true}).click();
    await expect(dialog.getByLabel("Квота 1 · максимум остатка одного начисления, единиц",{exact:true})).toHaveValue("5");
    await expect(dialog.getByLabel("Квота 2 · нет лимита нового переноса",{exact:true})).toBeChecked();
    await dialog.getByText("Ступенчатые ставки и переносимые остатки",{exact:true}).click();
    await expect(dialog.getByLabel("Остаток единиц 1 · количество",{exact:true})).toHaveValue("0.25");
    await expect(dialog.getByLabel("Остаток единиц 1 · последний день действия",{exact:true})).toHaveValue("2026-10-31");
    const reloaded=await project();expect(reloaded.months.map((m:any)=>m.accounts)).toEqual(capped.months.map((m:any)=>m.accounts));
    await dialog.getByLabel("Остаток единиц 1 · источник условий",{exact:true}).scrollIntoViewIfNeeded();
    await page.screenshot({path:resolve(output,"saved-opening.png"),fullPage:true});
    expect(actions).toEqual([]);writeFileSync(resolve(output,"browser.json"),JSON.stringify({unknown,uncapped,capped,saved,paid_requests:0,provider_settlement_verified:false},null,2));
  }finally{const restored=await request.put("/api/autotube/config",{headers,data:{config:original}});expect(restored.ok(),await restored.text()).toBeTruthy();}
});
