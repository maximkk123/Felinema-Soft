import { expect, test } from "@playwright/test";

const headers = { "X-Felinema": "1" };
const cached = (page: import("@playwright/test").Page, mode: string) => page.evaluate(key =>
  JSON.parse(localStorage.getItem("felinema-workspaces-v070")!)[key].config, mode);

test("new Story defaults to a persisted minimum and keeps deliberate exact, range and natural choices", async ({ page, request }) => {
  const defaults = await (await request.get("/api/story/defaults")).json();
  expect(defaults.duration_mode).toBe("minimum");
  await page.goto("/");
  await page.getByRole("button", { name: "Story", exact: true }).click();
  const mode = page.getByLabel("Длительность", { exact: true });
  const minimum = page.getByLabel("Минимальная длительность, сек.", { exact: true });
  await expect(mode).toHaveValue("minimum");
  await expect(page.getByLabel("Целевая длительность, сек.", { exact: true })).toHaveCount(0);
  await minimum.fill("70");
  await expect.poll(async () => (await cached(page, "story")).duration_min_seconds).toBe(70);
  await mode.selectOption("exact");
  await expect(page.getByLabel("Целевая длительность, сек.", { exact: true })).toHaveValue("70");
  await expect(page.getByLabel("Допуск точной длительности, сек.", { exact: true })).toBeVisible();
  await mode.selectOption("range");
  await minimum.fill("45");
  await page.getByLabel("Максимальная длительность, сек.", { exact: true }).fill("90");
  await page.getByLabel("Целевая длительность, сек.", { exact: true }).fill("60");
  await mode.selectOption("minimum");
  await expect(minimum).toHaveValue("60");
  await minimum.fill("75");
  const saving = page.waitForResponse(response => response.url().endsWith("/api/projects") && response.request().method() === "POST");
  await page.getByRole("button", { name: "Сохранить", exact: true }).click();
  const response = await saving;
  expect(response.ok(), await response.text()).toBe(true);
  const project = await response.json();
  expect(project.config).toMatchObject({ duration_mode: "minimum", duration_min_seconds: 75, target_duration_seconds: 75 });
  await page.reload();
  await page.getByRole("button", { name: "Story", exact: true }).click();
  await expect(mode).toHaveValue("minimum");
  await expect(minimum).toHaveValue("75");
  await mode.selectOption("natural");
  await expect(page.getByLabel("Ориентир для сценария, сек.", { exact: true })).toHaveValue("75");
  await expect(minimum).toHaveCount(0);
});

