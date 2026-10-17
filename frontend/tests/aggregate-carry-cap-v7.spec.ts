import {test,expect} from "@playwright/test";
import {readFileSync,mkdirSync,writeFileSync} from "node:fs";
import {resolve} from "node:path";

test("aggregate unit and subscription caps require explicit loss order and survive save reload",async({page,request})=>{
  const headers={"X-Felinema":"1"};const original=await(await request.get("/api/autotube/config")).json();
  const story=JSON.parse(readFileSync(resolve("../docs/demo/v7/content-languages/config.json"),"utf8"));
  const config=structuredClone(original);config.editorial_review={...config.editorial_review,enabled:false};
  config.llm={...config.llm,model:""};config.agent_profiles={};const channel=config.channels[0];channel.llm=null;channel.agent_profiles=null;
  channel.production={...config.production,format:"story",story};
  const configured=await request.put("/api/autotube/config",{headers,data:{config}});expect(configured.ok(),await configured.text()).toBeTruthy();
  const model="gemini-synthetic-cap";
  const scenario={month:"2026-10",channels:[{channel_id:channel.id,name:channel.name,billing_accounts:{gemini:"shared"},formats:[{
    id:"main",config:story,schedule:{start_date:"2026-10-31"},production_minutes_per_video:0,power_watts:0,electricity_usd_per_kwh:0,
    supplementary_stages:[["input_token",.1],["output_token",.2]].map(([unit,cost])=>({stage:`fixture_${unit}`,provider:"gemini",model,unit,
      units:1,estimated_usd:cost,price_verified:true,price_status:"synthetic_fixture",source:"Synthetic arithmetic; not provider quote"}))}]}],
    accounts:[{account_id:"shared",provider:"gemini",name:"Синтетический общий предел",source:"Synthetic plan",
      included_model_units:[["input_token","10"],["output_token","3"]].map(([unit,units])=>({model_id:model,unit,units,
        rollover:{effective_from:"2026-10-01",ongoing:true,expires_after_months:1,source:"Synthetic monthly entitlement",
          no_carry_cap:unit==="output_token",max_per_grant_units:unit==="input_token"?"5":null}})),
      carryover_unit_credits:[{id:"old-input",model_id:model,unit:"input_token",units:"5",opening_month:"2026-10",
        available_on:"2026-09-01",expires_on:"2026-11-15",source:"Synthetic previous input tokens"}],
      carryover_credits:[{id:"old-usd",amount_usd:".2",opening_month:"2026-10",available_on:"2026-09-01",expires_on:"2026-12-31",source:"Synthetic separate USD grant"}],
      graduated_rates:[["input_token",".1"],["output_token",".2"]].map(([unit,price])=>({model_id:model,unit,bands:[{price_usd:price}]}))}]};
  const seeded=await request.post("/api/budget/scenarios",{headers,data:{name:"Aggregate cap fixture",scenario}});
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
    await dialog.getByRole("button",{name:"Добавить общий предел переноса",exact:true}).click();
    const project=async()=>{
      const pending=page.waitForResponse(r=>r.url().endsWith("/api/budget/projection")&&r.request().method()==="POST");
      await dialog.getByRole("button",{name:"Прогноз остатков на 2 месяца",exact:true}).click();const response=await pending;
      expect(response.ok(),await response.text()).toBeTruthy();return response.json();
    };
    const unknown=await project();expect(unknown.complete).toBe(false);expect(unknown.months[0].accounts[0].cash_payment_usd).toBeNull();
    await dialog.getByLabel("Общий предел 1 · вид остатка",{exact:true}).selectOption("unit");
    await dialog.getByLabel("Общий предел 1 · модель",{exact:true}).fill(model);
    await dialog.getByLabel("Общий предел 1 · единица",{exact:true}).fill("input_token");
    await dialog.getByLabel("Общий предел 1 · максимум единиц",{exact:true}).fill("6");
    await dialog.getByLabel("Общий предел 1 · без даты окончания",{exact:true}).check();
    await dialog.getByLabel("Общий предел 1 · источник условий",{exact:true}).fill("Synthetic max all carried input tokens; no invoice");
    const missingOrder=await project();expect(missingOrder.complete).toBe(false);
    await dialog.getByLabel("Общий предел 1 · какие остатки теряются первыми",{exact:true}).selectOption("newest_grant_first");
    const newest=await project();expect(newest.complete).toBe(true);expect(newest.months[1].accounts[0].cash_payment_usd).toBe(6.2);
    expect(newest.months[0].accounts[0].plan_pricing.carry_cap_flow[0].grant_losses[0].grant_id).toBe("@monthly:0");
    await dialog.getByLabel("Общий предел 1 · какие остатки теряются первыми",{exact:true}).selectOption("earliest_expiry_first");
    const earliest=await project();expect(earliest.complete).toBe(true);
    expect(earliest.months[0].accounts[0].plan_pricing.carry_cap_flow[0].grant_losses[0].grant_id).toBe("old-input");
    await dialog.getByRole("button",{name:"Добавить общий предел переноса",exact:true}).click();
    await dialog.getByLabel("Общий предел 2 · максимум USD",{exact:true}).fill("0.1");
    await dialog.getByLabel("Общий предел 2 · без даты окончания",{exact:true}).check();
    await dialog.getByLabel("Общий предел 2 · какие остатки теряются первыми",{exact:true}).selectOption("newest_grant_first");
    await dialog.getByLabel("Общий предел 2 · источник условий",{exact:true}).fill("Synthetic included USD aggregate cap; prepaid excluded");
    const combined=await project();expect(combined.complete).toBe(true);expect(combined.months[1].accounts[0].cash_payment_usd).toBe(6.3);
    const capflow=combined.months[0].accounts[0].plan_pricing.carry_cap_flow;
    expect(capflow.map((row:any)=>Number(row.balance_after))).toEqual([6,.1]);
    expect(combined.months[1].total.conservative_api_usd).toBe(9);
    const saving=page.waitForResponse(r=>r.url().endsWith("/api/budget/scenarios")&&r.request().method()==="POST");
    await dialog.getByRole("button",{name:"Сохранить смету без применения",exact:true}).click();const saved=await(await saving).json();
    const output=resolve("../docs/demo/v7/aggregate-carry-cap-browser");mkdirSync(output,{recursive:true});
    await dialog.getByRole("region",{name:"Применение общих пределов переноса"}).first().scrollIntoViewIfNeeded();
    await page.screenshot({path:resolve(output,"cap-flow.png"),fullPage:true});
    await dialog.getByRole("button",{name:"Закрыть",exact:true}).click();await page.reload();dialog=await open();
    await dialog.getByLabel("Сохранённая смета").selectOption(saved.id);await dialog.getByRole("button",{name:"Загрузить смету",exact:true}).click();
    await dialog.getByText("Общие подписки, балансы и квоты",{exact:true}).click();await dialog.getByText("Ступенчатые ставки и переносимые остатки",{exact:true}).click();
    await expect(dialog.getByLabel("Общий предел 1 · какие остатки теряются первыми",{exact:true})).toHaveValue("earliest_expiry_first");
    await expect(dialog.getByLabel("Общий предел 1 · максимум единиц",{exact:true})).toHaveValue("6");
    await expect(dialog.getByLabel("Общий предел 2 · максимум USD",{exact:true})).toHaveValue("0.1");
    const replay=await project();expect(replay.months.map((m:any)=>m.accounts)).toEqual(combined.months.map((m:any)=>m.accounts));
    await dialog.getByLabel("Общий предел 1 · источник условий",{exact:true}).scrollIntoViewIfNeeded();
    await page.screenshot({path:resolve(output,"saved-terms.png"),fullPage:true});
    expect(actions).toEqual([]);writeFileSync(resolve(output,"browser.json"),JSON.stringify({unknown,missingOrder,newest,earliest,combined,saved,paid_requests:0,provider_settlement_verified:false},null,2));
  }finally{const restored=await request.put("/api/autotube/config",{headers,data:{config:original}});expect(restored.ok(),await restored.text()).toBeTruthy();}
});
