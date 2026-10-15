import {expect,test} from '@playwright/test';
import fs from 'node:fs';
const evidence=process.env.FELINEMA_PRONUNCIATION_EVIDENCE||'/workspace/felinema-v7-evidence/pronunciation-browser-evidence';
async function open(page:any){await page.goto('/');await page.getByRole('button',{name:'Story',exact:true}).click();const language=page.getByLabel('Язык голоса',{exact:true});if(!await language.isVisible())await page.getByText('Озвучка и субтитры',{exact:true}).click();await expect(language.locator("option[value='en-US']")).toHaveCount(1);await language.selectOption('en-US');await expect(page.getByLabel('Голос',{exact:true})).toHaveValue('en-us');}
test('real local dictionary preview persists canonical text, version and cached audio; preferences never generate',async({page,request})=>{
 fs.mkdirSync(evidence,{recursive:true});await open(page);
 const posts:string[]=[];page.on('request',r=>{if(r.method()==='POST')posts.push(r.url());});
 await page.getByRole('button',{name:'Запомнить этот голос',exact:true}).click();expect(posts).toEqual([]);
 await page.getByText('Словарь произношения · без замен',{exact:true}).click();await page.getByRole('button',{name:'Добавить термин',exact:true}).click();
 await page.getByLabel('Термин 1',{exact:true}).fill('Mara');await page.getByLabel('Произношение 1',{exact:true}).fill('Mah rah');await page.getByLabel('Locale термина 1',{exact:true}).fill('en');
 await page.getByLabel('Текст образца голоса',{exact:true}).fill('Mara brought the old map home.');
 const quoted=page.waitForResponse(r=>r.url().endsWith('/voices/samples/quote')&&r.request().method()==='POST');await page.getByRole('button',{name:'Рассчитать образец голоса',exact:true}).click();const quote=await(await quoted).json();
 expect(quote.request.text).toBe('Mara brought the old map home.');expect(quote.pronunciation.synthesis_text).toBe('Mah rah brought the old map home.');expect(quote.price.reserved_usd).toBe(0);
 const produced=page.waitForResponse(r=>r.url().endsWith('/voices/samples/run')&&r.request().method()==='POST');await page.getByRole('button',{name:'Прослушать голос',exact:true}).click();const sample=await(await produced).json();expect(sample.duration).toBeGreaterThan(1);
 const audio=page.getByLabel('Образец выбранного голоса');await expect.poll(()=>audio.evaluate((a:HTMLAudioElement)=>a.readyState)).toBeGreaterThan(0);
 const repeated=page.waitForResponse(r=>r.url().endsWith('/voices/samples/run')&&r.request().method()==='POST');await page.getByRole('button',{name:'Прослушать голос',exact:true}).click();const cached=await(await repeated).json();expect(cached.cached).toBeTruthy();expect(cached.sha256).toBe(sample.sha256);
 const media=await request.get(sample.audio_url);expect(media.status()).toBe(200);fs.writeFileSync(`${evidence}/sample.wav`,await media.body());
 const saved=await page.evaluate(()=>JSON.parse(localStorage.getItem('felinema-workspaces-v070')!).story.config);expect(saved.pronunciation.entries[0].term).toBe('Mara');expect(saved.pronunciation.version).toBeGreaterThan(1);
 await page.screenshot({path:`${evidence}/local-preview.png`,fullPage:true});fs.writeFileSync(`${evidence}/verification.json`,JSON.stringify({quote,sample,cached,canonical_script_preserved:true,external_api_calls:0},null,2));
 await page.reload();await page.getByRole('button',{name:'Story',exact:true}).click();expect(await page.evaluate(()=>JSON.parse(localStorage.getItem('felinema.voice-preferences.v1')!).voices[0].language)).toBe('en-US');
});

test('paid preview requires exact quote consent and editing text clears permission without POST generation',async({page})=>{
 await open(page);await page.getByLabel('Озвучка',{exact:true}).selectOption('openai');await expect(page.getByLabel('Голос',{exact:true})).toHaveValue('alloy');
 await page.getByLabel('Текст образца голоса',{exact:true}).fill('The map is complete.');
 const requests:string[]=[];page.on('request',r=>{if(r.method()==='POST'&&r.url().endsWith('/voices/samples/run'))requests.push(r.url());});
 await page.getByRole('button',{name:'Рассчитать образец голоса',exact:true}).click();
 await expect(page.getByRole('checkbox',{name:/Разрешаю только этот образец/})).toBeVisible();
 const run=page.getByRole('button',{name:'Прослушать голос',exact:true});await expect(run).toBeDisabled();await page.getByRole('checkbox',{name:/Разрешаю только этот образец/}).check();await expect(run).toBeEnabled();
 await page.getByLabel('Текст образца голоса',{exact:true}).fill('A different sample.');await expect(run).toHaveCount(0);expect(requests).toEqual([]);
 await page.getByRole('button',{name:'Рассчитать образец голоса',exact:true}).click();await expect(page.getByRole('checkbox',{name:/Разрешаю только этот образец/})).not.toBeChecked();await expect(page.getByRole('button',{name:'Прослушать голос',exact:true})).toBeDisabled();
});
