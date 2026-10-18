import { mkdirSync } from "node:fs";
import { createHash } from "node:crypto";
import { test, expect } from "@playwright/test";

const headers = { "X-Felinema": "1" };
mkdirSync("/workspace/felinema-features-evidence", { recursive: true });
test.beforeEach(async ({ page }) => {
  await page.goto("/");
  await expect(
    page.getByRole("heading", { name: "Один кадр. Несколько взглядов." }),
  ).toBeVisible();
});

test("Edits and AutoCut retain batch, semantic, hook and renderer settings independently", async ({
  page,
  request,
}) => {
  await page.getByRole("button", { name: "Edits", exact: true }).click();
  await page.getByLabel("Количество эдитов", { exact: true }).fill("3");
  await page.getByLabel("Целевая длительность, с", { exact: true }).fill("60");
  await page.getByLabel("Персонаж", { exact: true }).fill("Исследователь");
  await page
    .getByLabel("Сюжетная линия", { exact: true })
    .fill("Возвращение домой");
  await page.getByText("Индекс фильма и исполнители", { exact: true }).click();
  await page.getByLabel("Порог смены кадров", { exact: true }).fill("0.08");
  await page.getByLabel("Минимальная сцена, с", { exact: true }).fill("0.15");
  await page
    .getByLabel("Смысловой планировщик", { exact: true })
    .selectOption("local_model");
  await page
    .getByLabel("Установленная модель", { exact: true })
    .fill("local-test-model-not-run");
  await page.getByText("Стиль и рендер", { exact: true }).click();
  await page.getByLabel("Референс / профиль стиля").selectOption("ref_edit7");
  await expect(page.getByLabel("Рендерер", { exact: true })).toHaveValue(
    "native",
  );
  await page.screenshot({
    path: "/workspace/felinema-features-evidence/edits-batch-style.png",
  });
  await page.getByRole("button", { name: "AutoCut", exact: true }).click();
  await page.getByLabel("Тип отбора").selectOption("montage");
  await page.getByLabel("Количество роликов", { exact: true }).fill("2");
  await expect(page.getByLabel("Целевая длительность, с", { exact: true })).toHaveCount(0);
  await expect(page.getByLabel("Приоритет длительности")).toHaveCount(0);
  await page.getByLabel("Тема", { exact: true }).fill("Экспедиция");
  await page.getByLabel("Минимум, с", { exact: true }).fill("20");
  await page.getByLabel("Максимум, с", { exact: true }).fill("90");
  await page.screenshot({
    path: "/workspace/felinema-features-evidence/autocut-semantic.png",
  });
  await page.getByRole("button", { name: "Edits", exact: true }).click();
  await expect(
    page.getByLabel("Количество эдитов", { exact: true }),
  ).toHaveValue("3");
  await expect(page.getByLabel("Персонаж", { exact: true })).toHaveValue(
    "Исследователь",
  );
  const saved = await page.evaluate(() =>
    JSON.parse(localStorage.getItem("felinema-workspaces-v070")!),
  );
  expect(saved.edits.config.automation.planner).toBe("local_model");
  expect(saved.edits.config.automation.scene_threshold).toBe(0.08);
  expect(saved.edits.config.automation.minimum_scene_seconds).toBe(0.15);
  expect(saved.autocut.config.autocut.selection).toBe("montage");
  for (const mode of ["edits", "autocut"]) {
    const r = await request.post("/api/config/validate", {
      headers,
      data: { mode, config: saved[mode].config },
    });
    expect(r.ok(), await r.text()).toBeTruthy();
  }
  await page.getByRole("button", { name: "Faceless", exact: true }).click();
  await page
    .getByRole("button", { name: "Создавать из темы · без исходников" })
    .click();
  await expect(
    page.getByText("FACELESS · БЕЗ ИСХОДНИКОВ", { exact: true }),
  ).toBeVisible();
  await page.getByRole("button", { name: "По идее", exact: true }).click();
  await page.getByLabel("Исполнитель сценария").selectOption("local_model");
  await page
    .getByLabel("Идея истории")
    .fill("История вулканического острова без персонажей");
  await page.getByLabel("Персонажи", { exact: true }).selectOption("none");
  await page.getByLabel("Исполнитель сценария").selectOption("local_rules");
  await page.getByRole("button", { name: "Мой сценарий", exact: true }).click();
  await page
    .getByLabel("Исходный сценарий")
    .fill(
      "Над морем поднимается вулканический остров. Волны охлаждают чёрные скалы. В трещинах появляется первая зелень. Так начинается новая жизнь.",
    );
  await page.getByLabel("Длительность", { exact: true }).selectOption("natural");
  await page.getByLabel("Ориентир для сценария, сек.").fill("12");
  await page.getByLabel("Количество сцен", { exact: true }).fill("4");
  await page
    .getByLabel("Качество экспорта", { exact: true })
    .selectOption("480p");
  const generated = page.waitForResponse(
    (r) => r.url().endsWith("/api/jobs") && r.request().method() === "POST",
  );
  await page
    .getByRole("button", { name: "Создать Story бесплатно", exact: true })
    .click();
  const faceless = await (await generated).json();
  expect(faceless.id, JSON.stringify(faceless)).toBeTruthy();
  await expect
    .poll(
      async () => {
        const j = await (await request.get(`/api/jobs/${faceless.id}`)).json();
        if (j.status === "failed") throw new Error(j.error);
        return j.status;
      },
      { timeout: 90000 },
    )
    .toBe("completed");
  const complete = await (await request.get(`/api/jobs/${faceless.id}`)).json();
  expect(complete.mode).toBe("faceless");
  expect(complete.config.faceless.source_mode).toBe("generated");
  expect((await request.get(complete.result.output_url)).ok()).toBeTruthy();
  await page.screenshot({
    path: "/workspace/felinema-features-evidence/faceless-source-free-completed.png",
  });
  await page
    .getByRole("button", { name: "Перейти к своим материалам" })
    .click();
  await expect(
    page.getByRole("heading", { name: "От мысли до последнего кадра." }),
  ).toBeVisible();
});

