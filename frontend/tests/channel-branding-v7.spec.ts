import { expect, test } from "@playwright/test";
import { mkdirSync } from "node:fs";

const headers = { "X-Felinema": "1" };
async function open(page: import("@playwright/test").Page) {
  await page.goto("/");
  await page.getByRole("button", { name: "AutoTube", exact: true }).click();
  await page.getByRole("tab", { name: "Каналы и календарь", exact: true }).click();
  await page.getByRole("button", { name: "Обложки и публикация", exact: true }).click();
  return page.getByTestId("channel-onboarding");
}

test("local brand originals bind to saved draft and reload without changing YouTube", async ({ page, request }) => {
  const config = await (await request.get("/api/autotube/config")).json();
  const id = config.channels[0].id;
  const original = await (await request.get(`/api/autotube/channels/${id}/setup`)).json();
  const external: string[] = [];
  page.on("request", r => { if (r.method() === "POST" && /\/(apply-branding|connect|uploads|start)$/.test(r.url())) external.push(r.url()); });
  try {
    const panel = await open(page);
    await panel.getByLabel("Название нового канала", { exact: true }).fill("Океан и звёзды · тест");
    await panel.getByLabel("Описание канала", { exact: true }).fill("Локальный проверочный бренд без публикации");
    await panel.getByRole("button", { name: "Подготовить бренд · $0 API", exact: true }).click();
    await expect(panel.getByLabel("Шапка из медиатеки", { exact: true })).not.toHaveValue("");
    const state = await (await request.get(`/api/autotube/channels/${id}/setup`)).json();
    expect(state.draft.banner_asset_id).toBeTruthy();
    expect(state.draft.avatar_asset_id).toBeTruthy();
    expect(state.branding_api_verified).toBe(false);
    const assets = await (await request.get("/api/assets")).json();
    expect(assets.find((asset: any) => asset.id === state.draft.banner_asset_id).metadata.role).toBe("brand_banner");
    await expect.poll(() => panel.getByAltText("Выбранная шапка для применения без направляющих").evaluate((image: HTMLImageElement) => image.naturalWidth)).toBe(2560);
    await page.reload();
    await page.getByRole("button", { name: "AutoTube", exact: true }).click();
    await page.getByRole("tab", { name: "Каналы и календарь", exact: true }).click();
    await page.getByRole("button", { name: "Обложки и публикация", exact: true }).click();
    await expect(panel.getByLabel("Шапка из медиатеки", { exact: true })).toHaveValue(state.draft.banner_asset_id);
    await expect(panel.getByRole("button", { name: "Применить оформление к YouTube", exact: true })).toHaveCount(0);
    expect((await (await request.get("/api/autotube/config")).json()).channels[0].publishing).toEqual(config.channels[0].publishing);
    expect(external).toEqual([]);
    mkdirSync("../docs/demo/v7/channel-branding", { recursive: true });
    await page.screenshot({ path: "../docs/demo/v7/channel-branding/local-bound-originals.png", fullPage: true });
  } finally {
    const restored = await request.put(`/api/autotube/channels/${id}/setup`, { headers, data: original.draft });
    expect(restored.ok(), await restored.text()).toBeTruthy();
  }
});

test("branding apply needs reviewed account and draft; external mutation is a browser fixture", async ({ page, request }) => {
  const config = await (await request.get("/api/autotube/config")).json();
  const id = config.channels[0].id;
  const baseline = await (await request.get(`/api/autotube/channels/${id}/setup`)).json();
  const realId = "UC" + "b".repeat(22);
  let state = { ...baseline, oauth_verified: true, youtube_channel_id: realId, draft_revision: 7, branding_api_verified: false };
  const applied: any[] = [];
  await page.route(`**/api/autotube/channels/${id}/setup`, async route => {
    if (route.request().method() === "PUT") state = { ...state, draft: route.request().postDataJSON(), draft_revision: state.draft_revision + 1 };
    await route.fulfill({ json: state });
  });
  await page.route(`**/api/autotube/channels/${id}/setup/apply-branding`, async route => {
    applied.push(route.request().postDataJSON());
    state = { ...state, branding_api_verified: true };
    await route.fulfill({ json: state });
  });
  const panel = await open(page);
  const apply = panel.getByRole("button", { name: "Применить оформление к YouTube", exact: true });
  const consent = panel.getByLabel(`Разрешаю применить это оформление к ${realId}`, { exact: true });
  await expect(apply).toBeDisabled();
  await consent.check();
  await panel.getByLabel("Описание канала", { exact: true }).fill("Новая версия черновика");
  await expect(consent).not.toBeChecked();
  await expect(apply).toBeDisabled();
  expect(applied).toEqual([]);
  await consent.check();
  await apply.click();
  await expect.poll(() => applied.length).toBe(1);
  expect(applied[0]).toEqual({ confirm: true, expected_youtube_channel_id: realId, expected_draft_revision: 8 });
  await expect(panel.getByText(/YouTube подтвердил описание, ключевые слова, язык/)).toBeVisible();
  await expect(consent).not.toBeChecked();
});
