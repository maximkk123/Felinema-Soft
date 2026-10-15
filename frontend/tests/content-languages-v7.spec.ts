import { test, expect } from "@playwright/test";
import { execFileSync } from "node:child_process";
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";
import { resolve } from "node:path";
import { randomUUID } from "node:crypto";

test("four independent Story languages preserve the original through real playback and reload", async ({page,request}) => {
  test.setTimeout(180_000);
  const data=process.env.FELINEMA_LANGUAGE_DATA;
  test.skip(!data,"Requires isolated real API and local eSpeak/FFmpeg worker.");
  const root=resolve(".."), config=JSON.parse(readFileSync(resolve(root,"docs/demo/v7/content-languages/config.json"),"utf8"));
  const original=config.script_text, translations=config.translations;
  const initial={...config,language_profile:{},translations:{},seed:478};
  await page.addInitScript(value=>{if(!localStorage.getItem("felinema-workspaces-v070"))localStorage.setItem("felinema-workspaces-v070",JSON.stringify({story:{config:value,name:value.title,revision:0,dirty:false}}));},initial);
  await page.goto("/");
  await page.getByRole("button",{name:"Story",exact:true}).click();
  await page.getByText("Озвучка и субтитры",{exact:true}).click();
  await page.getByText("Языки сценария, речи, субтитров и оформления",{exact:true}).click();
  await page.getByLabel("Язык исходного сценария",{exact:true}).selectOption("ru");
  await page.getByLabel("Язык и локаль озвучки",{exact:true}).selectOption("en-US");
  await page.getByLabel("Язык субтитров",{exact:true}).selectOption("ar");
  await page.getByLabel("Язык оформления выпуска",{exact:true}).selectOption("de");
  await page.getByText("Варианты перевода озвучки",{exact:true}).click();
  for(const segment of translations.narration.segments)await page.getByLabel(`Перевод озвучки · ${segment.source_id}`,{exact:true}).fill(segment.text);
  for(const [role,label] of [["subtitles","субтитров"],["packaging","оформления"]]) {
    await page.getByText(`Варианты перевода ${label}`,{exact:true}).click();
    await page.getByText(`JSON вариантов ${label}`,{exact:true}).click();
    await page.getByLabel(`JSON перевода ${label}`,{exact:true}).fill(JSON.stringify(translations[role].segments));
    await page.getByRole("button",{name:`Применить JSON перевода ${label}`,exact:true}).click();
  }
  await expect.poll(async()=>page.evaluate(()=>JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).story.config.language_profile)).toEqual(config.language_profile);
  const before=await page.evaluate(()=>JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).story.config);
  expect(before.language).toBe("ru");expect(before.script_text).toBe(original);expect(before.voice).toBe("en-us");
  const queuedResponse=page.waitForResponse(r=>r.url().endsWith("/api/story/run") && r.request().method()==="POST");
  await page.getByRole("button",{name:"Создать Story бесплатно",exact:true}).click();
  const response=await queuedResponse;expect(response.ok(),await response.text()).toBeTruthy();const queued=await response.json();
  execFileSync(resolve(root,".venv/bin/python"),["-m","studio.worker","--data-dir",data!,"--once"],{cwd:root,timeout:100_000,env:process.env});
  const job=await(await request.get(`/api/jobs/${queued.id}`)).json();expect(job.status,job.error).toBe("completed");
  const get=async(name:string)=>(await request.get(`/api/jobs/${job.id}/files/${name}.json`)).json();
  const [captions,spoken,metadata,narration,verification]=await Promise.all([get("captions"),get("spoken-cues"),get("metadata"),get("narration-translation"),get("verification")]);
  expect(metadata.language).toBe("de");expect(metadata.audio_language).toBe("en-US");expect(metadata.title).toBe("Das Licht des Leuchtturms");
  expect(captions.cues.map((c:any)=>c.text)).toEqual(translations.subtitles.segments.map((c:any)=>c.text));
  expect(captions.cues.map((c:any)=>[c.start,c.end])).toEqual(spoken.cues.map((c:any)=>[c.start,c.end]));
  expect(captions.cues.every((c:any)=>c.words.length===0)).toBe(true);
  expect(narration.original_text).toBe(original);expect(narration.spoken_text).toBe(translations.narration.segments.map((c:any)=>c.text).join("\n\n"));
  expect(job.result.paid_api_calls).toBe(0);expect(verification.decoded).toBe(true);
  await expect(page.locator(`[data-story-job-id="${job.id}"]`)).toHaveAttribute("data-story-job-status","completed");
  const video=page.locator(`.video-preview video[src*="${job.id}"]`).first();
  await expect(video).toBeVisible();
  await video.evaluate(async(v:HTMLVideoElement)=>{v.muted=true;await v.play();});
  await expect.poll(async()=>video.evaluate((v:HTMLVideoElement)=>v.currentTime)).toBeGreaterThan(.15);
  await video.evaluate((v:HTMLVideoElement)=>v.pause());
  await page.getByRole("button",{name:"Загрузить исходные сегменты субтитров",exact:true}).click();
  await expect(page.getByLabel("Перевод субтитров · cue-000001",{exact:true})).toHaveValue(translations.subtitles.segments[0].text);
  await page.reload();await page.getByRole("button",{name:"Story",exact:true}).click();
  await page.getByText("Озвучка и субтитры",{exact:true}).click();
  await page.getByText("Языки сценария, речи, субтитров и оформления",{exact:true}).click();
  await expect(page.getByLabel("Язык и локаль озвучки",{exact:true})).toHaveValue("en-US");
  await expect(page.getByLabel("Язык субтитров",{exact:true})).toHaveValue("ar");
  await expect(page.getByLabel("Язык оформления выпуска",{exact:true})).toHaveValue("de");
  const after=await page.evaluate(()=>JSON.parse(localStorage.getItem("felinema-workspaces-v070")!).story.config);
  expect(after.script_text).toBe(original);expect(after.translations).toEqual(before.translations);
  const docs=resolve(root,"docs/demo/v7/content-languages");mkdirSync(docs,{recursive:true});
  await page.screenshot({path:resolve(docs,"ui.png"),fullPage:true});
  writeFileSync(resolve(docs,"browser-evidence.json"),JSON.stringify({job_id:job.id,profile:after.language_profile,source_preserved:after.script_text===original,playback:true,provider_requests:0,metadata,verification,narration,captions,spoken},null,2));
});

