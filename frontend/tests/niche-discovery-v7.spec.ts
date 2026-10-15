import { test, expect } from "@playwright/test";
import { mkdirSync } from "node:fs";

test("bounded research persists, missing OAuth is explicit, and a delayed result stays with its channel", async ({ page, request }) => {
  const headers = { "X-Felinema": "1" };
  const original = await (await request.get("/api/autotube/config")).json();
  const suffix = Date.now();
  const first = { ...structuredClone(original.channels[0]), id: `discovery-a-${suffix}`, name: "Исследование А", youtube_channel_id: "", operating_mode: "manual", scheduler_enabled: false, active_course_id: null };
  const second = { ...structuredClone(first), id: `discovery-b-${suffix}`, name: "Исследование Б" };
  first.niche = { ...first.niche, research_mode: "off", research_scope: "discovery", research_max_queries: 2, research_max_quota_units: 203 };
  second.niche = structuredClone(first.niche);
  const configured = { ...original, channels: [first, second, ...original.channels], scheduler: { ...original.scheduler, active_channel_ids: [] } };
  let release: (() => void) | undefined;
  let arrived: (() => void) | undefined;
  const held = new Promise<void>(resolve => { release = resolve; });
  const received = new Promise<void>(resolve => { arrived = resolve; });
  const writes: string[] = [];
  const open = async () => {
    await page.goto("/");
    await page.getByRole("button", { name: "AutoTube", exact: true }).click();
    await page.getByRole("tab", { name: "Каналы и календарь", exact: true }).click();
    await page.getByRole("button", { name: "Ниша и контент", exact: true }).click();
  };
  try {
    expect((await request.put("/api/autotube/config", { headers, data: { config: configured } })).ok()).toBeTruthy();
    page.on("request", r => { if (r.method() === "POST") writes.push(r.url()); });
    await open();
    const panel = page.locator("section.channel-card").filter({ has: page.getByRole("heading", { name: "Исследование по данным YouTube", exact: true }) });
    await panel.getByLabel("Максимум поисковых гипотез").fill("3");
    await panel.getByLabel("Предел единиц квоты YouTube").fill("304");
    await page.getByRole("button", { name: "Сохранить канал", exact: true }).click();
    await expect.poll(async () => (await (await request.get("/api/autotube/config")).json()).channels[0].niche.research_max_quota_units).toBe(304);
    await open();
    await expect(panel.getByLabel("Максимум поисковых гипотез")).toHaveValue("3");
    await expect(panel.getByLabel("Предел единиц квоты YouTube")).toHaveValue("304");
    // Forward the actual local API response; only its browser delivery is delayed.
    await page.route(`**/api/autotube/channels/${first.id}/niche/discovery`, async route => {
      if (route.request().method() !== "POST") return route.continue();
      const response = await route.fetch();
      const result = await response.json();
      expect(result.status).toBe("blocked");
      expect(result.reserved_quota_units).toBe(0);
      expect(result.report.diagnostic).toContain("Подключите реальный YouTube-канал");
      arrived!(); await held; await route.fulfill({ response });
    });
    await panel.getByRole("button", { name: "Исследовать темы самостоятельно", exact: true }).click();
    await received;
    await page.locator(".channel-nav-item").filter({ hasText: "Исследование Б" }).click();
    release!();
    await expect(panel.getByRole("button", { name: "Исследовать темы самостоятельно", exact: true })).toBeEnabled();
    await expect(panel.getByText(/Подключите реальный YouTube-канал/)).toHaveCount(0);
    await expect(panel.getByText(/Поиск: blocked/)).toHaveCount(0);
    await page.locator(".channel-nav-item").filter({ hasText: "Исследование А" }).click();
    await expect(panel.getByText(/Подключите реальный YouTube-канал/)).toBeVisible();
    await expect(panel.getByText(/Зарезервировано 0 из 304/)).toBeVisible();
    expect(writes.filter(url => /\/niche\/discovery$/.test(url))).toHaveLength(1);
    expect(writes.filter(url => /\/(research|propose|jobs|test|uploads|start)$/.test(url))).toEqual([]);
    const saved = await (await request.get("/api/autotube/config")).json();
    expect(saved.channels.slice(2)).toEqual(original.channels);
    expect(saved.channels[0].publishing).toEqual(first.publishing);
    mkdirSync("../docs/demo/v7/niche-discovery", { recursive: true });
    await page.screenshot({ path: "../docs/demo/v7/niche-discovery/missing-oauth.png", fullPage: true });
  } finally {
    release?.();
    expect((await request.put("/api/autotube/config", { headers, data: { config: original } })).ok()).toBeTruthy();
  }
});

