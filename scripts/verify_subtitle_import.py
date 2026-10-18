"""Produce external timestamp JSON from individually synthesized word clips.

This is a deterministic import fixture, NOT ASR/forced alignment/natural phrase
quality evidence. Every word interval is measured from its actual source WAV.
Heavy media stays outside Git; a short reproducible manifest stays in docs.
"""
from pathlib import Path
import argparse,hashlib,json,subprocess,sys,wave
import numpy as np
ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from studio.languages import espeak_executable
from studio.runtime import ffmpeg


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--output',type=Path,default=Path('/workspace/felinema-v7-evidence/subtitles/import'))
    parser.add_argument('--metadata-dir',type=Path,default=ROOT/'docs/demo/v7/subtitle-import')
    args=parser.parse_args()
    output=args.output.resolve();output.mkdir(parents=True,exist_ok=True)
    docs=args.metadata_dir.resolve();docs.mkdir(parents=True,exist_ok=True)
    voice=espeak_executable()
    if not voice:raise RuntimeError('eSpeak NG required')
    rate=None;pieces=[];cursor=0;words=[];source_records=[]
    for index,text in enumerate(['Маяк','покажет','путь','домой.']):
        file=output/f'word-{index+1}.wav'
        subprocess.run([voice,'-v','ru','-s','145','-w',str(file),text],check=True,capture_output=True)
        with wave.open(str(file)) as audio:
            assert audio.getsampwidth()==2 and audio.getnchannels()==1
            current=audio.getframerate();assert rate is None or rate==current;rate=current
            samples=np.frombuffer(audio.readframes(audio.getnframes()),dtype='<i2')
        active=np.flatnonzero(np.abs(samples.astype(np.int32))>120)
        assert len(active)>0
        # Preserve a short acoustic margin; these are source-clip bounds,
        # independently measured, not guessed subdivisions of a full phrase.
        samples=samples[max(0,active[0]-round(rate*.015)):min(len(samples),active[-1]+round(rate*.025))]
        silence=np.zeros(round(rate*.18),dtype='<i2');pieces.append(silence);cursor+=len(silence)
        start=cursor/rate;pieces.append(samples);cursor+=len(samples)
        words.append({'start':start,'end':cursor/rate,'text':text})
        source_records.append({'file':str(file),'sha256':hashlib.sha256(file.read_bytes()).hexdigest(),'kept_samples':len(samples)})
    pieces.append(np.zeros(round(rate*.3),dtype='<i2'));joined=np.concatenate(pieces)
    wav=output/'words.wav'
    with wave.open(str(wav),'wb') as audio:
        audio.setnchannels(1);audio.setsampwidth(2);audio.setframerate(rate);audio.writeframes(joined.tobytes())
    duration=len(joined)/rate
    document={'cues':[{'start':words[0]['start'],'end':words[-1]['end'],'text':' '.join(w['text'] for w in words),'words':words}],
        'provenance':'Each word is a separately generated real eSpeak source clip. Exact assembled clip sample bounds, not natural continuous-speech forced alignment.'}
    (docs/'timestamps.json').write_text(json.dumps(document,ensure_ascii=False,indent=2)+'\n')
    video=output/'speech.mp4'
    subprocess.run([ffmpeg(),'-v','error','-y','-f','lavfi','-i',f'testsrc2=s=640x360:r=24:d={duration}',
        '-i',str(wav),'-map','0:v','-map','1:a','-c:v','libx264','-threads','1','-preset','veryfast','-pix_fmt','yuv420p','-c:a','aac','-t',str(duration),str(video)],check=True)
    report={'audio_duration':duration,'sample_rate':rate,'audio_sha256':hashlib.sha256(wav.read_bytes()).hexdigest(),
        'video':str(video),'video_sha256':hashlib.sha256(video.read_bytes()).hexdigest(),'source_words':source_records,
        'method':document['provenance'],'speech_listened':False,'native_speech_quality_verified':False,'provider_requests':0}
    (docs/'fixture.json').write_text(json.dumps(report,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps({'duration':duration,'video':str(video),'words':len(words)}))


if __name__=='__main__':main()
