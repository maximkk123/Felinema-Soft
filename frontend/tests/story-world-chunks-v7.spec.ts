import { test,expect } from '@playwright/test';
import { execFileSync } from 'node:child_process';
import { mkdirSync,readFileSync,writeFileSync,copyFileSync,cpSync } from 'node:fs';
import { resolve } from 'node:path';

test('bounded chunk plan persists → explicit full review → actual local same-job video',async({page,request})=>{
  test.setTimeout(240_000);
  const data=process.env.FELINEMA_WORLD_EXTRACTION_DATA;
  test.skip(!data,'Needs isolated synthetic HTTP model and real local worker.');
  const root=resolve('..'),out=resolve(root,'docs/demo/v7/world-chunks-browser');mkdirSync(out,{recursive:true});
  const defaults=await(await request.get('/api/story/demo')).json();
  const blocks=Array.from({length:4},(_,i)=>({block_id:`chunk-block-${i}`,text:i===3?'Мара надела красный плащ. '+'Ключ остался на столе. '.repeat(33):'Мара в синем пальто смотрела на море. '+'Тихий ветер нёс солёный воздух. '.repeat(22),visual_prompt:'A calm coast.'}));
  const cfg={...defaults,title:'Мир по частям · HTTP fixture',script_text:blocks.map(b=>b.text).join('\n\n'),story_blocks:blocks,generation_count:4,
    text_provider:'openai',openai_text:{model:'fixture-world-model',reservation_usd_per_call:.1,max_output_tokens:8192,key_env:'OPENAI_API_KEY'},
    world_extraction:{mode:'off',max_source_characters:30000,max_output_tokens:8192,max_cost_usd:.5},image_provider:'demo',animation_provider:'camera',animated_scene_count:0,
    thumbnail:false,output_resolution:'480p',orientation:'square',image_size_mode:'custom',image_width:320,image_height:320,fps:15,speech_speed:240,paid_generation_approved:true,max_video_budget_usd:2};
  await page.addInitScript(value=>{if(!localStorage.getItem('felinema-workspaces-v070'))localStorage.setItem('felinema-workspaces-v070',JSON.stringify({story:{config:value,name:value.title,revision:0,dirty:false}}));},cfg);
  await page.goto('/');await page.getByRole('button',{name:'Story',exact:true}).click();
  const panel=page.getByTestId('world-extraction');await panel.getByLabel('Извлечение мира',{exact:true}).selectOption('review');
  await panel.getByLabel('Символов в части (целые блоки)',{exact:true}).fill('1800');
  await panel.getByLabel('Максимум частей анализа',{exact:true}).fill('10');
  await page.reload();await page.getByRole('button',{name:'Story',exact:true}).click();
  await expect(panel.getByLabel('Символов в части (целые блоки)',{exact:true})).toHaveValue('1800');
  await expect(panel.getByLabel('Максимум частей анализа',{exact:true})).toHaveValue('10');
  const reply=page.waitForResponse(r=>r.url().endsWith('/api/story/run')&&r.request().method()==='POST');await page.getByRole('button',{name:'Создать Story',exact:true}).click();
  const response=await reply;expect(response.ok(),await response.text()).toBeTruthy();const job=await response.json();
  const work=()=>execFileSync(resolve(root,'.venv/bin/python'),[resolve(root,'tests/support/world_extraction_server.py'),'--data-dir',data!,'--worker-once'],{cwd:root,timeout:180_000,env:process.env});
  work();const paused=await(await request.get(`/api/jobs/${job.id}`)).json();expect(paused.status,paused.error).toBe('paused');
  await expect(panel.getByTestId('world-extraction-plan')).toContainText('2 частей + 1 согласование');
  await expect(panel.getByTestId('world-extraction-plan')).toContainText('3/3');
  const record=await(await request.get(`/api/story/jobs/${job.id}/world/extraction`)).json();
  expect(record.candidate.covered_block_ids).toEqual(blocks.map(b=>b.block_id));expect(record.plan.parts[1].overlap_block_ids).toEqual(['chunk-block-1']);
  const approve=panel.getByRole('button',{name:'Применить мир и продолжить это же задание',exact:true});await expect(approve).toBeDisabled();
  await panel.getByLabel('Я проверил все блоки, свойства и цитаты этого кандидата',{exact:true}).check();
  const resume=page.waitForResponse(r=>r.url().endsWith(`/api/story/jobs/${job.id}/resume`)&&r.request().method()==='POST');await approve.click();expect((await resume).ok()).toBe(true);
  work();const completed=await(await request.get(`/api/jobs/${job.id}`)).json();expect(completed.status,completed.error).toBe('completed');
  expect(completed.result.plan.scenes.map((r:any)=>r.source_narration)).toEqual(blocks.map(b=>b.text));expect(completed.result.plan.scenes[3].world_state.rendered.mara.clothing).toBe('красный плащ');
  const video=resolve(data!,'jobs',job.id,'output.mp4');const verification=JSON.parse(execFileSync(resolve(root,'.venv/bin/python'),['-c','import json,sys;from studio.media import verify_video;print(json.dumps(verify_video(sys.argv[1])))',video],{cwd:root,encoding:'utf8'}));expect(verification.decoded).toBe(true);
  copyFileSync(video,resolve(out,'output.mp4'));await expect(panel).toContainText('approved');await panel.getByTestId('world-extraction-plan').scrollIntoViewIfNeeded();await page.screenshot({path:resolve(out,'plan-review.png')});
  const saved=JSON.parse(readFileSync(resolve(data!,'jobs',job.id,'world-extraction.json'),'utf8'));
  for(const name of ['world-extraction.json',saved.response_file,...saved.part_responses.map((r:any)=>r.response_file)])copyFileSync(resolve(data!,'jobs',job.id,name),resolve(out,name));
  cpSync(resolve(data!,'jobs',job.id,'world-extraction-history'),resolve(out,'world-extraction-history'),{recursive:true});
  writeFileSync(resolve(out,'result.json'),JSON.stringify({job_id:job.id,source_blocks:4,passes:3,same_job:true,real_espeak:true,real_ffmpeg:true,verification,model:'Synthetic HTTP fixture',live_semantic_accuracy_verified:false,visual_identity_verified:false},null,2)+'\n');
});

