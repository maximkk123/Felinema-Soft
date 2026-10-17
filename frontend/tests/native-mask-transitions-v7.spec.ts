import { test, expect } from '@playwright/test';
import { readFileSync,mkdirSync,writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { execFileSync } from 'node:child_process';

test('authored mask saves and renders only after explicit source audio choice',async({page,request})=>{
 const root=resolve('..'), data=process.env.FELINEMA_TEST_DATA;
 if(!data?.includes('native-mask-browser'))throw new Error('Use an isolated native-mask-browser directory');
 const evidence=resolve(process.env.FELINEMA_TEST_EVIDENCE||'../docs/demo/v7/native-mask-transitions/browser');mkdirSync(evidence,{recursive:true});
 const python=process.env.FELINEMA_TEST_PYTHON||resolve(root,'.venv/bin/python');
 execFileSync(python,['-c',`from PIL import Image,ImageDraw
from pathlib import Path
import subprocess,sys
from studio.runtime import ffmpeg
p=Path(sys.argv[1]);m=Image.new('L',(640,360),220);ImageDraw.Draw(m).ellipse((180,40,460,320),fill=30);m.save(p/'mask.png')
for name,pattern in [('out','testsrc2=s=640x360:r=24:d=1'),('in','color=c=blue:s=640x360:r=24:d=1')]:
 subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-y','-f','lavfi','-i',pattern,'-f','lavfi','-i','sine=frequency=330:sample_rate=48000','-t','1','-c:v','libx264','-threads','2','-pix_fmt','yuv420p','-c:a','aac',str(p/(name+'.mp4'))],check=True)`,evidence],{cwd:root});
 const headers={'X-Felinema':'1'},assets=[];
 for(const name of ['out.mp4','in.mp4','mask.png']){
  const reply=await request.post('/api/assets',{headers,multipart:{file:{name,mimeType:name.endsWith('png')?'image/png':'video/mp4',buffer:readFileSync(resolve(evidence,name))}}});
  expect(reply.ok(),await reply.text()).toBeTruthy();assets.push((await reply.json()).assets[0]);
 }
 const config=await(await request.get('/api/defaults/general')).json();
 Object.assign(config,{format:'16:9',resolution:360,fps:24,normalize:false,clips:assets.slice(0,2).map(a=>({asset_id:a.id,start:0,end:1,speed:1})),music_id:assets[0].id,music_volume:.2});
 await page.addInitScript(cfg=>{if(!localStorage.getItem('felinema-workspaces-v070'))localStorage.setItem('felinema-workspaces-v070',JSON.stringify({general:{config:cfg,name:'Authored mask reveal',dirty:true,revision:0}}));},config);
 await page.goto('/');await page.getByText('Переходы и цвет',{exact:true}).click();
 await page.getByLabel('Переход',{exact:true}).selectOption('author_mask');
 await page.getByLabel('PNG-маска перехода',{exact:true}).selectOption(assets[2].id);
 await page.getByLabel('Кривая раскрытия',{exact:true}).selectOption('smoothstep');
 await page.getByLabel('Мягкость раскрытия',{exact:true}).fill('.3');
 const savedResponse=page.waitForResponse(r=>r.url().endsWith('/api/projects')&&r.request().method()==='POST');
 await page.getByRole('button',{name:'Сохранить',exact:true}).click();const saved=await savedResponse;expect(saved.ok(),await saved.text()).toBeTruthy();const project=await saved.json();
 await page.reload();await page.getByText('Переходы и цвет',{exact:true}).click();
 await expect(page.getByLabel('Переход',{exact:true})).toHaveValue('author_mask');
 await expect(page.getByLabel('Кривая раскрытия',{exact:true})).toHaveValue('smoothstep');
 await expect(page.getByLabel('Мягкость раскрытия',{exact:true})).toHaveValue('0.3');
 async function run(){
  const queued=page.waitForResponse(r=>r.url().endsWith('/api/jobs')&&r.request().method()==='POST');
  await page.getByRole('button',{name:'Экспортировать видео',exact:true}).click();const reply=await queued;
  expect(reply.ok(),await reply.text()).toBeTruthy();const job=await reply.json();
  execFileSync(python,['-m','studio.worker','--data-dir',data!,'--once'],{cwd:root,timeout:90_000});
  return (await request.get(`/api/jobs/${job.id}`)).json();
 }
 const blocked=await run();expect(blocked.status).toBe('failed');expect(blocked.error).toContain('ненулевой исходный звук');
 expect((await(await request.get(`/api/projects/${project.id}`)).json()).config.source_volume).toBe(1);
 await page.getByText('Звук',{exact:true}).click();
 await page.getByLabel(/^Звук исходника/).press('Home');
 await expect(page.getByLabel(/^Звук исходника/)).toHaveValue('0');
 const update=page.waitForResponse(r=>r.url().endsWith(`/api/projects/${project.id}`)&&r.request().method()==='PUT');
 await page.getByRole('button',{name:'Сохранить',exact:true}).click();expect((await update).ok()).toBeTruthy();
 const complete=await run();expect(complete.status,complete.error).toBe('completed');
 for(const file of ['output.mp4','mask-transitions.json','verification.json','execution.json']){
  const reply=await request.get(`/api/jobs/${complete.id}/files/${file}`);expect(reply.ok()).toBeTruthy();writeFileSync(resolve(evidence,file),await reply.body());
 }
 const report=JSON.parse(readFileSync(resolve(evidence,'mask-transitions.json'),'utf8'));
 expect(report.source_sha256).toBe(assets[2].hash);
 expect(report.boundaries[0].windows.every((w:any)=>w.audio_guard==='explicit_source_audio_disabled')).toBeTruthy();
 expect(complete.result.verification.actual_seconds).toBeCloseTo(1.75,2);
 execFileSync(python,['-c','from pathlib import Path;from studio.media import verify_video;import sys;verify_video(Path(sys.argv[1]))',resolve(evidence,'output.mp4')],{cwd:root});
 await page.screenshot({path:resolve(evidence,'controls.png'),fullPage:true});
 writeFileSync(resolve(evidence,'browser-verification.json'),JSON.stringify({project:project.id,blocked_job:blocked.id,completed_job:complete.id,blocked_reason:blocked.error,explicit_source_volume:0,full_decode:true},null,2));
});
