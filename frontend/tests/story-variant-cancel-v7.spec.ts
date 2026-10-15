import { expect, test } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { resolve } from "node:path";

test("variant UI cancellation reaches real backend before delayed generation and recovery stays local", async ({ page, request }) => {
  const data = process.env.FELINEMA_VARIANT_TEST_DATA;
  test.skip(!data, "Requires an isolated local API data directory for an actual saved PNG scene fixture.");
  const root = resolve("..");
  // An actual PNG scene card fixture; it deliberately makes no video-readiness claim.
  const seeded = JSON.parse(execFileSync(resolve(root, ".venv/bin/python"), ["-c", `
import hashlib,json,sys,uuid
from PIL import Image
from autotube.models import StoryConfig
from studio.paths import data_root
from studio.store import Store
from studio.runtime import atomic_json
d=data_root(sys.argv[1]);s=Store(d)
block={'block_id':'cancel-block','text':'A light glows near the harbor.','heading':'Cancel fixture','visual_prompt':'A light near a harbor.','motion_prompt':'Gentle wind.'}
c=StoryConfig(script_text=block['text'],story_blocks=[block],generation_count=1,image_provider='demo',animation_provider='camera',paid_generation_approved=False,max_video_budget_usd=0)
j=s.enqueue({'mode':'story','kind':'automatic','config':c.model_dump()})
image=d/'assets'/('cancel-ui-'+uuid.uuid4().hex+'.png');Image.new('RGB',(128,128),'#607a96').save(image)
r=d/'jobs'/j['id'];r.mkdir()
atomic_json(r/'blocks.json',{'scenes':[{'id':'scene-001','block_id':block['block_id'],'narration':block['text'],'heading':block['heading'],'visual_prompt':block['visual_prompt'],'motion_prompt':block['motion_prompt'],'duration':2,'status':'rendered','image':{'path':str(image),'sha256':hashlib.sha256(image.read_bytes()).hexdigest(),'cache_key':'ui-cancel-source'},'voice':{},'clips':[]}]})
s.finish_job(j['id'],'completed',result={'fixture':'Actual saved PNG scene; no video generated in this UI control test'})
print(json.dumps({'job_id':j['id'],'config':c.model_dump(mode='json')}))
`, data!], { cwd: root, encoding: "utf8" }));
  await page.addInitScript(config => localStorage.setItem("felinema-workspaces-v070", JSON.stringify({ story: { config, name: "Variant cancel fixture", revision: 0, dirty: false } })), seeded.config);
  let forward!: () => void;
  const gate = new Promise<void>(resolve => { forward = resolve; });
  await page.route(/\/image-variants$/, async route => {
    if (route.request().method() === "POST") await gate;
    await route.continue();
  });
  await page.goto("/");
  await page.getByRole("button", { name: "Story", exact: true }).click();
  await page.getByText("Сюжетные блоки и ручная раскадровка", { exact: true }).click();
  await page.getByText("Варианты картинки: Cancel fixture", { exact: true }).click();
  const started = page.waitForRequest(value => value.url().endsWith("/image-variants") && value.method() === "POST");
  const finished = page.waitForResponse(value => value.url().endsWith("/image-variants") && value.request().method() === "POST");
  await page.getByRole("button", { name: "Создать варианты этой сцены", exact: true }).click();
  const batch = (await started).postDataJSON();
  const cancelled = page.waitForResponse(value => value.url().endsWith(`/${batch.batch_id}/cancel`));
  await page.getByRole("button", { name: "Остановить оставшиеся варианты", exact: true }).click();
  const marker = await (await cancelled).json();
  expect(marker.cancel_requested).toBe(true);
  expect(marker.provider_cancel_sent).toBe(false);
  await expect(page.getByRole("status")).toContainText("может быть оплачен");
  forward();
  const result = await (await finished).json();
  expect(result.status).toBe("cancelled");
  expect(result.count).toBe(2);
  expect(result.variants).toEqual([]);
  await expect(page.getByText("Оставшиеся варианты остановлены; принятый запрос может быть оплачен", { exact: false })).toBeVisible();
  const recovered = page.waitForResponse(value => value.url().endsWith(`/${batch.batch_id}/recover`));
  await page.getByRole("button", { name: "Восстановить только сохранённые варианты", exact: true }).click();
  expect((await (await recovered).json()).status).toBe("cancelled");
  const report = await (await request.get(`/api/story/jobs/${seeded.job_id}/scenes/cancel-block/image-variants`)).json();
  expect(report.batches[0].variants).toEqual([]);
});
