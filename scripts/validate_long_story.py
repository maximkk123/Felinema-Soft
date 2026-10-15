"""Long offline Story timing/speech evidence; no API or neural-quality claim."""
from __future__ import annotations

import argparse
import hashlib
import json
from pathlib import Path
import re
import sys
import time
import wave

import numpy as np
from PIL import Image, ImageDraw

sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from autotube.models import StoryConfig
from autotube.story import run_story
from studio.media import verify_video
from studio.runtime import JobContext, atomic_json, ffmpeg


def file_hash(path):
    digest=hashlib.sha256()
    with Path(path).open('rb') as source:
        for part in iter(lambda:source.read(1024*1024),b''):digest.update(part)
    return digest.hexdigest()


def compare_complete_audio(reference_path, decoded_path, scenes):
    """Check all narration samples, including speech outside the 60 excerpts."""
    checks=[]
    with wave.open(str(reference_path),'rb') as reference,wave.open(str(decoded_path),'rb') as actual:
        assert reference.getparams()[:3]==actual.getparams()[:3]==(1,2,48000)
        assert actual.getnframes()>=reference.getnframes()
        decoded_samples=actual.getnframes()
        for scene in scenes:
            start=round(scene['start']*48000);end=round(scene['end']*48000)
            reference.setpos(start);actual.setpos(start)
            left=np.frombuffer(reference.readframes(end-start),dtype='<i2').astype(np.float64)
            right=np.frombuffer(actual.readframes(end-start),dtype='<i2').astype(np.float64)
            assert len(left)==len(right)==end-start
            windows=[]
            for offset in range(0,len(left),5*48000):
                a,b=left[offset:offset+5*48000],right[offset:offset+5*48000]
                if np.max(np.abs(a))==0:
                    assert np.sqrt(np.mean(b*b))<10, 'Silent source interval became audible'
                    continue
                similarity=float(np.corrcoef(a,b)[0,1])
                assert np.isfinite(similarity) and similarity>.90, f'Audio discontinuity in {scene["block_id"]} at {offset/48000}s: {similarity}'
                windows.append(similarity)
            whole=float(np.corrcoef(left,right)[0,1])
            assert whole>.95
            checks.append({'block_id':scene['block_id'],'samples':len(left),'whole_block_correlation':whole,
                           'checked_audio_windows':len(windows),'minimum_window_correlation':min(windows)})
    return {'decoded_final_samples':decoded_samples,'blocks':checks,'all_samples_compared':True,
            'minimum_block_correlation':min(b['whole_block_correlation'] for b in checks),
            'minimum_window_correlation':min(b['minimum_window_correlation'] for b in checks)}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,required=True)
    parser.add_argument('--cached-rebuild',action='store_true',help='Change caption delivery and rebuild only from ready generated materials; poison all generators')
    args=parser.parse_args();destination=args.output.resolve();destination.mkdir(parents=True,exist_ok=True)
    source=Path(__file__).resolve().parents[1]/'docs/validation/v7/story/longform-source.txt'
    parts=re.split(r'^## ',source.read_text(encoding='utf-8'),flags=re.M)[1:]
    blocks=[]
    for index,part in enumerate(parts):
        heading,text=part.split('\n',1)
        blocks.append({'block_id':f'harbor-{index+1:02d}','heading':heading,'text':text.strip(),
                       'visual_prompt':f'Illustrated harbor chapter {index+1}: '+heading,
                       'motion_prompt':'Explicit procedural test: drifting light and moving environmental shapes; not neural I2V.'})
    assert len(blocks)==20
    config=StoryConfig(title='The Harbor Ledger — original long-form offline test',language='en',voice='en',speech_speed=150,
        script_text='\n\n'.join(block['text'] for block in blocks),story_blocks=blocks,generation_count=20,
        text_provider='local_rules',image_provider='demo',animation_provider='demo',animation_resolution='480p',
        image_size_mode='custom',image_width=854,image_height=480,output_resolution='480p',clip_seconds=3,
        thumbnail=False,paid_generation_approved=False,max_video_budget_usd=0,target_duration_seconds=1500)
    if args.cached_rebuild:
        config=config.model_copy(update={'generation_policy':'cache_only','subtitle_font_size':50})
        from autotube import story,illustrations,local_animation
        from studio import openai_images
        def forbidden(*args,**kwargs):raise AssertionError('Cache-only long rebuild attempted generation')
        story._local_speech=forbidden;illustrations.render_illustration=forbidden
        local_animation.procedural_animation=forbidden;local_animation.generate_local_animation=forbidden
        openai_images.generate_openai_image=forbidden
    atomic_json(destination/('config-rebuilt.json' if args.cached_rebuild else 'config.json'),config.model_dump())
    last=[None]
    def progress(value,stage,message):
        if not message.startswith('FFmpeg') and (stage!=last[0] or stage in {'voice','render'}):
            print(json.dumps({'progress':round(value,3),'stage':stage,'message':message},ensure_ascii=False),flush=True)
        last[0]=stage
    ctx=JobContext(destination/'data','long-story-offline',lambda _:None,lambda:False,progress)
    started=time.monotonic();output=destination/('rebuilt' if args.cached_rebuild else 'output')
    loaded_code_sha=file_hash(Path(__file__).resolve().parents[1]/'autotube/story.py')
    result=run_story(config,output,ctx)
    if args.cached_rebuild:
        assert result['cache_hits']=={'audio':20,'images':20,'motion':20}
    scenes=result['plan']['scenes']
    assert result['duration']>=1200, 'This acceptance run must exceed twenty minutes of actual audio/video'
    assert len(scenes)==20 and all(scene['requested_motion_mode']=='demo' for scene in scenes)
    captions=json.loads((output/'subtitle_cues.json').read_text())['cues']
    assert ' '.join(c['text'] for c in captions).split()==config.script_text.split()
    expected=hashlib.sha256();expected_samples=0
    for scene in scenes:
        with wave.open(scene['voice']['source'],'rb') as voice:
            assert voice.getparams()[:3]==(1,2,48000)
            expected_samples+=voice.getnframes()
            while data:=voice.readframes(240000):expected.update(data)
    combined=hashlib.sha256()
    with wave.open(str(output/'narration.wav'),'rb') as voice:
        assert voice.getnframes()==expected_samples
        while data:=voice.readframes(240000):combined.update(data)
    assert expected.hexdigest()==combined.hexdigest(), 'Every complete block PCM must survive the full narration concatenation'
    decoded=destination/'decoded-final-audio.wav'
    ctx.run([ffmpeg(),'-nostdin','-v','error','-y','-i',str(output/'output.mp4'),'-vn','-ar','48000','-ac','1','-c:a','pcm_s16le',str(decoded)],timeout=900)
    continuity=compare_complete_audio(output/'narration.wav',decoded,scenes)
    sample_dir=destination/('samples-rebuilt' if args.cached_rebuild else 'samples');sample_dir.mkdir(exist_ok=True)
    contact=Image.new('RGB',(750,20*166),'#17202b');draw=ImageDraw.Draw(contact)
    records=[]
    with wave.open(str(output/'narration.wav'),'rb') as reference,wave.open(str(decoded),'rb') as actual:
        assert actual.getnframes()>=expected_samples
        for index,scene in enumerate(scenes):
            scene_captions=[cue for cue in captions if cue['block_id']==scene['block_id']]
            assert ' '.join(c['text'] for c in scene_captions).split()==scene['narration'].split()
            if index:assert scene['start']==scenes[index-1]['end']
            verification=verify_video(output/(scene['id']+'.mp4'),ctx=ctx)
            samples=[]
            for column,(label,when) in enumerate([('beginning',scene['start']+.2),('middle',(scene['start']+scene['end'])/2-1),('end',scene['end']-2.2)]):
                start=round(when*48000);length=2*48000
                reference.setpos(start);actual.setpos(start)
                reference_pcm=reference.readframes(length);actual_pcm=actual.readframes(length)
                left=np.frombuffer(reference_pcm,dtype='<i2').astype(np.float64)
                right=np.frombuffer(actual_pcm,dtype='<i2').astype(np.float64)
                assert len(left)==len(right)==length
                correlation=float(np.corrcoef(left,right)[0,1])
                assert np.isfinite(correlation) and correlation>.90, f'Final AAC differs from complete narration in {scene["block_id"]}/{label}: {correlation}'
                wav=sample_dir/f'{scene["block_id"]}-{label}.wav'
                with wave.open(str(wav),'wb') as excerpt:
                    excerpt.setnchannels(1);excerpt.setsampwidth(2);excerpt.setframerate(48000);excerpt.writeframes(actual_pcm)
                frame=sample_dir/f'{scene["block_id"]}-{label}.jpg'
                ctx.run([ffmpeg(),'-nostdin','-v','error','-y','-ss',f'{when:.6f}','-i',str(output/'output.mp4'),'-frames:v','1','-q:v','3',str(frame)],timeout=120)
                with Image.open(frame) as image:contact.paste(image.resize((250,140)),(column*250,index*166+22))
                draw.text((column*250+4,index*166+4),f'{index+1:02d} {label} {when:.2f}s',fill='white')
                samples.append({'position':label,'timestamp_seconds':when,'pcm_correlation_with_full_reference':correlation,'audio':str(wav),'audio_sha256':file_hash(wav),'frame':str(frame),'frame_sha256':file_hash(frame)})
            records.append({'block_id':scene['block_id'],'heading':scene['heading'],'words':len(scene['narration'].split()),
                'text_sha256':hashlib.sha256(scene['narration'].encode()).hexdigest(),'end_anchor':' '.join(scene['narration'].split()[-14:]),
                'start':scene['start'],'end':scene['end'],'measured_voice_seconds':scene['voice']['measured_seconds'],
                'full_segment_decode':verification,'motion_mode':'procedural_demo','source_image_sha256':scene['image']['sha256'],
                'source_motion_sha256':scene['clips'][0]['sha256'],'samples':samples})
            print(json.dumps({'verified_block':index+1,'end_seconds':scene['end'],'minimum_audio_correlation':min(s['pcm_correlation_with_full_reference'] for s in samples)}),flush=True)
    contact.save(destination/('all-block-samples-rebuilt.jpg' if args.cached_rebuild else 'all-block-samples.jpg'),quality=90)
    report={'scope':'Actual original English narration and full long timeline; explicit local procedural media, not neural I2V/artistic acceptance',
        'source':str(source),'source_sha256':file_hash(source),'original_story_words':len(config.script_text.split()),'blocks':records,
        'duration_seconds':result['duration'],'output':str(output/'output.mp4'),'output_sha256':file_hash(output/'output.mp4'),
        'output_bytes':(output/'output.mp4').stat().st_size,'full_video_decode':json.loads((output/'verification.json').read_text()),
        'narration_samples':expected_samples,'narration_pcm_sha256':expected.hexdigest(),'all_complete_block_pcm_preserved':True,
        'all_caption_words_preserved':True,'all_sixty_audio_samples_match_reference':True,'complete_audio_continuity':continuity,'samples_visual_reviewed':False,
        'paid_api_calls':0,'published':False,'new_neural_inference':False,'speech_provider':'local eSpeak','speech_speed':150,
        'elapsed_seconds':time.monotonic()-started,'code_sha256':loaded_code_sha,'cache_hits':result['cache_hits'],'cache_only_rebuild':args.cached_rebuild,
        'limits':['Complete PCM assembly, decoded final sample coverage and whole-block/window waveform comparison verify audio continuity; no ASR transcription or human review of every spoken word is claimed.',
                  'Procedural scenes do not demonstrate semantic illustration, neural object motion, GPU, native 4K or Adobe quality.']}
    report_path=destination/('longform-rebuilt-report.json' if args.cached_rebuild else 'longform-report.json')
    atomic_json(report_path,report)
    print(json.dumps({'report':str(report_path),'duration':result['duration'],'blocks':20,'words':len(config.script_text.split())}),flush=True)


if __name__=='__main__':main()
