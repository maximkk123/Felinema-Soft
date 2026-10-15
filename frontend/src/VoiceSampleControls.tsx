import { useEffect,useRef,useState } from 'react';
import { post } from './api';
import type { Config } from './api';
import { Field } from './StudioTools';

export function VoiceSampleControls({config:c}:{config:Config}) {
  const [text,setText]=useState(''); const [quote,setQuote]=useState<Config|null>(null); const [sample,setSample]=useState<Config|null>(null);
  const [approved,setApproved]=useState(false); const [busy,setBusy]=useState(false); const [error,setError]=useState('');
  const payload={provider:c.tts_provider||'local',model:c.tts_provider==='local'?'system':c.tts_model,language:c.language||'ru',voice:c.voice,text,speech_speed:c.tts_provider==='local'?(c.speech_speed||165):165,pronunciation:c.preview_pronunciation??c.pronunciation??null,channel_id:c.channel_id||null};
  const identity=JSON.stringify(payload);const current=useRef(identity);current.current=identity;const request=useRef(0);
  useEffect(()=>{request.current++;setQuote(null);setSample(null);setApproved(false);setBusy(false);setError('');},[identity]);
  useEffect(()=>()=>{request.current++;},[]);
  const run=async()=>{if(!quote)return;const turn=++request.current,original=identity;setBusy(true);try{
    const result=await post<Config>('/voices/samples/run',{quote_id:quote.quote_id,approved,max_cost_usd:quote.price.reserved_usd});
    if(turn===request.current&&original===current.current){setSample(result);setError('');}
  }catch(e){if(turn===request.current)setError((e as Error).message);}finally{if(turn===request.current)setBusy(false);}};
  return <div aria-label="Проверяемый образец голоса">
    <Field label="Текст образца голоса"><input maxLength={400} value={text} onChange={e=>setText(e.target.value)} placeholder="Короткая фраза на выбранном языке"/></Field>
    <button type="button" disabled={busy||!text.trim()} onClick={async()=>{const turn=++request.current,original=identity;setBusy(true);try{
      const result=await post<Config>('/voices/samples/quote',payload);if(turn===request.current&&original===current.current){setQuote(result);setApproved(false);setError('');}
    }catch(e){if(turn===request.current)setError((e as Error).message);}finally{if(turn===request.current)setBusy(false);}}}>Рассчитать образец голоса</button>
    {quote&&<><p className="microcopy">{quote.request.provider} · {quote.request.model} · {quote.request.voice} · {quote.request.language}. {quote.cached?'Готовый проверенный кэш':`Резерв $${Number(quote.price.reserved_usd).toFixed(6)}`}. {quote.request.provider!=='local'?'Темп провайдера; изменение скорости этим адаптером не поддерживается.':''}</p>
      <p>Вход TTS: <span>{quote.pronunciation.synthesis_text}</span></p>
      {quote.pronunciation.warnings?.map((warning:string)=><p key={warning}>{warning}</p>)}
      {quote.requires_approval&&<label><input type="checkbox" checked={approved} onChange={e=>setApproved(e.target.checked)}/>Разрешаю только этот образец с резервом ${Number(quote.price.reserved_usd).toFixed(6)}</label>}
      <button type="button" disabled={busy||(quote.requires_approval&&!approved)} onClick={()=>void run()}>Прослушать голос{quote.cached?' · из кэша':''}</button>
    </>}
    {sample&&<><audio controls src={sample.audio_url} aria-label="Образец выбранного голоса"/><p className="microcopy">{sample.language} · {Number(sample.duration).toFixed(2)} с · {sample.cached?'повтор без API':'создан'} · качество произношения не оценено автоматически.</p></>}
    {error&&<p role="alert">{error}</p>}
  </div>;
}
