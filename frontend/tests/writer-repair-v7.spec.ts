import { test, expect } from "@playwright/test";

test("Story AutoTube saves the bounded creative repair limit separately from enabling review", async ({ page, request }) => {
  const headers = { "X-Felinema": "1" };
  const original = await (await request.get("/api/autotube/config")).json();
  const sent: string[] = [];
  page.on("request", r => {
    if (r.method() === "POST" && /\/api\/(jobs$|story\/run$|autotube\/(start|produce)$)/.test(r.url())) sent.push(r.url());
  });
  try {
    const settings = { ...original, production: { ...original.production, format: "story" },
      editorial_review: { enabled: false, max_retries: 0 }, scheduler: { ...original.scheduler, active_channel_ids: [] } };
    expect((await request.put("/api/autotube/config", { headers, data: { config: settings } })).ok()).toBeTruthy();
    await page.goto("/");
    await page.getByRole("button", { name: "AutoTube", exact: true }).click();
    await page.getByRole("tab", { name: "Производство", exact: true }).click();
    const retries = page.getByLabel("Исправления сценария, максимум", { exact: true });
    const review = page.getByRole("checkbox", { name: /^Проверка фактов и сценария/ });
    await expect(retries).toHaveValue("0");
    await expect(review).not.toBeChecked();
    await expect(retries).toHaveAttribute("min", "0");
    await expect(retries).toHaveAttribute("max", "2");
    await retries.fill("2");
    await page.getByRole("button", { name: "Сохранить настройки", exact: true }).click();
    await expect.poll(async () => (await (await request.get("/api/autotube/config")).json()).editorial_review).toEqual({ enabled: false, max_retries: 2 });
    await page.reload();
    await page.getByRole("button", { name: "AutoTube", exact: true }).click();
    await page.getByRole("tab", { name: "Производство", exact: true }).click();
    await expect(retries).toHaveValue("2");
    await expect(review).not.toBeChecked();
    await review.check();
    await page.getByRole("button", { name: "Сохранить настройки", exact: true }).click();
    await expect.poll(async () => (await (await request.get("/api/autotube/config")).json()).editorial_review).toEqual({ enabled: true, max_retries: 2 });
    expect(sent).toEqual([]);
  } finally {
    expect((await request.put("/api/autotube/config", { headers, data: { config: original } })).ok()).toBeTruthy();
  }
});