test("channel and AutoTube duration save a minimum and AutoCut keeps only its own clip bounds", async ({ page, request }, testInfo) => {
  const original = await (await request.get("/api/autotube/config")).json();
  const config = structuredClone(original);
  const id = config.channels[0].id;
  const legacy = { ...config.production, format: "story", target_duration_seconds: 37,
    story: { ...config.production.story, duration_mode: "natural", target_duration_seconds: 999, duration_min_seconds: 1, tts_provider: "local", language_profile: { voice_locale: "ru" } } };
  config.production = legacy;
  config.channels[0].production = structuredClone(legacy);
  config.channels[0].production.story.duration_mode = "exact";
  const seeded = await request.put("/api/autotube/config", { headers, data: { config } });
  expect(seeded.ok(), await seeded.text()).toBe(true);
  try {
    await page.goto("/");
    await page.getByRole("button", { name: "AutoTube", exact: true }).click();
    await page.getByRole("tab", { name: "Каналы и календарь", exact: true }).click();
    const generationRequests: string[] = [];
    page.on("request", value => {
      if (value.method() === "POST" && /\/(?:jobs|run|start|generations|preview)$/.test(new URL(value.url()).pathname)) generationRequests.push(value.url());
    });
    const languagesResponse = page.waitForResponse(value => value.url().endsWith("/api/languages"));
    const voicesResponse = page.waitForResponse(value => {
      const url = new URL(value.url());
      return url.pathname === "/api/voices" && url.searchParams.get("provider") === "local" && url.searchParams.get("language") === "ru";
    });
    await page.getByRole("button", { name: "Стиль", exact: true }).click();
    const languages = await languagesResponse;
    const voices = await voicesResponse;
    expect(languages.ok(), await languages.text()).toBe(true);
    expect(voices.ok(), await voices.text()).toBe(true);
    expect((await languages.json()).some((language: any) => (language.id || language.code) === "ru")).toBe(true);
    expect((await voices.json()).length).toBeGreaterThan(0);
    await expect(page.getByLabel("Язык голоса формата", { exact: true })).toHaveValue("ru");
    await expect.poll(() => page.getByLabel("Голос", { exact: true }).locator("option").count()).toBeGreaterThan(1);
    expect(generationRequests).toEqual([]);
    await page.getByRole("button", { name: "Формат и исходники", exact: true }).click();
    const minimum = page.getByLabel("Минимальная длительность выпуска, с", { exact: true });
    await expect(minimum).toHaveValue("37");
    await expect(page.getByText(/В дополнительных настройках Story выбран точный хронометраж/)).toBeVisible();
    await minimum.fill("42");
    await expect(page.getByText(/В дополнительных настройках Story выбран/)).toHaveCount(0);
    const saving = page.waitForResponse(response => response.url().endsWith("/api/autotube/config") && response.request().method() === "PUT");
    await page.getByRole("button", { name: "Сохранить канал", exact: true }).click();
    expect((await saving).ok()).toBe(true);
    const stored = await (await request.get("/api/autotube/config")).json();
    expect(stored.channels.find((channel: any) => channel.id === id).production).toMatchObject({
      target_duration_seconds: 42, story: { duration_mode: "minimum", duration_min_seconds: 42, target_duration_seconds: 42 },
    });
    await page.getByLabel("Формат канала", { exact: true }).selectOption("autocut");
    await expect(minimum).toHaveCount(0);
    await expect(page.getByLabel("Минимум, с", { exact: true })).toBeVisible();
    await expect(page.getByLabel("Максимум, с", { exact: true })).toBeVisible();
    await page.getByLabel("Минимум, с", { exact: true }).fill("3");
    await page.getByLabel("Максимум, с", { exact: true }).fill("7");
    const cutSaving = page.waitForResponse(response => response.url().endsWith("/api/autotube/config") && response.request().method() === "PUT");
    await page.getByRole("button", { name: "Сохранить канал", exact: true }).click();
    expect((await cutSaving).ok()).toBe(true);
    const cutConfig = await (await request.get("/api/autotube/config")).json();
    expect(cutConfig.channels.find((channel: any) => channel.id === id).production.project_config.autocut).toMatchObject({ min_duration: 3, max_duration: 7 });

    await page.getByRole("tab", { name: "Производство", exact: true }).click();
    await expect(page.getByLabel("Длительность", { exact: true })).toHaveValue("minimum");
    const storyMinimum = page.getByLabel("Минимальная длительность, сек.", { exact: true });
    await expect(storyMinimum).toHaveValue("37");
    await storyMinimum.fill("48");
    const globalSaving = page.waitForResponse(response => response.url().endsWith("/api/autotube/config") && response.request().method() === "PUT");
    await page.getByRole("button", { name: "Сохранить настройки", exact: true }).click();
    expect((await globalSaving).ok()).toBe(true);
    const global = await (await request.get("/api/autotube/config")).json();
    expect(global.production).toMatchObject({ target_duration_seconds: 48,
      story: { duration_mode: "minimum", duration_min_seconds: 48, target_duration_seconds: 48 } });
    await page.screenshot({ path: testInfo.outputPath("autotube-story-minimum.png") });
    const saveGlobal = async () => {
      const saving = page.waitForResponse(response => response.url().endsWith("/api/autotube/config") && response.request().method() === "PUT");
      await page.getByRole("button", { name: "Сохранить настройки", exact: true }).click();
      expect((await saving).ok()).toBe(true);
      return (await (await request.get("/api/autotube/config")).json()).production;
    };
    await page.getByLabel("Длительность", { exact: true }).selectOption("range");
    await storyMinimum.fill("30");
    await page.getByLabel("Целевая длительность, сек.", { exact: true }).fill("60");
    await page.getByLabel("Максимальная длительность, сек.", { exact: true }).fill("90");
    expect(await saveGlobal()).toMatchObject({ target_duration_seconds: 30,
      story: { duration_mode: "range", duration_min_seconds: 30, target_duration_seconds: 60, duration_max_seconds: 90 } });
    await page.getByLabel("Длительность", { exact: true }).selectOption("exact");
    await page.getByLabel("Допуск точной длительности, сек.", { exact: true }).fill("5");
    expect(await saveGlobal()).toMatchObject({ target_duration_seconds: 55,
      story: { duration_mode: "exact", target_duration_seconds: 60, duration_tolerance_seconds: 5 } });
    await page.getByLabel("Длительность", { exact: true }).selectOption("minimum");
    await storyMinimum.fill("48");
    await page.getByLabel("Производственный формат", { exact: true }).selectOption("autocut");
    await expect(minimum).toHaveCount(0);
    await page.getByLabel("Минимум, с", { exact: true }).fill("3");
    await page.getByLabel("Максимум, с", { exact: true }).fill("8");
    const globalCutSaving = page.waitForResponse(response => response.url().endsWith("/api/autotube/config") && response.request().method() === "PUT");
    await page.getByRole("button", { name: "Сохранить настройки", exact: true }).click();
    expect((await globalCutSaving).ok()).toBe(true);
    const globalCut = await (await request.get("/api/autotube/config")).json();
    expect(globalCut.production.project_config.autocut).toMatchObject({ min_duration: 3, max_duration: 8 });
    await page.getByLabel("Производственный формат", { exact: true }).selectOption("general");
    await expect(minimum).toHaveValue("48");
  } finally {
    const restored = await request.put("/api/autotube/config", { headers, data: { config: original } });
    expect(restored.ok(), await restored.text()).toBe(true);
  }
});

