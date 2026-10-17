import {test,expect} from "@playwright/test";
import {readFileSync,mkdirSync,writeFileSync} from "node:fs";
import {resolve} from "node:path";

test("explicit monthly grant rollover retains terms and changes next-month cash without spending",async({page,request})=>{
  const headers={"X-Felinema":"1"};const original=await(await request.get("/api/autotube/config")).json();
  const story=JSON.parse(readFileSync(resolve("../docs/demo/v7/content-languages/config.json"),"utf8"));
  const config=structuredClone(original);config.editorial_review={...config.editorial_review,enabled:false};
  config.llm={...config.llm,model:""};config.agent_profiles={};const channel=config.channels[0];channel.llm=null;channel.agent_profiles=null;
  channel.production={...config.production,format:"story",story};
  const configured=await request.put("/api/autotube/config",{headers,data:{config}});expect(configured.ok(),await configured.text()).toBeTruthy();
  const scenario={month:"2026-10",channels:[{channel_id:channel.id,name:channel.name,billing_accounts:{fal:"shared"},formats:[{
    id:"main",config:story,schedule:{start_date:"2026-10-31"},production_minutes_per_video:0,power_watts:0,electricity_usd_per_kwh:0,
    supplementary_stages:[{stage:"synthetic-monthly-usage",provider:"fal",model:"synthetic-image",unit:"image",units:1,estimated_usd:.1,
      price_verified:true,price_status:"synthetic_fixture",source:"Synthetic fixture; not provider quote"}]}]}],
    accounts:[{account_id:"shared",provider:"fal",name:"Синтетический месячный план",included_credit_usd:1,source:"Synthetic allowance"}]};
  const seeded=await request.post("/api/budget/scenarios",{headers,data:{name:"Monthly entitlement fixture",scenario}});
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
    await dialog.getByText("Ступенчатые ставки и переносимые остатки",{exact:true}).click();
    await dialog.getByLabel("Тариф разрешает перенос месячной квоты USD",{exact:true}).check();
    const unknownWait=page.waitForResponse(r=>r.url().endsWith("/api/budget/calculate")&&r.request().method()==="POST");
    await dialog.getByRole("button",{name:"Рассчитать",exact:true}).click();const unknown=await(await unknownWait).json();
    expect(unknown.accounts[0].cash_payment_usd).toBeNull();
    await dialog.getByLabel("Условия переноса действуют без даты окончания",{exact:true}).check();
    await dialog.getByLabel("Срок переноса после месяца начисления",{exact:true}).fill("1");
    await dialog.getByLabel("По условиям нет лимита на новый переносимый остаток",{exact:true}).check();
    await dialog.getByLabel("Источник условий месячного переноса",{exact:true}).fill("Synthetic per-grant entitlement; not official balance");
    const project=async()=>{
      const pending=page.waitForResponse(r=>r.url().endsWith("/api/budget/projection")&&r.request().method()==="POST");
      await dialog.getByRole("button",{name:"Прогноз остатков на 2 месяца",exact:true}).click();
      const response=await pending;expect(response.ok(),await response.text()).toBeTruthy();return response.json();
    };
    const uncapped=await project();expect(uncapped.complete).toBe(true);expect(uncapped.months.map((m:any)=>m.accounts[0].cash_payment_usd)).toEqual([0,1.1]);
    const flow=uncapped.months[0].accounts[0].plan_pricing.monthly_credit_flow;
    expect(Number(flow.remaining_usd)).toBe(.9);expect(flow.expires_on).toBe("2026-11-30");
    await dialog.getByLabel("По условиям нет лимита на новый переносимый остаток",{exact:true}).uncheck();
    await dialog.getByLabel("Максимум нового переноса за месяц, USD",{exact:true}).fill("0.5");
    const capped=await project();expect(capped.complete).toBe(true);expect(capped.months[1].accounts[0].cash_payment_usd).toBe(1.5);
    expect(Number(capped.months[0].accounts[0].plan_pricing.monthly_credit_flow.cap_forfeited_usd)).toBe(.4);
    const saving=page.waitForResponse(r=>r.url().endsWith("/api/budget/scenarios")&&r.request().method()==="POST");
    await dialog.getByRole("button",{name:"Сохранить смету без применения",exact:true}).click();const saved=await(await saving).json();
    const output=resolve("../docs/demo/v7/monthly-rollover-browser");mkdirSync(output,{recursive:true});
    await dialog.getByRole("region",{name:"Последовательный прогноз остатков"}).scrollIntoViewIfNeeded();
    await page.screenshot({path:resolve(output,"projection.png"),fullPage:true});
    await dialog.getByRole("button",{name:"Закрыть",exact:true}).click();await page.reload();dialog=await open();
    await dialog.getByLabel("Сохранённая смета").selectOption(saved.id);await dialog.getByRole("button",{name:"Загрузить смету",exact:true}).click();
    await dialog.getByText("Общие подписки, балансы и квоты",{exact:true}).click();await dialog.getByText("Ступенчатые ставки и переносимые остатки",{exact:true}).click();
    await expect(dialog.getByLabel("Тариф разрешает перенос месячной квоты USD",{exact:true})).toBeChecked();
    await expect(dialog.getByLabel("Максимум нового переноса за месяц, USD",{exact:true})).toHaveValue("0.5");
    await expect(dialog.getByLabel("Срок переноса после месяца начисления",{exact:true})).toHaveValue("1");
    await expect(dialog.getByLabel("Право переноса действует для начислений с даты",{exact:true})).toHaveValue("2026-10-01");
    await dialog.getByLabel("Источник условий месячного переноса",{exact:true}).scrollIntoViewIfNeeded();
    await page.screenshot({path:resolve(output,"saved-terms.png"),fullPage:true});
    expect(actions).toEqual([]);writeFileSync(resolve(output,"browser.json"),JSON.stringify({uncapped,capped,saved,unknown,paid_requests:0,provider_settlement_verified:false},null,2));
  }finally{const restored=await request.put("/api/autotube/config",{headers,data:{config:original}});expect(restored.ok(),await restored.text()).toBeTruthy();}
});
