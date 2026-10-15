import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync, mkdirSync, writeFileSync, copyFileSync } from "node:fs";
import { resolve } from "node:path";

test("CPU camera uses actual block/result images, persists regions and ignores stale preview", async ({ page, request }) => {
  test.setTimeout(180_000);
  const data = process.env.FELINEMA_CAMERA_DATA;
  test.skip(!data, "Requires isolated API + local worker; no cloud requests.");
  const root = resolve(".."); const headers = { "X-Felinema": "1" };
  const upload = async (name: string) => {
    const response = await request.post("/api/assets", { headers, multipart: { files: { name, mimeType: "image/png", buffer: readFileSync(resolve(root, "docs/demo/v7/camera-composition", name)) } } });
    expect(response.ok(), await response.text()).toBeTruthy(); return (await response.json()).assets[0];
  };
  const object = await upload("local-object.png"), chart = await upload("local-chart.png");
  const defaults = await (await request.get("/api/story/defaults")).json();
  const blocks = [{ block_id: "object", text: "A bright shape remains fully visible.", image_asset_id: object.id },
    { block_id: "chart", text: "The important label stays beside the chart.", image_asset_id: chart.id }];
  const config = { ...defaults, title: "CPU composition", language: "en-US", voice: "en-us", text_provider: "local_rules", tts_provider: "local",
    script_text: blocks.map(b => b.text).join("\n\n"), story_blocks: blocks, generation_count: 2, target_duration_seconds: 12,
    image_provider: "assets", image_asset_ids: [chart.id, object.id], animation_provider: "camera", camera: { ...defaults.camera, enabled: true, preset: "auto" },
    output_resolution: "480p", thumbnail: false, subtitles: false, max_video_budget_usd: 0, paid_generation_approved: false };
  const submitted = await request.post("/api/story/run", { headers, data: config });
  expect(submitted.ok(), await submitted.text()).toBeTruthy(); const job = await submitted.json();
  execFileSync(resolve(root, ".venv/bin/python"), ["-m", "studio.worker", "--data-dir", data!, "--once"], { cwd: root, timeout: 100_000, env: process.env });
  const complete = await (await request.get(`/api/jobs/${job.id}`)).json();
  expect(complete.status, complete.error).toBe("completed");
  const cards = await (await request.get(`/api/story/jobs/${job.id}/scenes`)).json();
  expect(cards.scenes[0].camera_analysis.status).toBe("motion");
  expect(cards.scenes[1].camera_analysis.status).toBe("static");
  expect(cards.scenes[0].image.sha256).toBe(object.hash);
  expect(cards.scenes[1].image.sha256).toBe(chart.hash);
  await page.addInitScript(value => { if (!localStorage.getItem("felinema-workspaces-v070")) localStorage.setItem("felinema-workspaces-v070", JSON.stringify({ story: { config: value, name: value.title, revision: 0, dirty: false } })); }, config);
  await page.goto("/"); await page.getByRole("button", { name: "Story", exact: true }).click();
  await page.getByText("Локальная камера", { exact: true }).click();
  const preview = page.getByTestId("camera-composition-preview");
  await expect(preview.locator("image")).toHaveAttribute("href", object.url);
  await page.getByRole("button", { name: "Проверить композицию · $0 API", exact: true }).click();
  await expect(page.getByTestId("camera-composition-result")).toContainText("Выбран путь: focus");
  await page.getByLabel("Редактируемая рамка", { exact: true }).selectOption("protected");
  await preview.click({ position: { x: 150, y: 80 } }); await preview.click({ position: { x: 250, y: 160 } });
  const saved = await page.evaluate(() => JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).story.config);
  expect(saved.camera.protected_regions).toHaveLength(1);
  await page.reload(); await page.getByRole("button", { name: "Story", exact: true }).click();
  await page.getByText("Локальная камера", { exact: true }).click();
  await expect(page.getByRole("button", { name: "Очистить ручные защищённые области", exact: true })).toBeVisible();
  await page.getByRole("button", { name: "Очистить ручные защищённые области", exact: true }).click();
  // Delay a genuine HTTP response; no detector result is invented.
  let release!: () => void; const hold = new Promise<void>(done => release = done);
  let arrived!: () => void; const received = new Promise<void>(done => arrived = done);
  await page.route("**/api/camera/analyze", async route => { const response = await route.fetch(); arrived(); await hold; await route.fulfill({ response }); }, { times: 1 });
  await page.getByRole("button", { name: "Проверить композицию · $0 API", exact: true }).click();
  await received;
  await page.getByLabel("Камера для сцен", { exact: true }).selectOption("chart"); release();
  await expect(preview.locator("image")).toHaveAttribute("href", chart.url);
  await expect(page.getByTestId("camera-composition-result")).toHaveCount(0);
  await page.getByRole("button", { name: "Проверить композицию · $0 API", exact: true }).click();
  await expect(page.getByTestId("camera-composition-result")).toContainText("Полный неподвижный кадр");
  const output = resolve(root, "docs/demo/v7/camera-composition"); mkdirSync(output, { recursive: true });
  await page.screenshot({ path: resolve(output, "ui-protected-chart.png"), fullPage: true });
  // Saved-result preview still works when current draft has no selected asset.
  await page.evaluate(() => { const value = JSON.parse(localStorage.getItem("felinema-workspaces-v070")!); value.story.config.image_asset_ids = [];
    value.story.config.story_blocks.forEach((block: any) => delete block.image_asset_id); localStorage.setItem("felinema-workspaces-v070", JSON.stringify(value)); });
  await page.reload(); await page.getByRole("button", { name: "Story", exact: true }).click();
  await page.getByText("Локальная камера", { exact: true }).click();
  await expect(preview.locator("image")).toHaveAttribute("href", cards.scenes[0].image.url);
  await page.getByRole("button", { name: "Проверить композицию · $0 API", exact: true }).click();
  await expect(page.getByTestId("camera-composition-result")).toContainText("Выбран путь: focus");
  const verified = await (await request.get(`/api/jobs/${job.id}/files/verification.json`)).json(); expect(verified.decoded).toBe(true);
  copyFileSync(resolve(data!, "jobs", job.id, "output.mp4"), resolve(output, "story-output.mp4"));
  writeFileSync(resolve(output, "browser-story.json"), JSON.stringify({ scope: "Actual local API/worker/Chromium; delayed real response for race test; no cloud", job: job.id, verified, cards }, null, 2));
});
