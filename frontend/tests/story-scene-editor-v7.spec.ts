import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdirSync, writeFileSync, copyFileSync, readFileSync } from "node:fs";
import { resolve, extname } from "node:path";
import { createHash } from "node:crypto";

// Real local TTS + procedural video + FFmpeg; no provider interception or mocks.
test("Story scene cards edit one clip, reuse other materials and rebuild without generation", async ({ page, request }) => {
  test.setTimeout(240_000);
  const data = process.env.FELINEMA_STORY_EDITOR_DATA;
  test.skip(!data, "Requires an isolated local API using FELINEMA_STORY_EDITOR_DATA and real worker dependencies.");
  const headers = { "X-Felinema": "1" };
  const root = resolve("..");
  const work = () => execFileSync(resolve(root, ".venv/bin/python"), ["-m", "studio.worker", "--data-dir", data!, "--once"], { cwd: root, timeout: 100_000, env: process.env });
  const defaults = await (await request.get("/api/story/demo")).json();
  const blocks = [
    { block_id: "harbor", heading: "Тихая гавань", text: "Кот увидел маяк у тихой гавани.", visual_prompt: "A cat near a quiet lighthouse", motion_prompt: "Soft wind and blinking light" },
    { block_id: "home", heading: "Возвращение домой", text: "Вечером он вернулся домой и уснул.", visual_prompt: "A cat peacefully returns home", motion_prompt: "Gentle breathing and drifting leaves" },
  ];
  const config = { ...defaults, title: "Проверка ручных карточек", script_text: blocks.map(b => b.text).join("\n\n"), story_blocks: blocks,
    generation_count: 2, animated_scene_count: 2, clip_seconds: 3, target_duration_seconds: 6, duration_mode: "natural",
    animation_provider: "demo", image_provider: "demo", tts_provider: "local", image_size_mode: "custom", image_width: 320, image_height: 320,
    output_resolution: "480p", orientation: "square", animation_resolution: "480p", subtitles: true, thumbnail: false,
    max_video_budget_usd: 0, paid_generation_approved: false, seed: 923 };
  const created = await request.post("/api/story/run", { headers, data: config });
  expect(created.ok(), await created.text()).toBeTruthy();
  const baselineJob = await created.json();
  work();
  const baseline = await (await request.get(`/api/jobs/${baselineJob.id}`)).json();
  expect(baseline.status, baseline.error).toBe("completed");
  const before = await (await request.get(`/api/story/jobs/${baseline.id}/scenes`)).json();
  expect(before.scenes).toHaveLength(2);
  for (const scene of before.scenes) {
    expect((await request.get(scene.image.url)).ok()).toBeTruthy();
    expect((await request.get(scene.voice.url)).ok()).toBeTruthy();
    expect((await request.get(scene.clips[0].url)).ok()).toBeTruthy();
  }
  await page.addInitScript(value => { if (!localStorage.getItem("felinema-workspaces-v070")) localStorage.setItem("felinema-workspaces-v070", JSON.stringify({ story: { config: value, name: value.title, revision: 0, dirty: false } })); }, config);
  await page.goto("/");
  await page.getByRole("button", { name: "Story", exact: true }).click();
  await page.getByText("Сюжетные блоки и ручная раскадровка", { exact: true }).click();
  await page.getByRole("button", { name: "Взять сцены результата для редактирования", exact: true }).click();
  await expect(page.getByRole("img", { name: "Исходная картинка: Тихая гавань" })).toBeVisible();
  await expect(page.getByLabel("Полная озвучка: Возвращение домой")).toBeVisible();
  await page.getByRole("button", { name: "Запланировать новый клип блока 2", exact: true }).click();
  await expect(page.getByText("Версия картинки: 0 · версия клипа: 1.", { exact: false })).toBeVisible();
  const planned = await page.evaluate(() => JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).story.config);
  expect(planned.story_blocks[1].motion_revision).toBe(1);
  expect(planned.story_blocks[0].motion_revision || 0).toBe(0);
  expect(planned.paid_generation_approved).toBe(false);
  const queued = page.waitForResponse(r => r.url().endsWith("/api/story/run") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Создать Story бесплатно", exact: true }).click();
  const changedJob = await (await queued).json();
  expect(changedJob.id).toBeTruthy(); work();
  const changed = await (await request.get(`/api/jobs/${changedJob.id}`)).json();
  expect(changed.status, changed.error).toBe("completed");
  const after = await (await request.get(`/api/story/jobs/${changed.id}/scenes`)).json();
  for (let i = 0; i < 2; i++) {
    expect(after.scenes[i].voice.sha256).toBe(before.scenes[i].voice.sha256);
    expect(after.scenes[i].image.sha256).toBe(before.scenes[i].image.sha256);
  }
  expect(after.scenes[0].clips[0].sha256).toBe(before.scenes[0].clips[0].sha256);
  expect(after.scenes[1].clips[0].sha256).not.toBe(before.scenes[1].clips[0].sha256);
  await expect(page.locator(`[data-story-job-id="${changed.id}"]`)).toHaveAttribute("data-story-job-status", "completed");
  // Two real local variants, explicit selection, then only its dependent clip changes.
  await page.getByText("Варианты картинки: Тихая гавань", { exact: true }).click();
  const variantsResponse = page.waitForResponse(r => r.url().includes(`/scenes/harbor/image-variants`) && r.request().method() === "POST");
  await page.getByRole("button", { name: "Создать варианты этой сцены", exact: true }).click();
  const variants = await (await variantsResponse).json();
  expect(variants.status, variants.error).toBe("ready");
  expect(variants.variants).toHaveLength(2);
  await page.getByRole("button", { name: "Выбрать вариант 2", exact: true }).click();
  await expect(page.getByLabel("Картинка блока 1", { exact: true })).toHaveValue(variants.variants[1].asset.id);
  const selectedResponse = page.waitForResponse(r => r.url().endsWith("/api/story/run") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Создать Story бесплатно", exact: true }).click();
  const selectedJob = await (await selectedResponse).json(); work();
  const selected = await (await request.get(`/api/jobs/${selectedJob.id}`)).json();
  expect(selected.status, selected.error).toBe("completed");
  const selectedCards = await (await request.get(`/api/story/jobs/${selected.id}/scenes`)).json();
  expect(selectedCards.scenes[0].image.sha256).toBe(variants.variants[1].asset.hash);
  expect(selectedCards.scenes[0].voice.sha256).toBe(after.scenes[0].voice.sha256);
  expect(selectedCards.scenes[1].voice.sha256).toBe(after.scenes[1].voice.sha256);
  expect(selectedCards.scenes[0].clips[0].sha256).not.toBe(after.scenes[0].clips[0].sha256);
  expect(selectedCards.scenes[1].image.sha256).toBe(after.scenes[1].image.sha256);
  expect(selectedCards.scenes[1].clips[0].sha256).toBe(after.scenes[1].clips[0].sha256);
  await expect(page.locator(`[data-story-job-id="${selected.id}"]`)).toHaveAttribute("data-story-job-status", "completed");
  await page.getByRole("button", { name: "Запланировать новую озвучку блока 2", exact: true }).click();
  const voiceResponse = page.waitForResponse(r => r.url().endsWith("/api/story/run") && r.request().method() === "POST");
  await page.getByRole("button", { name: "Создать Story бесплатно", exact: true }).click();
  const voiceJob = await (await voiceResponse).json();
  expect(voiceJob.config.story_blocks[1].voice_revision).toBe(1);
  expect(voiceJob.config.story_blocks[1].voice_revision_scope).toMatch(/^[0-9a-f-]{36}$/);
  work();
  const voiced = await (await request.get(`/api/jobs/${voiceJob.id}`)).json();
  expect(voiced.status, voiced.error).toBe("completed");
  expect(voiced.result.cache_hits).toEqual({ audio: 1, images: 2, motion: 2 });
  const voicedCards = await (await request.get(`/api/story/jobs/${voiced.id}/scenes`)).json();
  expect(voicedCards.scenes[0].voice.cache_key).toBe(selectedCards.scenes[0].voice.cache_key);
  expect(voicedCards.scenes[1].voice.cache_key).not.toBe(selectedCards.scenes[1].voice.cache_key);
  expect(voicedCards.scenes.map((scene: any) => [scene.image.sha256, scene.clips[0].sha256]))
    .toEqual(selectedCards.scenes.map((scene: any) => [scene.image.sha256, scene.clips[0].sha256]));
  await expect(page.locator(`[data-story-job-id="${voiced.id}"]`)).toHaveAttribute("data-story-job-status", "completed");
  await page.getByText("Озвучка и субтитры", { exact: true }).click();
  await page.getByRole("button", { name: "Загрузить реплики Story из результата", exact: true }).click();
  await page.getByText("Редактор реплик и слов", { exact: true }).click();
  await page.getByRole("button", { name: "Разделить реплику 1", exact: true }).click();
  const editedCues = await page.evaluate(() => JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).story.config.subtitle_cues);
  expect(editedCues).toHaveLength(3);
  expect(editedCues.map((cue: any) => cue.text).join(" ").split(/\s+/)).toEqual(config.script_text.split(/\s+/));
  // Delivery change through the real UI, followed by explicit no-generation action.
  await page.getByLabel("Качество экспорта", { exact: true }).selectOption("720p");
  const rebuiltResponse = page.waitForResponse(r => r.url().endsWith(`/api/story/jobs/${voiced.id}/rebuild`) && r.request().method() === "POST");
  await page.getByRole("button", { name: "Пересобрать из готовых материалов", exact: true }).click();
  const rebuildJob = await (await rebuiltResponse).json();
  expect(rebuildJob.config.generation_policy).toBe("cache_only"); work();
  const rebuilt = await (await request.get(`/api/jobs/${rebuildJob.id}`)).json();
  expect(rebuilt.status, rebuilt.error).toBe("completed");
  expect(rebuilt.result.outputs[0].width).toBe(720);
  const verification = await (await request.get(`/api/jobs/${rebuilt.id}/files/verification.json`)).json();
  expect(verification.decoded).toBe(true);
  expect(verification.caption_words_match).toBe(true);
  expect(verification.caption_timing).toBe("manual");
  const finalCaptions = await (await request.get(`/api/story/jobs/${rebuilt.id}/captions`)).json();
  expect(finalCaptions.cues).toEqual(editedCues);
  const rebuiltCards = await (await request.get(`/api/story/jobs/${rebuilt.id}/scenes`)).json();
  expect(rebuiltCards.scenes.map((s: any) => [s.voice.sha256, s.image.sha256, s.clips[0].sha256]))
    .toEqual(voicedCards.scenes.map((s: any) => [s.voice.sha256, s.image.sha256, s.clips[0].sha256]));
  await page.reload();
  await page.getByRole("button", { name: "Story", exact: true }).click();
  await page.getByText("Сюжетные блоки и ручная раскадровка", { exact: true }).click();
  await expect(page.getByRole("img", { name: "Исходная картинка: Тихая гавань" })).toBeVisible();
  await expect(page.getByLabel("Качество экспорта", { exact: true })).toHaveValue("720p");
  await expect(page.getByText("Версия картинки: 0 · версия клипа: 1.", { exact: false })).toBeVisible();
  await page.getByRole("img", { name: "Исходная картинка: Тихая гавань" }).scrollIntoViewIfNeeded();
  const evidence = resolve(root, "docs/requirements/evidence/a1-story-scene-editor"); mkdirSync(evidence, { recursive: true });
  await page.screenshot({ path: resolve(evidence, "scene-cards.png"), fullPage: true });
  const variant_artifacts = variants.variants.map((variant: any, index: number) => {
    const filename = `variant-${index + 1}${extname(variant.asset.name)}`;
    copyFileSync(resolve(data!, "assets", variant.asset.id + extname(variant.asset.name)), resolve(evidence, filename));
    return { filename, sha256: variant.asset.hash, asset_id: variant.asset.id };
  });
  const output = resolve(data!, "jobs", rebuilt.id, "output.mp4");
  copyFileSync(output, resolve(evidence, "rebuilt-720p.mp4"));
  writeFileSync(resolve(evidence, "browser-evidence.json"), JSON.stringify({ scope: "Actual local UI + Story worker; procedural illustration/motion, local Russian voice, not neural or external API acceptance", api_cost_usd: 0,
    jobs: [baseline.id, changed.id, selected.id, voiced.id, rebuilt.id], before, after, variants, variant_artifacts, selected: selectedCards, voiced: voicedCards, finalCaptions, rebuilt: rebuiltCards, output_sha256: createHash("sha256").update(readFileSync(output)).digest("hex"), verification, voice_revision_cache_hits: voiced.result.cache_hits }, null, 2));
});
