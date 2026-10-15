"""Actual CPU analysis and FFmpeg camera outputs. No network/model download/API."""
from pathlib import Path
import hashlib
import json
import shutil
import subprocess
import sys

ROOT=Path(__file__).resolve().parents[1];sys.path.insert(0,str(ROOT))
from PIL import Image,ImageDraw,ImageFont
import numpy as np
from studio.camera import CameraTransform,resolve_auto_camera,render_camera
from studio.camera_analysis import digest,capabilities
from studio.media import probe
from studio.runtime import ffmpeg,atomic_json


class Context:
    def run(self,args,**kwargs):
        return subprocess.run(args,capture_output=True,text=True,check=True,timeout=kwargs.get('timeout',120))


def main():
    out=ROOT/'docs/demo/v7/camera-composition';out.mkdir(parents=True,exist_ok=True)
    data=Path('/tmp/felinema-camera-composition-v7');data.mkdir(exist_ok=True)
    object_path=out/'local-object.png'
    im=Image.new('RGB',(640,360),'#f6f6f6');draw=ImageDraw.Draw(im);draw.rectangle((240,100,380,260),fill='#bd173c');im.save(object_path)
    chart=out/'local-chart.png';draw.line((2,10,2,340),fill='black',width=3)
    draw.text((4,5),'IMPORTANT AXIS 2026',font=ImageFont.truetype('DejaVuSans.ttf',20),fill='black');im.save(chart)
    photo=Path('/opt/codex/runtimes/codex-primary-runtime/dependencies/python/lib/python3.12/site-packages/matplotlib/mpl-data/sample_data/grace_hopper.jpg')
    if not photo.is_file():raise RuntimeError('Installed Matplotlib sample photo is absent; no download performed.')
    cases=[('object-focus',object_path,640,360),('object-neighbour',object_path,640,360),('edge-chart',chart,640,360),
           ('real-photo',photo,640,360),('unknown-stylized',ROOT/'examples/local_models/sintel-frame-012.jpg',640,360),
           ('portrait',object_path,360,640),('square',object_path,480,480)]
    report={'kind':'real_local_cpu_composition_and_ffmpeg_render','provider_requests':0,'capabilities':capabilities(),
            'source_modules':{name:digest(ROOT/name) for name in ['studio/camera.py','studio/camera_analysis.py']},
            'limitations':['Geometry/English OCR/frontal Haar are not semantic understanding or all-script/all-face coverage.',
                           'Matplotlib installed sample photo used for local analysis/render; no face identity inference.',
                           'Camera only; no neural image generation or object animation.'], 'cases':[]}
    frames=[];previous=None
    for name,source,width,height in cases:
        camera,evidence=resolve_auto_camera(CameraTransform(enabled=True),source=source,data_dir=data,width=width,height=height,
                                           fit='pad',duration=6,scene_index=len(report['cases']),previous_path=previous if name=='object-neighbour' else None)
        assert not evidence['fit_blocked']
        output=out/(name+'.mp4');render_camera(source,output,camera=camera,width=width,height=height,seconds=6,fps=24,ctx=Context())
        decoded=subprocess.run([ffmpeg(),'-v','error','-i',str(output),'-map','0:v:0','-f','null','-'],capture_output=True,text=True,check=True)
        assert not decoded.stderr.strip()
        widths=[]
        for index,time in enumerate([0,3,143/24]):
            frame=out/f'{name}-{index}.jpg'
            subprocess.run([ffmpeg(),'-v','error','-y','-ss',str(time),'-i',str(output),'-frames:v','1','-threads','1',str(frame)],check=True)
            rgb=np.asarray(Image.open(frame));mask=(rgb[:,:,0]>130)&(rgb[:,:,1]<65)&(rgb[:,:,2]>35)&(rgb[:,:,2]<110)
            ys,xs=np.nonzero(mask)
            widths.append(int(xs.max()-xs.min()+1) if len(xs) else 0)
            frames.append((name,index,frame))
        if name=='object-focus':assert widths[-1]-widths[0]>=3
        if name=='object-neighbour':assert widths[0]-widths[-1]>=3
        if name in {'edge-chart','unknown-stylized'}:assert evidence['status']=='static'
        if name=='real-photo':assert any(x['kind']=='face_candidate' for x in evidence['regions'])
        report['cases'].append({'name':name,'source_sha256':digest(source),'source':str(source),'video_sha256':digest(output),
                                'output':output.name,'measured':probe(output),'full_decode':True,'red_region_widths':widths,'camera':camera.model_dump(),'evidence':evidence})
        previous=evidence.get('path')
        print(name,evidence['status'],evidence.get('choice'),widths,flush=True)
    _,blocked=resolve_auto_camera(CameraTransform(enabled=True),source=chart,data_dir=data,width=360,height=640,fit='crop',duration=6,scene_index=0)
    assert blocked['fit_blocked'];report['base_crop_rejection']=blocked
    sheet=Image.new('RGB',(960,len(cases)*210),'#17212b')
    for row in range(len(cases)):
        for col in range(3):
            name,index,path=frames[row*3+col];tile=Image.open(path);tile.thumbnail((320,180))
            sheet.paste(tile,(col*320+(320-tile.width)//2,row*210+25))
            ImageDraw.Draw(sheet).text((col*320+5,row*210+5),f'{name} / {index}',fill='white')
    sheet.save(out/'contact-sheet.jpg',quality=94)
    atomic_json(out/'verification.json',report)


if __name__=='__main__':main()
