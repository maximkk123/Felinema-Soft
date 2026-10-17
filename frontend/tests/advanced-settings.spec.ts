import { test, expect } from "@playwright/test";

const headers = { "X-Felinema": "1" };

async function openBudget(page: import("@playwright/test").Page) {
  await page.getByRole("button", { name: "AutoTube", exact: true }).click();
  await page
    .getByRole("tab", { name: "Каналы и календарь", exact: true })
    .click();
  await page.getByRole("button", { name: "API и бюджет", exact: true }).click();
  await page
    .getByRole("button", { name: "Рассчитать бюджет на месяц", exact: true })
    .click();
  return page.getByRole("dialog");
}

test("shared subscription and model quotas save, reload and bill once across two channels", async ({
  page,
  request,
}) => {
  const original = await (await request.get("/api/autotube/config")).json();
  const demo = await (await request.get("/api/story/demo")).json();
  const first = {
    ...structuredClone(original.channels[0]),
    id: `billing-first-${Date.now()}`,
    name: "Первый расчётный канал",
    active_course_id: null, youtube_channel_id: "", scheduler_enabled: false,
    operating_mode: "manual", llm: null, agent_profiles: null,
    network_profile_id: null, network_profile_version: null,
    budget: { ...original.channels[0].budget, selected_scenario_id: null },
    production: { ...original.production, format: "story", mode: "prompt", master_prompt: "", story: demo },
    publishing: { ...original.publishing, enabled: false },
  };
  const second = { ...structuredClone(first), id: `billing-second-${Date.now()}`, name: "Второй расчётный канал" };
  // These two new profiles have no earlier course state or paid editorial route.
  // Preserve all existing profiles and restore the whole fixture in finally.
  const configured = await request.put("/api/autotube/config", {
    headers,
    data: { config: { ...original,
      editorial_review: { ...original.editorial_review, enabled: false },
      llm: { ...original.llm, provider: "openai_compatible", base_url: "https://openrouter.ai/api/v1", model: "" },
      agent_profiles: Object.fromEntries(Object.entries(original.agent_profiles).map(([role,value]) => [role,{ ...(value as object),enabled:false }])),
      channels: [first,second,...original.channels] } },
  });
  expect(configured.ok(), await configured.text()).toBeTruthy();
  const externalActions: string[] = [];
  page.on("request", (r) => {
    if (
      r.method() === "POST" &&
      /\/api\/(jobs$|.*\/test$|.*\/start$|.*\/uploads$)/.test(r.url())
    )
      externalActions.push(r.url());
  });
  try {
    await page.goto("/");
    let dialog = await openBudget(page);
    await dialog.getByText("Каналы общего расчёта", { exact: true }).click();
    await dialog
      .getByLabel("Включить в смету · Второй расчётный канал")
      .check();
    await dialog
      .getByText("Общие подписки, балансы и квоты", { exact: true })
      .click();
    await dialog
      .getByRole("button", { name: "Добавить общий аккаунт", exact: true })
      .click();
    await dialog
      .getByLabel("Название общего аккаунта")
      .fill("Общий fal · браузерный тест");
    await dialog.getByLabel("Подписка за месяц, USD").fill("30");
    await dialog
      .getByLabel("Включённая квота", { exact: true })
      .selectOption("units");
    await dialog
      .getByRole("button", { name: "Добавить квоту модели", exact: true })
      .click();
    await dialog
      .getByLabel("Модель квоты 1", { exact: true })
      .selectOption("fal-ai/flux/schnell");
    await dialog.getByLabel("Количество единиц квоты 1").fill("1000");
    await dialog.getByLabel("Уже оплаченный баланс, USD").fill("5");
    // A known balance requires explicit expiry terms; an omitted date is unknown.
    await dialog.getByLabel("Баланс действует до", { exact: true }).fill("2030-12-31");
    await dialog.getByLabel("Минимальное пополнение, USD").fill("10");
    await dialog.getByLabel("Шаг пополнения, USD").fill("5");
    await dialog
      .getByLabel("Источник условий тарифа")
      .fill("Тестовая пользовательская смета, не реальная покупка");
    await dialog.getByLabel("Дата проверки условий").fill("2026-10-14");
    const calc = page.waitForResponse(
      (r) =>
        r.url().endsWith("/api/budget/calculate") &&
        r.request().method() === "POST",
    );
    await dialog
      .getByRole("button", { name: "Рассчитать", exact: true })
      .click();
    const result = await (await calc).json();
    expect(result.accounts).toHaveLength(1);
    expect(result.accounts[0].subscription_monthly_equivalent_usd).toBe(30);
    expect(result.accounts[0].cash_payment_usd).toBe(30);
    // The shared API invoice is known. No electricity/time assumptions were
    // entered, so the complete operating payment must remain unknown.
    expect(result.total.cash_payment_usd).toBeNull();
    expect(result.channels.every((row:any)=>row.electricity_usd===null)).toBe(true);
    const saving = page.waitForResponse(
      (r) =>
        r.url().endsWith("/api/budget/scenarios") &&
        r.request().method() === "POST",
    );
    await dialog
      .getByRole("button", {
        name: "Сохранить смету без применения",
        exact: true,
      })
      .click();
    const response = await saving;
    expect(response.ok(), await response.text()).toBeTruthy();
    const saved = await response.json();
    expect(saved.scenario.channels.map((row:any)=>row.channel_id).sort()).toEqual([first.id,second.id].sort());
    expect(saved.scenario.accounts[0].included_units).toEqual({
      "fal-ai/flux/schnell": 1000,
    });
    expect(saved.scenario.accounts[0].included_credit_usd).toBe(0);
    expect(
      saved.scenario.channels.every(
        (c: any) =>
          c.billing_accounts.fal === saved.scenario.accounts[0].account_id,
      ),
    ).toBeTruthy();
    expect(
      (await (await request.get("/api/autotube/config")).json()).channels[0]
        .budget.selected_scenario_id,
    ).toBe(first.budget.selected_scenario_id);
    await dialog.getByRole("button", { name: "Закрыть", exact: true }).click();
    await page.reload();
    dialog = await openBudget(page);
    await dialog.getByLabel("Сохранённая смета").selectOption(saved.id);
    await dialog
      .getByRole("button", { name: "Загрузить смету", exact: true })
      .click();
    await dialog
      .getByText("Общие подписки, балансы и квоты", { exact: true })
      .click();
    await expect(dialog.getByLabel("Название общего аккаунта")).toHaveValue(
      "Общий fal · браузерный тест",
    );
    await expect(dialog.getByLabel("Количество единиц квоты 1")).toHaveValue(
      "1000",
    );
    await expect(dialog.getByLabel("Подписка за месяц, USD")).toHaveValue("30");
    await expect(
      dialog.getByLabel("Второй расчётный канал · аккаунт fal"),
    ).toHaveValue(saved.scenario.accounts[0].account_id);
    await dialog.getByLabel("Период оплаты подписки").selectOption("annual");
    await dialog.getByLabel("Годовая предоплата, USD").fill("240");
    await dialog
      .getByLabel("Включённая квота", { exact: true })
      .selectOption("credit");
    await dialog.getByLabel("Включено кредитов, USD").fill("12");
    const savingAnnual = page.waitForResponse(
      (r) =>
        r.url().endsWith("/api/budget/scenarios") &&
        r.request().method() === "POST",
    );
    await dialog
      .getByRole("button", {
        name: "Сохранить смету без применения",
        exact: true,
      })
      .click();
    const annualResponse = await savingAnnual;
    expect(annualResponse.ok(), await annualResponse.text()).toBeTruthy();
    const annual = await annualResponse.json();
    expect(annual.id).not.toBe(saved.id);
    expect(annual.scenario.accounts[0]).toMatchObject({
      annual_upfront_usd: 240,
      monthly_fee_usd: 0,
      included_credit_usd: 12,
      included_units: {},
    });
    await dialog
      .getByRole("button", { name: "Каждый день", exact: true })
      .click();
    const recalculating = page.waitForResponse(
      (r) =>
        r.url().endsWith("/api/budget/calculate") &&
        r.request().method() === "POST",
    );
    await dialog
      .getByRole("button", { name: "Рассчитать", exact: true })
      .click();
    expect((await recalculating).ok()).toBeTruthy();
    await dialog
      .getByRole("button", {
        name: "Просмотреть применение сценария",
        exact: true,
      })
      .click();
    const applying = page.waitForResponse((r) =>
      r
        .url()
        .endsWith(
          `/api/autotube/channels/${first.id}/budget/apply-scenario`,
        ),
    );
    await dialog
      .getByRole("button", { name: "Применить к каналу", exact: true })
      .click();
    const appliedResponse = await applying;
    expect(appliedResponse.ok(), await appliedResponse.text()).toBeTruthy();
    const applied = await appliedResponse.json();
    expect(applied.scheduler_started).toBe(false);
    expect(applied.publication_started).toBe(false);
    expect(applied.channel.budget.selected_scenario_id).toBeTruthy();
    const afterApply = await (await request.get("/api/autotube/config")).json();
    expect(
      afterApply.channels.find((c: any) => c.id === second.id).budget
        .selected_scenario_id,
    ).toBe(second.budget.selected_scenario_id);
    expect(externalActions).toEqual([]);
    expect(
      await page.evaluate(
        () => document.documentElement.scrollWidth <= window.innerWidth,
      ),
    ).toBeTruthy();
  } finally {
    const restored = await request.put("/api/autotube/config", {
      headers,
      data: { config: original },
    });
    expect(restored.ok(), await restored.text()).toBeTruthy();
  }
});

