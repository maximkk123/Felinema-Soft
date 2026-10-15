import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { copyFileSync, mkdirSync, readFileSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";

test("changed narration requires human source review, then keeps actual image/clip bytes and refreshes voice", async ({ page, request }) => {
  test.setTimeout(180_000);
  const data = process.env.FELINEMA_VISUAL_REVIEW_DATA;
  test.skip(!data, "Requires isolated local API/worker; no cloud calls.");
  const root = resolve(".."), headers = { "X-Felinema": "1" }, evidence = resolve(root, "docs/demo/v7/visual-review");
  mkdirSync(evidence, { recursive: true });
  const work = () => execFileSync(resolve(root, ".venv/bin/python"), ["-m", "studio.worker", "--data-dir", data!, "--once"], { cwd: root, timeout: 100_000, env: process.env });
  const upload = async (name: string, mimeType: string) => {
    const response = await request.post("/api/assets", { headers, multipart: { files: { name, mimeType, buffer: readFileSync(resolve(root, "docs/demo/v7/camera-composition", name)) } } });
    expect(response.ok(), await response.text()).toBeTruthy(); return (await response.json()).assets[0];
  };
  const image = await upload("local-object.png", "image/png"), clip = await upload("object-focus.mp4", "video/mp4");
  const defaults = await (await request.get("/api/story/defaults")).json();
  const blocks = [{ block_id: "red-shape", heading: "Red rectangle", text: "A red rectangle stands in the middle.", visual_prompt: "A red rectangle", image_asset_id: image.id, clip_asset_id: clip.id },
    { block_id: "ending", heading: "Ending", text: "The final picture remains fully visible.", visual_prompt: "A red rectangle", image_asset_id: image.id }];
  const config = { ...defaults, title: "Visual review", script_text: blocks.map(b => b.text).join("\n\n"), story_blocks: blocks, generation_count: 2,
    language: "en-US", voice: "en-us", tts_provider: "local", text_provider: "local_rules", image_provider: "assets", image_asset_ids: [image.id, image.id], animation_provider: "camera",
    thumbnail: false, subtitles: true, output_resolution: "480p", target_duration_seconds: 12, max_video_budget_usd: 0, paid_generation_approved: false };
  const first = await request.post("/api/story/run", { headers, data: config }); expect(first.ok(), await first.text()).toBeTruthy();
  const source = await first.json(); work();
  const baseline = await (await request.get(`/api/jobs/${source.id}`)).json(); expect(baseline.status, baseline.error).toBe("completed");
  const before = await (await request.get(`/api/story/jobs/${source.id}/scenes`)).json();
  const jobsBeforeReview = await (await request.get("/api/jobs")).json();
  expect(before.authored_blocks[0].visual_review.source_id).toMatch(/^[a-f0-9]{64}$/);
  await page.addInitScript(value => { if (!localStorage.getItem("felinema-workspaces-v070")) localStorage.setItem("felinema-workspaces-v070", JSON.stringify({ story: { config: value, name: value.title, revision: 0, dirty: false } })); }, config);
  const open = async () => { await page.getByRole("button", { name: "Story", exact: true }).click(); await page.getByText("Сюжетные блоки и ручная раскадровка", { exact: true }).click(); };
  const saved = () => page.evaluate(() => JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).story.config);
  await page.goto("/"); await open();
  await page.getByRole("button", { name: "Взять сцены результата для редактирования", exact: true }).click();
  await page.getByRole("textbox", { name: "Полный текст блока 1", exact: true }).fill("The same red rectangle remains in the centre.");
  const review = page.getByTestId("visual-review-red-shape");
  await expect(review).toContainText("Текст или озвучиваемый контекст изменён");
  const rejected = page.waitForResponse(response => response.url().endsWith("/api/story/run") && response.request().method() === "POST");
  await page.getByRole("button", { name: "Создать Story бесплатно", exact: true }).click();
  expect((await rejected).status()).toBe(400);
  expect(await (await request.get("/api/jobs")).json()).toEqual(jobsBeforeReview);
  // Genuine approval response delayed while narration changes: old receipt stays unusable.
  let arrived!: () => void, release!: () => void;
  const received = new Promise<void>(done => arrived = done), hold = new Promise<void>(done => release = done);
  await page.route("**/api/story/visual-review", async route => {
    if (!route.request().postDataJSON()?.confirm) { await route.continue(); return; }
    const response = await route.fetch(); arrived(); await hold; await route.fulfill({ response });
  });
  await review.getByRole("button", { name: "Я проверил: материалы подходят тексту блока", exact: true }).click(); await received;
  await page.getByRole("textbox", { name: "Полный текст блока 1", exact: true }).fill("This same red rectangle stays visible in the centre."); release();
  await expect(review.getByRole("button", { name: "Я проверил: материалы подходят тексту блока", exact: true })).toBeVisible();
  expect((await saved()).story_blocks[0].visual_review.approved_for).toBeNull();
  await page.unroute("**/api/story/visual-review");
  await review.getByRole("button", { name: "Я проверил: материалы подходят тексту блока", exact: true }).click();
  await expect(review).toContainText("Ручное подтверждение сохранено");
  const approved = await saved(); expect(approved.story_blocks[0].visual_review.approved_for).toMatch(/^[a-f0-9]{64}$/);
  expect(approved.paid_generation_approved).toBe(false);
  await page.reload(); await open(); await expect(review).toContainText("Ручное подтверждение сохранено");
  await review.scrollIntoViewIfNeeded(); await page.screenshot({ path: resolve(evidence, "human-review.png"), fullPage: true });
  const queued = page.waitForResponse(response => response.url().endsWith("/api/story/run") && response.request().method() === "POST");
  await page.getByRole("button", { name: "Создать Story бесплатно", exact: true }).click();
  const submitted = await queued; expect(submitted.ok(), await submitted.text()).toBeTruthy(); const changed = await submitted.json(); work();
  const finished = await (await request.get(`/api/jobs/${changed.id}`)).json(); expect(finished.status, finished.error).toBe("completed");
  const after = await (await request.get(`/api/story/jobs/${changed.id}/scenes`)).json();
  expect(after.scenes[0].image.sha256).toBe(before.scenes[0].image.sha256);
  expect(after.scenes[0].clips[0].sha256).toBe(before.scenes[0].clips[0].sha256);
  expect(after.scenes[0].voice.sha256).not.toBe(before.scenes[0].voice.sha256);
  expect(after.scenes[1].voice.sha256).toBe(before.scenes[1].voice.sha256);
  const verification = await (await request.get(`/api/jobs/${changed.id}/files/verification.json`)).json(); expect(verification.decoded).toBe(true);
  const report = await (await request.get(`/api/jobs/${changed.id}/files/visual-review.json`)).json();
  expect(report.blocks[0].status).toBe("user_confirmed"); expect(report.semantic_ai_verified).toBe(false);
  const provenance = await (await request.get(`/api/jobs/${changed.id}/files/provenance.json`)).json(); expect(provenance.paid_calls).toBe(false);
  copyFileSync(resolve(data!, "jobs", changed.id, "output.mp4"), resolve(evidence, "reviewed-output.mp4"));
  writeFileSync(resolve(evidence, "verification.json"), JSON.stringify({ scope: "Actual local browser/API/worker manual review; no semantic AI or paid calls. Imported source clip is camera-only fixture, not I2V.", source: source.id, job: changed.id, before, after, report, provenance, verification }, null, 2));
});
