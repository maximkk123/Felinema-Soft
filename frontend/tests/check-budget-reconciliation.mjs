// Focused rendering contract check; the reconciliation values are explicit fixtures.
// This check does not record or present them as actual account expenditure.
import { chromium, expect } from "@playwright/test";
const browser = await chromium.launch({
  executablePath: process.env.FELINEMA_CHROMIUM || "/usr/bin/chromium",
  args: ["--no-sandbox", "--disable-dev-shm-usage"],
});
const page = await browser.newPage({ viewport: { width: 1366, height: 768 } });
let call = 0;
await page.route("**/api/budget/calculate", async (route) => {
  const response = await route.fetch();
  const result = await response.json();
  result.reconciliation =
    call++ === 0
      ? {
          available: true,
          actual: { total_accounted_usd: 1.235 },
          remaining_productions: 8,
          remaining_episode_commitments_usd: 0.5,
          end_of_month_accounted_api_usd: 12.5,
          within_workspace_api_limit: false,
        }
      : {
          available: true,
          actual: { total_accounted_usd: null },
          remaining_productions: null,
          remaining_episode_commitments_usd: null,
          end_of_month_accounted_api_usd: null,
          within_workspace_api_limit: false,
        };
  await route.fulfill({ response, json: result });
});
try {
  await page.goto(process.env.FELINEMA_TEST_URL || "http://127.0.0.1:8765");
  await page.getByRole("button", { name: "AutoTube", exact: true }).click();
  await page
    .getByRole("tab", { name: "Каналы и календарь", exact: true })
    .click();
  await page.getByRole("button", { name: "API и бюджет", exact: true }).click();
  await page
    .getByRole("button", { name: "Рассчитать бюджет на месяц", exact: true })
    .click();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Рассчитать", exact: true })
    .click();
  const section = page.getByRole("region", {
    name: "Сверка фактических расходов",
  });
  await expect(section.getByText("$1.24", { exact: true })).toBeVisible();
  await expect(section.getByText("$12.50", { exact: true })).toBeVisible();
  await expect(
    section.getByText("Прогноз превышает общий лимит API.", { exact: true }),
  ).toBeVisible();
  await expect(
    page.getByRole("dialog").getByText("API с резервом", { exact: true }),
  ).toBeVisible();
  await page
    .getByRole("dialog")
    .getByRole("button", { name: "Рассчитать", exact: true })
    .click();
  await expect(section.getByText("Неизвестно", { exact: true })).toHaveCount(4);
  await expect(
    section.getByText(
      "Данных недостаточно для сравнения с общим лимитом API.",
      { exact: true },
    ),
  ).toBeVisible();
  console.log(
    "PASS: reconciliation amount/limit/unknown rendering; baseline retained; no paid calls.",
  );
} finally {
  await browser.close();
}
