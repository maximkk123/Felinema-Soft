import {test,expect} from "@playwright/test";
import {execFileSync} from "node:child_process";
import {copyFileSync,mkdirSync,readFileSync,writeFileSync} from "node:fs";
import {createHash} from "node:crypto";
import {resolve} from "node:path";

test("Measured rhythm preview, explicit apply, full voiced Story and cache-only replay",async({page,request})=>{
  test.setTimeout(180_000);
  const data=process.env.FELINEMA_STORY_EDITOR_DATA;
  test.skip(!data,"Requires an isolated real worker/API with FFmpeg and eSpeak.");
  const root=resolve(".."),headers={"X-Felinema":"1"};
  const evidence=resolve(root,"docs/demo/v7/reference-rhythm");mkdirSync(evidence,{recursive:true});
  const source=resolve(data!,"reference-markers.mp4");
  execFileSync("ffmpeg",["-v","error","-y","-f","lavfi","-i","color=red:s=96x64:r=24:d=0.5",
    "-f","lavfi","-i","color=blue:s=96x64:r=24:d=0.75","-f","lavfi","-i","color=green:s=96x64:r=24:d=0.5",
    "-f","lavfi","-i","sine=frequency=1234:duration=1.75",
    "-filter_complex","[0:v][1:v][2:v]concat=n=3:v=1:a=0[v]","-map","[v]","-map","3:a","-c:a","aac","-c:v","libx264","-threads","1","-pix_fmt","yuv420p",source]);
  const uploaded=await request.post("/api/assets",{headers,multipart:{file:{name:"reference-markers.mp4",mimeType:"video/mp4",buffer:readFileSync(source)}}});
  expect(uploaded.ok(),await uploaded.text()).toBeTruthy();const asset=(await uploaded.json()).assets[0];
  const analyzed=await request.post("/api/story/references/analyze",{headers,data:{asset_id:asset.id,expected_sha256:asset.hash,start_seconds:0,end_seconds:1.75,roles:["rhythm"],fields:["rhythm"],max_frames:4,motion_windows:0}});
  expect(analyzed.ok(),await analyzed.text()).toBeTruthy();const analysis=await analyzed.json();
  expect(analysis.measurements.shot_lengths_seconds).toEqual([.5,.75,.5]);
  const approved=await request.post("/api/story/references/profiles",{headers,data:{analysis_id:analysis.id,title:"Измеренный ритм",observations:analysis.observations}});
  expect(approved.ok(),await approved.text()).toBeTruthy();const profile=await approved.json();
  const defaults=await(await request.get("/api/story/demo")).json();
  const blocks=[{block_id:"harbor",text:"Мара зажгла фонарь у тихой гавани."},{block_id:"gate",text:"Ворота открылись, и путник вернулся домой."}];
  const config={...defaults,title:"Повтор измеренного ритма",script_text:blocks.map(b=>b.text).join("\n\n"),story_blocks:blocks,generation_count:2,
    animation_provider:"camera",animated_scene_count:0,output_resolution:"480p",orientation:"square",image_size_mode:"custom",image_width:320,image_height:320,thumbnail:false,max_video_budget_usd:0,
    reference_profiles:[{profile_id:profile.id,revision:profile.revision,digest:profile.digest,fields:["rhythm"],block_ids:[]}]};
  await page.addInitScript(value=>{if(!localStorage.getItem("felinema-workspaces-v070"))localStorage.setItem("felinema-workspaces-v070",JSON.stringify({story:{config:value,name:value.title,revision:0,dirty:false}}));},config);
  await page.goto("/");await page.getByRole("button",{name:"Story",exact:true}).click();
  const panel=page.locator("details").filter({has:page.locator("summary",{hasText:"Видеореференсы · анализ и профиль"})}).first();
  await panel.locator("summary").first().click();
  const editor=page.getByTestId("reference-execution-0");await expect(editor).toContainText("Повтор ритма внутри блока");
  await editor.getByLabel("Переход плана ритма 1",{exact:true}).selectOption("crossfade");
  await editor.getByLabel("Длительность перехода ритма 1, с",{exact:true}).fill("0.05");
  const previewResponse=page.waitForResponse(r=>r.url().endsWith("/api/story/references/execution-preview"));
  await editor.getByRole("button",{name:"Показать изменения ритма 1",exact:true}).click();
  const previewReply=await previewResponse;expect(previewReply.ok(),await previewReply.text()).toBeTruthy();const preview=await previewReply.json();
  await expect(editor).toContainText("повторённых планов");await expect(editor).toContainText("Не поддерживается");
  await expect(editor).toContainText("Переход: запрошено 0.05 с → 1 кадров");
  await editor.screenshot({path:resolve(evidence,"preview-rhythm-diff.png")});
  await editor.getByRole("button",{name:"Применить повтор ритма внутри блока 1",exact:true}).click();
  await expect.poll(async()=>page.evaluate(()=>JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).story.config.reference_profiles[0].execution?.accepted_mapping_digest)).toBe(preview.mappings[0].digest);
  await page.reload();await page.getByRole("button",{name:"Story",exact:true}).click();
  const saved=await page.evaluate(()=>JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).story.config);
  expect(saved.reference_profiles[0].execution.transition).toBe("crossfade");
  const work=()=>execFileSync(resolve(root,".venv/bin/python"),["-m","studio.worker","--data-dir",data!,"--once"],{cwd:root,timeout:100_000,env:process.env});
  const queuedResponse=page.waitForResponse(r=>r.url().endsWith("/api/story/run")&&r.request().method()==="POST");
  await page.getByRole("button",{name:"Создать Story бесплатно",exact:true}).click();
  const queue=await queuedResponse;expect(queue.ok(),await queue.text()).toBeTruthy();const job=await queue.json();work();
  const completed=await(await request.get(`/api/jobs/${job.id}`)).json();expect(completed.status,completed.error).toBe("completed");
  const scenes=completed.result.plan.scenes;expect(scenes.map((s:any)=>s.source_narration)).toEqual(blocks.map(b=>b.text));
  expect(scenes.every((s:any)=>s.reference_execution.plan.shots.length>1)).toBe(true);
  await expect(page.getByRole("button",{name:"Пересобрать из готовых материалов",exact:true})).toBeEnabled();
  const rebuiltResponse=page.waitForResponse(r=>r.url().endsWith(`/api/story/jobs/${job.id}/rebuild`)&&r.request().method()==="POST");
  await page.getByRole("button",{name:"Пересобрать из готовых материалов",exact:true}).click();
  const rebuiltReply=await rebuiltResponse;
  expect(rebuiltReply.ok(),await rebuiltReply.text()).toBeTruthy();const replay=await rebuiltReply.json();work();
  const rebuilt=await(await request.get(`/api/jobs/${replay.id}`)).json();expect(rebuilt.status,rebuilt.error).toBe("completed");
  expect(rebuilt.result.cache_hits.audio).toBe(2);expect(rebuilt.result.cache_hits.images).toBe(2);
  expect(rebuilt.result.plan.scenes.every((s:any)=>s.reference_execution.cached)).toBe(true);
  const sha=(path:string)=>createHash("sha256").update(readFileSync(path)).digest("hex");
  const pcm=sha(resolve(data!,"jobs",job.id,"narration.wav"));expect(sha(resolve(data!,"jobs",replay.id,"narration.wav"))).toBe(pcm);
  copyFileSync(resolve(data!,"jobs",replay.id,"output.mp4"),resolve(evidence,"crossfade-full-story.mp4"));
  copyFileSync(source,resolve(evidence,"reference-markers.mp4"));
  await page.locator("details").filter({has:page.locator("summary",{hasText:"Видеореференсы · анализ и профиль"})}).first().locator("summary").first().click();
  await page.getByTestId("reference-execution-0").scrollIntoViewIfNeeded();
  await page.screenshot({path:resolve(evidence,"saved-rhythm-controls.png"),fullPage:true});
  writeFileSync(resolve(evidence,"browser.json"),JSON.stringify({scope:"Actual measured marker reference, explicit repeat-within-block camera montage and authored crossfade; procedural images/eSpeak, not live neural I2V or artistic edit-copy acceptance",analysis,profile,preview,config:saved,job_id:job.id,replay_id:replay.id,scenes:rebuilt.result.plan.scenes,narration_sha256:pcm,output_sha256:sha(resolve(evidence,"crossfade-full-story.mp4"))},null,2));
});