test("channel default language profile persists without rewriting source language or episode overrides",async({page,request})=>{
  const config=await(await request.get("/api/autotube/config")).json();
  const originalConfig=structuredClone(config);
  try {
  const sample=JSON.parse(readFileSync(resolve("../docs/demo/v7/content-languages/config.json"),"utf8"));
  const channel={...config.channels[0],id:`lang-${randomUUID()}`,name:"Языки проверяемого канала",language:"ru",language_profile:{},production:{...config.production,format:"story",story:{...sample,language_profile:{subtitle_language:"fr"}}}};
  // Keep every stable channel ID: removing one deliberately retires its history.
  config.channels=[channel,...originalConfig.channels];
  config.scheduler={...config.scheduler,active_channel_ids:[]};
  await page.addInitScript(value=>{if(!localStorage.getItem("felinema-workspaces-v070"))localStorage.setItem("felinema-workspaces-v070",JSON.stringify({autotube:{config:value,name:"Language channel",revision:0,dirty:false}}));},config);
  await page.goto("/");await page.getByRole("button",{name:"AutoTube",exact:true}).click();
  await page.getByRole("tab",{name:"Каналы и календарь",exact:true}).click();
  await page.getByRole("button",{name:"Стиль",exact:true}).click();
  for(const[label,language]of[["Язык исходного сценария","ru"],["Язык и локаль озвучки","en-US"],["Язык субтитров","ar"],["Язык оформления выпуска","de"]])await page.getByLabel(label,{exact:true}).selectOption(language);
  await expect(page.getByLabel("Язык голоса формата",{exact:true})).toHaveValue("en-US");
  const saving=page.waitForResponse(r=>r.url().endsWith("/api/autotube/config") && r.request().method()==="PUT");
  await page.getByRole("button",{name:"Сохранить канал",exact:true}).click();
  const saveResponse=await saving;expect(saveResponse.ok(),await saveResponse.text()).toBeTruthy();
  await expect(page.getByRole("button",{name:"Сохранить канал",exact:true})).toHaveText("Сохранено");
  const persisted=await(await request.get("/api/autotube/config")).json();
  const saved=persisted.channels.find((row:any)=>row.id===channel.id);
  expect(persisted.channels.filter((row:any)=>row.id!==channel.id)).toEqual(originalConfig.channels);
  expect(saved.language).toBe("ru");expect(saved.language_profile).toEqual(sample.language_profile);
  expect(saved.production.story.language_profile.subtitle_language).toBe("fr");
  expect(saved.production.story.script_text).toBe(sample.script_text);
  await page.reload();await page.getByRole("button",{name:"AutoTube",exact:true}).click();
  await page.getByRole("tab",{name:"Каналы и календарь",exact:true}).click();
  await page.getByRole("button",{name:"Стиль",exact:true}).click();
  await expect(page.getByLabel("Язык и локаль озвучки",{exact:true})).toHaveValue("en-US");
  await expect(page.getByLabel("Язык субтитров",{exact:true})).toHaveValue("ar");
  } finally {
    const restored=await request.put("/api/autotube/config",{headers:{"X-Felinema":"1"},data:{config:originalConfig}});
    expect(restored.ok(),await restored.text()).toBeTruthy();
  }
});
