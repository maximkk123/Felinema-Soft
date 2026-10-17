import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { copyFileSync, mkdirSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";

const headers = { "X-Felinema": "1" };

test("Story pins and ranges persist in project and actual frozen local render", async ({ page, request }) => {
  const data = process.env.FELINEMA_CREATIVE_DATA;
  test.skip(!data, "Requires an isolated local API and worker; no paid calls.");
  const root = resolve(".."), evidence = resolve(root, "docs/demo/v7/creative-policies"); mkdirSync(evidence, { recursive: true });
  const defaults = await (await request.get("/api/story/demo")).json();
  const initialJobs = await (await request.get("/api/jobs")).json();
  const config = { ...defaults, title: "Creative constraints", script_text: "A blue boat arrives at the quiet harbor.\n\nThe lighthouse keeps every traveler safe.",
    generation_count: 2, language: "en-US", voice: "en-us", visual_style: "Blue ink on rice paper", animation_provider: "camera",
    target_duration_seconds: 10, output_resolution: "480p", image_size_mode: "custom", image_width: 480, image_height: 320,
    thumbnail: false, max_video_budget_usd: 0, paid_generation_approved: false };
  await page.addInitScript(value => { if (!localStorage.getItem("felinema-workspaces-v070")) localStorage.setItem("felinema-workspaces-v070", JSON.stringify({ story: { config: value, name: value.title, revision: 0, dirty: false } })); }, config);
  const saved = () => page.evaluate(() => JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).story.config);
  const open = async () => { await page.getByRole("button", { name: "Story", exact: true }).click(); await page.getByTestId("creative-policies").locator(":scope > summary").click(); };
  await page.goto("/"); await open();
  const panel = page.getByTestId("creative-policies");
  await expect(panel.getByTestId("creative-current")).toContainText("Blue ink");
  await panel.getByLabel("Правило выбора", { exact: true }).selectOption("pinned");
  await panel.getByLabel("Творческое свойство", { exact: true }).selectOption("generation_count");
  await panel.getByLabel("Правило выбора", { exact: true }).selectOption("range");
  await panel.getByLabel("Минимум", { exact: true }).fill("2"); await panel.getByLabel("Максимум", { exact: true }).fill("4");
  await panel.getByRole("button", { name: "Сохранить границы", exact: true }).click();
  await panel.getByRole("button", { name: "Показать эффективный творческий профиль", exact: true }).click();
  await expect(panel.getByTestId("creative-preview")).toContainText("Blue ink on rice paper");
  await panel.getByRole("button", { name: "Применить эффективный профиль", exact: true }).click();
  const selected = await saved();
  expect(selected.creative_selection.policies.generation_count).toEqual({ mode: "range", minimum: 2, maximum: 4 });
  expect(selected.creative_selection.policies.visual_style.value).toBe(config.visual_style);
  expect(selected.paid_generation_approved).toBe(false);
  const project = await request.post("/api/projects", { headers, data: { name: "UI creative profile", mode: "story", config: selected } });
  expect(project.ok(), await project.text()).toBeTruthy(); const projectId = (await project.json()).id;
  expect((await (await request.get(`/api/projects/${projectId}`)).json()).config.creative_selection.policies).toEqual(selected.creative_selection.policies);
  await page.reload(); await open(); await expect(panel.getByLabel("Правило выбора", { exact: true })).toHaveValue("pinned");
  const jobsBefore = await (await request.get("/api/jobs")).json();
  expect(jobsBefore.map((row:any)=>row.id).sort()).toEqual(initialJobs.map((row:any)=>row.id).sort());
  const enqueue = page.waitForResponse(r => r.url().endsWith("/api/story/run") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Создать Story бесплатно", exact: true }).click();
  const response = await enqueue; expect(response.ok(), await response.text()).toBeTruthy(); const job = await response.json();
  execFileSync(resolve(root, ".venv/bin/python"), ["-m", "studio.worker", "--data-dir", data!, "--once"], { cwd: root, env: process.env, timeout: 100_000 });
  const complete = await (await request.get(`/api/jobs/${job.id}`)).json(); expect(complete.status, complete.error).toBe("completed");
  const profile = await (await request.get(`/api/jobs/${job.id}/files/creative-profile.json`)).json();
  const blocks = await (await request.get(`/api/jobs/${job.id}/files/blocks.json`)).json();
  const verification = await (await request.get(`/api/jobs/${job.id}/files/verification.json`)).json();
  const provenance = await (await request.get(`/api/jobs/${job.id}/files/provenance.json`)).json();
  expect(profile.values.visual_style).toBe(config.visual_style); expect(profile.values.generation_count).toBe(2);
  expect(blocks.scenes).toHaveLength(2); expect(blocks.scenes.map((s: any) => s.source_narration || s.narration).join(" ").split(/\s+/)).toEqual(config.script_text.split(/\s+/));
  expect(verification.decoded).toBe(true); expect(provenance.paid_calls).toBe(false);
  const later = { ...selected, creative_selection: { version: 1, policies: {} }, visual_style: "Later changed preset" };
  expect((await request.put(`/api/projects/${projectId}`, { headers, data: { name: "Future settings", mode: "story", config: later } })).ok()).toBeTruthy();
  expect((await (await request.get(`/api/jobs/${job.id}`)).json()).config.visual_style).toBe(config.visual_style);
  copyFileSync(resolve(data!, "jobs", job.id, "output.mp4"), resolve(evidence, "pinned-story.mp4"));
  writeFileSync(resolve(evidence, "render.json"), JSON.stringify({ job: job.id, project: projectId, profile, verification, provenance, blocks,
    scope: "Actual browser/API/local worker. Procedural image with camera, no live AI artistic/style guarantee or paid request." }, null, 2));
  await panel.scrollIntoViewIfNeeded(); await page.screenshot({ path: resolve(evidence, "story-policies.png"), fullPage: true });
});

test("channel policies and independent Shorts/long overrides survive save and reload", async ({ page, request }) => {
  const config = await (await request.get("/api/autotube/config")).json(), defaults = await (await request.get("/api/story/demo")).json();
  const story = { ...defaults, visual_style: "Blue ink", animation_provider: "camera", generation_count: 2, thumbnail: false };
  const first = { ...structuredClone(config.channels[0]), id: "creative-a", name: "Творческий А", production: { ...config.production, story }, active_course_id: null, scheduler_enabled: false };
  const second = { ...structuredClone(first), id: "creative-b", name: "Творческий Б" };
  const savedConfig = { ...config, channels: [first, second], scheduler: { ...config.scheduler, active_channel_ids: [] } };
  const response = await request.put("/api/autotube/config", { headers, data: { config: savedConfig } }); expect(response.ok(), await response.text()).toBeTruthy();
  const open = async () => {
    await page.getByRole("button", { name: "AutoTube", exact: true }).click(); await page.getByRole("tab", { name: "Каналы и календарь", exact: true }).click();
    await page.locator(".channel-nav-item").filter({ hasText: "Творческий А" }).last().click(); await page.getByRole("button", { name: "Стиль", exact: true }).click();
  };
  await page.goto("/"); await open();
  const panel = page.getByTestId("creative-policies"); await panel.locator(":scope > summary").click();
  await panel.getByLabel("Правило выбора", { exact: true }).selectOption("pinned");
  const outputs = page.getByTestId("creative-output-profiles"); await outputs.locator(":scope > summary").click();
  await outputs.getByLabel("Значение для типа выпуска", { exact: true }).fill("30");
  await outputs.getByLabel("Правило типа выпуска", { exact: true }).selectOption("range");
  await outputs.getByLabel("Минимум типа выпуска", { exact: true }).fill("20"); await outputs.getByLabel("Максимум типа выпуска", { exact: true }).fill("40");
  await outputs.getByRole("button", { name: "Сохранить свойство типа выпуска", exact: true }).click();
  await outputs.getByRole("button", { name: "Проверить профиль типа выпуска", exact: true }).click();
  await expect(outputs.getByTestId("output-profile-preview")).toContainText("30");
  await outputs.getByLabel("Тип выпуска", { exact: true }).selectOption("long");
  await outputs.getByLabel("Значение для типа выпуска", { exact: true }).fill("300");
  await outputs.getByRole("button", { name: "Сохранить свойство типа выпуска", exact: true }).click();
  await page.getByRole("button", { name: "Сохранить канал", exact: true }).click();
  await expect(page.getByRole("button", { name: "Сохранить канал", exact: true })).toHaveText("Сохранено");
  const persisted = await (await request.get("/api/autotube/config")).json();
  expect(persisted.channels[0].production.story.creative_selection.policies.visual_style.mode).toBe("pinned");
  expect(persisted.channels[0].production.story_output_profiles.short.values.target_duration_seconds).toBe(30);
  expect(persisted.channels[0].production.story_output_profiles.long.values.target_duration_seconds).toBe(300);
  expect(persisted.channels[1].production.story.creative_selection.policies).toEqual({});
  await page.reload(); await open(); await panel.locator(":scope > summary").click();
  await expect(panel.getByLabel("Правило выбора", { exact: true })).toHaveValue("pinned");
  await outputs.locator(":scope > summary").click();
  await expect(outputs.getByLabel("Значение для типа выпуска", { exact: true })).toHaveValue("30");
  await page.locator(".channel-nav-item").filter({ hasText: "Творческий Б" }).last().click();
  await panel.locator(":scope > summary").click();
  await expect(panel.getByLabel("Правило выбора", { exact: true })).toHaveValue("inherited");
  mkdirSync("../docs/demo/v7/creative-policies", { recursive: true });
  writeFileSync("../docs/demo/v7/creative-policies/channel-roundtrip.json", JSON.stringify(persisted, null, 2));
});
