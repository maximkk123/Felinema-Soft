"""Actual local FFmpeg comparison; existing CC BY excerpt, no model/API calls."""
from pathlib import Path
from io import BytesIO
import hashlib,json,subprocess,time
import numpy as np
from PIL import Image,ImageDraw
from studio.media import probe
from studio.models import ProjectConfig
from studio.render import execute
from studio.runtime import JobContext,atomic_json,ffmpeg
repo=Path(__file__).resolve().parents[4]
root=Path(__file__).resolve().parent
source=repo/'docs/demo/0.8/editor/action-manual-selection/output.mp4'
asset={'id':'complete-available-action-excerpt','path':str(source),'name':source.name,'hash':hashlib.sha256(source.read_bytes()).hexdigest(),'metadata':probe(source)}
ctx=JobContext(repo/'.data'/'a1-native-zoom','a1-native-zoom',lambda key:asset if key==asset['id'] else None,lambda:False,lambda *args:None)
reports={};started=time.monotonic()
for name,zoom in [('baseline',0),('animated',.18)]:
    config=ProjectConfig(mode='edits',clips=[{'asset_id':asset['id'],'end':5}],format='1:1',resolution=360,fps=24,effects={'zoom':zoom})
    result=execute(config,'export',root/name,ctx)
    atomic_json(root/name/'config.json',config.model_dump());atomic_json(root/name/'result.json',result)
    reports[name]={'video':name+'/'+result['output'],'duration':result['verification']['duration'],'source_map':result['verification']['source_time_map']}
def frame(path,at):
    cmd=[ffmpeg(),'-hide_banner','-loglevel','error','-ss',str(at),'-i',str(path),'-frames:v','1','-c:v','png','-threads','1','-f','image2pipe','-']
    return Image.open(BytesIO(subprocess.run(cmd,check=True,capture_output=True).stdout)).convert('RGB')
contact=Image.new('RGB',(360*3,360*2+60),'#202020');draw=ImageDraw.Draw(contact);metrics=[]
for col,at in enumerate((0,2.5,119/24)):
    images=[frame(root/reports[key]['video'],at) for key in ('baseline','animated')]
    for row,image in enumerate(images):
        contact.paste(image,(col*360,row*390+30));draw.text((col*360+8,row*390+8),('baseline / zoom off' if row==0 else 'animated zoom 0.18')+f'  t={at:.3f}s',fill='white')
    metrics.append({'at':at,'mean_pixel_difference':float(np.abs(np.asarray(images[0],dtype=float)-np.asarray(images[1],dtype=float)).mean())})
contact.save(root/'contact.png')
def audio_hash(path):
    result=subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-i',str(path),'-vn','-f','s16le','-ar','48000','-ac','2','-'],check=True,capture_output=True)
    return hashlib.sha256(result.stdout).hexdigest()
audio={key:audio_hash(root/value['video']) for key,value in reports.items()}
assert reports['baseline']['duration']==reports['animated']['duration']==5
assert audio['baseline']==audio['animated'], 'Zoom must not alter the final audio'
atomic_json(root/'comparison.json',{'reports':reports,'frame_metrics':metrics,'audio_sha256':audio,'audio_identical':True,'elapsed_seconds':time.monotonic()-started,'api_cost_usd':0,
    'source':str(source.relative_to(repo)),'source_sha256':asset['hash'],'source_material':'Existing manually selected Sintel action excerpt; this test changes only zoom on deterministic first5 seconds, not scene-selection acceptance.',
    'copyright':'Blender Foundation | durian.blender.org','license':'CC BY 3.0','scope':'Actual animated effect and preservation of timing/audio. No full-film semantic/AE/reference-equivalence claim.'})
print(json.dumps({'frames':metrics,'audio_identical':True,'seconds':time.monotonic()-started}))
