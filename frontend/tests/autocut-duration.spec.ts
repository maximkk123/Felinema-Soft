import { expect, test } from "@playwright/test";

test("legacy AutoCut uses clip bounds and source subtitle timing while Edits keeps its duration controls", async ({ page, request }, testInfo) => {
  const config = await (await request.get("/api/defaults/autocut")).json();
  config.autocut = { ...config.autocut, target_duration: 30, duration_priority: "strict" };
  await page.addInitScript(value => {
    localStorage.setItem("felinema-workspaces-v070", JSON.stringify({
      autocut: { name: "Сохранённый AutoCut", config: value, dirty: false, revision: 0 },
    }));
  }, config);
  await page.goto("/");
  await page.getByRole("button", { name: "AutoCut", exact: true }).click();
  await expect(page.getByLabel("Целевая длительность, с", { exact: true })).toHaveCount(0);
  await expect(page.getByLabel("Приоритет длительности", { exact: true })).toHaveCount(0);
  await page.getByLabel("Минимум, с", { exact: true }).fill("20");
  await page.getByLabel("Максимум, с", { exact: true }).fill("90");
  await page.getByText("Субтитры", { exact: true }).click();
  await page.getByLabel("Источник текста", { exact: true }).selectOption("file");
  const timing = page.getByLabel("Таймкоды текста", { exact: true });
  await expect(timing).toHaveValue("source");
  await expect(timing.locator("option:checked")).toHaveText("Исходное видео");
  await timing.selectOption("final");
  await expect(timing).toHaveValue("final");
  await page.getByLabel("Источник текста", { exact: true }).selectOption("asr");
  await expect(timing).toHaveCount(0);
  await page.getByLabel("Источник текста", { exact: true }).selectOption("manual");
  await expect(timing).toHaveValue("source");
  await timing.selectOption("timeline");
  await expect.poll(() => page.evaluate(() => JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).autocut.config.subtitles.cue_timing)).toBe("timeline");
  const saved = await page.evaluate(() => JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).autocut.config);
  const response = await request.post("/api/config/validate", { headers: { "X-Felinema": "1" }, data: { mode: "autocut", config: saved } });
  expect(response.ok(), await response.text()).toBe(true);
  const normalized = await response.json();
  expect(normalized.autocut).not.toHaveProperty("target_duration");
  expect(normalized.autocut).not.toHaveProperty("duration_priority");
  expect(normalized.autocut.min_duration).toBe(20);
  expect(normalized.autocut.max_duration).toBe(90);
  expect(normalized.subtitles.cue_timing).toBe("timeline");
  await page.screenshot({ path: testInfo.outputPath("autocut-source-timing.png") });

  await page.getByRole("button", { name: "Edits", exact: true }).click();
  await expect(page.getByLabel("Целевая длительность, с", { exact: true })).toBeVisible();
  await expect(page.getByLabel("Приоритет длительности", { exact: true })).toBeVisible();
});
