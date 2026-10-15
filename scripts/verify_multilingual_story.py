"""Create real offline RU/EN/Arabic/Chinese Story fixtures, never live AI samples.

Run: XDG_CACHE_HOME=/workspace/.cache .venv/bin/python scripts/verify_multilingual_story.py
Requires installed eSpeak NG, FFmpeg/libass and the named Noto/DejaVu fonts.
"""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import time
import wave

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))

from PIL import Image,ImageDraw
import numpy as np
from fontTools.ttLib import TTFont

from autotube.models import StoryConfig
from autotube.story import run_story
from studio.languages import espeak_executable,local_voices,validate_voice
from studio.media import probe
from studio.models import Subtitles
from studio.runtime import JobContext,atomic_json,ffmpeg
from studio.subtitles import fallback_font

CASES=[
    ('ru','ru','Свет маяка',['Вечером кот пошёл за огоньком у моря.','Маяк указал дорогу домой, где его уже ждали друзья.']),
    ('en-US','en-us','The lighthouse',['At dusk, the cat followed a light beside the sea.','The lighthouse guided her home, where her friends were waiting.']),
    ('ar','ar','ضوء المنارة',['عند الغروب، تبعت القطة ضوءًا قرب البحر.','أرشدتها المنارة إلى البيت، حيث كان أصدقاؤها ينتظرونها.']),
    ('zh-CN','cmn','灯塔的光',['傍晚，小猫沿着海边追寻一束灯光。','灯塔照亮了回家的路，朋友们正在门口等它。']),
]