test("subtitle gallery renders real previews, persists favorites and custom styles; free hooks enter actual Story export", async ({
  page,
  request,
}) => {
  await page.getByRole("button", { name: "Story", exact: true }).click();
  await page
    .getByRole("button", { name: "Загрузить бесплатный пример", exact: true })
    .click();
  await page
    .getByLabel("Качество экспорта", { exact: true })
    .selectOption("480p");
  await page.getByText("Озвучка и субтитры", { exact: true }).click();
  await page.getByRole("button", { name: /Галерея субтитров/ }).click();
  const dialog = page.getByRole("dialog");
  await expect
    .poll(() => dialog.locator(".template-card").count())
    .toBeGreaterThanOrEqual(30);
  await dialog
    .getByRole("button", { name: /Karaoke.*Локальный|Karaoke.*libass/ })
    .click();
  await expect
    .poll(() =>
      dialog
        .getByAltText("Фактический предпросмотр субтитров libass")
        .evaluate((el: HTMLImageElement) => el.naturalWidth),
    )
    .toBeGreaterThan(0);
  await dialog
    .getByRole("button", { name: "Видеопредпросмотр текущих настроек" })
    .click();
  const animated = dialog.getByLabel(
    "Реальный анимированный образец субтитров",
  );
  await expect
    .poll(() => animated.evaluate((v: HTMLVideoElement) => v.duration), {
      timeout: 30000,
    })
    .toBeGreaterThan(0);
  await animated.evaluate((v: HTMLVideoElement) => v.play());
  await expect
    .poll(() => animated.evaluate((v: HTMLVideoElement) => v.currentTime))
    .toBeGreaterThan(0.5);
  await animated.evaluate((v: HTMLVideoElement) => v.pause());
  const favorite = dialog.getByRole("button", { name: /избранное Karaoke/ });
  if ((await favorite.getAttribute("aria-pressed")) !== "true")
    await favorite.click();
  await dialog.getByLabel("Избранное", { exact: true }).check();
  await expect(dialog.getByRole("button", { name: /Karaoke.*Локальный|Karaoke.*libass/ })).toBeVisible();
  await expect(favorite).toHaveAttribute("aria-pressed", "true");
  await expect(dialog.locator('.template-card button[aria-pressed="false"]')).toHaveCount(0);
  await dialog.getByLabel("Размер при 1080p").fill("53");
  await page.screenshot({
    path: "/workspace/felinema-features-evidence/subtitle-gallery.png",
  });
  await dialog
    .getByLabel("Название своего пресета")
    .fill(`Мой читаемый стиль ${Date.now()}`);
  await dialog
    .getByRole("button", { name: "Сохранить пресет", exact: true })
    .click();
  await dialog
    .getByRole("button", { name: "Применить стиль", exact: true })
    .click();
  await page.getByText("Хук в начале", { exact: true }).click();
  await page.getByLabel("Режим хука").selectOption("manual");
  await page.getByLabel("Тип хука").selectOption("quote");
  await page.getByRole("button", { name: "Создать хук", exact: true }).click();
  await expect(page.locator(".hook-candidates article")).toHaveCount(3);
  await page
    .getByRole("button", { name: "Применить вариант", exact: true })
    .nth(1)
    .click();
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
        const r = await (await request.get(`/api/jobs/${job.id}`)).json();
        if (r.status === "failed") throw new Error(r.error);
        return r.status;
      },
      { timeout: 110000 },
    )
    .toBe("completed");
  const result = await (await request.get(`/api/jobs/${job.id}`)).json();
  expect(result.config.hook.selected_id).toBeTruthy();
  expect(result.config.subtitle_style.size).toBe(53);
  expect(result.config.subtitle_style.preset).toBe("karaoke");
  expect(result.config.paid_generation_approved).toBe(false);
  await expect
    .poll(() =>
      page
        .locator(".story-monitor video")
        .evaluate((v: HTMLVideoElement) => v.videoWidth),
    )
    .toBe(854);
  await page
    .locator(".story-monitor")
    .getByRole("button", { name: "Воспроизвести", exact: true })
    .click();
  await expect
    .poll(() =>
      page
        .locator(".story-monitor video")
        .evaluate((v: HTMLVideoElement) => v.currentTime),
    )
    .toBeGreaterThan(1);
  await page
    .locator(".story-monitor")
    .getByRole("button", { name: "Пауза", exact: true })
    .click();
  await page.screenshot({
    path: "/workspace/felinema-features-evidence/story-hook-completed.png",
  });
  await page.getByLabel("Поиск языка", { exact: true }).fill("Español");
  await page.getByLabel("Язык голоса", { exact: true }).selectOption("es");
  await expect(page.getByLabel("Голос", { exact: true })).not.toHaveValue("ru");
});