test('author full script above 60k survives actual editor and saved API request',async({page,request})=>{
  const defaults=await(await request.get('/api/story/demo')).json();
  const text='Полный авторский сценарий. '.repeat(2600)+'ПОСЛЕДНИЕ СЛОВА БЕЗ ПОТЕРИ';expect(text.length).toBeGreaterThan(60000);
  const cfg={...defaults,title:'Полный длинный авторский текст',script_text:text,story_blocks:[],generation_count:100,text_provider:'local_rules',world_extraction:{mode:'off'},thumbnail:false};
  await page.addInitScript(value=>localStorage.setItem('felinema-workspaces-v070',JSON.stringify({story:{config:value,name:value.title,revision:0,dirty:false}})),cfg);
  await page.goto('/');await page.getByRole('button',{name:'Story',exact:true}).click();
  const source=page.getByRole('region',{name:'Сценарий Story'}).locator('textarea').first();expect((await source.inputValue())).toBe(text);
  const saved=await page.evaluate(()=>JSON.parse(localStorage.getItem('felinema-workspaces-v070')!).story.config);
  const response=await request.post('/api/config/validate',{headers:{'X-Felinema':'1'},data:{mode:'story',config:saved}});expect(response.ok(),await response.text()).toBeTruthy();
  const validation=await response.json();expect(JSON.stringify(validation)).toContain('ПОСЛЕДНИЕ СЛОВА БЕЗ ПОТЕРИ');
});
