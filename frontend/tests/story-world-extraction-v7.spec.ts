import { test,expect } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { mkdirSync,readFileSync,writeFileSync,copyFileSync,cpSync } from 'node:fs';
import { resolve } from 'node:path';
import { createHash } from 'node:crypto';

test('full source → explicit edited world review → same-job real local video',async({page,request})=>{
  test.setTimeout(180_000);
  const data=process.env.FELINEMA_WORLD_EXTRACTION_DATA;
  test.skip(!data,'Requires isolated API with explicitly synthetic HTTP model and real local worker.');
  const evidenceFolder=resolve('..','docs/demo/v7/world-extraction-browser');mkdirSync(evidenceFolder,{recursive:true});
  const root=resolve('..'),defaults=await(await request.get('/api/story/demo')).json();
  const blocks=[{block_id:'arrival',text:'Мара пришла в синем пальто. Мара держала ключ.',visual_prompt:'A coastal harbor.'},
    {block_id:'change',text:'Мара надела красный плащ и оставила ключ на столе.',visual_prompt:'A shelter in rain.'},
    {block_id:'last',text:'Мара вернулась в красном плаще. Ключ остался на столе.',visual_prompt:'A table by the harbor.'}];
  const cfg={...defaults,title:'Полный мир · HTTP fixture',script_text:blocks.map(row=>row.text).join('\n\n'),story_blocks:blocks,generation_count:3,
    text_provider:'openai',openai_text:{model:'fixture-world-model',reservation_usd_per_call:.1,max_output_tokens:8192,key_env:'OPENAI_API_KEY'},
    world_extraction:{mode:'off',max_source_characters:30000,max_output_tokens:8192,max_cost_usd:.5},
    image_provider:'demo',animation_provider:'camera',animated_scene_count:0,thumbnail:false,output_resolution:'480p',orientation:'square',image_size_mode:'custom',image_width:320,image_height:320,paid_generation_approved:true,max_video_budget_usd:2};
  await page.addInitScript(value=>{if(!localStorage.getItem('felinema-workspaces-v070'))localStorage.setItem('felinema-workspaces-v070',JSON.stringify({story:{config:value,name:value.title,revision:0,dirty:false}}));},cfg);
  await page.goto('/');await page.getByRole('button',{name:'Story',exact:true}).click();
  const panel=page.getByTestId('world-extraction');
  await panel.getByLabel('Извлечение мира',{exact:true}).selectOption('review');
  const saved=await page.evaluate(()=>JSON.parse(localStorage.getItem('felinema-workspaces-v070')!).story.config);
  expect(saved.world_extraction.mode).toBe('review');
  await page.reload();await page.getByRole('button',{name:'Story',exact:true}).click();
  await expect(panel.getByLabel('Извлечение мира',{exact:true})).toHaveValue('review');
  const reply=page.waitForResponse(r=>r.url().endsWith('/api/story/run')&&r.request().method()==='POST');
  await page.getByRole('button',{name:'Создать Story',exact:true}).click();
  const response=await reply;expect(response.ok(),await response.text()).toBeTruthy();const job=await response.json();
  const work=()=>execFileSync(resolve(root,'.venv/bin/python'),[resolve(root,'tests/support/world_extraction_server.py'),'--data-dir',data!,'--worker-once'],{cwd:root,timeout:100_000,env:process.env});
  work();
  const paused=await(await request.get(`/api/jobs/${job.id}`)).json();expect(paused.status,paused.error).toBe('paused');
  await expect(panel).toContainText('awaiting_review');
  const approve=panel.getByRole('button',{name:'Применить мир и продолжить это же задание',exact:true});await expect(approve).toBeDisabled();
  await panel.getByText('Полный источник анализа и ID блоков',{exact:true}).click();
  await expect(panel).toContainText(blocks[2].text);
  await expect(panel.getByTestId('world-candidate-readable')).toContainText('синее пальто');
  await panel.getByText('Правки карточек и оснований',{exact:true}).click();
  const editor=panel.getByLabel('Кандидат мира и точные основания',{exact:true});const candidate=JSON.parse(await editor.inputValue());
  expect(candidate.covered_block_ids).toEqual(blocks.map(row=>row.block_id));
  candidate.limitations.push('User-reviewed fixture: exact three blocks checked.');await editor.fill(JSON.stringify(candidate,null,2));
  await panel.getByRole('button',{name:'Проверить и сохранить правки кандидата',exact:true}).click();
  await expect(panel.getByText('Сначала сохраните и проверьте изменённого кандидата.',{exact:true})).toHaveCount(0);
  await panel.getByTestId('world-candidate-readable').screenshot({path:resolve(evidenceFolder,'candidate-cards.png')});
  await panel.getByLabel('Я проверил все блоки, свойства и цитаты этого кандидата',{exact:true}).check();
  const resumeReply=page.waitForResponse(r=>r.url().endsWith(`/api/story/jobs/${job.id}/resume`)&&r.request().method()==='POST');
  await approve.click();const resumed=await resumeReply;expect(resumed.ok(),await resumed.text()).toBeTruthy();expect((await resumed.json()).id).toBe(job.id);
  work();
  const completed=await(await request.get(`/api/jobs/${job.id}`)).json();expect(completed.status,completed.error).toBe('completed');
  expect(completed.result.plan.scenes.map((row:any)=>row.source_narration)).toEqual(blocks.map(row=>row.text));
  expect(completed.result.plan.scenes[2].world_state.rendered.mara.clothing).toBe('красный плащ');
  const out=resolve(root,'docs/demo/v7/world-extraction-browser');mkdirSync(out,{recursive:true});
  const video=resolve(data!,'jobs',job.id,'output.mp4');copyFileSync(video,resolve(out,'output.mp4'));
  const verification=JSON.parse(execFileSync(resolve(root,'.venv/bin/python'),['-c','import json,sys;from studio.media import verify_video;print(json.dumps(verify_video(sys.argv[1])))',video],{cwd:root,encoding:'utf8'}));
  expect(verification.decoded).toBe(true);expect(verification.verified).toBe(true);
  await expect(panel).toContainText('approved');await panel.scrollIntoViewIfNeeded();await page.screenshot({path:resolve(out,'controls.png'),fullPage:true});
  const record=JSON.parse(readFileSync(resolve(data!,'jobs',job.id,'world-extraction.json'),'utf8'));
  copyFileSync(resolve(data!,'jobs',job.id,record.response_file),resolve(out,record.response_file));
  copyFileSync(resolve(data!,'jobs',job.id,'world-extraction.json'),resolve(out,'world-extraction.json'));
  cpSync(resolve(data!,'jobs',job.id,'world-extraction-history'),resolve(out,'world-extraction-history'),{recursive:true});
  expect(record.edited_by_user).toBe(true);expect(record.decision.kind).toBe('explicit_user_review');
  writeFileSync(resolve(out,'result.json'),JSON.stringify({job_id:job.id,same_job:true,world:record,source_block_count:3,real_voice:'eSpeak',real_render:'FFmpeg',model_transport:'Synthetic HTTP fixture',live_semantic_accuracy_verified:false,visual_identity_verified:false,verification,output_sha256:createHash('sha256').update(readFileSync(video)).digest('hex')},null,2)+'\n');
});