test("100 channel profiles stay isolated, course approval is versioned, calendar budget and profile test work without publication", async ({
  page,
  request,
}) => {
  const original = await (await request.get("/api/autotube/config")).json();
  const demo = await (await request.get("/api/story/demo")).json();
  const base = original.channels[0];
  const fixturePrefix = `uitest-${Date.now()}`;
  const config = {
    ...original,
    version: 2,
    // This is explicitly a local profile/worker scenario. Other tests may
    // leave reviewed API role settings in the shared fixture workspace.
    editorial_review: { ...original.editorial_review, enabled: false },
    llm: { ...original.llm, provider: "openai_compatible", base_url: "https://openrouter.ai/api/v1", model: "" },
    agent_profiles: Object.fromEntries(Object.entries(original.agent_profiles).map(([role, value]) => [role, { ...(value as object), enabled: false }])),
    scheduler: {
      ...original.scheduler,
      active_channel_ids: [],
      active_group_limit: 100,
    },
    channels: Array.from({ length: 100 }, (_, i) => ({
      ...structuredClone(base),
      id: original.channels[i]?.id || `${fixturePrefix}-${i + 1}`,
      name: `Тестовый профиль ${String(i + 1).padStart(3, "0")}`,
      operating_mode: "manual",
      scheduler_enabled: false,
      youtube_channel_id: "",
      active_course_id: null,
      llm: null,
      agent_profiles: null,
      network_profile_id: null,
      network_profile_version: null,
      niche: { ...base.niche, proposal_method: "local", research_mode: "off" },
      production: { ...original.production, format: "story", mode: "prompt", master_prompt: "", story: demo },
      publishing: { ...original.publishing, enabled: false },
    })),
  };
  const targetChannel = config.channels[99].id;
  const stored = await request.put("/api/autotube/config", {
    headers,
    data: { config },
  });
  expect(stored.ok(), await stored.text()).toBeTruthy();
  try {
    await page.evaluate(() => {
      const drafts = JSON.parse(
        localStorage.getItem("felinema-workspaces-v070") || "{}",
      );
      delete drafts.autotube;
      localStorage.setItem("felinema-workspaces-v070", JSON.stringify(drafts));
    });
    await page.reload();
    await page.getByRole("button", { name: "AutoTube", exact: true }).click();
    await page
      .getByRole("tab", { name: "Каналы и календарь", exact: true })
      .click();
    await expect(page.locator(".channel-nav-item")).toHaveCount(100);
    await expect(
      page.getByRole("button", { name: "Создать проект канала", exact: true }),
    ).toBeEnabled();
    await page.getByLabel("Поиск каналов").fill("100");
    await expect(page.locator(".channel-nav-item")).toHaveCount(1);
    await page.locator(".channel-nav-item").click();
    await page
      .getByRole("button", { name: "Задать нишу", exact: true })
      .click();
    await page
      .getByRole("button", { name: "Предложить нишу и стиль", exact: true })
      .click();
    await expect(
      page.getByRole("button", { name: "Одобрить нишу и стиль", exact: true }),
    ).toBeVisible();
    await page.getByRole("button", { name: "Изменить", exact: true }).click();
    await page.getByLabel("Персонажи курса").selectOption("none");
    await page.getByLabel("Ниша курса").fill("Загадки северного океана");
    await page
      .getByRole("button", { name: "Сохранить новую версию", exact: true })
      .click();
    await page
      .getByRole("button", { name: "Одобрить нишу и стиль", exact: true })
      .click();
    const course = await expect
      .poll(
        async () =>
          (
            await (
              await request.get(
                `/api/autotube/channels/${targetChannel}/course`,
              )
            ).json()
          ).active?.profile?.character_policy,
      )
      .toBe("none");
    void course;
    await page
      .getByRole("button", { name: "Формат и исходники", exact: true })
      .click();
    await page
      .getByLabel("Количество сцен / изображений", { exact: true })
      .fill("20");
    await page
      .getByLabel("Минимальная длительность выпуска, с", { exact: true })
      .fill("720");
    await page
      .getByRole("button", { name: "API и бюджет", exact: true })
      .click();
    await page
      .getByRole("button", { name: "Рассчитать бюджет на месяц", exact: true })
      .click();
    const budget = page.getByRole("dialog");
    await budget.getByLabel("Календарный месяц").fill("2026-10");
    await budget.getByRole("button", { name: "2 в день", exact: true }).click();
    await budget
      .getByRole("button", { name: "Каждый день", exact: true })
      .click();
    await budget
      .getByRole("button", { name: "Рассчитать", exact: true })
      .click();
    await expect(
      budget.getByText(/62 новых выпусков · 1240 изображений/),
    ).toBeVisible();
    await page.screenshot({
      path: "/workspace/felinema-features-evidence/monthly-budget.png",
    });
    await page.keyboard.press("Escape");
    await page
      .getByRole("button", { name: "Планировщик", exact: true })
      .click();
    const group = page.locator(".active-channel-selection");
    for (let i = 0; i < 12; i++)
      await group.getByRole("checkbox").nth(i).check();
    await expect(
      page.getByText("12 из 100 профилей выбрано", { exact: true }),
    ).toBeVisible();
    await page
      .getByRole("button", { name: "Сохранить канал", exact: true })
      .click();
    await expect(
      page.getByRole("button", { name: "Сохранить канал", exact: true }),
    ).toHaveText("Сохранено");
    mkdirSync("/workspace/felinema-features-evidence", { recursive: true });
    await page.screenshot({
      path: "/workspace/felinema-features-evidence/100-channel-profiles.png",
    });
    const saved = await (await request.get("/api/autotube/config")).json();
    expect(saved.scheduler.active_channel_ids).toHaveLength(12);
    expect(saved.channels[99].production.story.generation_count).toBe(20);
    expect(saved.channels[0].production.story.generation_count).toBe(4);
    expect(
      saved.channels.every(
        (c: { youtube_channel_id: string }) => !c.youtube_channel_id,
      ),
    ).toBeTruthy();
    await page
      .getByRole("button", { name: "Формат и исходники", exact: true })
      .click();
    await page.getByLabel("Минимальная длительность выпуска, с", { exact: true }).fill("9");
    await page
      .getByLabel("Количество сцен / изображений", { exact: true })
      .fill("4");
    await page
      .getByRole("button", { name: "Тест и история", exact: true })
      .click();
    const quoteResponse = page.waitForResponse(r => r.url().endsWith(`/api/autotube/channels/${targetChannel}/test-estimate`));
    await page
      .getByRole("button", { name: "Рассчитать тест", exact: true })
      .click();
    await expect(page.getByText(/Смета теста:/)).toBeVisible();
    const quote = await (await quoteResponse).json();
    expect(quote.estimated_usd).toBe(0);
    expect(quote.requires_paid_approval).toBe(false);
    expect(quote.editorial_stages).toEqual([]);
    await expect(page.getByRole("checkbox", { name: /Разрешаю тест по профилю/ })).toHaveCount(0);
    const created = page.waitForResponse(
      (r) =>
        r.url().endsWith(`/api/autotube/channels/${targetChannel}/test`) &&
        r.request().method() === "POST",
    );
    await page
      .getByRole("button", { name: "Создать тестовый выпуск", exact: true })
      .click();
    const job = await (await created).json();
    expect(job.id, JSON.stringify(job)).toBeTruthy();
    expect(job.publishing).toBe("never");
    await expect
      .poll(
        async () => {
          const r = await (await request.get(`/api/jobs/${job.id}`)).json();
          if (r.status === "failed") throw new Error(r.error);
          return r.status;
        },
        { timeout: 110000 },
      )
      .toBe("completed");
    const status = await (await request.get("/api/autotube/status")).json();
    expect(status.running).toBe(false);
    const episode = status.jobs.find(
      (e: { job_id: string }) => e.job_id === job.id,
    );
    expect(episode.channel_id || episode.channel).toBe(targetChannel);
    expect(episode.state).toBe("ready");
    expect((await request.get(episode.video_url)).ok()).toBeTruthy();
    await expect(
      page.locator(".channel-section-body video").first(),
    ).toBeVisible();
    await page
      .locator(".channel-section-body video")
      .first()
      .scrollIntoViewIfNeeded();
    await page
      .locator(".channel-section-body video")
      .first()
      .evaluate((v: HTMLVideoElement) => v.play());
    await expect
      .poll(() =>
        page
          .locator(".channel-section-body video")
          .first()
          .evaluate((v: HTMLVideoElement) => v.currentTime),
      )
      .toBeGreaterThan(1);
    await page
      .locator(".channel-section-body video")
      .first()
      .evaluate((v: HTMLVideoElement) => v.pause());
    await page.screenshot({
      path: "/workspace/felinema-features-evidence/channel-profile-test-completed.png",
    });
    for (const width of [1366, 1024]) {
      await page.setViewportSize({ width, height: 768 });
      expect(
        await page.evaluate(() => document.documentElement.scrollWidth),
      ).toBe(width);
    }
  } finally {
    const restored = await fetch(
      `${test.info().project.use.baseURL}/api/autotube/config`,
      {
        method: "PUT",
        headers: { ...headers, "Content-Type": "application/json" },
        body: JSON.stringify({ config: original }),
        signal: AbortSignal.timeout(15000),
      },
    );
    expect(restored.ok, await restored.text()).toBeTruthy();
  }
});

