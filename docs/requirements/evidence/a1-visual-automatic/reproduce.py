"""Real automatic technical batch over an entire available short excerpt.

No original full film or model inference is available. These outputs are
explicitly visual-only; their story closure remains unknown.
"""
from pathlib import Path
import hashlib,json,time,subprocess
from io import BytesIO
from PIL import Image,ImageDraw
from studio.media import probe
from studio.models import ProjectConfig
from studio.runtime import JobContext,atomic_json,ffmpeg
from studio.render import execute

repo=Path(__file__).resolve().parents[4]
root=Path(__file__).resolve().parent
source=repo/'docs/demo/0.8/editor/action-manual-selection/output.mp4'
asset={'id':'whole-available-action-excerpt','path':str(source),'name':source.name,
       'hash':hashlib.sha256(source.read_bytes()).hexdigest(),'metadata':probe(source)}
config=ProjectConfig(mode='edits',name='A1 visual-only automatic excerpt batch',
    clips=[{'asset_id':asset['id']}],format='1:1',resolution=360,fps=24,
    automation={'planner':'local','execution_mode':'local','max_index_frames':4},
    edits={'count':3,'target_duration':8,'min_duration':6,'max_duration':12,'max_overlap':0},
    subtitles={'enabled':False},effects={'zoom':.12})
ctx=JobContext(repo/'.data'/'a1-visual-automatic','a1-visual-automatic',
    lambda key:asset if key==asset['id'] else None,lambda:False,lambda *args:None)
started=time.monotonic()
result=execute(config,'automatic',root,ctx)
atomic_json(root/'config.json',config.model_dump())
atomic_json(root/'result.json',result)
intervals=[];hashes=[]
contact=Image.new('RGB',(3*360,len(result['outputs'])*390),'#202020')
draw=ImageDraw.Draw(contact)
for row,output in enumerate(result['outputs']):
    video=root/output['filename']
    plan=json.loads((video.parent/'plan.json').read_text())
    assert plan['completion']['status']=='unknown'
    assert plan['candidate']['semantic_verified'] is False
    for interval in plan['candidate']['intervals']:
        assert all(min(interval['end'],old['end'])<=max(interval['start'],old['start']) for old in intervals)
        intervals.append(interval)
    hashes.append(hashlib.sha256(video.read_bytes()).hexdigest())
    for column,at in enumerate((.1,output['duration']/2,output['duration']-.1)):
        command=[ffmpeg(),'-hide_banner','-loglevel','error','-ss',str(at),'-i',str(video),
            '-frames:v','1','-c:v','png','-threads','1','-f','image2pipe','-']
        frame=Image.open(BytesIO(subprocess.run(command,check=True,capture_output=True).stdout)).convert('RGB')
        contact.paste(frame,(column*360,row*390+30))
        draw.text((column*360+8,row*390+8),f'Visual-only {row+1} / t={at:.3f}s / closure unknown',fill='white')
assert len(set(hashes))==len(hashes)
contact.save(root/'contact.png')
atomic_json(root/'provenance.json',{'source':str(source.relative_to(repo)),
    'source_sha256':asset['hash'],'source_duration':asset['metadata']['duration'],
    'copyright':'Blender Foundation | durian.blender.org','license':'CC BY 3.0',
    'source_material':'Previously manually selected/rendered short Sintel action excerpt, not the complete original film.',
    'selection':'Current batch uses the entire supplied excerpt without manually chosen intervals; local measured scene boundaries only.',
    'closure':'unknown','semantic_model_used':False,'human_semantic_acceptance':False,
    'requested_count':config.edits.count,'created_count':len(result['outputs']),
    'nonoverlapping_intervals':intervals,'output_sha256':hashes,
    'elapsed_seconds':time.monotonic()-started,'api_cost_usd':0,
    'claim':'Technical automatic non-overlapping multi-export and animated zoom only. No full-film, narrative completeness, AE or artistic-reference acceptance.'})
print(json.dumps({'created_count':len(result['outputs']),'partial':result['partial'],
    'durations':[item['duration'] for item in result['outputs']],'failures':result['failures'],
    'elapsed_seconds':time.monotonic()-started},ensure_ascii=False))
