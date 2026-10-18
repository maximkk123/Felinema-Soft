import { expect, test } from "@playwright/test";

for (const viewport of [{ width: 1366, height: 768 }, { width: 1024, height: 680 }]) {
  test(`independent channel form scrolls by wheel and keyboard at ${viewport.width}x${viewport.height}`, async ({ page, request }, testInfo) => {
    await page.setViewportSize(viewport);
    const errors: string[] = [];
    page.on("pageerror", error => errors.push(error.message));
    const screenshot = async (name: string) => {
      const path = testInfo.outputPath(`${name}.png`);
      await page.screenshot({ path });
      await testInfo.attach(name, { path, contentType: "image/png" });
    };
    await page.goto("/");
    await page.getByRole("button", { name: "AutoTube", exact: true }).click();
    await page.getByRole("tab", { name: "Каналы и календарь", exact: true }).click();
    await page.getByRole("button", { name: "Создать новый канал", exact: true }).click();
    const panel = page.getByTestId("brand-projects");
    await panel.getByRole("button", { name: "Новый независимый проект", exact: true }).click();
    const title = panel.getByLabel("Название проекта канала", { exact: true });
    const name = `Прокрутка канала ${viewport.width}`;
    const selected = panel.getByLabel("Сохранённый проект оформления", { exact: true });
    await expect(selected).not.toHaveValue("");
    const id = await selected.inputValue();
    const lastAction = panel.getByRole("button", { name: "Открыть смету и пробный выпуск", exact: true });
    await expect(lastAction).not.toBeInViewport();
    await screenshot("form-before-scroll");
    await testInfo.attach("scroll-dimensions", {
      body: JSON.stringify(await panel.evaluate(element => ({
        height: element.clientHeight,
        contentHeight: element.scrollHeight,
        parentHeight: element.parentElement!.clientHeight,
      }))), contentType: "application/json",
    });

    // Use real wheel input: locator.click/scrollIntoView would also scroll a
    // clipped overflow:hidden ancestor and conceal the original defect.
    const bounds = (await panel.boundingBox())!;
    await page.mouse.move(bounds.x + bounds.width / 2, bounds.y + 80);
    await page.mouse.wheel(0, 10000);
    await expect.poll(() => panel.evaluate(element => element.scrollTop)).toBeGreaterThan(0);
    await expect(lastAction).toBeInViewport();
    const saved = page.waitForResponse(response => /\/onboarding-projects\/[^/]+\/step$/.test(response.url()) && response.request().method() === "POST");
    await panel.getByRole("button", { name: "Сохранить шаг: ожидаю создания YouTube", exact: true }).click();
    expect((await saved).ok()).toBe(true);
    await expect(panel.getByText(/Ожидает официального шага YouTube · версия/)).toBeVisible();
    await screenshot("form-bottom");

    const region = page.getByRole("region", { name: "Идея, оформление и первый план", exact: true });
    await region.focus();
    await expect(region).toBeFocused();
    await page.keyboard.press("Home");
    await expect.poll(() => panel.evaluate(element => element.scrollTop)).toBe(0);
    await title.fill(name);
    await expect(title).toHaveValue(name);
    await region.focus();
    await page.keyboard.press("Home");
    await expect.poll(() => panel.evaluate(element => element.scrollTop)).toBe(0);
    await page.keyboard.press("PageDown");
    await expect.poll(() => panel.evaluate(element => element.scrollTop)).toBeGreaterThan(0);
    await page.keyboard.press("End");
    await expect(lastAction).toBeInViewport();
    await page.keyboard.press("Home");
    await expect.poll(() => panel.evaluate(element => element.scrollTop)).toBe(0);
    expect(await page.evaluate(() => ({ width: document.documentElement.scrollWidth, height: document.documentElement.scrollHeight }))).toEqual(viewport);
    await screenshot("form-top-keyboard");

    await page.keyboard.press("Tab");
    await expect(panel.getByRole("button", { name: "К профилям каналов", exact: true })).toBeFocused();
    await page.keyboard.press("Enter");
    await expect(panel).toHaveCount(0);
    await expect(page.getByRole("navigation", { name: "Разделы канала" })).toBeVisible();
    const response = await request.get(`/api/autotube/onboarding-projects/${id}`);
    expect(response.ok(), await response.text()).toBe(true);
    const project = await response.json();
    expect(project.document.name).toBe(name);
    expect(errors).toEqual([]);
  });
}
