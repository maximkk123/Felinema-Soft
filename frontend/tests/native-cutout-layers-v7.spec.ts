import { test, expect } from '@playwright/test';
import { readFileSync, mkdirSync, writeFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { execFileSync } from 'node:child_process';

test('author PNG keyed foreground layer saves, reloads, exports and reuses source cache', async ({page,request}) => {
  const root=resolve('..'),data=process.env.FELINEMA_TEST_DATA;
  if(!data || !data.includes('native-cutout-browser'))throw new Error('Use isolated native-cutout-browser data');
  const evidence=resolve(process.env.FELINEMA_TEST_EVIDENCE || '../docs/demo/v7/native-cutout-layers/browser');mkdirSync(evidence,{recursive:true});
  const python=process.env.FELINEMA_TEST_PYTHON || resolve(root,'.venv/bin/python');
  execFileSync(python,['-c',`from PIL import Image,ImageDraw
from pathlib import Path
import sys
p=Path(sys.argv[1]);Image.new('RGB',(640,360),'black').save(p/'source.png')
a=Image.new('RGBA',(200,200));d=ImageDraw.Draw(a);d.ellipse((4,4,196,196),fill=(240,30,30,255));d.ellipse((65,65,135,135),fill=(0,0,0,0));a.save(p/'cutout.png')`,evidence],{cwd:root});
  const headers={'X-Felinema':'1'}, assets=[];
  for(const name of ['source.png','cutout.png']){
    const r=await request.post('/api/assets',{headers,multipart:{file:{name,mimeType:'image/png',buffer:readFileSync(resolve(evidence,name))}}});
    expect(r.ok(),await r.text()).toBeTruthy();assets.push((await r.json()).assets[0]);
  }
  const config=await(await request.get('/api/defaults/general')).json();
  Object.assign(config,{format:'16:9',resolution:360,fps:24,clips:[{asset_id:assets[0].id,start:0,end:2,speed:1}]});
  config.subtitles={...config.subtitles,enabled:true,size:120,position:'center',outline:0,shadow:0,cues:[{start:0,end:2,text:'MASK THROUGH HOLE',words:[]}]};
  await page.addInitScript(cfg=>{if(!localStorage.getItem('felinema-workspaces-v070'))localStorage.setItem('felinema-workspaces-v070',JSON.stringify({general:{config:cfg,name:'Native cutout controls',dirty:true,revision:0}}));},config);
  await page.goto('/');await page.getByText('Надписи и наложения',{exact:true}).click();
  await page.getByRole('button',{name:'Добавить изображение или видео',exact:true}).click();
  let layer=page.getByTestId('overlay-0');
  await layer.getByLabel('Материал слоя',{exact:true}).selectOption(assets[1].id);
  await layer.getByLabel('Роль изображения',{exact:true}).selectOption('author_cutout');
  await layer.getByLabel('Положение относительно субтитров',{exact:true}).selectOption('after_subtitles');
  await layer.getByLabel('Конец',{exact:true}).fill('2');
  await layer.getByRole('button',{name:'Добавить движение по ключам',exact:true}).click();
  let first=layer.getByTestId('overlay-key-0'),last=layer.getByTestId('overlay-key-1');
  await first.getByLabel('X',{exact:true}).fill('.1');await first.getByLabel('Y',{exact:true}).fill('.1');
  await first.getByLabel('Ширина',{exact:true}).fill('.2');
  await first.getByLabel('Кривая к следующему ключу',{exact:true}).selectOption('smoothstep');
  await last.getByLabel('X',{exact:true}).fill('.6');await last.getByLabel('Y',{exact:true}).fill('.2');
  await last.getByLabel('Ширина',{exact:true}).fill('.3');await last.getByLabel('Непрозрачность',{exact:true}).fill('.5');
  const saving=page.waitForResponse(r=>r.url().endsWith('/api/projects')&&r.request().method()==='POST');
  await page.getByRole('button',{name:'Сохранить',exact:true}).click();const savedReply=await saving;
  expect(savedReply.ok(),await savedReply.text()).toBeTruthy();const project=await savedReply.json();
  expect(project.config.overlays[0].keyframes[0].easing).toBe('smoothstep');
  expect(project.config.overlays[0].compositing).toBe('after_subtitles');
  await page.reload();await page.getByText('Надписи и наложения',{exact:true}).click();layer=page.getByTestId('overlay-0');
  await expect(layer.getByLabel('Роль изображения',{exact:true})).toHaveValue('author_cutout');
  await expect(layer.getByTestId('overlay-key-1').getByLabel('X',{exact:true})).toHaveValue('0.6');
  await layer.screenshot({path:resolve(evidence,'saved-controls.png')});
  async function exportVideo(label:string){
    const queue=page.waitForResponse(r=>r.url().endsWith('/api/jobs')&&r.request().method()==='POST');
    await page.getByRole('button',{name:'Экспортировать видео',exact:true}).click();
    const queued=await queue;expect(queued.ok(),await queued.text()).toBeTruthy();const job=await queued.json();
    execFileSync(python,['-m','studio.worker','--data-dir',data!,'--once'],{cwd:root,timeout:90_000});
    const finished=await(await request.get(`/api/jobs/${job.id}`)).json();expect(finished.status,finished.error).toBe('completed');
    for(const name of ['output.mp4','overlay-layers.json','verification.json','execution.json']){
      const reply=await request.get(`/api/jobs/${job.id}/files/${name}`);expect(reply.ok(),name).toBeTruthy();writeFileSync(resolve(evidence,`${label}-${name}`),await reply.body());
    }
    return finished;
  }
  const one=await exportVideo('foreground');
  await layer.getByLabel('Положение относительно субтитров',{exact:true}).selectOption('before_subtitles');
  const two=await exportVideo('background');
  expect(two.result.verification.render_performance.cache_hits).toBe(1);
  const persisted=await(await request.get(`/api/projects/${project.id}`)).json();
  expect(persisted.config.overlays[0]).toEqual(project.config.overlays[0]);
  execFileSync(python,['-c',`from studio.media import verify_video
from pathlib import Path
import sys
for name in ('foreground-output.mp4','background-output.mp4'):verify_video(Path(sys.argv[1])/name)`,evidence],{cwd:root});
  expect(JSON.parse(readFileSync(resolve(evidence,'foreground-execution.json'),'utf8')).cloud_requests).toBe(0);
  writeFileSync(resolve(evidence,'browser-verification.json'),JSON.stringify({project:project.id,jobs:[one.id,two.id],saved:project.config.overlays[0],source_cache_reused:true,full_decode:true,api_calls:0},null,2));
});
