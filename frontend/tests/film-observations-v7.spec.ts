import { test, expect } from '@playwright/test';
import { createServer } from 'node:http';
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { createHash } from 'node:crypto';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';

test('real uploaded excerpt: bounded refinement, source registry, preserved cache and actual batch export', async ({ page, request }) => {
  test.setTimeout(180_000);
  const root=resolve('..'), data=process.env.FELINEMA_TEST_DATA;
  if(!data?.includes('film-observations-browser'))throw new Error('Dedicated film-observations-browser data directory required');
  const evidence=resolve(process.env.FELINEMA_TEST_EVIDENCE || '../docs/demo/v7/film-observations/browser');
  mkdirSync(evidence,{recursive:true});
  const python=process.env.FELINEMA_TEST_PYTHON || resolve(root,'.venv/bin/python');
  const calls:{image_sha256:string;frame_id:string;scene_id:string;time:number}[]=[];
  // Explicit controlled local model transport, not an installed trained VLM.
  const model=createServer((req,res)=>{
    const chunks:Buffer[]=[];
    req.on('data',chunk=>chunks.push(chunk));
    req.on('end',()=>{
      try {
        const body=JSON.parse(Buffer.concat(chunks).toString()), content=body.messages.at(-1).content;
        const metadata=JSON.parse(content[0].text.split('Metadata:')[1]);
        const bytes=Buffer.from(content[1].image_url.url.split(',')[1],'base64');
        expect(bytes.subarray(0,2).toString('hex')).toBe('ffd8');
        calls.push({...metadata,image_sha256:createHash('sha256').update(bytes).digest('hex')});
        const frames=[{...metadata,description:'Controlled test observation of a decoded licensed excerpt frame.',
          characters:['unverified visual test label'],events:['visible frame only'],location:'unknown',confidence:.5}];
        res.writeHead(200,{'Content-Type':'application/json'});
        res.end(JSON.stringify({choices:[{finish_reason:'stop',message:{content:JSON.stringify({frames})}}]}));
      } catch(error) {res.writeHead(500);res.end(String(error));}
    });
  });
  await new Promise<void>(resolve=>model.listen(0,'127.0.0.1',resolve));
  const address=model.address();if(!address||typeof address==='string')throw new Error('No fixture port');
  try {
    const headers={'X-Felinema':'1'};
    const source=readFileSync(resolve(root,'docs/demo/0.8/editor/dialogue-full-pipeline/output.mp4'));
    const imported=await request.post('/api/assets',{headers,multipart:{file:{name:'Sintel-CC-BY-3.0-previously-edited-excerpt.mp4',mimeType:'video/mp4',buffer:source}}});
    expect(imported.ok(),await imported.text()).toBeTruthy();const asset=(await imported.json()).assets[0];
    const config=await(await request.get('/api/defaults/edits')).json();
    Object.assign(config,{clips:[{asset_id:asset.id,start:0,speed:1}],resolution:360,format:'16:9',fps:24});
    config.automation={...config.automation,index_sample_interval:1,max_index_frames:2,
      visual_analyzer:'local_model',visual_model:'controlled-browser-fixture',visual_endpoint:`http://127.0.0.1:${address.port}/v1`};
    config.edits={...config.edits,count:2,min_duration:.4,max_duration:4,target_duration:1};
    config.edits.drop={...config.edits.drop,enabled:false};config.subtitles.enabled=false;
    await page.addInitScript(cfg=>{
      if(!localStorage.getItem('felinema-workspaces-v070'))localStorage.setItem('felinema-workspaces-v070',JSON.stringify({edits:{config:cfg,name:'Film observation contract',revision:0,dirty:true}}));
    },config);
    await page.goto('/');await page.getByRole('button',{name:'Edits',exact:true}).click();
    await page.getByText('Индекс фильма и исполнители',{exact:true}).click();
    await page.getByLabel('Дополнительных кадров для углубления (0 — выключено)',{exact:true}).fill('4');
    await page.getByLabel('Сцен для углубления максимум',{exact:true}).fill('2');
    await page.getByLabel('Желаемый шаг наблюдения, с',{exact:true}).fill('0.5');
    await expect(page.getByText(/Совпадение описаний персонажей не подтверждает личность/)).toBeVisible();
    await page.getByRole('button',{name:'Индексировать фильм',exact:true}).scrollIntoViewIfNeeded();
    await page.screenshot({path:resolve(evidence,'refinement-controls.png')});
    const queued=page.waitForResponse(r=>r.url().endsWith('/api/film/index')&&r.request().method()==='POST');
    await page.getByRole('button',{name:'Индексировать фильм',exact:true}).click();
    const response=await queued;expect(response.ok(),await response.text()).toBeTruthy();const job=await response.json();
    await promisify(execFile)(python,['-m','studio.worker','--data-dir',data,'--once'],{cwd:root,timeout:120_000});
    const completed=await(await request.get(`/api/jobs/${job.id}`)).json();expect(completed.status,completed.error).toBe('completed');
    const index=completed.result.indexes[0];
    expect(index.source_sha256).toBe(createHash('sha256').update(source).digest('hex'));
    expect(index.coverage.refined_intervals).toHaveLength(2);
    expect(index.coverage.visual_observations.length).toBeGreaterThanOrEqual(2);
    expect(index.coverage.unobserved_visual_intervals.length).toBeGreaterThan(1);
    expect(index.observation_registry.identity_verified).toBe(false);
    expect(calls.length).toBeLessThanOrEqual(6);
    const firstCallCount=calls.length;
    const saved=await page.evaluate(()=>JSON.parse(localStorage.getItem('felinema-workspaces-v070')!).edits.config);
    expect(saved.automation.max_refinement_frames).toBe(4);
    await page.reload();await page.getByRole('button',{name:'Edits',exact:true}).click();
    expect(await page.evaluate(()=>JSON.parse(localStorage.getItem('felinema-workspaces-v070')!).edits.config.automation.max_refinement_frames)).toBe(4);
    const batch=await request.post('/api/jobs',{headers,data:{mode:'edits',kind:'automatic',config:saved}});
    expect(batch.ok(),await batch.text()).toBeTruthy();const batchJob=await batch.json();
    await promisify(execFile)(python,['-m','studio.worker','--data-dir',data,'--once'],{cwd:root,timeout:120_000});
    const rendered=await(await request.get(`/api/jobs/${batchJob.id}`)).json();expect(rendered.status,rendered.error).toBe('completed');
    expect(rendered.result.completed_count).toBe(2);expect(calls).toHaveLength(firstCallCount);
    for(const item of rendered.result.outputs){
      const reply=await request.get(`/api/jobs/${batchJob.id}/files/${item.filename}`);
      expect(reply.ok()).toBeTruthy();const local=resolve(evidence,item.filename);mkdirSync(resolve(local,'..'),{recursive:true});writeFileSync(local,await reply.body());
      await promisify(execFile)(python,['-c','from pathlib import Path;from studio.media import verify_video;import sys;verify_video(Path(sys.argv[1]))',local],{cwd:root});
    }
    writeFileSync(resolve(evidence,'index.json'),JSON.stringify(index,null,2));
    writeFileSync(resolve(evidence,'report.json'),JSON.stringify({source_sha256:index.source_sha256,model:'controlled transport, no trained-model acceptance',
      source:'Previously edited Sintel excerpt; Blender Foundation, CC BY 3.0; not a new whole film',firstCallCount,calls,
      completed:rendered.result.completed_count,outputs:rendered.result.outputs,config:saved},null,2));
  } finally {await new Promise<void>((resolve,reject)=>model.close(error=>error?reject(error):resolve()));}
});
