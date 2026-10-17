import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdirSync, readFileSync, writeFileSync, copyFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { resolve } from "node:path";

test("Reference profiles, pinned creative snapshot and pronunciation survive real scene import and cache-only rebuild", async ({ page, request }) => {
  test.setTimeout(240_000);
  const data = process.env.FELINEMA_STORY_EDITOR_DATA;
  test.skip(!data, "Requires isolated actual API/worker, FFmpeg and eSpeak; no external calls.");
  const root = resolve(".."), headers = { "X-Felinema": "1" };
  const sha = (path: string) => createHash("sha256").update(readFileSync(path)).digest("hex");
  const source = resolve(root, "docs/demo/0.8/editor/action-manual-selection/output.mp4");
  const upload = await request.post("/api/assets", { headers, multipart: { file: { name: "Sintel-CC-BY-3.0-unified.mp4", mimeType: "video/mp4", buffer: readFileSync(source) } } });
  expect(upload.ok(), await upload.text()).toBeTruthy(); const asset = (await upload.json()).assets[0];
  const analysisResponse = await request.post("/api/story/references/analyze", { headers, data: {
    asset_id: asset.id, expected_sha256: asset.hash, start_seconds: 3.3, end_seconds: 9, roles: ["style"], fields: ["palette"],
    max_frames: 6, semantic_executor: "none", audio_mode: "off", motion_windows: 0,
  } });
  expect(analysisResponse.ok(), await analysisResponse.text()).toBeTruthy(); const analysis = await analysisResponse.json();
  const approval = await request.post("/api/story/references/profiles", { headers, data: { analysis_id: analysis.id, expected_revision: 0,
    title: "Sintel interval palette", observations: analysis.observations } });
  expect(approval.ok(), await approval.text()).toBeTruthy(); const profile = await approval.json();
  const defaults = await (await request.get("/api/story/demo")).json();
  const blocks = [
    { block_id: "gate", text: "Mara opened the gate.", visual_prompt: "The harbor gate under a distant lighthouse.", motion_prompt: "The water ripples." },
    { block_id: "harbor", text: "The harbor stayed quiet.", visual_prompt: "A peaceful harbor at night.", motion_prompt: "A quiet current." },
  ];
  const config = { ...defaults, title: "Combined reference, creative and pronunciation", script_text: blocks.map(b => b.text).join("\n\n"), story_blocks: blocks,
    generation_count: 2, language: "en-US", voice: "en-us", visual_style: "Blue ink on rice paper", animation_provider: "camera", animated_scene_count: 0,
    output_resolution: "480p", orientation: "square", image_size_mode: "custom", image_width: 320, image_height: 320, thumbnail: false, max_video_budget_usd: 0,
    reference_profiles: [{ profile_id: profile.id, revision: profile.revision, digest: profile.digest, fields: ["palette"], block_ids: ["gate"] }] };
  await page.addInitScript(value => { if (!localStorage.getItem("felinema-workspaces-v070")) localStorage.setItem("felinema-workspaces-v070", JSON.stringify({ story: { config: value, name: value.title, revision: 0, dirty: false } })); }, config);
  const saved = () => page.evaluate(() => JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).story.config);
  const work = () => execFileSync(resolve(root, ".venv/bin/python"), ["-m", "studio.worker", "--data-dir", data!, "--once"], { cwd: root, timeout: 100_000, env: process.env });
  const completed = async (id: string) => { const job = await (await request.get(`/api/jobs/${id}`)).json(); expect(job.status, job.error).toBe("completed"); return job; };
  const run = async () => {
    const response = page.waitForResponse(r => r.url().endsWith("/api/story/run") && r.request().method() === "POST");
    await page.getByRole("button", { name: "Создать Story бесплатно", exact: true }).click();
    const reply = await response; expect(reply.ok(), await reply.text()).toBeTruthy(); const job = await reply.json(); work(); return completed(job.id);
  };
  await page.goto("/"); await page.getByRole("button", { name: "Story", exact: true }).click();
  const creative = page.getByTestId("creative-policies"); await creative.locator(":scope > summary").click();
  await creative.getByLabel("Творческое свойство", { exact: true }).selectOption("visual_style");
  await creative.getByLabel("Правило выбора", { exact: true }).selectOption("pinned");
  await creative.getByRole("button", { name: "Показать эффективный творческий профиль", exact: true }).click();
  await creative.getByRole("button", { name: "Применить эффективный профиль", exact: true }).click();
  await expect.poll(async () => (await saved()).creative_selection.snapshot?.effective_sha256).toMatch(/^[0-9a-f]{64}$/);
  await page.getByText("Озвучка и субтитры", { exact: true }).click();
  await page.getByText("Словарь произношения · без замен", { exact: true }).click();
  await page.getByRole("button", { name: "Добавить термин", exact: true }).click();
  await page.getByLabel("Термин 1", { exact: true }).fill("Mara"); await page.getByLabel("Произношение 1", { exact: true }).fill("Mah rah");
  await page.getByLabel("Locale термина 1", { exact: true }).fill("en");
  const first = await run();
  const sourceConfigPath = resolve(data!, "jobs", first.id, "config.json");
  const sourceConfigHash = sha(sourceConfigPath);
  const sourceBlocks = await (await request.get(`/api/jobs/${first.id}/files/blocks.json`)).json();
  const canonicalConfigPath = resolve(data!, "jobs", first.id, sourceBlocks.config_snapshot.file);
  const canonicalConfigHash = sha(canonicalConfigPath);
  expect(canonicalConfigHash).toBe(sourceBlocks.config_snapshot.sha256);
  const dictionary = await (await request.get(`/api/jobs/${first.id}/files/pronunciation.json`)).json();
  const creativeReport = await (await request.get(`/api/jobs/${first.id}/files/creative-profile.json`)).json();
  expect(dictionary.segments.some((s: any) => s.source_text.includes("Mara") && s.synthesis_text.includes("Mah rah"))).toBe(true);
  expect(creativeReport.values.visual_style).toBe(config.visual_style);
  expect(first.result.plan.scenes.map((s: any) => s.source_narration)).toEqual(blocks.map(b => b.text));
  const cards = page.locator("details").filter({ has: page.locator("summary", { hasText: "Сюжетные блоки и ручная раскадровка" }) }).first();
  await cards.locator("summary").first().click();
  await page.getByRole("button", { name: "Взять сцены результата для редактирования", exact: true }).click();
  const imported = await saved();
  expect(imported.story_blocks.map((b: any) => b.visual_prompt)).toEqual(blocks.map(b => b.visual_prompt));
  expect(imported.story_blocks.map((b: any) => b.motion_prompt)).toEqual(blocks.map(b => b.motion_prompt));
  expect(imported.story_blocks.map((b: any) => b.text)).toEqual(blocks.map(b => b.text));
  expect(imported.story_blocks.every((b: any) => b.visual_review)).toBe(true);
  const rebuildResponse = page.waitForResponse(r => r.url().endsWith(`/api/story/jobs/${first.id}/rebuild`) && r.request().method() === "POST");
  await page.getByRole("button", { name: "Пересобрать из готовых материалов", exact: true }).click();
  const reply = await rebuildResponse; expect(reply.ok(), await reply.text()).toBeTruthy(); const rebuildJob = await reply.json(); work();
  const rebuild = await completed(rebuildJob.id);
  expect(rebuild.result.cache_hits.audio).toBe(2); expect(rebuild.result.cache_hits.images).toBe(2);
  expect(rebuild.config.pronunciation).toEqual(first.config.pronunciation);
  expect(rebuild.config.creative_selection.policies).toEqual(first.config.creative_selection.policies);
  const originalImages = first.result.plan.scenes.map((s: any) => sha(s.image.path));
  expect(rebuild.result.plan.scenes.map((s: any) => sha(s.image.path))).toEqual(originalImages);

  await page.getByRole("textbox", { name: "Полный текст блока 1", exact: true }).fill("Mara closed the gate.");
  const review = page.getByTestId("visual-review-gate");
  await expect(review.getByRole("button", { name: "Я проверил: материалы подходят тексту блока", exact: true })).toBeVisible();
  const blocked = await request.post("/api/story/run", { headers, data: await saved() });
  expect(blocked.status()).toBe(400);
  const references = page.locator("details").filter({ has: page.locator("summary", { hasText: "Видеореференсы · анализ и профиль" }) }).first();
  await references.locator("summary").first().click();
  await references.getByRole("button", { name: "Открыть профиль 1 для новой версии", exact: true }).click();
  await references.getByLabel(/Профиль: Палитра/).fill("#000000 #FFFFFF");
  await references.getByRole("button", { name: "Утвердить профиль v2", exact: true }).click();
  await references.getByRole("button", { name: "Применить утверждённый профиль в этом проекте / канале", exact: true }).click();
  await references.getByLabel("Блоки профиля 1 (пусто — все)", { exact: true }).fill("gate");
  await expect.poll(async () => { const r = await request.post("/api/story/visual-review", { headers, data: { config: await saved(), block_id: "gate" } }); return (await r.json()).block?.status; }).toBe("new_material_planned");
  await expect(review.getByRole("button", { name: "Я проверил: материалы подходят тексту блока", exact: true })).toHaveCount(0);
  const changed = await run();
  expect(changed.result.cache_hits.images).toBe(1); expect(changed.result.cache_hits.audio).toBe(1);
  const changedImages = changed.result.plan.scenes.map((s: any) => sha(s.image.path));
  expect(changedImages[0]).not.toBe(originalImages[0]); expect(changedImages[1]).toBe(originalImages[1]);
  expect(changed.result.plan.scenes.map((s: any) => s.source_narration)).toEqual(["Mara closed the gate.", blocks[1].text]);
  expect(changed.config.pronunciation).toEqual(first.config.pronunciation);
  expect(changed.config.creative_selection.policies).toEqual(first.config.creative_selection.policies);
  expect(changed.config.story_blocks[0].visual_prompt).toBe(blocks[0].visual_prompt);
  const newDictionary = await (await request.get(`/api/jobs/${changed.id}/files/pronunciation.json`)).json();
  expect(newDictionary.segments.some((s: any) => s.source_text === "Mara closed the gate." && s.synthesis_text.includes("Mah rah"))).toBe(true);
  expect(sha(sourceConfigPath)).toBe(sourceConfigHash);
  expect(sha(canonicalConfigPath)).toBe(canonicalConfigHash);
  const originalConfig = JSON.parse(readFileSync(canonicalConfigPath, "utf8"));
  expect(originalConfig.story_blocks.map((b: any) => b.text)).toEqual(blocks.map(b => b.text));
  const changedPath = resolve(data!, "jobs", changed.id, "output.mp4");
  const probe = JSON.parse(execFileSync("ffprobe", ["-v", "error", "-show_streams", "-show_format", "-of", "json", changedPath], { encoding: "utf8" }));
  expect(probe.streams.some((s: any) => s.codec_name === "h264" && s.width === 480 && s.height === 480)).toBe(true);
  expect(probe.streams.some((s: any) => s.codec_name === "aac")).toBe(true);
  execFileSync("ffmpeg", ["-v", "error", "-xerror", "-i", changedPath, "-f", "null", "-"], { timeout: 60_000 });
  const evidence = resolve(root, "docs/requirements/evidence/a1-video-reference-review/unified-browser"); mkdirSync(evidence, { recursive: true });
  copyFileSync(resolve(data!, "jobs", changed.id, "output.mp4"), resolve(evidence, "changed-story.mp4"));
  copyFileSync(first.result.plan.scenes[0].image.path, resolve(evidence, "source-palette.png"));
  copyFileSync(changed.result.plan.scenes[0].image.path, resolve(evidence, "changed-palette.png"));
  await review.scrollIntoViewIfNeeded(); await page.screenshot({ path: resolve(evidence, "combined-controls.png"), fullPage: true });
  writeFileSync(resolve(evidence, "report.json"), JSON.stringify({ scope: "Actual licensed excerpt analysis, browser, API and local worker; procedural palette, eSpeak and camera. No trained VLM, neural artistic quality or paid API claim.",
    source: { path: "docs/demo/0.8/editor/action-manual-selection/output.mp4", sha256: sha(source), license: "Sintel, Blender Foundation, CC BY 3.0", interval: analysis.interval },
    source_job: first.id, rebuild_job: rebuild.id, changed_job: changed.id, imported_blocks: imported.story_blocks,
    original_images: originalImages, changed_images: changedImages, rebuild_cache_hits: rebuild.result.cache_hits, changed_cache_hits: changed.result.cache_hits,
    creative: creativeReport, pronunciation: dictionary, changed_pronunciation: newDictionary, changed_reference_bindings: changed.config.reference_profiles,
    blocked_before_profile_change_http_status: blocked.status(), canonical_source_config_preserved: true,
    source_config_sha256: sourceConfigHash, canonical_config_sha256: canonicalConfigHash,
    decoded_entire_output: true, probe, paid_requests: analysis.cost.paid_requests,
    artifacts: ["changed-story.mp4", "source-palette.png", "changed-palette.png", "combined-controls.png"].map(file => ({ file, sha256: sha(resolve(evidence, file)) })) }, null, 2));
});
