import { test, expect } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { mkdirSync, readFileSync, writeFileSync, copyFileSync } from 'node:fs';
import { resolve } from 'node:path';
import { createHash } from 'node:crypto';

test('Factual ZIP preserves external proof and immediately rebuilds in a fresh store without API calls',async({page,request,playwright},testInfo)=>{
  test.setTimeout(180_000);
  const destination=process.env.FELINEMA_TRANSFER_TARGET_URL,targetData=process.env.FELINEMA_TRANSFER_TARGET_DATA,fixture=process.env.FELINEMA_FACTUAL_BROWSER_FIXTURE;
  test.skip(!destination||!targetData||!fixture,'Requires a completed synthetic editorial fixture and empty second API store.');
  const root=resolve('..'),info=JSON.parse(readFileSync(resolve(fixture!,'source-info.json'),'utf8'));
  const target=await playwright.request.newContext({baseURL:destination}),original=await(await request.get(`/api/jobs/${info.job_id}`)).json();
  expect(original.status).toBe('completed');expect((await(await target.get('/api/jobs')).json()).length).toBe(0);
  const open=async()=>{const area=page.locator('details').filter({has:page.locator('summary',{hasText:'Перенос готового Story'})}).first();if(!(await area.evaluate(el=>(el as HTMLDetailsElement).open)))await area.locator('summary').first().click();return area;};
  await page.goto('/');await page.getByRole('button',{name:'Story',exact:true}).click();let area=await open();
  await expect(area.getByRole('button',{name:'Подготовить перенос готового Story',exact:true})).toBeEnabled();
  const exporting=page.waitForResponse(r=>r.url().endsWith(`/api/story/jobs/${original.id}/history/0/export`)&&r.request().method()==='POST');await area.getByRole('button',{name:'Подготовить перенос готового Story',exact:true}).click();const er=await exporting;expect(er.ok(),await er.text()).toBeTruthy();const exported=await er.json();
  const downloading=page.waitForEvent('download');await area.getByRole('link',{name:'Скачать готовый Story ZIP'}).click();const zip=testInfo.outputPath('completed-factual-story.zip');await(await downloading).saveAs(zip);expect(createHash('sha256').update(readFileSync(zip)).digest('hex')).toBe(exported.sha256);
  await page.goto(destination!);await page.getByRole('button',{name:'Story',exact:true}).click();area=await open();
  const inspecting=page.waitForResponse(r=>r.url().endsWith('/api/story/archives/inspect')&&r.request().method()==='POST');await area.getByLabel('Импорт готового Story ZIP',{exact:true}).setInputFiles(zip);const ir=await inspecting;expect(ir.ok(),await ir.text()).toBeTruthy();const inspected=await ir.json();expect(inspected.factual_proof_included).toBe(true);
  await expect(area.getByText('Включены исходные источники и автоматические проверки factual Story.',{exact:false})).toBeVisible();expect((await(await target.get('/api/jobs')).json()).length).toBe(0);
  await expect(area.getByRole('button',{name:'Импортировать готовый Story',exact:true})).toBeDisabled();await area.getByLabel('Принимаю внешнюю историю этого Story',{exact:true}).check();
  const importing=page.waitForResponse(r=>r.url().endsWith('/api/story/archives/import')&&r.request().method()==='POST');await area.getByRole('button',{name:'Импортировать готовый Story',exact:true}).click();const im=await importing;expect(im.ok(),await im.text()).toBeTruthy();const imported=await im.json();
  expect(imported.job.execution_context.factual_review).toEqual(original.execution_context.factual_review);expect(imported.job.execution_context.publish_policy).toBe('never');expect(imported.job.config.generation_policy).toBe('cache_only');expect(imported.job.config.paid_generation_approved).toBe(false);
  const rebuilding=page.waitForResponse(r=>r.url().endsWith(`/api/story/jobs/${imported.job.id}/rebuild`)&&r.request().method()==='POST');await page.getByRole('button',{name:'Пересобрать из готовых материалов',exact:true}).click();const rr=await rebuilding;expect(rr.ok(),await rr.text()).toBeTruthy();const queued=await rr.json();
  // Real native worker and real cache bytes; every generator/editor/search call is fatal.
  const script="from unittest.mock import patch;from contextlib import ExitStack;from studio.worker import main;import sys\nwith ExitStack() as stack:\n for target in ['autotube.story._local_speech','autotube.agents.RoleRunner.run','autotube.workflows.Workflow.search','autotube.local_animation.procedural_animation','autotube.illustrations.render_illustration']:\n  stack.enter_context(patch(target,side_effect=AssertionError('Unexpected API/generator call')))\n main(['--data-dir',sys.argv[1],'--once'])";
  execFileSync(resolve(root,'.venv/bin/python'),['-c',script,targetData!],{cwd:root,timeout:110_000,env:process.env});
  const rebuilt=await(await target.get(`/api/jobs/${queued.id}`)).json();expect(rebuilt.status,rebuilt.error).toBe('completed');expect(rebuilt.result.cache_hits.audio).toBeGreaterThan(0);expect(rebuilt.result.cache_hits.images).toBe(1);
  const before=JSON.parse(readFileSync(resolve(info.source_data,'jobs',original.id,'spoken-review.json'),'utf8')),after=JSON.parse(readFileSync(resolve(targetData!,'jobs',queued.id,'spoken-review.json'),'utf8'));expect(after).toEqual(before);
  const metadata=JSON.parse(readFileSync(resolve(targetData!,'jobs',queued.id,'metadata.json'),'utf8'));expect(metadata.final_spoken_review.accepted.spoken_sha256).toBe(before.spoken_sha256);
  const count=execFileSync(resolve(root,'.venv/bin/python'),['-c',"import sqlite3,sys;print(sqlite3.connect(sys.argv[1]).execute('SELECT COUNT(*) FROM episodes').fetchone()[0])",resolve(targetData!,'autotube/state.sqlite3')],{encoding:'utf8'}).trim();expect(count).toBe('0');
  const out=resolve(root,'docs/requirements/evidence/factual-transfer/browser');mkdirSync(out,{recursive:true});copyFileSync(zip,resolve(out,'completed-factual-story.zip'));const video=resolve(out,'fresh-cache-only.mp4');copyFileSync(resolve(targetData!,'jobs',queued.id,'output.mp4'),video);execFileSync('ffmpeg',['-v','error','-xerror','-i',video,'-map','0:v:0','-map','0:a:0','-f','null','-'],{timeout:60_000});
  await open();await expect(page.getByRole('button',{name:'Пересобрать из готовых материалов',exact:true})).toBeEnabled();await page.screenshot({path:resolve(out,'imported-factual-controls.png'),fullPage:true});
  writeFileSync(resolve(out,'report.json'),JSON.stringify({scope:'Synthetic editorial fixtures; real eSpeak/FFmpeg/browser. No live truth or visual-quality claim.',exported,inspected,imported_job_id:imported.job.id,rebuilt_job_id:queued.id,cache_hits:rebuilt.result.cache_hits,exact_final_spoken_proof:true,foreign_episodes_imported:Number(count),provider_calls:0,full_audio_video_decode:true,output_sha256:createHash('sha256').update(readFileSync(video)).digest('hex')},null,2));await target.dispose();
});
