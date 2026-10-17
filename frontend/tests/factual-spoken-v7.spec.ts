import {expect,test} from '@playwright/test';
import {mkdirSync,writeFileSync} from 'node:fs';
import {resolve} from 'node:path';

// Seed the real API data directory with test_factual_spoken_v7.py and
// FELINEMA_SPOKEN_BROWSER_DATA. This test does not mock API responses.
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
  await expect(original).toContainText('поздний publisher не вызывался');
  const folder=resolve('..','docs/demo/v7/factual-spoken');mkdirSync(folder,{recursive:true});
  await original.scrollIntoViewIfNeeded();await page.screenshot({path:resolve(folder,'final-text-ui.png'),fullPage:true});
  writeFileSync(resolve(folder,'browser-evidence.json'),JSON.stringify({real_api:true,source_and_display_and_synthesis_visible:true,caption_packaging_display_only:true,late_publisher_omission_visible:true,paid_permission:false,publication:false},null,2));
});
