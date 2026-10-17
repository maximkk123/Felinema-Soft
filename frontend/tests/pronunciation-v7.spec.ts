import {expect,test} from '@playwright/test';
import fs from 'node:fs';
import {execFileSync} from 'node:child_process';
import {resolve} from 'node:path';
const evidence=process.env.FELINEMA_PRONUNCIATION_EVIDENCE||'/workspace/felinema-v7-evidence/pronunciation-browser-evidence';
async function open(page:any){await page.goto('/');await page.getByRole('button',{name:'Story',exact:true}).click();const language=page.getByLabel('Язык голоса',{exact:true});if(!await language.isVisible())await page.getByText('Озвучка и субтитры',{exact:true}).click();await expect(language.locator("option[value='en-US']")).toHaveCount(1);// Wait for the debounced read-only estimate caused by selecting the voice.
 // The following assertion can then attribute POSTs to the preference action.
 const estimate=page.waitForResponse((r:any)=>r.url().endsWith('/api/story/estimate')&&r.request().method()==='POST'&&r.request().postDataJSON()?.voice==='en-us'&&r.request().postDataJSON()?.language_profile?.voice_locale==='en-US');
 await language.selectOption('en-US');await expect(page.getByLabel('Голос',{exact:true})).toHaveValue('en-us');await estimate;}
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

test('paid preview blocks unreviewed tariff, then exact fixture quote consent resets without POST generation',async({page})=>{
 await open(page);await page.getByLabel('Озвучка',{exact:true}).selectOption('openai');await expect(page.getByLabel('Голос',{exact:true})).toHaveValue('alloy');
 await expect(page.getByLabel('Модель голоса',{exact:true})).toHaveValue('tts-1');
 await page.getByLabel('Текст образца голоса',{exact:true}).fill('The map is complete.');
 const requests:string[]=[];page.on('request',r=>{if(r.method()==='POST'&&r.url().endsWith('/voices/samples/run'))requests.push(r.url());});
 // The shipped OpenAI price is deliberately unreviewed. Exercise the real
 // refusal first; do not silently trust the public catalog's numeric hint.
 const refused=page.waitForResponse(r=>r.url().endsWith('/voices/samples/quote')&&r.request().method()==='POST');
 await page.getByRole('button',{name:'Рассчитать образец голоса',exact:true}).click();
 expect((await refused).status()).toBe(400);
 await expect(page.getByRole('alert').filter({hasText:'актуальный тариф'})).toBeVisible();
 await expect(page.getByRole('checkbox',{name:/Разрешаю только этот образец/})).toHaveCount(0);
 await expect(page.getByRole('button',{name:'Прослушать голос',exact:true})).toHaveCount(0);
 expect(requests).toEqual([]);
 // Consent UI uses the genuine quote calculator with a clearly synthetic
 // reviewed tariff in a fresh temporary workspace. No main tariff/ledger is
 // altered, no provider key is loaded, and no paid sample is submitted.
 const quotes:any[]=[];
 await page.route('**/api/voices/samples/quote',async route=>{
  const payload=route.request().postDataJSON();expect(payload.provider).toBe('openai');expect(payload.model).toBe('tts-1');expect(payload.voice).toBe('alloy');
  const quote=JSON.parse(execFileSync(resolve('../.venv/bin/python'),['-c',String.raw`
import json,sys,tempfile
from datetime import datetime,timezone
from pathlib import Path
from studio.cloud import set_model_tariff,BudgetLedger
from studio.voice_samples import VoiceSample,quote_sample
with tempfile.TemporaryDirectory(prefix='felinema-voice-consent-fixture-') as folder:
    directory=Path(folder)
    set_model_tariff(directory,'openai/tts-1',usd=.015,unit='1000_characters',source='https://openai.com/api/pricing/',checked_at=datetime.now(timezone.utc).date().isoformat(),reviewed=True,note='SYNTHETIC browser consent fixture; no current live price verification')
    value=quote_sample(directory,VoiceSample.model_validate(json.load(sys.stdin)))
    assert BudgetLedger(directory).summary()['operation_count']==0
    print(json.dumps(value))
`],{cwd:resolve('..'),input:JSON.stringify(payload),encoding:'utf8'}));
  expect(quote.requires_approval).toBe(true);expect(quote.price.reserved_usd).toBeGreaterThan(0);quotes.push(quote);
  await route.fulfill({json:quote});
 });
 await page.getByRole('button',{name:'Рассчитать образец голоса',exact:true}).click();
 await expect(page.getByRole('checkbox',{name:/Разрешаю только этот образец/})).toBeVisible();
 await expect(page.getByRole('checkbox',{name:/Разрешаю только этот образец/})).toHaveAccessibleName(`Разрешаю только этот образец с резервом $${Number(quotes[0].price.reserved_usd).toFixed(6)}`);
 const run=page.getByRole('button',{name:'Прослушать голос',exact:true});await expect(run).toBeDisabled();await page.getByRole('checkbox',{name:/Разрешаю только этот образец/}).check();await expect(run).toBeEnabled();
 await page.getByLabel('Текст образца голоса',{exact:true}).fill('A different sample.');await expect(run).toHaveCount(0);expect(requests).toEqual([]);
 await page.getByRole('button',{name:'Рассчитать образец голоса',exact:true}).click();await expect(page.getByRole('checkbox',{name:/Разрешаю только этот образец/})).not.toBeChecked();await expect(page.getByRole('button',{name:'Прослушать голос',exact:true})).toBeDisabled();
 expect(quotes).toHaveLength(2);expect(quotes[0].quote_id).not.toBe(quotes[1].quote_id);expect(requests).toEqual([]);
 fs.mkdirSync(evidence,{recursive:true});fs.writeFileSync(`${evidence}/paid-consent-fixture.json`,JSON.stringify({unreviewed_tariff_refused:true,model:'tts-1',quotes:quotes.map(q=>({quote_id:q.quote_id,text:q.request.text,reserved_usd:q.price.reserved_usd})),paid_sample_posts:requests.length,scope:'real browser + genuine quote calculator with isolated synthetic tariff; no live generation or current price claim'},null,2));
});
