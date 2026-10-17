import {test,expect} from "@playwright/test";
import {readFileSync,mkdirSync,writeFileSync} from "node:fs";
import {resolve} from "node:path";

test("model quotas preserve input and output token units through calculate save reload",async({page,request})=>{
  const headers={"X-Felinema":"1"};
  const original=await(await request.get("/api/autotube/config")).json();
  const story=JSON.parse(readFileSync(resolve("../docs/demo/v7/content-languages/config.json"),"utf8"));
  const config=structuredClone(original);config.editorial_review={...config.editorial_review,enabled:false};
  config.llm={...config.llm,model:""};config.agent_profiles={};
  const channel=config.channels[0];channel.llm=null;channel.agent_profiles=null;channel.production={...config.production,format:"story",story};
  const configured=await request.put("/api/autotube/config",{headers,data:{config}});
  expect(configured.ok(),await configured.text()).toBeTruthy();
  const model="gemini-synthetic-dimensional";
  const scenario={month:"2026-10",channels:[{channel_id:channel.id,name:channel.name,billing_accounts:{gemini:"shared"},formats:[{
    id:"main",config:story,schedule:{start_date:"2026-10-01",stop_date:"2026-10-01"},production_minutes_per_video:0,power_watts:0,electricity_usd_per_kwh:0,
    supplementary_stages:[["input_token",.5],["output_token",1]].map(([unit,cost])=>({stage:`fixture_${unit}`,provider:"gemini",model,unit,
      units:50,estimated_usd:cost,price_verified:true,price_status:"synthetic_fixture",source:"Synthetic arithmetic only; no official quote"}))}]}],
    accounts:[{account_id:"shared",provider:"gemini",name:"Синтетические токены",included_units:{[model]:100},source:"Synthetic test, not provider settlement",
      graduated_rates:[["input_token",".01"],["output_token",".02"]].map(([unit,price])=>({model_id:model,unit,bands:[{price_usd:price}]}))}]};
  const seeded=await request.post("/api/budget/scenarios",{headers,data:{name:"Dimensional synthetic fixture",scenario}});
  expect(seeded.ok(),await seeded.text()).toBeTruthy();const fixture=await seeded.json();
  const paid:string[]=[];page.on("request",r=>{if(r.method()==="POST"&&/\/api\/(jobs$|.*\/test$|.*\/start$|.*\/uploads$)/.test(r.url()))paid.push(r.url());});
  const open=async()=>{
    await page.getByRole("button",{name:"AutoTube",exact:true}).click();
    await page.getByRole("tab",{name:"Каналы и календарь",exact:true}).click();
    await page.getByRole("button",{name:"API и бюджет",exact:true}).click();
    await page.getByRole("button",{name:"Рассчитать бюджет на месяц",exact:true}).click();
    return page.getByRole("dialog");
  };
  try {
    await page.goto("/");let dialog=await open();
    await dialog.getByLabel("Сохранённая смета").selectOption(fixture.id);
    await dialog.getByRole("button",{name:"Загрузить смету",exact:true}).click();
    const beforePending=page.waitForResponse(r=>r.url().endsWith("/api/budget/calculate")&&r.request().method()==="POST");
    await dialog.getByRole("button",{name:"Рассчитать",exact:true}).click();
    const before=await(await beforePending).json();expect(before.accounts[0].known).toBe(false);expect(before.accounts[0].cash_payment_usd).toBeNull();
    await dialog.getByText("Общие подписки, балансы и квоты",{exact:true}).click();
    await dialog.getByLabel("Включённая квота",{exact:true}).selectOption("scoped_units");
    for(const [index,unit,count] of [[1,"input_token","50"],[2,"output_token","20"]] as const){
      await dialog.getByRole("button",{name:"Добавить точную квоту",exact:true}).click();
      await dialog.getByLabel(`Модель точной квоты ${index}`,{exact:true}).fill(model);
      await dialog.getByLabel(`Единица точной квоты ${index}`,{exact:true}).fill(unit);
      await dialog.getByLabel(`Количество точной квоты ${index}`,{exact:true}).fill(count);
    }
    const afterPending=page.waitForResponse(r=>r.url().endsWith("/api/budget/calculate")&&r.request().method()==="POST");
    await dialog.getByRole("button",{name:"Рассчитать",exact:true}).click();
    const afterResponse=await afterPending;expect(afterResponse.ok(),await afterResponse.text()).toBeTruthy();const after=await afterResponse.json();
    expect(after.accounts[0].known).toBe(true);expect(after.accounts[0].cash_payment_usd).toBe(.6);
    expect(after.total.conservative_api_usd).toBe(1.5);
    await expect(dialog.getByRole("table",{name:"Квоты по точным единицам"})).toContainText("input_token");
    await expect(dialog.getByRole("table",{name:"Квоты по точным единицам"})).toContainText("output_token");
    const saving=page.waitForResponse(r=>r.url().endsWith("/api/budget/scenarios")&&r.request().method()==="POST");
    await dialog.getByRole("button",{name:"Сохранить смету без применения",exact:true}).click();
    const saved=await(await saving).json();expect(saved.scenario.accounts[0].included_units).toEqual({});
    expect(saved.scenario.accounts[0].included_model_units.map((q:any)=>q.unit)).toEqual(["input_token","output_token"]);
    const output=resolve("../docs/demo/v7/account-dimensional-browser");mkdirSync(output,{recursive:true});
    await dialog.getByRole("table",{name:"Квоты по точным единицам"}).scrollIntoViewIfNeeded();
    await page.screenshot({path:resolve(output,"quotas.png"),fullPage:true});
    await dialog.getByRole("button",{name:"Закрыть",exact:true}).click();await page.reload();dialog=await open();
    await dialog.getByLabel("Сохранённая смета").selectOption(saved.id);await dialog.getByRole("button",{name:"Загрузить смету",exact:true}).click();
    await dialog.getByText("Общие подписки, балансы и квоты",{exact:true}).click();
    await expect(dialog.getByLabel("Включённая квота",{exact:true})).toHaveValue("scoped_units");
    await expect(dialog.getByLabel("Единица точной квоты 1",{exact:true})).toHaveValue("input_token");
    await expect(dialog.getByLabel("Единица точной квоты 2",{exact:true})).toHaveValue("output_token");
    await expect(dialog.getByLabel("Количество точной квоты 2",{exact:true})).toHaveValue("20");
    expect(paid).toEqual([]);
    writeFileSync(resolve(output,"browser.json"),JSON.stringify({before:before.accounts,after:after.accounts,conservative:after.total.conservative_api_usd,
      saved_quota:saved.scenario.accounts[0].included_model_units,paid_requests:0,live_provider_verified:false},null,2));
  } finally {
    const restored=await request.put("/api/autotube/config",{headers,data:{config:original}});expect(restored.ok(),await restored.text()).toBeTruthy();
  }
});
