import { test, expect } from "@playwright/test";
import { readFileSync } from "node:fs";

test("real subtitle video, cue history and saved project survive reopening without regeneration", async ({ page, request }) => {
  const catalog = await (await request.get("/api/subtitle-styles")).json();
  const builtins = catalog.filter((style: any) => !style.custom);
  const customBefore = catalog.filter((style: any) => style.custom);
  const expectedBuiltins = ["clean", "bold_shorts", "karaoke", "word_pop", "phrase_pop", "cinematic", "documentary", "storybook", "neon", "box", "typewriter", "minimal_lower_third", "cinema_wide", "cinema_top", "word_highlight", "focus_word", "keyword_marker", "bounce_caption", "reveal_phrase", "slide_plate", "slide_right", "dialogue", "news_lower_third", "comic_burst", "minimal_outline", "giant_two_line", "rise_caption", "drop_caption", "stretch_caption", "soft_focus", "tilt_caption", "pulse_accent"];
  expect(builtins.map((style: any) => style.id).sort()).toEqual(expectedBuiltins.sort());
  expect(builtins).toHaveLength(32);
  const defaults = await (await request.get("/api/defaults/general")).json();
  const imported = await request.post("/api/assets", {
    headers: { "X-Felinema": "1" },
    multipart: { file: { name: "caption-speech-example.mp4", mimeType: "video/mp4", buffer: readFileSync("../examples/story_features/ru/output.mp4") } },
  });
  expect(imported.ok(), await imported.text()).toBeTruthy();
  const media = await imported.json();
  expect(media.assets?.length ?? media.imported?.length, JSON.stringify(media)).toBe(1);
  const asset = (media.assets || media.imported)[0];
  defaults.clips = [{ asset_id: asset.id, start: 0, end: 3, speed: 1 }];
  defaults.subtitles = { ...defaults.subtitles, enabled: true, cues: [
    { start: .2, end: 2, text: "Александра нашла письмо дома", words: [
      { start: .2, end: .6, text: "Александра" }, { start: .7, end: 1.1, text: "нашла" },
      { start: 1.2, end: 1.6, text: "письмо" }, { start: 1.7, end: 2, text: "дома" },
    ], speaker: "Анна" },
    { start: 2.1, end: 3, text: "Она вернулась.", words: [] },
  ] };
  await page.addInitScript((config) => {
    if (!localStorage.getItem("felinema-workspaces-v070"))
      localStorage.setItem("felinema-workspaces-v070", JSON.stringify({ general: { config, name: "Caption browser verification", dirty: true, revision: 0 } }));
  }, defaults);
  const paidOrGenerationRequests: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && /\/api\/(jobs$|.*\/generate$|.*\/uploads$)/.test(r.url())) paidOrGenerationRequests.push(r.url());
  });
  await page.goto("/");
  await page.getByText("Субтитры", { exact: true }).click();
  await page.getByRole("button", { name: /Галерея субтитров/ }).click();
  let dialog = page.getByRole("dialog");
  // Other scenarios may save their own styles in the shared local library.
  // Match every actual card to its distinct preview identity: all 32 builtins
  // and all pre-existing custom entries must remain present exactly once.
  await expect(dialog.locator(".template-card")).toHaveCount(catalog.length);
  await expect.poll(() => dialog.locator(".template-card img").evaluateAll((images) =>
    images.map((image) => new URL((image as HTMLImageElement).src).pathname).sort(),
  )).toEqual(catalog.map((style: any) => style.preview_url.split("?")[0]).sort());
  await dialog.getByRole("button", { name: "Воспроизвести образец Bounce Caption", exact: true }).click();
  await expect.poll(() => dialog.getByLabel("Видеопредпросмотр Bounce Caption", { exact: true }).evaluate((video: HTMLVideoElement) => video.currentTime)).toBeGreaterThan(.1);
  await dialog.getByRole("button", { name: /^Bounce Caption/ }).click();
  await dialog.getByRole("button", { name: "Видеопредпросмотр текущих настроек" }).click();
  const animation = dialog.getByLabel("Реальный анимированный образец субтитров", { exact: true });
  await expect(animation).toBeVisible({ timeout: 30000 });
  await animation.evaluate((video: HTMLVideoElement) => { video.muted = true; return video.play(); });
  await expect.poll(() => animation.evaluate((video: HTMLVideoElement) => video.currentTime)).toBeGreaterThan(.2);
  await dialog.getByText("Редактор реплик и слов", { exact: true }).click();
  await dialog.getByRole("button", { name: "Прослушать реплику 1", exact: true }).click();
  const speech = dialog.getByLabel("Прослушивание речи", { exact: true });
  await expect.poll(() => speech.evaluate((audio: HTMLAudioElement) => audio.currentTime)).toBeGreaterThan(.3);
  await expect.poll(() => speech.evaluate((audio: HTMLAudioElement) => audio.paused)).toBeTruthy();
  await dialog.getByRole("button", { name: "Разделить реплику 1", exact: true }).click();
  await expect(dialog.getByLabel("Текст реплики 3", { exact: true })).toHaveValue("Она вернулась.");
  await dialog.getByRole("button", { name: "Отменить правку реплик" }).click();
  await expect(dialog.getByLabel("Текст реплики 3", { exact: true })).toHaveCount(0);
  await dialog.getByRole("button", { name: "Повторить правку реплик" }).click();
  await expect(dialog.getByLabel("Текст реплики 3", { exact: true })).toHaveCount(1);
  await dialog.getByRole("button", { name: "Объединить реплику 1 со следующей", exact: true }).click();
  await expect(dialog.getByLabel("Текст реплики 3", { exact: true })).toHaveCount(0);
  await dialog.getByLabel("Текст реплики 1", { exact: true }).fill("Александра Станиславовна нашла письмо.");
  await dialog.getByText("Расположение и анимация", { exact: true }).click();
  await dialog.getByLabel("Исчезновение", { exact: true }).selectOption("slide");
  await dialog.getByLabel("Межстрочный интервал", { exact: true }).fill("1.6");
  await dialog.getByRole("button", { name: "Применить стиль", exact: true }).click();
  await expect.poll(async () => page.evaluate(() => JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).general.config.subtitles.cues[0].text)).toBe("Александра Станиславовна нашла письмо.");
  const saved = await page.evaluate(() => JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).general.config);
  expect(saved.subtitles.cues[0].words).toEqual([]);
  expect(saved.subtitles.line_spacing).toBe(1.6);
  expect(saved.subtitles.exit_animation).toBe("slide");
  const valid = await request.post("/api/config/validate", { headers: { "X-Felinema": "1" }, data: { mode: "general", config: saved } });
  expect(valid.ok(), await valid.text()).toBeTruthy();
  await page.reload();
  await page.getByText("Субтитры", { exact: true }).click();
  await page.getByRole("button", { name: /Галерея субтитров/ }).click();
  dialog = page.getByRole("dialog");
  await dialog.getByText("Редактор реплик и слов", { exact: true }).click();
  await expect(dialog.getByLabel("Текст реплики 1", { exact: true })).toHaveValue("Александра Станиславовна нашла письмо.");
  await page.screenshot({ path: "/workspace/felinema-v7-evidence/subtitles/browser-cue-editor.png", fullPage: true });
  expect(paidOrGenerationRequests).toEqual([]);
  const customAfter = (await (await request.get("/api/subtitle-styles")).json()).filter((style: any) => style.custom);
  expect(customAfter).toEqual(customBefore);
});
