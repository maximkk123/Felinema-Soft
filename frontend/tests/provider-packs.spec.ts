import { expect, test } from "@playwright/test";

test("API packs show complete mode-specific setup and tariffs without changing configuration or generating media", async ({ page, request }, testInfo) => {
  const before = await (await request.get("/api/autotube/config")).json();
  const mutations: string[] = [];
  const errors: string[] = [];
  page.on("pageerror", error => errors.push(error.message));
  const packsResponse = (mode: string, channelId?: string) => page.waitForResponse(value => {
    const url = new URL(value.url());
    return url.pathname === "/api/provider-packs" && url.searchParams.get("mode") === mode &&
      url.searchParams.get("channel_id") === (channelId || null);
  });
  await page.goto("/");
  const initialEstimate = page.waitForResponse(value => new URL(value.url()).pathname === "/api/story/estimate");
  await page.getByRole("button", { name: "Story", exact: true }).click();
  // Story itself calculates a read-only estimate on mount. Observe only the
  // catalogue/navigation interaction after that existing request completes.
  expect((await initialEstimate).ok()).toBe(true);
  page.on("request", value => {
    const url = new URL(value.url());
    if (url.pathname.startsWith("/api/") && !["GET", "HEAD", "OPTIONS"].includes(value.method())) mutations.push(`${value.method()} ${url.pathname}`);
  });
  const loading = packsResponse("story");
  await page.getByRole("button", { name: "Наборы API и тарифы", exact: true }).click();
  const response = await loading;
  expect(response.ok(), await response.text()).toBe(true);
  const data = await response.json();
  const dialog = page.getByRole("dialog", { name: "Наборы API и тарифы", exact: true });
  await expect(dialog.getByLabel("Формат для набора", { exact: true })).toHaveValue("story");
  await expect(dialog).toContainText("не запускает генерацию");
  await expect(dialog.locator(".pack-card")).toHaveCount(data.packs.length);
  await dialog.getByLabel("Стоимость набора", { exact: true }).selectOption("economy");
  await expect(dialog.locator(".pack-card")).toHaveCount(data.packs.filter((pack: any) => pack.cost_tier === "economy").length);
  const generated = dialog.locator('[data-pack-id="story-economy-generated"]');
  const manual = dialog.locator('[data-pack-id="story-economy-manual"]');
  await expect(generated).toContainText("С генерацией сценария");
  await expect(manual).toContainText("Для готового сценария");
  const textDependency = generated.locator(".pack-requirement").filter({ hasText: "openai/gpt-4.1-mini" });
  expect(data.packs.find((pack: any) => pack.id === "story-economy-generated")
    .dependencies.find((dependency: any) => dependency.id === "cloud-text").price.unit).toBe("reserved_call");
  await expect(textDependency).toContainText(/Резерв \$[\d.]+ на один запрос/);
  await expect(textDependency).not.toContainText("reserved_call");
  await expect(textDependency).toContainText("Требует проверки");
  await expect(manual).not.toContainText("openai/gpt-4.1-mini");
  await expect(generated.getByRole("link").first()).toHaveAttribute("href", /^https:\/\//);
  await page.screenshot({ path: testInfo.outputPath("story-api-pack-composition.png") });
  const generalLoading = packsResponse("general");
  await dialog.getByLabel("Формат для набора", { exact: true }).selectOption("general");
  expect((await generalLoading).ok()).toBe(true);
  await dialog.getByLabel("Стоимость набора", { exact: true }).selectOption("all");
  await expect(dialog.locator(".pack-card")).toHaveCount(1);
  await expect(dialog.locator('[data-pack-id="native-edit"]')).toBeVisible();
  await dialog.getByRole("button", { name: "Тарифы по моделям", exact: true }).click();
  await expect(dialog.getByRole("heading", { name: "Провайдеры, подключения и тарифы", exact: true })).toBeVisible();
  await dialog.getByRole("button", { name: "Подключения и ключи", exact: true }).click();
  const settings = page.getByRole("dialog", { name: "Настройки студии", exact: true });
  await expect(settings).toBeVisible();
  await settings.getByRole("button", { name: "Закрыть", exact: true }).click();

  await page.getByRole("button", { name: "AutoTube", exact: true }).click();
  const allLoading = packsResponse("all");
  await page.getByRole("button", { name: "Наборы для AutoTube", exact: true }).click();
  expect((await allLoading).ok()).toBe(true);
  await expect(dialog.getByLabel("Формат для набора", { exact: true })).toHaveValue("all");
  await dialog.getByRole("button", { name: "Закрыть", exact: true }).click();
  await page.setViewportSize({ width: 1024, height: 680 });
  await page.getByRole("tab", { name: "Каналы и календарь", exact: true }).click();
  const channel = before.channels[0];
  const channelLoading = packsResponse(channel.production?.format || before.production.format, channel.id);
  const channelButton = page.getByRole("button", { name: "Наборы для этого формата", exact: true });
  await expect(channelButton).toBeInViewport();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(1024);
  await page.screenshot({ path: testInfo.outputPath("channel-header-1024.png") });
  await channelButton.click();
  const channelResponse = await channelLoading;
  expect(channelResponse.ok(), await channelResponse.text()).toBe(true);
  expect((await channelResponse.json()).scope).toBe("effective_channel");
  await dialog.getByRole("button", { name: "Локальные модели", exact: true }).click();
  await expect(page.getByRole("dialog", { name: "Исполнители и модели", exact: true })).toBeVisible();
  expect(await (await request.get("/api/autotube/config")).json()).toEqual(before);
  expect(mutations).toEqual([]);
  expect(errors).toEqual([]);
});
