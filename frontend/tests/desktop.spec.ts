import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdtempSync, writeFileSync } from "node:fs";
import { tmpdir } from "node:os";
import path from "node:path";

const fixtureDirectory = mkdtempSync(path.join(tmpdir(), "felinema-browser-"));
const video = path.join(fixtureDirectory, `Тест моря — ${Date.now()}.mp4`);
const broken = path.join(fixtureDirectory, "Повреждённый.mp4");
test.beforeAll(() => {
  execFileSync(process.env.FELINEMA_FFMPEG || "ffmpeg", [
    "-v",
    "error",
    "-f",
    "lavfi",
    "-i",
    "testsrc2=size=320x180:rate=24:duration=3",
    "-f",
    "lavfi",
    "-i",
    "sine=frequency=440:duration=3",
    "-c:v",
    "libx264",
    "-pix_fmt",
    "yuv420p",
    "-c:a",
    "aac",
    "-shortest",
    "-y",
    video,
  ]);
  writeFileSync(broken, "not a video");
});
test.beforeEach(async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Один кадр. Несколько взглядов." }),
  ).toBeVisible();
});

test("six workspaces retain edits, 4K settings, bounded viewport and keyboard dialogs", async ({
  page,
}) => {
  const errors: string[] = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page
    .getByLabel("Название проекта")
    .fill("Несохранённая морская история");
  await page
    .getByLabel("Качество экспорта", { exact: true })
    .selectOption("2160");
  await page.getByLabel("Формат кадра", { exact: true }).selectOption("16:9");
  await expect(page.locator(".quality-summary strong")).toHaveText(
    "3840 × 2160",
  );
  await page.getByRole("button", { name: "Story", exact: true }).click();
  await page.getByLabel("Исходный сценарий").fill("Свет маяка ведёт домой.");
  await page.getByRole("button", { name: "AutoTube", exact: true }).click();
  await page.getByRole("tab", { name: "Производство" }).click();
  await expect(page.getByLabel("Производственный формат")).toHaveValue("story");
  await expect(
    page.getByRole("button", { name: "Создать Story бесплатно", exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Story", exact: true }).click();
  await expect(page.getByLabel("Исходный сценарий")).toHaveValue(
    "Свет маяка ведёт домой.",
  );
  await page.getByRole("button", { name: "General", exact: true }).click();
  await expect(page.getByLabel("Название проекта")).toHaveValue(
    "Несохранённая морская история",
  );
  await expect(
    page.getByLabel("Качество экспорта", { exact: true }),
  ).toHaveValue("2160");
  await page.reload();
  await expect(page.getByLabel("Название проекта")).toHaveValue(
    "Несохранённая морская история",
  );
  for (const size of [
    { width: 1366, height: 768 },
    { width: 1024, height: 680 },
  ]) {
    await page.setViewportSize(size);
    await page.mouse.move(800, 400);
    await page.mouse.wheel(1000, 1000);
    expect(
      await page.evaluate(() => ({
        w: document.documentElement.scrollWidth,
        h: document.documentElement.scrollHeight,
      })),
    ).toEqual({ w: size.width, h: size.height });
    const box = await page
      .getByRole("button", { name: "Экспортировать видео", exact: true })
      .boundingBox();
    expect(box).not.toBeNull();
    expect(box!.y + box!.height).toBeLessThanOrEqual(size.height);
  }
  await page
    .getByRole("button", { name: "Открыть настройки", exact: true })
    .click();
  await page.getByLabel("Анимации интерфейса").selectOption("reduced");
  await expect(page.locator("html")).toHaveAttribute("data-motion", "reduced");
  await page.keyboard.press("Escape");
  await expect(page.getByRole("dialog")).toHaveCount(0);
  expect(errors).toEqual([]);
});

test("project save, reopen and reversible trash preserve source-independent settings", async ({
  page,
}) => {
  const name = `Браузерный проект ${Date.now()}`;
  await page.getByLabel("Название проекта").fill(name);
  await page.getByRole("button", { name: "Сохранить", exact: true }).click();
  await expect(page.locator(".save-status")).toHaveText("Сохранённый проект");
  await page
    .getByRole("button", { name: "Проекты", exact: true })
    .first()
    .click();
  const card = page.locator(".project-card").filter({ hasText: name });
  await expect(card).toBeVisible();
  await card.getByRole("button", { name: `В корзину ${name}` }).click();
  await page.getByLabel("Введите точное имя проекта").fill(name);
  await page
    .getByRole("button", { name: "Перенести в корзину", exact: true })
    .click();
  await expect(page.getByRole("heading", { name: "Перенести" })).toHaveCount(0);
  await page.getByRole("button", { name: "Корзина", exact: true }).click();
  await expect(card).toBeVisible();
  await card.getByRole("button", { name: "Восстановить", exact: true }).click();
  await page.getByRole("button", { name: "Активные", exact: true }).click();
  await card.getByRole("button", { name: "Открыть", exact: true }).click();
  if (
    await page
      .getByRole("button", { name: "Открыть без сохранения", exact: true })
      .isVisible()
  ) {
    await page
      .getByRole("button", { name: "Открыть без сохранения", exact: true })
      .click();
  }
  await expect(page.getByLabel("Название проекта")).toHaveValue(name);
  await expect(page.locator(".save-status")).toHaveText("Сохранённый проект");
});

test("Unicode media import keeps valid file beside corrupt one; actual export and player seek work", async ({
  page,
  request,
}) => {
  await page
    .getByLabel("Импортировать материалы")
    .setInputFiles([video, broken]);
  await expect(
    page
      .locator(".asset-main strong")
      .filter({ hasText: path.basename(video) }),
  ).toBeVisible();
  await expect(page.getByRole("alert")).toContainText("Повреждённый.mp4");
  await page.getByRole("button", { name: "Закрыть уведомление" }).click();
  const player = page.locator(".monitor-panel video");
  await expect(player).toBeVisible();
  await expect
    .poll(() => player.evaluate((v: HTMLVideoElement) => v.duration))
    .toBeGreaterThan(2);
  await page
    .getByRole("button", { name: "Воспроизвести", exact: true })
    .click();
  await expect
    .poll(() => player.evaluate((v: HTMLVideoElement) => v.currentTime))
    .toBeGreaterThan(0.15);
  await page.getByRole("button", { name: "Пауза", exact: true }).click();
  await page.getByLabel("Позиция видео").focus();
  await page.keyboard.press("Home");
  await page.keyboard.press("ArrowRight");
  await expect
    .poll(() => player.evaluate((v: HTMLVideoElement) => v.currentTime))
    .toBeGreaterThanOrEqual(0.99);
  await page
    .getByLabel("Качество экспорта", { exact: true })
    .selectOption("480");
  const created = page.waitForResponse(
    (r) => r.url().endsWith("/api/jobs") && r.request().method() === "POST",
  );
  await page
    .getByRole("button", { name: "Экспортировать видео", exact: true })
    .click();
  const job = await (await created).json();
  expect(job.id).toBeTruthy();
  await expect
    .poll(
      async () => {
        const value = await (await request.get(`/api/jobs/${job.id}`)).json();
        if (value.status === "failed") throw new Error(value.error);
        return value.status;
      },
      { timeout: 90_000 },
    )
    .toBe("completed");
  await expect(
    page.getByRole("button", { name: "Результат", exact: true }),
  ).toBeEnabled({ timeout: 10_000 });
  await page.getByRole("button", { name: "Результат", exact: true }).click();
  await expect
    .poll(() => player.evaluate((v: HTMLVideoElement) => v.videoHeight))
    .toBe(854);
  const completed = await (await request.get(`/api/jobs/${job.id}`)).json();
  const verify = await (
    await request.get(`/api/jobs/${job.id}/files/verification.json`)
  ).json();
  expect(JSON.stringify(verify)).toContain("480");
  expect(completed.result.output_url).toBeTruthy();
  expect((await request.get(completed.result.output_url)).ok()).toBeTruthy();
});

test("Story free demo produces real narrated MP4 and keeps output quality independent", async ({
  page,
  request,
}) => {
  await page.getByRole("button", { name: "Story", exact: true }).click();
  await page
    .getByRole("button", { name: "Загрузить бесплатный пример", exact: true })
    .click();
  await expect(page.getByLabel("Количество сцен")).toHaveValue("4");
  await page
    .getByLabel("Качество экспорта", { exact: true })
    .selectOption("1080p");
  const created = page.waitForResponse(
    (r) =>
      r.url().endsWith("/api/story/run") && r.request().method() === "POST",
  );
  await page
    .getByRole("button", { name: "Создать Story бесплатно", exact: true })
    .click();
  const job = await (await created).json();
  expect(job.id).toBeTruthy();
  await expect
    .poll(
      async () => {
        const value = await (await request.get(`/api/jobs/${job.id}`)).json();
        if (value.status === "failed") throw new Error(value.error);
        return value.status;
      },
      { timeout: 110_000 },
    )
    .toBe("completed");
  await expect(page.locator(".story-monitor video")).toBeVisible({
    timeout: 10_000,
  });
  await expect
    .poll(() =>
      page
        .locator(".story-monitor video")
        .evaluate((v: HTMLVideoElement) => v.videoWidth),
    )
    .toBe(1920);
  const complete = await (await request.get(`/api/jobs/${job.id}`)).json();
  expect(complete.config.output_resolution).toBe("1080p");
  expect(complete.config.animation_resolution).toBe("480p");
  expect(complete.config.paid_generation_approved).toBe(false);
  await expect(
    page.locator(".artifact-links a").filter({ hasText: ".srt" }),
  ).toBeVisible();
});

test("AutoTube free demo creates a real episode with working video endpoint", async ({
  page,
  request,
}) => {
  await page.getByRole("button", { name: "AutoTube", exact: true }).click();
  const created = page.waitForResponse(
    (r) =>
      r.url().endsWith("/api/autotube/demo") && r.request().method() === "POST",
  );
  await page
    .getByRole("button", { name: "Создать бесплатный деморолик", exact: true })
    .click();
  const job = await (await created).json();
  expect(job.id).toBeTruthy();
  await expect
    .poll(
      async () => {
        const value = await (await request.get(`/api/jobs/${job.id}`)).json();
        if (value.status === "failed") throw new Error(value.error);
        return value.status;
      },
      { timeout: 110_000 },
    )
    .toBe("completed");
  await expect(page.locator(".episode video").first()).toBeVisible({
    timeout: 10_000,
  });
  await expect
    .poll(() =>
      page
        .locator(".episode video")
        .first()
        .evaluate((v: HTMLVideoElement) => v.duration),
    )
    .toBeGreaterThan(1);
  const status = await (await request.get("/api/autotube/status")).json();
  const episode = status.jobs.find(
    (entry: { job_id: string }) => entry.job_id === job.id,
  );
  expect(episode.state).toBe("ready");
  expect((await request.get(episode.video_url)).ok()).toBeTruthy();
});

test("cloud selectors serialize matching models without paid calls; local publishing metadata and model diagnostics work", async ({
  page,
  request,
}) => {
  const paidRuns: string[] = [];
  page.on("request", (r) => {
    if (r.method() === "POST" && /\/story\/(run|start)$/.test(r.url()))
      paidRuns.push(r.url());
  });
  await page.getByRole("button", { name: "Story", exact: true }).click();
  await page
    .getByRole("button", { name: "Загрузить бесплатный пример", exact: true })
    .click();
  await page
    .getByLabel("Качество экспорта", { exact: true })
    .selectOption("2160p");
  await page.getByLabel("Способ анимации", { exact: true }).selectOption("fal");
  await page
    .getByLabel("Нативная анимация", { exact: true })
    .selectOption("720p");
  await page.locator("summary").filter({ hasText: /^Исходные изображения$/ }).click();
  await page
    .getByLabel("Модель изображения", { exact: true })
    .selectOption("fal-ai/nano-banana-pro");
  const config = await page.evaluate(
    () =>
      JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).story
        .config,
  );
  expect(config.output_resolution).toBe("2160p");
  expect(config.animation_resolution).toBe("720p");
  expect(config.animation_model).toBe(
    "fal-ai/longcat-video/distilled/image-to-video/720p",
  );
  expect(config.voice).toBe("Dmitry (ru)");
  const valid = await request.post("/api/config/validate", {
    headers: { "X-Felinema": "1" },
    data: { mode: "story", config },
  });
  expect(valid.ok()).toBeTruthy();
  await expect(
    page.getByRole("button", { name: "Создать Story", exact: true }),
  ).toBeDisabled();
  expect(paidRuns).toEqual([]);
  await page
    .getByRole("button", { name: "Открыть настройки", exact: true })
    .click();
  await page
    .getByRole("button", {
      name: "Исполнители, локальные модели и каталог",
      exact: true,
    })
    .click();
  await expect(
    page.getByRole("heading", {
      name: "Локальное распознавание речи",
      exact: true,
    }),
  ).toBeVisible();
  await expect(
    page.getByRole("heading", { name: "Whisper tiny", exact: true }),
  ).toBeVisible();
  await page.keyboard.press("Escape");
  await page.getByRole("button", { name: "Публикация", exact: true }).click();
  await expect(
    page.getByLabel("Проверенный результат", { exact: true }),
  ).not.toHaveValue("");
  const generated = page.waitForResponse((r) =>
    r.url().endsWith("/api/publishing/generate"),
  );
  await page
    .getByRole("button", { name: "Заполнить по готовому выпуску", exact: true })
    .click();
  expect((await (await generated).json()).paid_api_calls).toBe(0);
  await expect(page.getByLabel("Заголовок", { exact: true })).not.toHaveValue(
    "",
  );
  await expect(
    page.getByRole("button", { name: "Отправить на YouTube", exact: true }),
  ).toBeDisabled();
});
