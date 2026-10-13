// Optional real UI recording against a running local API + worker; no paid calls.
// Linux: FELINEMA_EVIDENCE_DIR=/workspace/felinema-evidence node tests/capture-evidence.mjs
import {
  mkdirSync,
  readFileSync,
  writeFileSync,
  existsSync,
  symlinkSync,
} from "node:fs";
import { execFileSync } from "node:child_process";
import path from "node:path";

const evidence =
  process.env.FELINEMA_EVIDENCE_DIR || "/workspace/felinema-evidence";
const browserCache =
  process.env.PLAYWRIGHT_BROWSERS_PATH ||
  "/workspace/.cache/felinema-playwright";
const ffmpeg = process.env.FELINEMA_FFMPEG || "/usr/bin/ffmpeg";
const revision = JSON.parse(
  readFileSync(
    new URL("../node_modules/playwright-core/browsers.json", import.meta.url),
  ),
).browsers.find((b) => b.name === "ffmpeg").revision;
const recorder = path.join(browserCache, `ffmpeg-${revision}`, "ffmpeg-linux");
mkdirSync(path.dirname(recorder), { recursive: true });
if (!existsSync(recorder)) symlinkSync(ffmpeg, recorder);
process.env.PLAYWRIGHT_BROWSERS_PATH = browserCache;
mkdirSync(evidence, { recursive: true });
const { chromium } = await import("@playwright/test");
const browser = await chromium.launch({
  executablePath: process.env.FELINEMA_CHROMIUM || "/usr/bin/chromium",
  headless: true,
  slowMo: 240,
  args: ["--no-sandbox", "--disable-dev-shm-usage"],
});
const context = await browser.newContext({
  viewport: { width: 1366, height: 768 },
  recordVideo: { dir: evidence, size: { width: 1366, height: 768 } },
});
const page = await context.newPage();
const errors = [];
page.on("pageerror", (error) => errors.push(error.message));
const url = process.env.FELINEMA_TEST_URL || "http://127.0.0.1:8765";
async function waitJob(id) {
  const start = Date.now();
  while (Date.now() - start < 150000) {
    const job = await (
      await context.request.get(`${url}/api/jobs/${id}`)
    ).json();
    if (job.status === "completed") return job;
    if (["failed", "cancelled"].includes(job.status))
      throw new Error(job.error || job.status);
    await page.waitForTimeout(750);
  }
  throw new Error("Video rendering timed out");
}
await page.goto(url);
await page
  .getByRole("heading", { name: "Один кадр. Несколько взглядов." })
  .waitFor();
await page.getByRole("button", { name: "Story", exact: true }).click();
await page
  .getByRole("button", { name: "Загрузить бесплатный пример", exact: true })
  .click();
await page
  .locator(".story-script .panel-scroll")
  .evaluate((element) => (element.scrollTop = 0));
await page
  .getByLabel("Качество экспорта", { exact: true })
  .selectOption("2160p");
await page.waitForTimeout(900);
await page.screenshot({
  path: path.join(evidence, "browser-story-4k-settings.png"),
});
const create = page.waitForResponse(
  (response) =>
    response.url().endsWith("/api/story/run") &&
    response.request().method() === "POST",
);
await page
  .getByRole("button", { name: "Создать Story бесплатно", exact: true })
  .click();
const submitted = await (await create).json();
const story = await waitJob(submitted.id);
await page.locator(".story-monitor video").waitFor();
await page
  .locator(".story-monitor")
  .getByRole("button", { name: "Воспроизвести", exact: true })
  .click();
await page.waitForTimeout(2300);
await page
  .locator(".story-monitor")
  .getByRole("button", { name: "Пауза", exact: true })
  .click();
await page.screenshot({
  path: path.join(evidence, "browser-story-4k-completed.png"),
});
writeFileSync(
  path.join(evidence, "browser-story-4k.mp4"),
  await (await context.request.get(url + story.result.output_url)).body(),
);
writeFileSync(
  path.join(evidence, "browser-story-4k-verification.json"),
  await (
    await context.request.get(
      `${url}/api/jobs/${story.id}/files/verification.json`,
    )
  ).body(),
);
await page.getByRole("button", { name: "AutoTube", exact: true }).click();
await page.getByRole("tab", { name: "Производство" }).click();
await page
  .getByLabel("Качество экспорта", { exact: true })
  .selectOption("2160p");
await page.screenshot({
  path: path.join(evidence, "browser-autotube-story-4k-settings.png"),
});
await page.getByRole("tab", { name: "Обзор" }).click();
const demoCreate = page.waitForResponse(
  (response) =>
    response.url().endsWith("/api/autotube/demo") &&
    response.request().method() === "POST",
);
await page
  .getByRole("button", { name: "Создать бесплатный деморолик", exact: true })
  .click();
const demoSubmitted = await (await demoCreate).json();
const demo = await waitJob(demoSubmitted.id);
await page.locator(".episode video").first().waitFor();
await page
  .locator(".episode")
  .first()
  .getByRole("button", { name: "Воспроизвести", exact: true })
  .click();
await page.waitForTimeout(2300);
await page
  .locator(".episode")
  .first()
  .getByRole("button", { name: "Пауза", exact: true })
  .click();
await page.screenshot({
  path: path.join(evidence, "browser-autotube-free-story-completed.png"),
});
writeFileSync(
  path.join(evidence, "browser-autotube-free-story.mp4"),
  await (await context.request.get(url + demo.result.output_url)).body(),
);
const recording = page.video();
await context.close();
await browser.close();
const recordingPath = await recording.path();
execFileSync(ffmpeg, [
  "-v",
  "error",
  "-i",
  recordingPath,
  "-c:v",
  "libx264",
  "-crf",
  "24",
  "-pix_fmt",
  "yuv420p",
  "-movflags",
  "+faststart",
  "-y",
  path.join(evidence, "browser-demo-recording.mp4"),
]);
writeFileSync(
  path.join(evidence, "browser-evidence.json"),
  JSON.stringify(
    {
      story_job: story.id,
      autotube_job: demo.id,
      story_output: story.result.outputs[0],
      autotube_output: demo.result.outputs[0],
      browser_errors: errors,
      paid_api_calls: 0,
      recording: "browser-demo-recording.mp4",
      recording_audio: false,
    },
    null,
    2,
  ),
);
console.log(
  JSON.stringify({ evidence, story: story.id, autotube: demo.id, errors }),
);
