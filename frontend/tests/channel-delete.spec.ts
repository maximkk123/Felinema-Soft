import { expect, test } from "@playwright/test";

test("local channel deletion confirms, preserves other drafts and supports deleting the final profile", async ({ page, request }, testInfo) => {
  const headers = { "X-Felinema": "1" };
  // This spec owns dedicated API data: deleted IDs deliberately remain retired.
  const original = await (await request.get("/api/autotube/config")).json();
  const config = structuredClone(original);
  config.channels = [
    { ...structuredClone(original.channels[0]), id: "delete-first", name: "Первый профиль", scheduler_enabled: false, youtube_channel_id: "", publishing: { ...config.publishing, enabled: false } },
    { ...structuredClone(original.channels[0]), id: "delete-second", name: "Второй профиль", scheduler_enabled: false, youtube_channel_id: "", publishing: { ...config.publishing, enabled: false } },
  ];
  config.scheduler.active_channel_ids = [];
  const seeded = await request.put("/api/autotube/config", { headers, data: { config } });
  expect(seeded.ok(), await seeded.text()).toBe(true);
  const deletes: string[] = [];
  page.on("request", value => { if (value.method() === "DELETE") deletes.push(new URL(value.url()).pathname); });
  await page.goto("/");
  await page.getByRole("button", { name: "AutoTube", exact: true }).click();
  await page.getByRole("tab", { name: "Каналы и календарь", exact: true }).click();
  const list = page.getByRole("complementary", { name: "Список каналов" });
  await list.getByRole("button", { name: /Второй профиль/ }).click();
  await page.getByLabel("Название канала", { exact: true }).fill("Второй · несохранённые правки");
  await list.getByRole("button", { name: /Первый профиль/ }).click();
  await page.getByRole("button", { name: "Удалить профиль", exact: true }).click();
  const dialog = page.getByRole("dialog", { name: "Удалить профиль из AutoTube?", exact: true });
  await expect(dialog).toContainText("Первый профиль");
  await expect(dialog).toContainText("Канал и видео на YouTube останутся");
  await dialog.getByRole("button", { name: "Отмена", exact: true }).click();
  expect(deletes).toEqual([]);
  expect((await (await request.get("/api/autotube/config")).json()).channels).toHaveLength(2);

  await page.getByLabel("Поиск каналов", { exact: true }).fill("Первый");
  await page.getByRole("button", { name: "Удалить профиль", exact: true }).click();
  await page.screenshot({ path: testInfo.outputPath("confirm-local-channel-deletion.png") });
  await dialog.getByRole("button", { name: "Удалить локальный профиль", exact: true }).click();
  await expect(dialog).toHaveCount(0);
  await expect(page.getByRole("heading", { name: "Второй · несохранённые правки", exact: true })).toBeVisible();
  await expect(page.getByLabel("Поиск каналов", { exact: true })).toHaveValue("");
  await expect(page.getByLabel("Название канала", { exact: true })).toHaveValue("Второй · несохранённые правки");
  const remaining = (await (await request.get("/api/autotube/config")).json()).channels;
  expect(remaining.map((channel: any) => channel.id)).toEqual(["delete-second"]);
  expect(remaining[0].name).toBe("Второй профиль");

  await page.getByRole("button", { name: "Удалить профиль", exact: true }).click();
  await dialog.getByRole("button", { name: "Удалить локальный профиль", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Начните с проекта канала", exact: true })).toBeVisible();
  expect((await (await request.get("/api/autotube/config")).json()).channels).toEqual([]);
  await page.reload();
  await page.getByRole("button", { name: "AutoTube", exact: true }).click();
  await page.getByRole("tab", { name: "Каналы и календарь", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Начните с проекта канала", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Создать проект канала", exact: true }).click();
  await page.getByRole("button", { name: "Удалить профиль", exact: true }).click();
  await dialog.getByRole("button", { name: "Удалить локальный профиль", exact: true }).click();
  await expect(page.getByRole("heading", { name: "Начните с проекта канала", exact: true })).toBeVisible();
  expect(deletes).toEqual(["/api/autotube/channels/delete-first", "/api/autotube/channels/delete-second"]);
  expect((await (await request.get("/api/autotube/config")).json()).channels).toEqual([]);
});
