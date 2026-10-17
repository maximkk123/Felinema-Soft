import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { mkdirSync, copyFileSync, readFileSync, writeFileSync } from "node:fs";
import { createHash } from "node:crypto";
import { resolve } from "node:path";

for (const parent of ["faceless", "autotube"]) {
  test(`${parent}: saved scene cards survive reload and rebuild locally without changing the episode`, async ({ page, request }) => {
    test.setTimeout(180_000);
    const data = process.env.FELINEMA_STORY_EDITOR_DATA;
    test.skip(!data, "Needs an isolated real API, local TTS and FFmpeg.");
    const root = resolve(".."); const headers = { "X-Felinema": "1" };
    const work = () => execFileSync(resolve(root, ".venv/bin/python"), ["-m", "studio.worker", "--data-dir", data!, "--once"], { cwd:root, timeout:100_000, env:process.env });
    const demo = await (await request.get("/api/story/demo")).json();
    const blocks = [{ block_id:"harbor", text:"Кот увидел маяк у гавани.", heading:"Гавань", visual_prompt:"A cat sees a lighthouse" },
      { block_id:"home", text:"Вечером кот вернулся домой.", heading:"Домой", visual_prompt:"A cat returns home" }];
    const story = { ...demo, title:`Вложенная пересборка ${parent}`, script_text:blocks.map(b=>b.text).join("\n\n"), story_blocks:blocks,
      generation_count:2, animated_scene_count:2, image_size_mode:"custom",image_width:320,image_height:320,
      output_resolution:"480p",orientation:"square",thumbnail:false,max_video_budget_usd:0,seed:227 };
    let workspace: any;
    let created: any;
    if (parent === "faceless") {
      workspace = await (await request.get("/api/defaults/faceless")).json();
      workspace.faceless = { ...workspace.faceless, source_mode:"generated", story_config:story };
      const response = await request.post("/api/jobs",{ headers,data:{ mode:"faceless",config:workspace,kind:"automatic" }});
      expect(response.ok(),await response.text()).toBeTruthy(); created = await response.json();
    } else {
      workspace = await (await request.get("/api/autotube/config")).json();
      workspace.production = { ...workspace.production, format:"story", story };
      const response = await request.post("/api/autotube/demo",{ headers,data:{config:story} });
      expect(response.ok(),await response.text()).toBeTruthy(); created = await response.json();
    }
    work();
    const baseline = await (await request.get(`/api/jobs/${created.id}`)).json();
    expect(baseline.status,baseline.error).toBe("completed");
    const before = await (await request.get(`/api/story/jobs/${baseline.id}/scenes`)).json();
    expect(before.scenes).toHaveLength(2);
    const episodeBefore = parent === "autotube" ? (await (await request.get("/api/autotube/status")).json()).jobs.find((item:any)=>item.job_id===baseline.id) : null;
    await page.addInitScript(({parent,workspace}) => {
      if (!localStorage.getItem("felinema-workspaces-v070")) localStorage.setItem("felinema-workspaces-v070", JSON.stringify({ [parent]:{config:workspace,name:"Nested verified",revision:0,dirty:false} }));
    }, { parent, workspace });
    await page.goto("/");
    await page.getByRole("button",{name:parent === "faceless" ? "Faceless" : "AutoTube",exact:true}).click();
    if (parent === "autotube") {
      await page.getByRole("tab",{name:"Производство",exact:true}).click();
      await page.getByLabel("Результат AutoTube для редактирования сцен",{exact:true}).selectOption(baseline.id);
      await page.getByRole("button",{name:"Взять настройки выбранного задания",exact:true}).click();
    }
    await page.getByText("Сюжетные блоки и ручная раскадровка",{exact:true}).click();
    await expect(page.locator(`[data-story-job-id="${baseline.id}"]`)).toHaveAttribute("data-story-job-status","completed");
    await page.getByRole("button",{name:"Взять сцены результата для редактирования",exact:true}).click();
    await expect(page.getByRole("img",{name:"Исходная картинка: Гавань",exact:true})).toBeVisible();
    await page.getByText("Озвучка и субтитры",{exact:true}).click();
    // An actual late captions response must not roll back settings edited while it loads.
    let releaseCaptions!: () => void;
    const captionsGate = new Promise<void>(resolve => { releaseCaptions = resolve; });
    const captionsUrl = `**/api/story/jobs/${baseline.id}/captions`;
    await page.route(captionsUrl, async route => {
      const response = await route.fetch();
      await captionsGate;
      await route.fulfill({ response });
    });
    const captionsLoaded = page.waitForResponse(response => response.url().endsWith(`/story/jobs/${baseline.id}/captions`));
    await page.getByRole("button",{name:"Загрузить реплики Story из результата",exact:true}).click();
    await page.getByLabel("Качество экспорта",{exact:true}).selectOption("720p");
    releaseCaptions(); await captionsLoaded;
    await expect.poll(() => page.evaluate(parent => {
      const value = JSON.parse(localStorage.getItem("felinema-workspaces-v070")!)[parent].config;
      return (parent === "autotube" ? value.production.story : value.faceless.story_config).subtitle_cues?.length || 0;
    }, parent)).toBeGreaterThan(0);
    await expect(page.getByLabel("Качество экспорта",{exact:true})).toHaveValue("720p");
    await page.unroute(captionsUrl);
    const forbiddenRequests: string[] = [];
    page.on("request", req => { if(req.method()==="POST" && /\/autotube\/story\/start$/.test(req.url())) forbiddenRequests.push(req.url()); });
    const rebuiltResponse = page.waitForResponse(response => response.url().endsWith(`/api/story/jobs/${baseline.id}/rebuild`) && response.request().method()==="POST");
    await page.getByRole("button",{name:"Пересобрать из готовых материалов",exact:true}).click();
    const response = await rebuiltResponse;
    expect(response.ok(),await response.text()).toBeTruthy();
    const queued = await response.json(); work();
    const rebuilt = await (await request.get(`/api/jobs/${queued.id}`)).json();
    expect(rebuilt.status,rebuilt.error).toBe("completed");
    expect(rebuilt.mode).toBe(parent === "faceless" ? "faceless" : "story");
    expect(rebuilt.execution_context.publish_policy).toBe("never");
    expect(rebuilt.execution_context.story_rebuild_source_job_id).toBe(baseline.id);
    expect(rebuilt.result.cache_hits).toEqual({audio:2,images:2,motion:2});
    expect(rebuilt.result.paid_api_calls).toBe(0);
    expect(rebuilt.result.outputs[0].width).toBe(720);
    const after = await (await request.get(`/api/story/jobs/${rebuilt.id}/scenes`)).json();
    const hashes = (cards:any) => cards.scenes.map((s:any)=>[s.voice.sha256,s.image.sha256,s.clips[0].sha256]);
    expect(hashes(after)).toEqual(hashes(before));
    const verification = await (await request.get(`/api/jobs/${rebuilt.id}/files/verification.json`)).json();
    expect(verification.decoded).toBe(true); expect(verification.caption_words_match).toBe(true);
    expect(forbiddenRequests).toEqual([]);
    const episodeAfter = parent === "autotube" ? (await (await request.get("/api/autotube/status")).json()).jobs.find((item:any)=>item.id===episodeBefore.id) : null;
    if (episodeAfter) expect(episodeAfter.job_id).toBe(baseline.id);
    await expect(page.locator(`[data-story-job-id="${rebuilt.id}"]`)).toHaveAttribute("data-story-job-status","completed");
    await page.reload();
    await page.getByRole("button",{name:parent === "faceless" ? "Faceless" : "AutoTube",exact:true}).click();
    if (parent === "autotube") {
      await page.getByRole("tab",{name:"Производство",exact:true}).click();
      await expect(page.getByLabel("Результат AutoTube для редактирования сцен",{exact:true})).toHaveValue(rebuilt.id);
    }
    await page.getByText("Сюжетные блоки и ручная раскадровка",{exact:true}).click();
    await expect(page.locator(`[data-story-job-id="${rebuilt.id}"]`)).toHaveAttribute("data-story-job-status","completed");
    await expect(page.getByRole("img",{name:"Исходная картинка: Гавань",exact:true})).toBeVisible();
    const evidence = resolve(process.env.FELINEMA_NESTED_EVIDENCE_DIR || resolve(root,"docs/requirements/evidence/a1-nested-story")); mkdirSync(evidence,{recursive:true});
    await page.getByRole("img",{name:"Исходная картинка: Гавань",exact:true}).scrollIntoViewIfNeeded();
    await page.screenshot({path:resolve(evidence,`${parent}.png`),fullPage:true});
    const output = resolve(data!,"jobs",rebuilt.id,"output.mp4"); copyFileSync(output,resolve(evidence,`${parent}-720p.mp4`));
    writeFileSync(resolve(evidence,`${parent}.json`),JSON.stringify({scope:"Real browser/API/worker with procedural local images/motion and local Russian TTS; no live paid/AI quality acceptance",api_cost_usd:0,source_job:baseline.id,rebuilt_job:rebuilt.id,before,after,execution_context:rebuilt.execution_context,verification,cache_hits:rebuilt.result.cache_hits,episodeBefore,episodeAfter,forbiddenRequests,output_sha256:createHash("sha256").update(readFileSync(output)).digest("hex")},null,2));
  });
}