test("overview shows effective channel formats and publication settings instead of global defaults", async ({ page, request }) => {
  const original = await (await request.get("/api/autotube/config")).json();
  const config = structuredClone(original);
  config.production.format = "story";
  config.channels = [config.channels[0], { ...structuredClone(config.channels[0]), id: "summary-fallback", name: "Default format", production: null }];
  config.channels[0].production = { ...config.production, format: "autocut" };
  config.publishing.enabled = false;
  config.channels[0].publishing = { ...config.publishing, enabled: true };
  config.channels[1].publishing = { ...config.publishing, enabled: false };
  await page.route("**/api/autotube/config", route => route.fulfill({ json: config }));
  await page.goto("/");
  await page.getByRole("button", { name: "AutoTube", exact: true }).click();
  const publication = page.locator(".overview-metrics > div").filter({ hasText: "ПУБЛИКАЦИЯ YOUTUBE" });
  const formats = page.locator(".overview-metrics > div").filter({ hasText: "ФОРМАТЫ КАНАЛОВ" });
  await expect(formats.locator("strong")).toHaveText(["Story · 1", "AutoCut · 1"]);
  await expect(publication).toContainText("Каналов: 1");
  await expect(publication).toContainText("демо и тесты остаются на компьютере");
  await page.getByRole("tab", { name: "Производство", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Производство по умолчанию", exact: true })).toBeVisible();
  await page.getByLabel("Производственный формат", { exact: true }).selectOption("edits");
  await page.getByRole("tab", { name: "Обзор", exact: true }).click();
  await expect(formats.locator("strong")).toHaveText(["Edits · 1", "AutoCut · 1"]);
  config.publishing.enabled = true;
  config.channels[0].publishing.enabled = false;
  await page.evaluate(() => localStorage.removeItem("felinema-workspaces-v070"));
  await page.reload();
  await page.getByRole("button", { name: "AutoTube", exact: true }).click();
  await expect(publication).toContainText("Выключена");
  await expect(publication).toContainText("Видео сохраняются только на компьютере");
  config.channels = [];
  await page.evaluate(() => localStorage.removeItem("felinema-workspaces-v070"));
  await page.reload();
  await page.getByRole("button", { name: "AutoTube", exact: true }).click();
  await expect(formats).toContainText("Нет каналов");
});
