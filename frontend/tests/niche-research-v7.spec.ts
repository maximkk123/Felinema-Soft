import { test, expect } from "@playwright/test";

test("niche research opens without a fabricated report and saves an explicit per-channel policy", async ({ page, request }) => {
  const headers = { "X-Felinema": "1" };
  const original = await (await request.get("/api/autotube/config")).json();
  const channel = structuredClone(original.channels[0]);
  channel.operating_mode = "manual";
  channel.scheduler_enabled = false;
  channel.niche.research_mode = "off";
  const configured = { ...original, channels: [channel, ...original.channels.slice(1)], scheduler: { ...original.scheduler, active_channel_ids: [] } };
  const writes: string[] = [];
  try {
    expect((await request.put("/api/autotube/config", { headers, data: { config: configured } })).ok()).toBeTruthy();
    page.on("request", r => { if (r.method() === "POST") writes.push(r.url()); });
    await page.goto("/");
    await page.getByRole("button", { name: "AutoTube", exact: true }).click();
    await page.getByRole("tab", { name: "Каналы и календарь", exact: true }).click();
    await page.getByRole("button", { name: "Ниша и контент", exact: true }).click();
    const panel = page.locator("section.channel-card").filter({ has: page.getByRole("heading", { name: "Исследование по данным YouTube", exact: true }) });
    await expect(panel).toBeVisible();
    await expect(panel.getByRole("alert")).toHaveCount(0);
    await expect(panel.getByLabel("Исследование при автоматическом выборе ниши")).toHaveValue("off");
    await panel.getByLabel("Регион YouTube").fill("de");
    await panel.getByLabel("Исследование при автоматическом выборе ниши").selectOption("youtube");
    await panel.getByLabel("Обновлять наблюдения через часов").fill("48");
    await page.getByRole("button", { name: "Сохранить канал", exact: true }).click();
    await expect.poll(async () => (await (await request.get("/api/autotube/config")).json()).channels[0].niche.research_refresh_hours).toBe(48);
    await page.reload();
    await page.getByRole("button", { name: "AutoTube", exact: true }).click();
    await page.getByRole("tab", { name: "Каналы и календарь", exact: true }).click();
    await page.getByRole("button", { name: "Ниша и контент", exact: true }).click();
    await expect(panel.getByLabel("Регион YouTube")).toHaveValue("DE");
    await expect(panel.getByLabel("Исследование при автоматическом выборе ниши")).toHaveValue("youtube");
    await expect(panel.getByLabel("Обновлять наблюдения через часов")).toHaveValue("48");
    const saved = await (await request.get("/api/autotube/config")).json();
    expect(saved.channels.slice(1)).toEqual(original.channels.slice(1));
    expect(saved.channels[0].publishing).toEqual(channel.publishing);
    expect(saved.channels[0].operating_mode).toBe("manual");
    expect(writes.filter(url => /\/(research|propose|jobs|test|uploads)$/.test(url))).toEqual([]);
  } finally {
    expect((await request.put("/api/autotube/config", { headers, data: { config: original } })).ok()).toBeTruthy();
  }
});
