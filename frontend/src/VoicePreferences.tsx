import {useEffect,useState} from 'react';
import type {Config} from './api';
const KEY='felinema.voice-preferences.v1';
function read():Config[]{try{const value=JSON.parse(localStorage.getItem(KEY)||'{}');return value.version===1&&Array.isArray(value.voices)?value.voices.filter((row:Config)=>['local','fal','openai','elevenlabs'].includes(row.tts_provider)&&[row.language,row.voice,row.tts_model].every(x=>typeof x==='string'&&x.length<201)).slice(0,24):[];}catch{return [];}}
export function VoicePreferences({config:c,onChange}:{config:Config;onChange:(patch:Config)=>void}){
 const [voices,setVoices]=useState(read);const [error,setError]=useState('');
 useEffect(()=>{const update=()=>setVoices(read());window.addEventListener('storage',update);return()=>window.removeEventListener('storage',update);},[]);
 const current={language:c.language||'ru',voice:c.voice||'',tts_provider:c.tts_provider||'local',tts_model:c.tts_model||'system'};
 const save=(items:Config[])=>{try{localStorage.setItem(KEY,JSON.stringify({version:1,voices:items}));setVoices(items);setError('');}catch{setError('Браузер не разрешил сохранить голос.');}};
 return <div aria-label="Сохранённые голоса"><button type="button" disabled={!c.voice} onClick={()=>save([current,...voices.filter(row=>JSON.stringify(row)!==JSON.stringify(current))].slice(0,24))}>Запомнить этот голос</button>
  {voices.map((row,index)=><span key={JSON.stringify(row)}><button type="button" onClick={()=>onChange({...row,paid_generation_approved:false})}>{row.language} · {row.tts_provider} · {row.voice}</button><button type="button" aria-label={`Удалить сохранённый голос ${index+1}`} onClick={()=>save(voices.filter((_,i)=>i!==index))}>×</button></span>)}
  {error&&<p>{error}</p>}<p className="microcopy">Сохраняются locale, голос и модель; выбор не запускает API и не меняет словарь канала.</p></div>;
}
