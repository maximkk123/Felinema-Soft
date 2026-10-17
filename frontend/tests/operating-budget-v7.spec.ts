import {test,expect} from "@playwright/test";
import {randomUUID} from "node:crypto";
import {readFileSync,mkdirSync,writeFileSync} from "node:fs";
import {resolve} from "node:path";

for (const reviewEnabled of [false,true]) {
test(`network assumptions and one-time setup survive saved calculator and working forecast · review ${reviewEnabled}`,async({page,request})=>{
  const original=await(await request.get("/api/autotube/config")).json();
  const id=`cost-${randomUUID()}`;
  const story=JSON.parse(readFileSync(resolve("../docs/demo/v7/content-languages/config.json"),"utf8"));
  const config=structuredClone(original);
  // This scenario measures known local production and network costs. Preserve
  // unrelated workspace review settings during cleanup, but do not inherit a
  // preceding factual/review test's separately billed web-search workflow.
  config.editorial_review={...config.editorial_review,enabled:reviewEnabled};
  // No configured remote language models are necessary to quote the explicit
  // research reservation; this scenario never runs research or generation.
  config.llm={...config.llm,model:""};config.agent_profiles={};
  const currentTotal=reviewEnabled?26.24:26.04;
  const nextTotal=reviewEnabled?20.30:20.05;
  const channel={...config.channels[0],id,name:"Проверка полной сметы",schedule:[{weekday:0,time:"12:00",kind:"custom"}],
    llm:null,agent_profiles:null,production:{...config.production,format:"story",story,factual:{...config.production.factual,source_mode:"search"}},scheduler_enabled:false,operating_mode:"manual"};
  config.channels=[channel,...original.channels];config.scheduler.active_channel_ids=[];
  await page.addInitScript(value=>{if(!localStorage.getItem("felinema-workspaces-v070"))localStorage.setItem("felinema-workspaces-v070",JSON.stringify({autotube:{config:value,name:"Проверка расходов",revision:0,dirty:false}}));},config);
  try {
    await page.goto("/");await page.getByRole("button",{name:"AutoTube",exact:true}).click();
    await page.getByRole("tab",{name:"Каналы и календарь",exact:true}).click();
    await page.getByRole("button",{name:"Обложки и публикация",exact:true}).click();
    await page.getByRole("button",{name:"+ Новый прокси",exact:true}).click();
    await page.getByLabel("Имя профиля",{exact:true}).fill("Прогноз сети без подключения");
    await page.getByLabel("Сервер",{exact:true}).fill("proxy.example");
    await page.getByLabel("Прокси за месяц, USD",{exact:true}).fill("12");
    await page.getByLabel("Общий платёжный аккаунт сети",{exact:true}).fill(`account-${randomUUID()}`);
    await page.getByLabel("Трафик, ГБ на видео",{exact:true}).fill("0.5");
    await page.getByLabel("Цена трафика, USD/ГБ",{exact:true}).fill("2");
    const created=page.waitForResponse(r=>r.url().endsWith("/api/network-profiles")&&r.request().method()==="POST");
    await page.getByRole("button",{name:"Сохранить и назначить",exact:true}).click();
    const networkResponse=await created;expect(networkResponse.ok(),await networkResponse.text()).toBeTruthy();
    const network=await networkResponse.json();
    const saving=page.waitForResponse(r=>r.url().endsWith("/api/autotube/config")&&r.request().method()==="PUT");
    await page.getByRole("button",{name:"Сохранить канал",exact:true}).click();
    expect((await saving).ok()).toBeTruthy();
    await page.getByRole("button",{name:"API и бюджет",exact:true}).click();
    await page.getByRole("button",{name:"Рассчитать бюджет на месяц",exact:true}).click();
    await page.getByLabel("Календарный месяц",{exact:true}).fill("2026-10");
    await page.getByText("Локальные ресурсы и дополнительные расходы",{exact:true}).click();
    await page.getByLabel("Измеренное время производства, мин/видео",{exact:true}).fill("10");
    await page.getByLabel("Потребление ПК, Вт",{exact:true}).fill("120");
    await page.getByLabel("Электричество, USD/кВт·ч",{exact:true}).fill("0.5");
    await page.getByLabel("Прочие фиксированные расходы в месяц, USD",{exact:true}).fill("3");
    await page.getByLabel("Разовая настройка / бренд, USD",{exact:true}).fill("7");
    await page.getByLabel("Включить настройку в этот месяц",{exact:true}).check();
    const calculated=page.waitForResponse(r=>r.url().endsWith("/api/budget/calculate")&&r.request().method()==="POST");
    await page.getByRole("button",{name:"Рассчитать",exact:true}).click();
    const calculationResponse=await calculated;expect(calculationResponse.ok(),await calculationResponse.text()).toBeTruthy();
    const calculation=await calculationResponse.json();
    expect(calculation.total.new_productions).toBe(4);
    expect(calculation.total.api_usage_usd).toBe(reviewEnabled?.2:0);
    expect(calculation.channels[0].proxy_variable_usd).toBe(4);
    expect(calculation.total.operational_usd).toBe(currentTotal);
    expect(calculation.total.cash_payment_usd).toBe(currentTotal);
    const stages=calculation.channels[0].formats[0].monthly_stages;
    expect(stages.some((stage:any)=>stage.stage==="autotube_research_search")).toBe(reviewEnabled);
    await expect(page.getByRole("region",{name:"Этапы AutoTube в смете",exact:true})).toBeVisible();
    expect(calculation.accounts.filter((a:any)=>a.provider==="network")).toHaveLength(1);
    const extra=page.waitForResponse(r=>r.url().endsWith("/api/budget/marginal")&&r.request().method()==="POST");
    await page.getByRole("button",{name:"Стоимость добавления канала",exact:true}).click();
    const extraResponse=await extra;expect(extraResponse.ok(),await extraResponse.text()).toBeTruthy();
    const marginal=await extraResponse.json();expect(marginal.additional.operational_usd).toBe(currentTotal);
    await expect(page.getByRole("region",{name:"Стоимость добавления канала",exact:true})).toContainText(`$${currentTotal.toFixed(2)}`);
    const saved=page.waitForResponse(r=>r.url().endsWith("/api/budget/scenarios")&&r.request().method()==="POST");
    await page.getByRole("button",{name:"Сохранить смету без применения",exact:true}).click();
    const savedResponse=await saved;expect(savedResponse.ok(),await savedResponse.text()).toBeTruthy();const record=await savedResponse.json();
    const applied=await request.post(`/api/autotube/channels/${id}/budget/apply-scenario`,{headers:{"X-Felinema":"1"},data:{scenario_id:record.id}});
    expect(applied.ok(),await applied.text()).toBeTruthy();
    const current=await(await request.get(`/api/autotube/channels/${id}/budget?month=2026-10`)).json();
    const next=await(await request.get(`/api/autotube/channels/${id}/budget?month=2026-11`)).json();
    expect(record.scenario.channels[0].formats[0].planning_context).toBe("autotube");
    expect(record.calculation.total.operational_usd).toBe(currentTotal);
    expect(current.baseline.operational_monthly_usd).toBe(currentTotal);
    expect(next.baseline.setup_usd).toBe(0);expect(next.baseline.operational_monthly_usd).toBe(nextTotal);
    const persisted=await(await request.get("/api/autotube/config")).json();
    expect(persisted.channels.filter((c:any)=>c.id!==id)).toEqual(original.channels);
    expect(persisted.channels.find((c:any)=>c.id===id).scheduler_enabled).toBe(false);
    await page.evaluate(value=>localStorage.setItem("felinema-workspaces-v070",JSON.stringify({autotube:{config:value,name:"Проверка расходов",revision:0,dirty:false}})),persisted);
    const output=resolve(`../docs/demo/v7/operating-forecast-review-${reviewEnabled}`);mkdirSync(output,{recursive:true});
    await page.screenshot({path:resolve(output,"calculation.png"),fullPage:true});
    await page.reload();await page.getByRole("button",{name:"AutoTube",exact:true}).click();
    await page.getByRole("tab",{name:"Каналы и календарь",exact:true}).click();
    await page.getByRole("button",{name:"API и бюджет",exact:true}).click();
    await page.getByRole("button",{name:"Рассчитать бюджет на месяц",exact:true}).click();
    await page.getByText("Локальные ресурсы и дополнительные расходы",{exact:true}).click();
    await expect(page.getByLabel("Разовая настройка / бренд, USD",{exact:true})).toHaveValue("7");
    await expect(page.getByLabel("Включить настройку в этот месяц",{exact:true})).toBeChecked();
    await expect(page.getByLabel("Календарный месяц",{exact:true})).toHaveValue("2026-10");
    writeFileSync(resolve(output,"browser.json"),JSON.stringify({network,calculation,marginal,current,next,paid_requests:0,external_network_test:false},null,2));
  } finally {
    const restore=await request.put("/api/autotube/config",{headers:{"X-Felinema":"1"},data:{config:original}});
    expect(restore.ok(),await restore.text()).toBeTruthy();
  }
});
}
