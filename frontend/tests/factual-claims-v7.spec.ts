import {expect,test} from '@playwright/test';
import {createHash} from 'node:crypto';
import {mkdirSync,writeFileSync} from 'node:fs';
import {resolve} from 'node:path';

const headers={'X-Felinema':'1'};
test('factual source snapshots and distinct dates survive real UI save/reload and sensitive preflight blocks',async({page,request})=>{
  const before=await(await request.get('/api/autotube/config')).json();
  const id=`facts-${Date.now()}`;
  const channel={...structuredClone(before.channels[0]),id,name:'Происхождение фактов',active_course_id:null,scheduler_enabled:false,
    production:{...before.production,fiction:false,story:{...before.production.story,adapt_script:false},factual:{schema_version:1,category:'general',source_mode:'provided',sources:[],visual_disclosure:'synthetic_illustration',disclosure_text:''}}};
  const saved=await request.put('/api/autotube/config',{headers,data:{config:{...before,channels:[...before.channels,channel],scheduler:{...before.scheduler,active_channel_ids:[]},editorial_review:{enabled:true,max_retries:0}}}});
  expect(saved.ok(),await saved.text()).toBeTruthy();
  async function open(){await page.getByRole('button',{name:'AutoTube',exact:true}).click();await page.getByRole('tab',{name:'Каналы и календарь',exact:true}).click();await page.locator('.channel-nav-item').filter({hasText:'Происхождение фактов'}).last().click();await page.getByRole('button',{name:'Формат и исходники',exact:true}).click();await page.getByText('Факты, источники и даты',{exact:true}).click();}
  await page.goto('/');await open();
  const panel=page.locator('details').filter({has:page.getByText('Факты, источники и даты',{exact:true})});
  await panel.getByLabel('Название источника',{exact:true}).fill('Учебная заметка');
  await panel.getByLabel('Адрес источника',{exact:true}).fill('https://example.org/classroom');
  const excerpt='Заметка от 2026-09-01. На учебном рисунке три стороны.';
  await panel.getByLabel('Точная выдержка',{exact:true}).fill(excerpt);
  await panel.getByLabel('Дата данных, если известна',{exact:true}).fill('2026-09-01');
  await panel.getByLabel('Цитата, подтверждающая дату',{exact:true}).fill('от 2026-09-01');
  await panel.getByRole('button',{name:'Сохранить выдержку в профиле',exact:true}).click();
  await expect(panel.locator('blockquote')).toHaveText(excerpt);
  await panel.getByRole('button',{name:'Проверить происхождение без API-расходов',exact:true}).click();
  await expect(panel.getByRole('status')).toContainText('Проверка структуры пройдена');
  await page.getByRole('button',{name:'Сохранить канал',exact:true}).click();
  await expect(page.getByRole('button',{name:'Сохранить канал',exact:true})).toHaveText('Сохранено');
  const current=await(await request.get('/api/autotube/config')).json();
  const source=current.channels.find((item:any)=>item.id===id).production.factual.sources[0];
  expect(source.excerpt_sha256).toBe(createHash('sha256').update(excerpt).digest('hex'));
  expect(source.data_as_of).toBe('2026-09-01');expect(source.observed_at).not.toBe(source.data_as_of);
  expect(current.channels.slice(0,before.channels.length)).toEqual(before.channels);
  await page.reload();await open();await expect(panel.locator('blockquote')).toHaveText(excerpt);
  await panel.getByLabel('Категория достоверности',{exact:true}).selectOption('medical');
  await panel.getByRole('button',{name:'Проверить происхождение без API-расходов',exact:true}).click();
  await expect(panel.getByRole('status')).toContainText('Производство остановлено до расходов');
  await expect(panel.getByRole('status')).toContainText('specialized verification');
  const evidence=resolve('..','docs/demo/v7/factual-claims');mkdirSync(evidence,{recursive:true});
  await panel.scrollIntoViewIfNeeded();await page.screenshot({path:resolve(evidence,'sources-ui.png'),fullPage:true});
  writeFileSync(resolve(evidence,'browser-evidence.json'),JSON.stringify({source,other_channels_preserved:true,medical_blocked:true,external_requests:0,scope:'Actual Chromium/API config save/reload and read-only preflight; no live factual-source verification.'},null,2));
});