test("stale initial reads cannot erase a completed discovery; lost responses retain the exact request identity", async ({ page, request }) => {
  const headers = { "X-Felinema": "1" };
  const original = await (await request.get("/api/autotube/config")).json();
  const channel = { ...structuredClone(original.channels[0]), id: `discovery-race-${Date.now()}`, name: "Граница ответа", youtube_channel_id: "", operating_mode: "manual", scheduler_enabled: false, active_course_id: null };
  channel.niche = { ...channel.niche, research_mode: "off", research_scope: "discovery" };
  let release!: () => void;
  const held = new Promise<void>(resolve => { release = resolve; });
  const initialReads = new Set<string>();
  const identities: string[] = [];
  let delayInitial = true;
  let loseResponse = false;
  let loseReads = false;
  const panel = page.locator("section.channel-card").filter({ has: page.getByRole("heading", { name: "Исследование по данным YouTube", exact: true }) });
  const open = async () => {
    await page.goto("/");
    await page.getByRole("button", { name: "AutoTube", exact: true }).click();
    await page.getByRole("tab", { name: "Каналы и календарь", exact: true }).click();
    await page.getByRole("button", { name: "Ниша и контент", exact: true }).click();
  };
  try {
    expect((await request.put("/api/autotube/config", { headers, data: { config: { ...original, channels: [channel, ...original.channels], scheduler: { ...original.scheduler, active_channel_ids: [] } } } })).ok()).toBeTruthy();
    await page.route(`**/api/autotube/channels/${channel.id}/niche/*`, async route => {
      const resource = route.request().url().split("/").at(-1)!;
      if (route.request().method() === "POST" && resource === "discovery") {
        identities.push(route.request().postDataJSON().request_id);
        const response = await route.fetch();
        if (loseResponse) { loseResponse = false; loseReads = true; return route.abort("failed"); }
        return route.fulfill({ response });
      }
      if (route.request().method() === "GET") {
        if (loseReads && resource === "discovery") return route.abort("failed");
        if (delayInitial && !initialReads.has(resource)) {
          const response = await route.fetch();
          initialReads.add(resource); await held; return route.fulfill({ response });
        }
      }
      return route.continue();
    });
    await open();
    await expect.poll(() => initialReads.size).toBe(2);
    await panel.getByRole("button", { name: "Исследовать темы самостоятельно", exact: true }).click();
    await expect(panel.getByText(/Поиск: blocked/)).toBeVisible();
    delayInitial = false; release();
    // The old responses are real empty observations from before the POST.
    await expect.poll(async () => page.evaluate(() => performance.getEntriesByType("resource").filter(e => /\/niche\/(research|discovery)$/.test(e.name)).length)).toBeGreaterThanOrEqual(3);
    await expect(panel.getByText(/Поиск: blocked/)).toBeVisible();
    await expect(panel.getByText(/Подключите реальный YouTube-канал/)).toBeVisible();
    loseResponse = true;
    await panel.getByRole("button", { name: "Исследовать темы самостоятельно", exact: true }).click();
    await expect(panel.getByText(/Ответ не подтверждён/)).toBeVisible();
    const attempted = identities.at(-1);
    expect(identities).toHaveLength(2);
    expect(JSON.parse(await page.evaluate(id => sessionStorage.getItem(`niche-attempt:${id}`), channel.id) || "null").id).toBe(attempted);
    loseReads = false;
    await open();
    await panel.getByRole("button", { name: "Продолжить сохранённый поиск", exact: true }).click();
    await expect(panel.getByText(/Ответ не подтверждён/)).toHaveCount(0);
    await expect(panel.getByText(/Поиск: blocked/)).toBeVisible();
    expect(identities).toHaveLength(3);
    expect(identities[2]).toBe(attempted);
    expect(await page.evaluate(id => sessionStorage.getItem(`niche-attempt:${id}`), channel.id)).toBeNull();
    const latest = await (await request.get(`/api/autotube/channels/${channel.id}/niche/discovery`)).json();
    expect(latest.run.id).toBe(attempted);
    expect(latest.run.reserved_quota_units).toBe(0);
  } finally {
    release();
    expect((await request.put("/api/autotube/config", { headers, data: { config: original } })).ok()).toBeTruthy();
  }
});
