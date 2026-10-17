import {test,expect} from '@playwright/test';
import {existsSync,mkdirSync,readFileSync,writeFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {execFileSync} from 'node:child_process';

test('independent subtitle tracks persist, render and download through the real API',async({page,request})=>{
  test.setTimeout(180_000);
  const data=process.env.FELINEMA_SUBTITLE_DELIVERY_DATA;
  test.skip(!data,'Requires an isolated real API data directory and local eSpeak/FFmpeg worker.');
  const root=resolve('..');
  const config=JSON.parse(readFileSync(resolve(root,'docs/demo/v7/content-languages/config.json'),'utf8'));
  config.subtitle_delivery=null;config.subtitles=false;
  await page.addInitScript(value=>{if(!localStorage.getItem('felinema-workspaces-v070'))localStorage.setItem('felinema-workspaces-v070',JSON.stringify({story:{config:value,name:value.title,revision:0,dirty:false}}));},config);
  await page.goto('/');await page.getByRole('button',{name:'Story',exact:true}).click();
  const open=async()=>{
    await page.getByText('Озвучка и субтитры',{exact:true}).click();
    await page.getByText('Языки сценария, речи, субтитров и оформления',{exact:true}).click();
    await page.getByText('Дорожки и экспорт субтитров',{exact:true}).click();
  };
  await open();
  await page.getByLabel('Независимые дорожки субтитров',{exact:true}).check();
  for(const label of ['Текст озвучки до словаря произношения','Выбранные субтитры / перевод']) {
    await page.getByLabel(`${label}: в MP4`,{exact:true}).check();
    for(const format of ['SRT','VTT','ASS'])await page.getByLabel(`${label}: ${format}`,{exact:true}).check();
  }
  await page.getByLabel('Дорожка MP4 по умолчанию',{exact:true}).selectOption('display');
  const saved=await page.evaluate(()=>JSON.parse(localStorage.getItem('felinema-workspaces-v070')!).story.config);
  expect(saved.translations).toEqual(config.translations);expect(saved.script_text).toBe(config.script_text);
  await page.reload();await page.getByRole('button',{name:'Story',exact:true}).click();await open();
  await expect(page.getByLabel('Независимые дорожки субтитров',{exact:true})).toBeChecked();
  await expect(page.getByLabel('Дорожка MP4 по умолчанию',{exact:true})).toHaveValue('display');
  await expect(page.getByLabel('Текст озвучки до словаря произношения: VTT',{exact:true})).toBeChecked();
  const queuedResponse=page.waitForResponse(r=>r.url().endsWith('/api/story/run') && r.request().method()==='POST');
  await page.getByRole('button',{name:'Создать Story бесплатно',exact:true}).click();
  const response=await queuedResponse;expect(response.ok(),await response.text()).toBeTruthy();const queued=await response.json();
  const virtualenv=resolve(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
  const python=process.env.FELINEMA_PYTHON || (existsSync(virtualenv)?virtualenv:process.platform==='win32'?'python':'python3');
  execFileSync(python,['-m','studio.worker','--data-dir',data!,'--once'],{cwd:root,env:process.env,timeout:100_000});
  const job=await(await request.get(`/api/jobs/${queued.id}`)).json();expect(job.status,job.error).toBe('completed');
  const manifest=await(await request.get(`/api/jobs/${job.id}/files/subtitle-delivery.json`)).json();
  expect(manifest.tracks.map((track:any)=>track.locale)).toEqual(['en-US','ar']);
  expect(manifest.embedded_verification.every((track:any)=>track.literal_utf8_text_match)).toBe(true);
  expect(job.result.paid_api_calls).toBe(0);
  await expect(page.locator(`[data-story-job-id="${job.id}"]`)).toHaveAttribute('data-story-job-status','completed');
  for(const track of manifest.tracks)for(const file of track.files) {
    const link=page.getByRole('link',{name:file.name,exact:true}).first();await expect(link).toBeVisible();
    const href=await link.getAttribute('href');expect(href).toBe(`/api/jobs/${job.id}/files/${file.name}`);
    const download=await request.get(href!);expect(download.ok()).toBeTruthy();
    const text=await download.text();expect(text.length).toBeGreaterThan(20);
    if(file.name.endsWith('.srt') || file.name.endsWith('.vtt'))for(const cue of track.source_cues)expect(text).toContain(cue.text);
  }
  const video=page.locator(`.video-preview video[src*="${job.id}"]`).first();
  await video.evaluate(async(element:HTMLVideoElement)=>{element.muted=true;await element.play();});
  await expect.poll(async()=>video.evaluate((element:HTMLVideoElement)=>element.currentTime)).toBeGreaterThan(.15);
  await video.evaluate((element:HTMLVideoElement)=>element.pause());
  const folder=resolve(process.env.FELINEMA_SUBTITLE_DELIVERY_EVIDENCE || '../docs/demo/v7/subtitle-delivery');mkdirSync(folder,{recursive:true});
  await page.screenshot({path:resolve(folder,'ui.png'),fullPage:true});
  writeFileSync(resolve(folder,'browser-evidence.json'),JSON.stringify({real_api:true,job_id:job.id,config:job.config.subtitle_delivery,
    selection_and_reload:true,all_selected_downloads_checked:true,real_playback:true,manifest,
    paid_provider_calls:job.result.paid_api_calls,published:false},null,2));
});

test('channel delivery choices persist independently of the voice and translation settings',async({page,request})=>{
  test.skip(!process.env.FELINEMA_SUBTITLE_DELIVERY_DATA,'Requires isolated real API data directory.');
  const original=await(await request.get('/api/autotube/config')).json();
  const config=structuredClone(original);
  const sample=JSON.parse(readFileSync(resolve('../docs/demo/v7/content-languages/config.json'),'utf8'));
  config.channels[0].production={...config.production,...config.channels[0].production,format:'story',story:sample};
  const headers={'X-Felinema':'1'};
  try {
    const seeded=await request.put('/api/autotube/config',{headers,data:{config}});expect(seeded.ok(),await seeded.text()).toBeTruthy();
    await page.goto('/');await page.getByRole('button',{name:'AutoTube',exact:true}).click();
    await page.getByRole('tab',{name:'Каналы и календарь',exact:true}).click();
    await page.getByRole('button',{name:'Стиль',exact:true}).click();
    await page.getByText('Дорожки и экспорт субтитров',{exact:true}).click();
    await page.getByLabel('Независимые дорожки субтитров',{exact:true}).check();
    await page.getByLabel('Текст озвучки до словаря произношения: в MP4',{exact:true}).check();
    await page.getByLabel('Дорожка MP4 по умолчанию',{exact:true}).selectOption('spoken');
    const saving=page.waitForResponse(r=>r.url().endsWith('/api/autotube/config') && r.request().method()==='PUT');
    await page.getByRole('button',{name:'Сохранить канал',exact:true}).click();
    const response=await saving;expect(response.ok(),await response.text()).toBeTruthy();
    const current=await(await request.get('/api/autotube/config')).json();
    const story=current.channels.find((row:any)=>row.id===config.channels[0].id).production.story;
    expect(story.subtitle_delivery.spoken.embed).toBe(true);expect(story.subtitle_delivery.default_track).toBe('spoken');
    expect(story.translations).toEqual(sample.translations);expect(story.voice).toBe(sample.voice);
    await page.reload();await page.getByRole('button',{name:'AutoTube',exact:true}).click();
    await page.getByRole('tab',{name:'Каналы и календарь',exact:true}).click();await page.getByRole('button',{name:'Стиль',exact:true}).click();
    await page.getByText('Дорожки и экспорт субтитров',{exact:true}).click();
    await expect(page.getByLabel('Дорожка MP4 по умолчанию',{exact:true})).toHaveValue('spoken');
    const folder=resolve(process.env.FELINEMA_SUBTITLE_DELIVERY_EVIDENCE || '../docs/demo/v7/subtitle-delivery');mkdirSync(folder,{recursive:true});
    writeFileSync(resolve(folder,'channel-browser-evidence.json'),JSON.stringify({real_api:true,channel_id:config.channels[0].id,
      saved_and_reloaded:true,delivery:story.subtitle_delivery,voice_preserved:story.voice===sample.voice,
      translations_preserved:JSON.stringify(story.translations)===JSON.stringify(sample.translations),published:false},null,2));
  } finally {
    const restored=await request.put('/api/autotube/config',{headers,data:{config:original}});expect(restored.ok(),await restored.text()).toBeTruthy();
  }
});
