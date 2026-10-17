import { test, expect } from "@playwright/test";
import { readFileSync, mkdirSync, writeFileSync } from "node:fs";
import { resolve } from "node:path";
import { execFileSync } from "node:child_process";
import { createHash } from "node:crypto";

test("upload custom font, preview CJK, persist selection and export actual ASS font bundle", async ({ page, request }) => {
  const root=resolve('..'),data=process.env.FELINEMA_TEST_DATA;
  if(!data || !data.includes('imported-font-browser'))throw new Error('Use a dedicated imported-font-browser data directory');
  const evidence=resolve(process.env.FELINEMA_TEST_EVIDENCE || '../docs/demo/v7/imported-fonts/browser');mkdirSync(evidence,{recursive:true});
  const python=process.env.FELINEMA_TEST_PYTHON || resolve(root,'.venv/bin/python');
  const backdrop=resolve(evidence,'black-source.png');
  execFileSync(python,['-c','from PIL import Image;import sys;Image.new("RGB",(720,720),"black").save(sys.argv[1])',backdrop],{cwd:root});
  const headers={'X-Felinema':'1'};
  const imported=await request.post('/api/assets',{headers,multipart:{file:{name:'font-browser-source.png',mimeType:'image/png',buffer:readFileSync(backdrop)}}});
  expect(imported.ok(),await imported.text()).toBeTruthy();const source=(await imported.json()).assets[0];
  const config=await(await request.get('/api/defaults/general')).json();
  Object.assign(config,{format:'1:1',resolution:720,fps:24,clips:[{asset_id:source.id,start:0,end:1,speed:1}]});
  config.subtitles={...config.subtitles,enabled:true,animation:'none',bold:false,size:72,outline:0,shadow:0,cues:[]};
  await page.addInitScript(cfg=>{if(!localStorage.getItem('felinema-workspaces-v070'))localStorage.setItem('felinema-workspaces-v070',JSON.stringify({general:{config:cfg,name:'Imported font verification',dirty:true,revision:0}}));},config);
  await page.goto('/');
  await page.getByRole('button',{name:'Медиатека',exact:true}).click();
  let dialog=page.getByRole('dialog');
  const fontName=`browser-imported-serif-${Date.now()}.ttf`;
  const uploaded=page.waitForResponse(r=>r.url().endsWith('/api/assets')&&r.request().method()==='POST');
  await dialog.locator('input[type=file]').setInputFiles({name:fontName,mimeType:'font/ttf',buffer:readFileSync(resolve(root,'assets/fonts/DejaVuSerif.ttf'))});
  const upload=await uploaded;expect(upload.ok(),await upload.text()).toBeTruthy();const font=(await upload.json()).assets[0];
  await expect(dialog.getByText(fontName,{exact:true})).toBeVisible();
  await dialog.getByRole('button',{name:'Закрыть',exact:true}).click();
  await page.getByText('Субтитры',{exact:true}).click();
  await page.getByRole('button',{name:/Галерея субтитров/}).click();dialog=page.getByRole('dialog');
  if(!await dialog.getByLabel('Импортированный шрифт',{exact:true}).isVisible())await dialog.getByText('Оформление текста',{exact:true}).click();
  await dialog.getByLabel('Импортированный шрифт',{exact:true}).selectOption(font.id);
  await dialog.screenshot({path:resolve(evidence,'font-controls.png')});
  const previews:string[]=[];
  for(const [index,text] of ['猫回家','灯照路'].entries()){
    const response=page.waitForResponse(r=>r.url().endsWith('/api/subtitles/preview')&&r.request().postDataJSON()?.text===text);
    await dialog.getByLabel('Текст для проверки',{exact:true}).fill(text);
    const reply=await response;expect(reply.ok(),await reply.text()).toBeTruthy();const image=(await reply.json()).image;
    await expect(dialog.getByAltText('Фактический предпросмотр субтитров libass')).toHaveAttribute('src',image);
    const bytes=Buffer.from(image.split(',')[1],'base64');writeFileSync(resolve(evidence,`preview-${index}.png`),bytes);
    previews.push(createHash('sha256').update(bytes).digest('hex'));
  }
  expect(previews[0]).not.toBe(previews[1]);
  await dialog.getByRole('button',{name:'Видеопредпросмотр текущих настроек',exact:true}).click();
  const animated=dialog.getByLabel('Реальный анимированный образец субтитров',{exact:true});
  await expect(animated).toBeVisible({timeout:30_000});await animated.evaluate((video:HTMLVideoElement)=>{video.muted=true;return video.play();});
  await expect.poll(()=>animated.evaluate((video:HTMLVideoElement)=>video.currentTime)).toBeGreaterThan(.1);
  await dialog.screenshot({path:resolve(evidence,'font-gallery.png')});
  await dialog.getByRole('button',{name:'Применить стиль',exact:true}).click();
  const saved=await page.evaluate(()=>JSON.parse(localStorage.getItem('felinema-workspaces-v070')!).general.config);
  expect(saved.subtitles.font_asset).toBe(font.id);
  await page.reload();
  expect(await page.evaluate(()=>JSON.parse(localStorage.getItem('felinema-workspaces-v070')!).general.config.subtitles.font_asset)).toBe(font.id);
  const finalConfig={...saved,subtitles:{...saved.subtitles,cues:[{start:0,end:1,text:'猫回家',words:[]}]}};
  const queued=await request.post('/api/jobs',{headers,data:{mode:'general',kind:'export',config:finalConfig}});
  expect(queued.ok(),await queued.text()).toBeTruthy();const job=await queued.json();
  execFileSync(python,['-m','studio.worker','--data-dir',data,'--once'],{cwd:root,timeout:90_000});
  const completed=await(await request.get(`/api/jobs/${job.id}`)).json();expect(completed.status,completed.error).toBe('completed');
  const files=completed.result.files;expect(files).toContain('subtitle-fonts.zip');
  const report=await(await request.get(`/api/jobs/${job.id}/files/captions.json`)).json();
  expect(report.imported_font.source_sha256).toBe(font.hash);expect(report.cues[0].text).toBe('猫回家');
  const execution=await(await request.get(`/api/jobs/${job.id}/files/execution.json`)).json();expect(execution.cloud_requests).toBe(0);
  for(const name of ['output.mp4','captions.ass','captions.json','subtitle-fonts.zip','execution.json']){
    const file=await request.get(`/api/jobs/${job.id}/files/${name}`);expect(file.ok(),name).toBeTruthy();writeFileSync(resolve(evidence,name),await file.body());
  }
  execFileSync(python,['-c','from studio.media import verify_video;import sys;verify_video(__import__("pathlib").Path(sys.argv[1]))',resolve(evidence,'output.mp4')],{cwd:root});
  writeFileSync(resolve(evidence,'verification.json'),JSON.stringify({job:job.id,font_sha256:font.hash,previews,decoded:true,files,cloud_requests:execution.cloud_requests},null,2));
});
