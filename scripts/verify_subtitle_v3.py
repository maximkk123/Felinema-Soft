"""Render reproducible native-caption evidence, with explicit alignment limits.

FELINEMA_ESPEAK=/path/to/espeak-ng .venv/bin/python scripts/verify_subtitle_v3.py --output /workspace/felinema-v7-evidence/subtitles
Gallery timing is illustrative. Speech samples use measured phrase audio;
word-specific templates correctly fall back instead of inventing alignment.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import subprocess
import sys
import wave
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, ImageDraw, ImageFont
from studio.languages import espeak_executable
from studio.models import Cue
from studio.runtime import JobContext, ffmpeg
from studio.media import probe
from studio.subtitle_styles import StyleStore, render_style_preview
from studio.subtitles import write_subtitles


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def animation_sheet(root):
    """Extract repeatable phases from actual encoded gallery MP4 files."""
    folder=root/"animation-frames";folder.mkdir(exist_ok=True)
    ids=["bounce_caption","reveal_phrase","slide_plate","soft_focus","focus_word","typewriter"]
    times=[.292,.375,.5,.75,1.2,2.625]
    sheet=Image.new("RGB",(1920,150*len(ids)),(20,30,26));draw=ImageDraw.Draw(sheet)
    font=ImageFont.truetype(str(Path(__file__).resolve().parents[1]/"assets/fonts/DejaVuSans.ttf"),13)
    for row,ident in enumerate(ids):
        for column,timestamp in enumerate(times):
            path=folder/f"{ident}-{timestamp}.png"
            subprocess.run([ffmpeg(),"-v","error","-y","-ss",str(timestamp),"-i",str(root/"gallery"/ident/"preview.mp4"),"-frames:v","1",str(path)],check=True,timeout=30)
            with Image.open(path) as frame:picture=frame.convert("RGB").crop((0,100,640,360)).resize((320,130))
            sheet.paste(picture,(column*320,row*150))
            draw.text((column*320+4,row*150+132),f"{ident}  {timestamp:.3f}s",font=font,fill="white")
    sheet.save(root/"animation-phases.jpg")


def main():
    parser=argparse.ArgumentParser()
    parser.add_argument("--output",type=Path,required=True)
    parser.add_argument("--gallery-only",action="store_true")
    args=parser.parse_args();root=args.output.resolve();root.mkdir(parents=True,exist_ok=True)
    context=JobContext(root,"subtitle-verification",lambda _:None,lambda:False,lambda *_:None)
    store=StyleStore(root/"state");catalog=store.catalog();manifest={"api_spend_usd":0,"renderer":"native_libass","gallery":[],"speech":[],"limits":["Gallery word timestamps are illustrative, not speech alignment.","Speech samples use measured phrase boundaries; word highlighting is deliberately a phrase fallback.","Moving testsrc2 is synthetic test imagery, not a film-quality/edit/reference acceptance.","4K is native text/layout over generated test imagery, not restoration of low-resolution footage.","No GoldStudio/user reference comparison or AE host validation is claimed."]}
    if args.gallery_only and (root/"manifest.json").is_file():
        previous=json.loads((root/"manifest.json").read_text())
        manifest["speech"]=[item for item in previous.get("speech",[]) if (root/item["video"]).is_file() and digest(root/item["video"])==item["sha256"]]
        if previous.get("narration_audio_sha256"):manifest["narration_audio_sha256"]=previous["narration_audio_sha256"]
    sheet=Image.new("RGB",(1280,180*8),(20,30,26));draw=ImageDraw.Draw(sheet)
    font=ImageFont.truetype(str(Path(__file__).resolve().parents[1]/"assets/fonts/DejaVuSans.ttf"),14)
    for index,item in enumerate(catalog):
        folder=root/"gallery"/item["id"]
        video=render_style_preview(store.apply(item["id"]),folder,context)
        frame=folder/"frame.png"
        context.run([ffmpeg(),"-v","error","-y","-ss","0.9","-i",str(video),"-frames:v","1",str(frame)],timeout=30)
        image=Image.open(frame).convert("RGB").resize((320,160))
        x=index%4*320;y=index//4*180;sheet.paste(image,(x,y));draw.text((x+5,y+162),item["name"],font=font,fill="white")
        manifest["gallery"].append({"id":item["id"],"family":item["behavior_family"],"video":str(video.relative_to(root)),"sha256":digest(video),"probe":probe(video)})
    sheet.save(root/"gallery-contact-sheet.jpg")
    animation_sheet(root)
    if not args.gallery_only:
        espeak=espeak_executable()
        if not espeak:raise RuntimeError("Set FELINEMA_ESPEAK to the installed multilingual espeak-ng executable")
        speech=root/"speech";speech.mkdir(exist_ok=True)
        phrases=["Александра Станиславовна рассказывает новую историю.","На станции нашли один миллион двести тысяч писем.","Каждая история начинается с первого шага."]
        cues=[];parts=[];cursor=0
        for index,text in enumerate(phrases):
            path=speech/f"phrase-{index+1}.wav"
            subprocess.run([espeak,"-v","ru","-s","155","-w",str(path),"--stdin"],input=text.encode(),check=True,capture_output=True,timeout=30)
            with wave.open(str(path),"rb") as wav:
                frames=wav.readframes(wav.getnframes());params=wav.getparams();duration=wav.getnframes()/wav.getframerate()
            parts.append(frames);cues.append(Cue(start=cursor,end=cursor+duration,text=text,speaker="Александра"));cursor+=duration
        audio=speech/"narration.wav"
        with wave.open(str(audio),"wb") as wav:
            wav.setparams(params)
            for frames in parts:wav.writeframes(frames)
        for ident,width,height in [("bounce_caption",1920,1080),("reveal_phrase",1080,1920),("dialogue",1080,1080),("focus_word",1920,1080),("news_lower_third",3840,2160),("giant_two_line",2160,3840)]:
            folder=speech/ident;folder.mkdir(exist_ok=True)
            write_subtitles(cues,store.apply(ident),folder,width,height)
            output=folder/"output.mp4"
            fonts=Path(__file__).resolve().parents[1]/"assets/fonts"
            filters=f"eq=saturation=0.2:brightness=-0.3,ass=captions.ass:fontsdir='{fonts}'"
            context.run([ffmpeg(),"-v","error","-y","-f","lavfi","-i",f"testsrc2=s={width}x{height}:r=24:d={cursor}","-i",str(audio),"-vf",filters,"-c:v","libx264","-threads","2","-preset","ultrafast","-crf","25","-pix_fmt","yuv420p","-c:a","aac","-movflags","+faststart","-shortest",str(output)],cwd=folder,timeout=180)
            context.run([ffmpeg(),"-v","error","-y","-ss","1.2","-i",str(output),"-frames:v","1",str(folder/"frame.png")],timeout=30)
            manifest["speech"].append({"id":ident,"video":str(output.relative_to(root)),"sha256":digest(output),"probe":probe(output),"audio_source":"new local eSpeak NG Russian synthesis","timing_source":"measured_final_phrase_audio","words_aligned":False})
        manifest["narration_audio_sha256"]=digest(audio)
    (root/"manifest.json").write_text(json.dumps(manifest,ensure_ascii=False,indent=2)+"\n")
    print(json.dumps({"output":str(root),"gallery_videos":len(manifest["gallery"]),"speech_videos":len(manifest["speech"]),"api_spend_usd":0}))


if __name__=="__main__":main()