test("local voice sample and customized thumbnail are real assets", async ({
  page,
  request,
}) => {
  const original = await (await request.get("/api/autotube/config")).json();
  const channelId = original.channels[0].id;
  const originalSetup = await (await request.get(`/api/autotube/channels/${channelId}/setup`)).json();
  try {
  await page.getByRole("button", { name: "Story", exact: true }).click();
  await page
    .getByRole("button", { name: "Загрузить бесплатный пример", exact: true })
    .click();
  await page.getByText("Озвучка и субтитры", { exact: true }).click();
  await page
    .getByLabel("Текст образца голоса")
    .fill("Это настоящая локальная проверка голоса.");
  const voiceResponse = page.waitForResponse(
    (r) =>
      r.url().endsWith("/api/voices/preview") &&
      r.request().method() === "POST",
  );
  await page
    .getByRole("button", { name: "Прослушать голос · $0 API", exact: true })
    .click();
  const voice = await (await voiceResponse).json();
  expect(voice.api_cost_usd, JSON.stringify(voice)).toBe(0);
  expect(voice.duration).toBeGreaterThan(1);
  const audio = page.getByLabel("Локальный образец голоса");
  await expect
    .poll(() => audio.evaluate((e: HTMLAudioElement) => e.readyState))
    .toBeGreaterThan(0);
  await page.locator("summary").filter({ hasText: /^Обложка$/ }).click();
  await page.getByRole("button", { name: /Галерея обложек/ }).click();
  const dialog = page.getByRole("dialog");
  await expect
    .poll(() => dialog.locator(".thumbnail-card").count())
    .toBeGreaterThanOrEqual(8);
  let releaseTemplate!: () => void;
  const templateGate = new Promise<void>((resolve) => { releaseTemplate = resolve; });
  await page.route("**/api/thumbnail-templates/apply", async (route) => {
    const response = await route.fetch();
    await templateGate;
    await route.fulfill({ response });
  });
  const templateRequested = page.waitForRequest("**/api/thumbnail-templates/apply");
  await dialog.locator(".thumbnail-card").nth(2).click();
  await templateRequested;
  await dialog.getByLabel("Текст обложки").fill("Тайна северного океана");
  await dialog.getByLabel("Подпись канала").fill("Морские истории");
  releaseTemplate();
  await expect(dialog.locator(".thumbnail-card").nth(2)).toHaveClass(/selected/);
  await expect(dialog.getByLabel("Текст обложки")).toHaveValue("Тайна северного океана");
  await expect(dialog.getByLabel("Подпись канала")).toHaveValue("Морские истории");
  const thumbnailResponse = page.waitForResponse(
    (r) =>
      r.url().endsWith("/api/thumbnail-templates/render") &&
      r.request().method() === "POST",
  );
  await dialog
    .getByRole("button", {
      name: "Обновить локальный предпросмотр",
      exact: true,
    })
    .click();
  const thumbnail = await (await thumbnailResponse).json();
  const image = dialog.getByAltText("Реальная обложка выпуска");
  await expect(image).toHaveAttribute("src", thumbnail.url);
  await expect
    .poll(() => image.evaluate((e: HTMLImageElement) => e.naturalWidth))
    .toBe(1280);
  const assetUrl = await image.getAttribute("src");
  expect((await request.get(assetUrl!)).headers()["content-type"]).toContain(
    "image/jpeg",
  );
  await dialog
    .getByRole("button", { name: "Применить обложку", exact: true })
    .click();
  const savedConfig = () => page.evaluate(
    () =>
      JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).story
        .config,
  );
  await expect.poll(async () => (await savedConfig()).thumbnail_style.title)
    .toBe("Тайна северного океана");
  const saved = await savedConfig();
  expect(saved.thumbnail_style.title).toBe("Тайна северного океана");
  expect(saved.thumbnail_style.channel_name).toBe("Морские истории");
  expect(saved.paid_generation_approved).toBe(false);
  await page.reload();
  await page.getByRole("button", { name: "Story", exact: true }).click();
  await page.locator("summary").filter({ hasText: /^Обложка$/ }).click();
  await page.getByRole("button", { name: /Галерея обложек/ }).click();
  await expect(page.getByRole("dialog").getByLabel("Текст обложки"))
    .toHaveValue("Тайна северного океана");
  await page.getByRole("dialog").getByRole("button", { name: "Применить обложку", exact: true }).click();
  await page.getByRole("button", { name: "AutoTube", exact: true }).click();
  await page
    .getByRole("tab", { name: "Каналы и календарь", exact: true })
    .click();
  await page
    .getByRole("button", { name: "Обложки и публикация", exact: true })
    .click();
  await page
    .getByLabel("Название нового канала")
    .fill("Felinema · Морские истории");
  const onboarding = page.getByTestId("channel-onboarding");
  const concepts = onboarding.locator(".brand-concept");
  await expect(concepts).toHaveCount(6);
  await concepts.filter({ hasText: "Архив историй" }).click();
  await expect(concepts.filter({ hasText: "Архив историй" })).toHaveAttribute("aria-pressed", "true");
  const branded = page.waitForResponse(
    (r) =>
      r.url().endsWith("/api/thumbnail-templates/brand-kit") &&
      r.request().method() === "POST",
  );
  await page
    .getByRole("button", { name: "Подготовить бренд · $0 API", exact: true })
    .click();
  const kit = await (await branded).json();
  expect(kit.urls["banner.png"], JSON.stringify(kit)).toBeTruthy();
  expect(kit.art.concept).toBe("noir");
  const originalPng = await request.get(kit.urls["banner.png"]);
  expect(originalPng.headers()["content-type"]).toContain("image/png");
  expect(createHash("sha256").update(await originalPng.body()).digest("hex")).toBe(kit.sha256["banner.png"]);
  const banner = onboarding.getByAltText(
    "Выбранная шапка для применения без направляющих",
  );
  await expect
    .poll(() => banner.evaluate((e: HTMLImageElement) => e.naturalWidth))
    .toBe(2560);
  await expect.poll(() => banner.evaluate((e: HTMLImageElement) => e.naturalHeight)).toBe(1440);
  const bound = await (await request.get(`/api/autotube/channels/${channelId}/setup`)).json();
  expect(bound.draft.banner_asset_id).toBe(kit.assets.banner_asset_id);
  expect(bound.draft.avatar_asset_id).toBe(kit.assets.avatar_asset_id);
  expect(bound.branding_api_verified).toBe(false);
  await page.screenshot({
    path: "/workspace/felinema-features-evidence/channel-brand-kit.png",
  });
  await page.reload();
  await page.getByRole("button", { name: "AutoTube", exact: true }).click();
  await page.getByRole("tab", { name: "Каналы и календарь", exact: true }).click();
  await page.getByRole("button", { name: "Обложки и публикация", exact: true }).click();
  await expect(page.getByLabel("Шапка из медиатеки", { exact: true })).toHaveValue(kit.assets.banner_asset_id);
  await expect(page.getByTestId("channel-onboarding").getByAltText("Выбранная шапка для применения без направляющих")).toHaveAttribute("src", `/api/assets/${kit.assets.banner_asset_id}/file`);
  await page
    .getByRole("button", { name: "+ Новый прокси", exact: true })
    .click();
  await page.getByLabel("Тип прокси").selectOption("socks5");
  await page.getByLabel("Сервер", { exact: true }).fill("proxy.example.com");
  await page.getByLabel("Порт", { exact: true }).fill("1080");
  await expect(page.getByLabel("Пароль прокси")).toHaveAttribute(
    "type",
    "password",
  );
  await expect(
    page.getByText(/Вход в Google открывается в системном браузере/),
  ).toBeVisible();
  } finally {
    const restore = async (path: string, data: object) => {
      const response = await fetch(`${test.info().project.use.baseURL}/api${path}`, { method: "PUT", headers: { ...headers, "Content-Type": "application/json" }, body: JSON.stringify(data), signal: AbortSignal.timeout(15000) });
      expect(response.ok, await response.text()).toBeTruthy();
    };
    await restore(`/autotube/channels/${channelId}/setup`, originalSetup.draft);
    await restore("/autotube/config", { config: original });
  }
});
