import { test, expect } from '@playwright/test';
import { createServer } from 'node:http';
import { readFileSync, writeFileSync, mkdirSync } from 'node:fs';
import { resolve } from 'node:path';
import { execFile } from 'node:child_process';
import { promisify } from 'node:util';
import { createHash } from 'node:crypto';

test('selected appearance: actual upload, UI opt-in, source-bound plan, local crop and cache export', async ({page,request})=>{
  test.setTimeout(180_000);
  const root=resolve('..'),data=process.env.FELINEMA_TEST_DATA;
  if(!data?.includes('selected-subject-browser'))throw new Error('Dedicated selected-subject-browser data required');
  const evidence=resolve(process.env.FELINEMA_TEST_EVIDENCE || '../docs/demo/v7/selected-subject/browser');mkdirSync(evidence,{recursive:true});
  const python=process.env.FELINEMA_TEST_PYTHON || resolve(root,'.venv/bin/python');
  const fixture=process.env.FELINEMA_SUBJECT_FIXTURE || resolve(root,'docs/demo/v7/selected-subject/source.mp4');
  const calls:string[]=[];
  const model=createServer((req,res)=>{
    const chunks:Buffer[]=[];req.on('data',x=>chunks.push(x));req.on('end',async()=>{
      try {
        const body=JSON.parse(Buffer.concat(chunks).toString());const content=body.messages.at(-1).content;
        expect(content[0].text).toContain('subjects:');
        const image=Buffer.from(content[1].image_url.url.split(',')[1],'base64');
        const imagePath=resolve(evidence,`observed-${calls.length}.jpg`);writeFileSync(imagePath,image);
        calls.push(createHash('sha256').update(image).digest('hex'));
        // Controlled local fixture computes boxes from the actual supplied JPEG.
        const {stdout}=await promisify(execFile)(python,['-c',
          "import sys,json;from pathlib import Path;sys.path.insert(0,'tests');from test_selected_subject_crop_v7 import localize;print(json.dumps(localize([])(sys.argv[1],image_paths=[Path(sys.argv[2])])) )",content[0].text,imagePath],{cwd:root});
        res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({choices:[{finish_reason:'stop',message:{content:stdout}}]}));
      }catch(error){res.writeHead(500);res.end(String(error));}
    });
  });
  await new Promise<void>(done=>model.listen(0,'127.0.0.1',done));const address=model.address();if(!address||typeof address==='string')throw new Error('No model port');
  try {
    const headers={'X-Felinema':'1'};const source=readFileSync(fixture);
    const imported=await request.post('/api/assets',{headers,multipart:{file:{name:'Selected-subject-synthetic-test.mp4',mimeType:'video/mp4',buffer:source}}});
    expect(imported.ok(),await imported.text()).toBeTruthy();const asset=(await imported.json()).assets[0];
    const cfg=await(await request.get('/api/defaults/edits')).json();
    Object.assign(cfg,{clips:[{asset_id:asset.id,start:0,end:3,speed:1}],resolution:360,format:'9:16',fps:24,fit:'fill'});
    cfg.edits={...cfg.edits,count:1,target_duration:3,min_duration:2,max_duration:4,character:'red marker',face_tracking:false,subject_tracking:false};
    cfg.edits.drop={...cfg.edits.drop,enabled:false};cfg.subtitles.enabled=false;cfg.subtitles.export=false;cfg.effects.zoom=0;cfg.effects.shake=0;
    cfg.automation={...cfg.automation,index_enabled:true,index_sample_interval:10,max_index_frames:1,visual_analyzer:'local_model',visual_model:'controlled-pixel-model',visual_endpoint:`http://127.0.0.1:${address.port}/v1`};
    await page.addInitScript(config=>{if(!localStorage.getItem('felinema-workspaces-v070'))localStorage.setItem('felinema-workspaces-v070',JSON.stringify({edits:{config,name:'Observed subject crop',revision:0,dirty:true}}));},cfg);
    await page.goto('/');await page.getByRole('button',{name:'Edits',exact:true}).click();
    await page.getByText('Стиль и рендер',{exact:true}).click();
    await page.getByLabel('По наблюдаемому персонажу',{exact:true}).check();
    await expect(page.getByText(/локальная геометрия одного появления/)).toBeVisible();
    await page.getByLabel('По наблюдаемому персонажу',{exact:true}).scrollIntoViewIfNeeded();
    await page.screenshot({path:resolve(evidence,'selected-subject-controls.png')});
    const saved=await page.evaluate(()=>JSON.parse(localStorage.getItem('felinema-workspaces-v070')!).edits.config);
    expect(saved.edits.subject_tracking).toBe(true);expect(saved.automation.approved).toBe(false);
    await page.reload();await page.getByRole('button',{name:'Edits',exact:true}).click();
    expect(await page.evaluate(()=>JSON.parse(localStorage.getItem('felinema-workspaces-v070')!).edits.config.edits.subject_tracking)).toBe(true);
    const run=async(kind:string,plan?:unknown)=>{
      const queued=await request.post('/api/jobs',{headers,data:{mode:'edits',kind,config:saved,plan}});
      expect(queued.ok(),await queued.text()).toBeTruthy();const job=await queued.json();
      await promisify(execFile)(python,['-m','studio.worker','--data-dir',data,'--once'],{cwd:root,timeout:120_000});
      const completed=await(await request.get(`/api/jobs/${job.id}`)).json();expect(completed.status,completed.error).toBe('completed');return completed;
    };
    const planned=await run('plan');const plan=planned.result.plan;
    expect(plan.subject_crop[0].binding.source_sha256).toBe(createHash('sha256').update(source).digest('hex'));
    expect(plan.subject_crop[0].status).toBe('seed_bound');expect(calls).toHaveLength(1);
    const output=await run('export',plan);const repeat=await run('export',plan);
    expect(calls).toHaveLength(1);expect(repeat.result.verification.render_performance.cache_hits).toBe(1);
    expect(output.result.verification.subject_crop_observations[0].status).toBe('tracked_local_geometry');
    const file=await request.get(`/api/jobs/${output.id}/files/output.mp4`);expect(file.ok()).toBeTruthy();writeFileSync(resolve(evidence,'output.mp4'),await file.body());
    await promisify(execFile)(python,['-c',"from studio.media import verify_video;from pathlib import Path;import sys;verify_video(Path(sys.argv[1]))",resolve(evidence,'output.mp4')],{cwd:root});
    writeFileSync(resolve(evidence,'browser-report.json'),JSON.stringify({source_sha256:createHash('sha256').update(source).digest('hex'),model_calls:calls,plan,verification:output.result.verification,repeat_cache:repeat.result.verification.render_performance.cache_hits,config:saved,model_acceptance:false},null,2));
  }finally{await new Promise<void>((done,reject)=>model.close(error=>error?reject(error):done()));}
});
