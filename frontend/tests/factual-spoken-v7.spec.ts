import {expect,test} from '@playwright/test';
import {existsSync,mkdirSync,readFileSync,writeFileSync} from 'node:fs';
import {resolve} from 'node:path';
import {spawnSync} from 'node:child_process';

const dataDir=process.env.FELINEMA_SPOKEN_BROWSER_DATA;
test.skip(!dataDir,'Requires a fresh isolated API database and FELINEMA_SPOKEN_BROWSER_DATA; run separately from shared browser scenarios.');
test.beforeAll(async({request},testInfo)=>{
  testInfo.setTimeout(180_000);
  const before=await(await request.get('/api/autotube/status')).json();
  expect(before.jobs,'Use a fresh isolated API data directory; existing episodes must never be overwritten by a verification seed.').toEqual([]);
  const root=resolve('..');
  const virtualenv=resolve(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
  const python=process.env.FELINEMA_PYTHON||(existsSync(virtualenv)?virtualenv:process.platform==='win32'?'python':'python3');
  const env={...process.env,FELINEMA_SPOKEN_BROWSER_DATA:dataDir!};
  delete env.FELINEMA_SPOKEN_EVIDENCE;
  const seeded=spawnSync(python,['-m','pytest','-q','tests/test_factual_spoken_v7.py::test_real_full_translated_speech_hook_commentary_alias_and_cache_only_replay[False]',
    '--basetemp',resolve(dataDir!,'browser-seed-tmp')],{cwd:root,env,encoding:'utf8',timeout:150_000});
  expect(seeded.status,seeded.stdout+'\n'+seeded.stderr+'\n'+String(seeded.error||'')).toBe(0);
  const receipt=JSON.parse(readFileSync(resolve(dataDir!,'factual-browser-receipt.json'),'utf8'));
  expect(receipt.real_media).toBe(true);expect(receipt.paid_permission).toBe(false);
  const current=await(await request.get('/api/autotube/status')).json();
  expect(current.jobs.map((item:any)=>item.id),'The fixture data directory must belong to the actual API under test.').toEqual([receipt.episode_id]);
  const evidence=await(await request.get(`/api/autotube/jobs/${receipt.episode_id}/evidence`)).json();
  expect(evidence.final_spoken_review.accepted.spoken_sha256).toBe(receipt.spoken_sha256);
});

// All browser requests use the actual API. Only editorial provider replies in
// the isolated Python media fixture are declared synthetic contract responses.
test('original and actual final words remain visibly distinct in the channel report',async({page,request})=>{
  const config=await(await request.get('/api/autotube/config')).json();
  expect(config.budget.paid_operations_approved).toBe(false);
  await page.goto('/');
  await page.getByRole('button',{name:'AutoTube',exact:true}).click();
  await page.getByRole('tab',{name:'Каналы и календарь',exact:true}).click();
  await page.locator('.channel-nav-item').filter({hasText:'Окончательный фактический текст'}).click();
  await page.getByRole('button',{name:'Тест и история',exact:true}).click();
  await page.getByRole('button',{name:'Показать происхождение утверждений',exact:true}).click();
  const original=page.locator('details').filter({has:page.getByText('Происхождение утверждений: 1',{exact:true})}).first();
  await original.locator('summary').first().click();
  await expect(original).toContainText('The measured box has three sides in this drawing.');
  await original.getByText('Окончательные слова перед озвучкой',{exact:true}).click();
  await expect(original).toContainText('Источник: The measured box has three sides');
  await expect(original).toContainText('Отображение: Die Box hat drei Seiten');
  await expect(original).toContainText('Передано синтезатору: Die Kasten hat drei Seiten');
  await expect(original).toContainText('Только отображается');
  await expect(original).toContainText('Publisher подготовил оформление до окончательной проверки');
  const folder=resolve(process.env.FELINEMA_FACTUAL_UI_EVIDENCE||'../docs/demo/v7/factual-publisher');mkdirSync(folder,{recursive:true});
  await original.scrollIntoViewIfNeeded();await page.screenshot({path:resolve(folder,'final-text-ui.png'),fullPage:true});
  writeFileSync(resolve(folder,'browser-evidence.json'),JSON.stringify({real_api:true,source_and_display_and_synthesis_visible:true,caption_packaging_display_only:true,publisher_before_review_visible:true,paid_permission:false,publication:false},null,2));
});
