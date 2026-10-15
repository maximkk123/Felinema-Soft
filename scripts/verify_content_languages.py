"""Real offline RU source -> provided EN voice -> AR captions -> DE packaging.

Author-supplied translations, measured phrase timing, no paid APIs or ASR claim.
"""
from __future__ import annotations
import hashlib,json,subprocess,sys,wave
from pathlib import Path
from PIL import Image,ImageDraw
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from autotube.models import StoryConfig
from autotube.story import run_story
from studio.runtime import JobContext,ffmpeg
from studio.models import Subtitles

SOURCE=['Вечером маяк зажёг свет.','Лодка вернулась домой.']
SPOKEN=['At dusk, the lighthouse lit the shore.','The boat returned home.']
CAPTIONS=['عند الغروب، أضاءت المنارة الشاطئ.','عاد القارب إلى البيت.']


def variant(ident,source,target):return {'source_id':ident,'source_text':source,'text':target,'revision':'authored-example-v1'}


def settings():
    description='\n\n'.join(SPOKEN)
    return StoryConfig(title='Свет маяка',language='ru',voice='en-us',tts_provider='local',text_provider='local_rules',
        script_text='\n\n'.join(SOURCE),story_blocks=[{'block_id':f'block-{i+1}','text':text,'heading':['Начало','Домой'][i]} for i,text in enumerate(SOURCE)],
        generation_count=2,target_duration_seconds=10,output_resolution='720p',animation_provider='demo',image_provider='demo',
        clip_seconds=3,thumbnail=True,max_video_budget_usd=0,paid_generation_approved=False,
        language_profile={'script_language':'ru','voice_locale':'en-US','subtitle_language':'ar','packaging_language':'de'},
        subtitle_style=Subtitles(size=52,background=True,word_mode='highlight'),
        translations={'narration':{'segments':[variant(f'block-{i+1}',a,b) for i,(a,b) in enumerate(zip(SOURCE,SPOKEN))]},
          'subtitles':{'segments':[variant(f'cue-{i+1:06d}',a,b) for i,(a,b) in enumerate(zip(SPOKEN,CAPTIONS))]},
          'packaging':{'segments':[variant('title','Свет маяка','Das Licht des Leuchtturms'),variant('description',description,'Am Abend erhellte der Leuchtturm die Küste.\n\nDas Boot kehrte nach Hause zurück.'),
              variant('tag-001','Felinema','Felinema'),variant('tag-002','en-US','en-US'),variant('chapter-001','Начало','Am Abend'),variant('chapter-002','Домой','Nach Hause')]}})


def main():
    work=Path('/workspace/felinema-v7-evidence/content-languages');docs=ROOT/'docs/demo/v7/content-languages'
    work.mkdir(parents=True,exist_ok=True);docs.mkdir(parents=True,exist_ok=True)
    config=settings();(docs/'config.json').write_text(config.model_dump_json(indent=2))
    ctx=JobContext(work/'data','content-languages-example',lambda _:None,lambda:False,lambda *_:None)
    output=work/'result';result=run_story(config,output,ctx)
    subprocess.run([ffmpeg(),'-v','error','-i',str(output/'output.mp4'),'-map','0:v:0','-map','0:a:0','-f','null','-'],check=True)
    captions=json.loads((output/'captions.json').read_text());metadata=json.loads((output/'metadata.json').read_text());spoken=json.loads((output/'spoken-cues.json').read_text())
    assert result['plan']['original_script']=='\n\n'.join(SOURCE)
    assert result['plan']['narration_script']=='\n\n'.join(SPOKEN)
    assert [cue['text'] for cue in captions['cues']]==CAPTIONS
    assert all(not cue['words'] for cue in captions['cues'])
    assert [(c['start'],c['end']) for c in captions['cues']]==[(c['start'],c['end']) for c in spoken['cues']]
    assert metadata['language']=='de' and metadata['audio_language']=='en-US' and metadata['title']=='Das Licht des Leuchtturms'
    with wave.open(str(output/'narration.wav')) as audio:
        samples=np.frombuffer(audio.readframes(audio.getnframes()),dtype='<i2').astype(float);rms=float(np.sqrt(np.mean(samples*samples)))
    assert rms>100
    tiles=[]
    for i,cue in enumerate(captions['cues']):
        time=(cue['start']+cue['end'])/2;frame=output/f'frame-{i+1}.png'
        subprocess.run([ffmpeg(),'-v','error','-y','-ss',str(time),'-i',str(output/'output.mp4'),'-frames:v','1','-threads','1',str(frame)],check=True)
        tiles.append(Image.open(frame).resize((640,360)))
    sheet=Image.new('RGB',(1280,390),'#121723');draw=ImageDraw.Draw(sheet)
    for i,tile in enumerate(tiles):sheet.paste(tile,(i*640,30));draw.text((i*640+12,8),f'RU source / EN voice / AR phrase {i+1} / DE metadata',fill='white')
    sheet.save(docs/'contact-sheet.jpg',quality=92)
    for name in ['narration-translation.json','subtitle-translation.json','packaging-translation.json','spoken-cues.json','captions.json','metadata.json','thumbnail.json']:
        if (output/name).exists():(docs/name).write_bytes((output/name).read_bytes())
    report={'output':str(output/'output.mp4'),'output_sha256':hashlib.sha256((output/'output.mp4').read_bytes()).hexdigest(),
        'source_sha256':hashlib.sha256(config.script_text.encode()).hexdigest(),'source_text_preserved':True,
        'audio_rms_pcm16':round(rms,2),'full_av_decode':'passed','cue_intervals_preserved':True,'translated_word_timestamps':False,
        'translation_method':'author_supplied','semantic_fidelity_verified':False,'native_speech_review':False,'provider_requests':0,'published':False,'duration':result['duration']}
    (docs/'verification.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n');print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':main()
