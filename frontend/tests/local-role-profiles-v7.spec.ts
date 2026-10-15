import { expect, test } from "@playwright/test";
import { createServer } from "node:http";
import { mkdirSync, writeFileSync } from "node:fs";

test("explicit local roles save per channel and probe a real loopback catalogue without generation", async ({ page, request }) => {
  const headers = { "X-Felinema": "1" };
  const original = await (await request.get("/api/autotube/config")).json();
  const id = `local-roles-${Date.now()}`;
  const first = { ...structuredClone(original.channels[0]), id, name: "Локальные роли", llm: null, agent_profiles: null, operating_mode: "manual", scheduler_enabled: false, active_course_id: null };
  const seen: string[] = [];
  const server = createServer((req, res) => {
    seen.push(`${req.method} ${req.url}`);
    if (req.method !== "GET" || req.url !== "/v1/models") { res.writeHead(500); res.end(); return; }
    res.writeHead(200, { "Content-Type": "application/json" });
    res.end(JSON.stringify({ data: [{ id: "local-role-fixture" }, { id: "writer-fixture" }] }));
  });
  await new Promise<void>(resolve => server.listen(0, "127.0.0.1", resolve));
  const address = server.address();
  if (!address || typeof address === "string") throw new Error("No fixture loopback port");
  const endpoint = `http://127.0.0.1:${address.port}/v1`;
  try {
    const saved = await request.put("/api/autotube/config", { headers, data: { config: { ...original, channels: [...original.channels, first] } } });
    expect(saved.ok(), await saved.text()).toBeTruthy();
    await page.goto("/");
    await page.getByRole("button", { name: "AutoTube", exact: true }).click();
    await page.getByRole("tab", { name: "Каналы и календарь", exact: true }).click();
    await page.locator(".channel-nav-item").filter({ hasText: first.name }).last().click();
    await page.getByRole("button", { name: "API и бюджет", exact: true }).click();
    const panel = page.getByTestId("channel-agent-providers");
    await panel.getByLabel("Собственное текстовое подключение канала", { exact: true }).check();
    await panel.getByLabel("Провайдер текста канала", { exact: true }).selectOption("local_model");
    await panel.getByLabel("Локальная модель: Канал", { exact: true }).fill("local-role-fixture");
    await panel.getByLabel("Локальный адрес: Канал", { exact: true }).fill(endpoint);
    await panel.getByRole("button", { name: "Проверить локальную роль", exact: true }).click();
    await expect(panel.getByRole("status")).toContainText("Модель указана в локальном каталоге");
    await expect(panel.getByLabel("Переменная ключа текста канала", { exact: true })).toHaveCount(0);
    const writer = panel.getByTestId("agent-writer");
    await writer.locator(":scope > summary").click();
    await writer.getByLabel("Подключение: Сценарист", { exact: true }).selectOption("custom");
    await writer.getByLabel("Провайдер: Сценарист", { exact: true }).selectOption("local_model");
    await writer.getByLabel("Локальная модель: Сценарист", { exact: true }).fill("writer-fixture");
    await writer.getByLabel("Локальный адрес: Сценарист", { exact: true }).fill(endpoint);
    await writer.getByLabel("Лимит токенов: Сценарист", { exact: true }).fill("4096");
    await page.getByRole("button", { name: "Сохранить канал", exact: true }).click();
    await expect(page.getByRole("button", { name: "Сохранить канал", exact: true })).toHaveText("Сохранено");
    const actual = await (await request.get("/api/autotube/config")).json();
    const channel = actual.channels.find((row: any) => row.id === id);
    expect(channel.llm.provider).toBe("local_model");
    expect(channel.llm.reservation_usd_per_call).toBe(0);
    expect(channel.agent_profiles.writer.model).toBe("writer-fixture");
    expect(channel.agent_profiles.writer.max_output_tokens).toBe(4096);
    expect(actual.llm).toEqual(original.llm);
    expect(actual.channels.find((row: any) => row.id === original.channels[0].id)).toEqual(original.channels[0]);
    expect(seen).toEqual(["GET /v1/models"]);
    const evidence = "../docs/requirements/evidence/b1-local-roles";
    mkdirSync(evidence, { recursive: true });
    writeFileSync(`${evidence}/browser.json`, JSON.stringify({ fixture: "real loopback catalogue, no model inference", requests: seen, channel: { provider: channel.llm.provider, reserve: channel.llm.reservation_usd_per_call, writer: channel.agent_profiles.writer.model, tokens: channel.agent_profiles.writer.max_output_tokens }, other_channel_preserved: true }, null, 2));
    await page.screenshot({ path: `${evidence}/local-role-controls.png`, fullPage: true });
  } finally {
    server.close();
    const restored = await request.put("/api/autotube/config", { headers, data: { config: original } });
    expect(restored.ok(), await restored.text()).toBeTruthy();
  }
});