def command(args,**kwargs):
    return subprocess.run(args,capture_output=True,text=True,encoding='utf-8',errors='replace',check=True,timeout=kwargs.pop('timeout',180),**kwargs)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=ROOT/'docs/demo/v7/multilingual')
    parser.add_argument('--work-dir',type=Path,default=Path('/tmp/felinema-multilingual-v7'))
    parser.add_argument('--render-revision',default='',help='New local render folder using the existing media cache (letters, digits and hyphens).')
    args=parser.parse_args();output=args.output.resolve();work=args.work_dir.resolve()
    if args.render_revision and (not args.render_revision.replace('-','').isalnum()):
        parser.error('--render-revision accepts letters, digits and hyphens only')
    output.mkdir(parents=True,exist_ok=True);work.mkdir(parents=True,exist_ok=True)
    engine=espeak_executable()
    if not engine:raise RuntimeError('Install eSpeak NG or configure FELINEMA_ESPEAK before running verification')
    catalog=local_voices()
    report={'kind':'real_local_multilingual_story_render','provider_requests':0,'published':False,
        'voices_discovered_before_story_preflight':len(catalog),'engine':engine,
        'engine_sha256':hashlib.sha256(Path(engine).read_bytes()).hexdigest(),
        'story_source_sha256':hashlib.sha256((ROOT/'autotube/story.py').read_bytes()).hexdigest(),
        'subtitle_source_sha256':hashlib.sha256((ROOT/'studio/subtitles.py').read_bytes()).hexdigest(),
        'render_revision':args.render_revision,
        'cases':[], 'limitations':['Procedural animation fixtures, not neural I2V or arbitrary-niche generation.',
            'Speech files were measured and decoded, not evaluated by native speakers or audited for pronunciation.',
            'Subtitle intervals use measured phrase audio; no word-alignment quality claim.',
            'Linux execution only; no Windows or external provider verification.']}
    tiles=[]
    for locale,voice,title,blocks in CASES:
        selected=validate_voice('local','espeak-ng',locale,voice)
        settings=StoryConfig(title=title,language=locale,voice=voice,script_text='\n\n'.join(blocks),
            story_blocks=[{'block_id':f'block-{i+1}','text':text,'heading':title} for i,text in enumerate(blocks)],
            generation_count=2,target_duration_seconds=12,output_resolution='720p',animation_resolution='480p',
            animation_provider='demo',image_provider='demo',text_provider='local_rules',tts_provider='local',
            clip_seconds=3,thumbnail=False,max_video_budget_usd=0,paid_generation_approved=False,
            subtitle_style=Subtitles(font='DejaVu Sans',size=42,position='bottom',max_lines=2,background=True))
        folder=work/locale
        if args.render_revision:folder=folder/args.render_revision
        artifact=output/locale;artifact.mkdir(parents=True,exist_ok=True)
        ctx=JobContext(work/'data','multilingual-'+locale,lambda _:None,lambda:False,lambda *_:None)
        started=time.monotonic();result=run_story(settings,folder,ctx)
        measured=probe(folder/'output.mp4')
        decoded=command([ffmpeg(),'-v','error','-i',str(folder/'output.mp4'),'-map','0:v:0','-map','0:a:0','-f','null','-'])
        assert not decoded.stderr.strip()
        assert measured['has_audio'] and (measured['width'],measured['height'])==(1280,720)
        assert len(result['plan']['scenes'])==2 and result['plan']['narration_script']==settings.script_text
        captions=json.loads((folder/'captions.json').read_text())
        assert ' '.join(c['text'] for c in captions['cues']).split()==' '.join(blocks).split()
        families=sorted({cue['font'] for cue in captions['renderer_cues']})
        expected=fallback_font(settings.script_text)
        assert families==[expected],(locale,families,expected)
        font=command(['fc-match','-f','%{file}\n%{index}\n',expected]).stdout.splitlines()
        path=Path(font[0]);index=int(font[1] or 0)
        with TTFont(path,fontNumber=index) as file:
            missing=sorted({char for char in settings.script_text if not char.isspace() and ord(char) not in file.getBestCmap()})
        assert not missing,(locale,missing)
        # Ask the actual libass build to select the recorded family on the real
        # generated ASS. Its diagnostics are evidence, not a mock font claim.
        font_probe=command([ffmpeg(),'-hide_banner','-loglevel','info','-f','lavfi','-i','color=c=black:s=1280x720:r=24:d=1',
            '-vf',f'ass={folder / "captions.ass"}', '-frames:v','1','-f','null','-'])
        assert 'Glyph 0x' not in font_probe.stderr and 'failed to find' not in font_probe.stderr
        (artifact/'libass-fonts.log').write_text(font_probe.stderr)
        with wave.open(str(folder/'narration.wav'),'rb') as wav:
            assert wav.getsampwidth()==2
            samples=np.frombuffer(wav.readframes(wav.getnframes()),dtype='<i2').astype(float)
            rms=float(np.sqrt(np.mean(samples*samples)))
            audio_seconds=wav.getnframes()/wav.getframerate()
        assert rms>100 and abs(audio_seconds-result['duration'])<.12
        for name in ['output.mp4','narration.wav','captions.ass','captions.srt','captions.vtt','captions.json','plan.json','metadata.json','production.json']:
            shutil.copy2(folder/name,artifact/name)
        pixel_probes=[]
        for i,scene in enumerate(result['plan']['scenes']):
            second=(scene['render_start']+scene['render_end'])/2
            frame=artifact/f'scene-{i+1}.jpg'
            command([ffmpeg(),'-v','error','-y','-ss',str(second),'-i',str(artifact/'output.mp4'),'-frames:v','1','-threads','1',str(frame)])
            tiles.append((locale,i+1,second,frame))
            region=np.asarray(Image.open(frame))[640:710]
            ys,xs=np.nonzero(np.all(region>220,axis=2))
            pixel_probes.append({'frame':i+1,'roi':[0,640,1280,710],
                'bright_text_bbox':[int(xs.min()),int(ys.min()+640),int(xs.max()+1),int(ys.max()+641)] if len(xs) else None,
                'measurement':'Bright-pixel bbox in bottom caption band; JPEG threshold, not a font-size equivalence guarantee.'})
        record={'locale':locale,'requested_voice':voice,'selected_voice':selected,'duration':measured['duration'],
            'audio_seconds':audio_seconds,'audio_rms_pcm16':round(rms,2),'subtitle_fonts':families,
            'font_file':str(path),'font_index':index,'font_sha256':hashlib.sha256(path.read_bytes()).hexdigest(),
            'missing_glyphs':missing,'libass_fontselect':[line.strip() for line in font_probe.stderr.splitlines() if 'fontselect:' in line],
            'measured':measured,'elapsed_seconds':round(time.monotonic()-started,3),'decode':'all video and audio streams passed',
            'subtitle_text_preserved':True,'block_count':2,'native_speech_quality_verified':False,
            'cache_hits':result['cache_hits'],'completed_result_reused':result.get('completed_result_reused',False),
            'renderer_sizes':[{'font':cue['font'],'font_size':cue.get('font_size'),
                'automatic_font_scale':cue.get('automatic_font_scale')} for cue in captions['renderer_cues']],
            'caption_pixel_probes':pixel_probes,
            'video_sha256':hashlib.sha256((artifact/'output.mp4').read_bytes()).hexdigest(),'output':str((artifact/'output.mp4').relative_to(output))}
        report['cases'].append(record);atomic_json(output/'verification.json',report)
        print(json.dumps({'locale':locale,'duration':record['duration'],'font':families,'decoded':True}),flush=True)
    sheet=Image.new('RGB',(1280,4*390),'#121723')
    for row in range(4):
        for col in range(2):
            locale,index,second,frame=tiles[row*2+col]
            tile=Image.open(frame).resize((640,360));sheet.paste(tile,(col*640,row*390+30))
            ImageDraw.Draw(sheet).text((col*640+12,row*390+8),f'{locale} / block {index} / {second:.2f}s',fill='white')
    sheet.save(output/'contact-sheet.jpg',quality=92)
    atomic_json(output/'verification.json',report)


if __name__=='__main__':main()
