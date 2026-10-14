// Optional real UI recording against a running local API + worker; no paid calls.
// Linux: FELINEMA_EVIDENCE_DIR=/workspace/felinema-evidence node tests/capture-evidence.mjs
import {
  mkdirSync,
  readFileSync,
  writeFileSync,
  existsSync,
  symlinkSync,
  statSync,
} from "node:fs";
import { execFileSync } from "node:child_process";
import path from "node:path";

const evidence =
  process.env.FELINEMA_EVIDENCE_DIR || "/workspace/felinema-features-evidence";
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
// Records the complete acceptance suite, including real local MP4 creation.
// Browser contexts reset between tests; the recording contains these visible cuts.
const report = path.join(evidence, "browser-acceptance.json");
const results = path.join(evidence, "recorded-tests");
execFileSync(
  "npm",
  ["run", "test:e2e", "--", "--reporter=line,json", "--output", results],
  {
    stdio: "inherit",
    env: {
      ...process.env,
      FELINEMA_RECORD_E2E: "1",
      PLAYWRIGHT_JSON_OUTPUT_FILE: report,
    },
  },
);
const data = JSON.parse(readFileSync(report, "utf8"));
const tests = [];
function walk(suites) {
  for (const suite of suites) {
    for (const spec of suite.specs || [])
      for (const test of spec.tests || [])
        for (const result of test.results || [])
          tests.push({ name: spec.title, ...result });
    walk(suite.suites || []);
  }
}
walk(data.suites);
const videos = tests
  .sort((a, b) => String(a.startTime).localeCompare(String(b.startTime)))
  .map((t) => ({
    name: t.name,
    status: t.status,
    path: t.attachments.find((a) => a.contentType === "video/webm")?.path,
  }))
  .filter((v) => v.path);
if (!videos.length || tests.some((t) => t.status !== "passed"))
  throw new Error("Acceptance recording requires every test to pass");
const list = path.join(evidence, "recording-inputs.txt");
writeFileSync(
  list,
  videos.map((v) => `file '${v.path.replaceAll("'", "'\\''")}'`).join("\n"),
);
const output = path.join(evidence, "interface-test.mp4");
execFileSync(
  ffmpeg,
  [
    "-v",
    "error",
    "-f",
    "concat",
    "-safe",
    "0",
    "-i",
    list,
    "-c:v",
    "libx264",
    "-preset",
    "veryfast",
    "-crf",
    "27",
    "-vf",
    "scale=out_range=tv,format=yuv420p",
    "-color_range",
    "tv",
    "-pix_fmt",
    "yuv420p",
    "-movflags",
    "+faststart",
    "-y",
    output,
  ],
  { stdio: "inherit" },
);
writeFileSync(
  path.join(evidence, "interface-test.json"),
  JSON.stringify(
    {
      version: "0.8.0",
      recording: "interface-test.mp4",
      recording_audio: false,
      contexts_reset_between_tests: true,
      bytes: statSync(output).size,
      tests: videos.map(({ name, status }) => ({ name, status })),
      paid_requests: 0,
    },
    null,
    2,
  ),
);
console.log(
  JSON.stringify({
    evidence,
    recording: output,
    passed: tests.length,
    bytes: statSync(output).size,
  }),
);
