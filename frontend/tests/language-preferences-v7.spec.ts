import { expect, test, type Page } from "@playwright/test";

async function openLanguages(page: Page) {
  await page.goto("/");
  await page.getByRole("button", { name: "Story", exact: true }).click();
  const language = page.getByLabel("Язык голоса", { exact: true });
  if (!(await language.isVisible()))
    await page.getByText("Озвучка и субтитры", { exact: true }).click();
  await expect(language).toBeVisible();
  await expect(language.locator("option[value='en']")).toHaveCount(1);
  return language;
}

test("selecting a voice locale prefers its installed matching voice and preserves script language",async({page})=>{
  const language=await openLanguages(page);
  await language.selectOption("en-US");
  await expect(language).toHaveValue("en-US");
  await expect(page.getByLabel("Голос",{exact:true})).toHaveValue("en-us");
  const config=await page.evaluate(()=>JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).story.config);
  expect(config.language).toBe("ru");
  expect(config.language_profile.voice_locale).toBe("en-US");
});

test("favorite and recent languages persist without launching generation", async ({ page }) => {
  const paidOrPublishing: string[] = [];
  page.on("request", (request) => {
    if (request.method() === "POST" && /\/api\/(jobs$|.*\/uploads$|.*\/start$)/.test(request.url())) paidOrPublishing.push(request.url());
  });
  const language = await openLanguages(page);
  await language.selectOption("ru");
  await expect(language).toHaveValue("ru");
  await page.getByRole("button", { name: "Добавить язык в избранное", exact: true }).click();
  await expect(page.getByRole("group", { name: "Избранные языки" }).getByRole("button", { name: "Русский (ru)", exact: true })).toBeVisible();
  await language.selectOption("en");
  await expect(language).toHaveValue("en");
  await page.getByRole("button", { name: "Добавить язык в избранное", exact: true }).click();
  await expect(page.getByRole("group", { name: "Недавние языки" }).getByRole("button").first()).toHaveText("Английский (en)");
  await openLanguages(page);
  const favorites = page.getByRole("group", { name: "Избранные языки" });
  await expect(favorites.getByRole("button")).toHaveCount(2);
  await favorites.getByRole("button", { name: "Английский (en)", exact: true }).click();
  await expect(language).toHaveValue("en");
  await page.getByLabel("Поиск языка", { exact: true }).fill("العربية");
  await expect(language.locator("option[value='ar']")).toHaveCount(1);
  await expect(language).toHaveValue("en");
  await page.getByRole("button", { name: "Убрать язык из избранного", exact: true }).click();
  await openLanguages(page);
  await expect(page.getByRole("group", { name: "Избранные языки" }).getByRole("button")).toHaveCount(1);
  expect(paidOrPublishing).toEqual([]);
});

test("a delayed language lookup cannot overwrite the latest choice", async ({ page }) => {
  const language = await openLanguages(page);
  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  let entered!: () => void;
  const pending = new Promise<void>((resolve) => { entered = resolve; });
  let finished!: () => void;
  const done = new Promise<void>((resolve) => { finished = resolve; });
  await page.route("**/api/voices?provider=local&language=es", async (route) => {
    entered(); await gate;
    try { await route.fulfill({ json: [{ id: "es", name: "Español", locale: "es" }] }); }
    finally { finished(); }
  });
  await language.selectOption("es"); await pending;
  await language.selectOption("en"); await expect(language).toHaveValue("en");
  release(); await done;
  await expect(language).toHaveValue("en");
  await expect(page.getByRole("group", { name: "Недавние языки" }).getByRole("button").first()).toHaveText("Английский (en)");
});

test("a previous-language voice sample stays hidden after switching", async ({ page }) => {
  const language = await openLanguages(page);
  let release!: () => void;
  const gate = new Promise<void>((resolve) => { release = resolve; });
  let entered!: () => void;
  const pending = new Promise<void>((resolve) => { entered = resolve; });
  let finished!: () => void;
  const done = new Promise<void>((resolve) => { finished = resolve; });
  await page.route("**/api/voices/preview", async (route) => {
    entered(); await gate;
    try { await route.fulfill({ json: { audio_url: "/stale-language-sample.wav", language: "ru", duration: 1, cached: false } }); }
    finally { finished(); }
  });
  await page.getByLabel("Текст образца голоса", { exact: true }).fill("Проверка устаревшего образца.");
  await page.getByRole("button", { name: "Прослушать голос · $0 API", exact: true }).click(); await pending;
  await language.selectOption("en"); await expect(language).toHaveValue("en");
  release(); await done;
  await expect(page.getByRole("button", { name: "Прослушать голос · $0 API", exact: true })).toBeEnabled();
  await expect(page.locator('audio[src="/stale-language-sample.wav"]')).toHaveCount(0);
});