test("hook voice parameters and Story branding persist in validated projects without generation", async ({
  page,
  request,
}) => {
  const generated: string[] = [];
  page.on("request", (r) => {
    if (
      r.method() === "POST" &&
      /\/api\/(jobs$|hooks\/propose$|story\/run$)/.test(r.url())
    )
      generated.push(r.url());
  });
  await page.goto("/");
  await page.getByText("Хук в начале", { exact: true }).click();
  await page.getByLabel("Режим хука").selectOption("manual");
  await page.getByLabel("Формат хука").selectOption("voice_scene");
  await page.getByLabel("Свой текст хука").fill("Куда ведёт эта дорога?");
  await page.getByText("Голос и звук хука", { exact: true }).click();
  await page.getByLabel("Озвучка хука", { exact: true }).selectOption("api");
  await page.getByLabel("API хука", { exact: true }).selectOption("fal");
  await page.getByLabel("Модель озвучки хука").fill("fal-ai/inworld-tts");
  await page.getByLabel("Голос хука · ID").fill("Dmitry (ru)");
  await page.getByLabel("Громкость исходного звука во время хука").fill("0.25");
  await page.getByLabel("Громкость музыки во время хука").fill("0.1");
  await page.getByLabel("Лимит хука, USD").fill("1.5");
  await page.getByLabel("Оценка запроса, USD").fill("0.05");
  await expect(
    page.getByLabel("Разрешить API хука в этом лимите"),
  ).not.toBeChecked();
  let saving = page.waitForResponse(
    (r) =>
      /\/api\/projects(?:\/[^/]+)?$/.test(r.url()) &&
      ["POST", "PUT"].includes(r.request().method()),
  );
  await page.getByRole("button", { name: "Сохранить", exact: true }).click();
  let response = await saving;
  expect(response.ok(), await response.text()).toBeTruthy();
  const general = await response.json();
  expect(general.config.hook).toMatchObject({
    voice_provider: "api",
    provider: "fal",
    voice_model: "fal-ai/inworld-tts",
    voice_id: "Dmitry (ru)",
    source_volume: 0.25,
    music_volume: 0.1,
    approved: false,
  });
  await page.getByRole("button", { name: "Story", exact: true }).click();
  await page.getByText("Хук в начале", { exact: true }).click();
  await page.getByText("Голос и звук хука", { exact: true }).click();
  await page.getByLabel("Озвучка хука", { exact: true }).selectOption("api");
  await expect(
    page.getByText(/Story использует выбранную озвучку/),
  ).toBeVisible();
  await expect(page.getByLabel("Модель озвучки хука")).toHaveCount(0);
  await page.getByLabel("Озвучка хука", { exact: true }).selectOption("local");
  await page.getByText("Оформление в кадре", { exact: true }).click();
  await page.getByLabel("Добавлять оформление в видео").check();
  await page.getByLabel("Текст знака канала").fill("Felinema · исследование");
  await page.getByLabel("Вид оформления").selectOption("frame");
  await page.getByLabel("Фон бренда").fill("#102030");
  await page.getByLabel("Акцент бренда").fill("#cc9966");
  await page.getByLabel("Текст бренда").fill("#eeeecc");
  await page
    .getByLabel("Положение текстового знака")
    .selectOption("bottom_left");
  await page.getByLabel("Непрозрачность бренда").fill("0.6");
  await page.getByLabel("Ширина знака, доля кадра").fill("0.3");
  await page.getByLabel("Отступ бренда, доля кадра").fill("0.06");
  await page.getByLabel("Толщина рамки при 1080p").fill("6");
  await page.getByLabel("Показать бренд с секунды").fill("1");
  await page.getByLabel("Показывать бренд до конца видео").uncheck();
  await page.getByLabel("Скрыть бренд на секунде").fill("5");
  saving = page.waitForResponse(
    (r) =>
      /\/api\/projects(?:\/[^/]+)?$/.test(r.url()) &&
      ["POST", "PUT"].includes(r.request().method()),
  );
  await page.getByRole("button", { name: "Сохранить", exact: true }).click();
  response = await saving;
  expect(response.ok(), await response.text()).toBeTruthy();
  const story = await response.json();
  expect(story.config.branding).toMatchObject({
    enabled: true,
    template: "frame",
    background_color: "#102030",
    accent_color: "#cc9966",
    text_color: "#eeeecc",
    position: "bottom_left",
    opacity: 0.6,
    scale: 0.3,
    margin: 0.06,
    frame_width: 6,
    start: 1,
    end: 5,
  });
  await page.reload();
  await page.getByRole("button", { name: "Story", exact: true }).click();
  await page.getByText("Оформление в кадре", { exact: true }).click();
  await expect(page.getByLabel("Текст знака канала")).toHaveValue(
    "Felinema · исследование",
  );
  await expect(page.getByLabel("Скрыть бренд на секунде")).toHaveValue("5");
  await page.getByLabel("Вид оформления").selectOption("lower_third");
  await expect(page.getByLabel("Положение текстового знака")).toHaveCount(0);
  expect(
    (await (await request.get(`/api/projects/${story.id}`)).json()).config
      .branding.end,
  ).toBe(5);
  expect(generated).toEqual([]);
  expect(
    await page.evaluate(
      () => document.documentElement.scrollWidth <= window.innerWidth,
    ),
  ).toBeTruthy();
});
