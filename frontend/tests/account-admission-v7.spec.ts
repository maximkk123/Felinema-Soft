import {test,expect} from "@playwright/test";
import {mkdirSync,writeFileSync} from "node:fs";
import {resolve} from "node:path";

test("shared account request ceilings and unknown API access survive save, reload and explicit apply",async({page,request})=>{
  const headers={"X-Felinema":"1"};
  const original=await(await request.get("/api/autotube/config")).json();
  const forbidden:string[]=[];
  page.on("request",r=>{if(r.method()==="POST"&&/\/api\/(jobs$|.*\/test$|.*\/start$|.*\/uploads$)/.test(r.url()))forbidden.push(r.url());});
  try {
    await page.goto("/");
    const open=async()=>{
      await page.getByRole("button",{name:"AutoTube",exact:true}).click();
      await page.getByRole("tab",{name:"Каналы и календарь",exact:true}).click();
      await page.getByRole("button",{name:"API и бюджет",exact:true}).click();
      await page.getByRole("button",{name:"Рассчитать бюджет на месяц",exact:true}).click();
      return page.getByRole("dialog");
    };
    let dialog=await open();
    await dialog.getByText("Общие подписки, балансы и квоты",{exact:true}).click();
    await dialog.getByRole("button",{name:"Добавить общий аккаунт",exact:true}).click();
    await dialog.getByLabel("Название общего аккаунта").fill("Синтетический общий предел");
    await dialog.getByLabel("Этот тариф включает доступ к API").selectOption("unknown");
    await dialog.getByLabel("Запросов в минуту на общий аккаунт").fill("12");
    await dialog.getByLabel("Одновременных операций общего аккаунта").fill("2");
    await dialog.getByLabel("Источник условий тарифа").fill("Синтетическая проверка интерфейса; официальный тариф не проверен");
    const saving=page.waitForResponse(r=>r.url().endsWith("/api/budget/scenarios")&&r.request().method()==="POST");
    await dialog.getByRole("button",{name:"Сохранить смету без применения",exact:true}).click();
    const response=await saving;expect(response.ok(),await response.text()).toBeTruthy();
    const saved=await response.json();
    expect(saved.scenario.accounts[0]).toMatchObject({api_access:null,request_limits:{requests_per_minute:12,max_parallel:2},user_estimate:true});
    expect((await(await request.get("/api/autotube/config")).json()).channels[0].budget.selected_scenario_id).toBe(original.channels[0].budget.selected_scenario_id);
    await dialog.getByRole("button",{name:"Закрыть",exact:true}).click();
    await page.reload();dialog=await open();
    await dialog.getByLabel("Сохранённая смета").selectOption(saved.id);
    await dialog.getByRole("button",{name:"Загрузить смету",exact:true}).click();
    await dialog.getByText("Общие подписки, балансы и квоты",{exact:true}).click();
    await expect(dialog.getByLabel("Этот тариф включает доступ к API")).toHaveValue("unknown");
    await expect(dialog.getByLabel("Запросов в минуту на общий аккаунт")).toHaveValue("12");
    await expect(dialog.getByLabel("Одновременных операций общего аккаунта")).toHaveValue("2");
    // Explicit "no API" is distinct from an unknown entitlement. It can be
    // stored as an unusable plan; runtime must reject it before provider POST.
    await dialog.getByLabel("Этот тариф включает доступ к API").selectOption("no");
    await dialog.getByLabel("Запросов в минуту на общий аккаунт").fill("");
    const resaving=page.waitForResponse(r=>r.url().endsWith("/api/budget/scenarios")&&r.request().method()==="POST");
    await dialog.getByRole("button",{name:"Сохранить смету без применения",exact:true}).click();
    const revisedResponse=await resaving;expect(revisedResponse.ok(),await revisedResponse.text()).toBeTruthy();
    const revised=await revisedResponse.json();
    expect(revised.scenario.accounts[0]).toMatchObject({api_access:false,request_limits:{requests_per_minute:null,max_parallel:2}});
    const applied=await request.post(`/api/autotube/channels/${original.channels[0].id}/budget/apply-scenario`,{headers,data:{scenario_id:revised.id}});
    expect(applied.ok(),await applied.text()).toBeTruthy();
    const application=await applied.json();
    expect(application.channel.budget.selected_scenario_id).toBe(revised.id);
    expect(application.scheduler_started).toBe(false);expect(application.publication_started).toBe(false);
    expect(forbidden).toEqual([]);
    const output=resolve("../docs/demo/v7/account-admission-browser");mkdirSync(output,{recursive:true});
    await dialog.getByLabel("Этот тариф включает доступ к API").scrollIntoViewIfNeeded();
    await page.screenshot({path:resolve(output,"limits.png"),fullPage:true});
    writeFileSync(resolve(output,"browser.json"),JSON.stringify({saved,revised,application,paid_requests:0,live_provider_verified:false},null,2));
  } finally {
    const restored=await request.put("/api/autotube/config",{headers,data:{config:original}});
    expect(restored.ok(),await restored.text()).toBeTruthy();
  }
});
