import { expect, test } from "@playwright/test";
import { mkdirSync } from "node:fs";

test("Gemini policy and camera trajectory persist without generation or publication", async ({ page, request }) => {
  const actions: string[] = [];
  page.on("request", request => {
    if (request.method() === "POST" && /\/api\/(jobs$|story\/run$|.*\/start$|.*\/uploads$)/.test(request.url())) actions.push(request.url());
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Story", exact: true }).click();
  await page.getByRole("button", { name: "По идее", exact: true }).click();
  await page.getByLabel("Идея истории", { exact: true }).fill("Учебный бизнес-кейс об управлении запасами");
  await page.getByLabel("Исполнитель сценария", { exact: true }).selectOption("gemini");
  await page.getByLabel("Профиль ключа Gemini", { exact: true }).fill("business-free");
  await page.getByLabel("Переменная выбранного ключа", { exact: true }).fill("BUSINESS_GEMINI_KEY");
  await page.getByLabel("Google project ID", { exact: true }).fill("shared-project-contract-test");
  await page.getByLabel("Точная модель Gemini", { exact: true }).fill("gemini-contract-test");
  await expect(page.getByLabel("Оплата текста", { exact: true })).toHaveValue("free_only");
  if (process.env.FELINEMA_EXPECT_GEMINI_RPM) {
    await expect(page.getByText(`Сохранённый общий предел этого проекта: ${process.env.FELINEMA_EXPECT_GEMINI_RPM} запросов/мин, одновременно 1.`, { exact: false })).toBeVisible();
  }
  await page.getByText("Локальная камера", { exact: true }).click();
  await page.getByLabel("Движение картинки", { exact: true }).selectOption("zoom_out");
  await page.getByLabel("Плавность камеры", { exact: true }).selectOption("ease_out");
  await page.getByLabel("Камера для сцен", { exact: true }).selectOption("scene-001");
  await page.getByLabel("Движение картинки", { exact: true }).selectOption("pan_left");
  await page.getByRole("img", { name: /Редактор траектории камеры/ }).click({ position: { x: 100, y: 60 } });
  await expect(page.getByLabel("Движение картинки", { exact: true })).toHaveValue("custom");
  await page.reload();
  await page.getByRole("button", { name: "Story", exact: true }).click();
  await expect(page.getByLabel("Исполнитель сценария", { exact: true })).toHaveValue("gemini");
  await expect(page.getByLabel("Профиль ключа Gemini", { exact: true })).toHaveValue("business-free");
  const saved = await page.evaluate(() => JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).story.config);
  expect(saved.camera.preset).toBe("zoom_out");
  expect(saved.scene_camera["scene-001"].preset).toBe("custom");
  expect(saved.gemini.key_env).toBe("BUSINESS_GEMINI_KEY");
  expect(saved.gemini.billing_tier).toBe("unknown");
  const validate = await request.post("/api/config/validate", { headers: { "X-Felinema": "1" }, data: { mode: "story", config: saved } });
  expect(validate.ok(), await validate.text()).toBeTruthy();
  await expect(page.getByRole("button", { name: "Создать Story", exact: true })).toBeDisabled();
  mkdirSync("../docs/demo/v7/camera", { recursive: true });
  await page.screenshot({ path: "../docs/demo/v7/camera/ui-profiles.png", fullPage: true });
  expect(actions).toEqual([]);
});
