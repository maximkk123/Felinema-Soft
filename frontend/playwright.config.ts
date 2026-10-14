import { defineConfig } from "@playwright/test";
export default defineConfig({
  testDir: "./tests",
  timeout: 120_000,
  fullyParallel: false,
  workers: 1,
  reporter: [["list"], ["html", { open: "never" }]],
  use: {
    baseURL: process.env.FELINEMA_TEST_URL || "http://127.0.0.1:8765",
    viewport: { width: 1366, height: 768 },
    trace: "retain-on-failure",
    video: process.env.FELINEMA_RECORD_E2E
      ? { mode: "on", size: { width: 1366, height: 768 } }
      : "off",
    screenshot: "only-on-failure",
    actionTimeout: 15000,
    launchOptions: {
      slowMo: process.env.FELINEMA_RECORD_E2E ? 100 : 0,
      executablePath: process.env.FELINEMA_CHROMIUM || "/usr/bin/chromium",
      args: ["--no-sandbox", "--disable-dev-shm-usage"],
    },
  },
});
