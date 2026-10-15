from pathlib import Path
import json,hashlib,time
from studio.media import probe
from studio.models import ProjectConfig
from studio.runtime import JobContext,atomic_json
from studio.render import execute
from studio.subtitles import parse_subtitles
repo=Path(__file__).resolve().parents[4]
source=repo/'docs/demo/0.8/editor/dialogue-full-pipeline/output.mp4'
root=repo/'docs/requirements/evidence/a1-excerpt-automatic'
root.mkdir(parents=True,exist_ok=True)
asset={'id':'whole-available-excerpt','path':str(source),'name':source.name,'metadata':probe(source),'hash':hashlib.sha256(source.read_bytes()).hexdigest()}
cues=parse_subtitles(source.with_name('captions.srt'))
cfg=ProjectConfig(mode='edits',name='A1 technical automatic excerpt batch',clips=[{'asset_id':asset['id']}],format='9:16',resolution=360,fps=24,
    automation={'planner':'local','execution_mode':'local','max_index_frames':4},edits={'count':4,'target_duration':8,'min_duration':5,'max_duration':12,'max_overlap':0},
    subtitles={'enabled':False,'source':'manual','cue_timing':'source','cue_asset_id':asset['id'],'cues':[cue.model_dump() for cue in cues]})
ctx=JobContext(repo/'.data'/'a1-excerpt-data','a1-real-excerpt',lambda key:asset if key==asset['id'] else None,lambda:False,lambda *a:None)
start=time.monotonic();result=execute(cfg,'automatic',root,ctx)
atomic_json(root/'config.json',cfg.model_dump())
atomic_json(root/'result.json',result)
atomic_json(root/'provenance.json',{'source':'docs/demo/0.8/editor/dialogue-full-pipeline/output.mp4','source_sha256':asset['hash'],'source_duration':asset['metadata']['duration'],'material':'Previously rendered 36.83s excerpt of Sintel (2010); not a full film.','copyright':'Blender Foundation | durian.blender.org','license':'CC BY 3.0','new_operations':'Automatically selected source intervals over all supplied excerpt, resized for technical batch test. No manually selected source times. Existing burned-in captions/effects are part of input.','selection':'local utterance/window heuristics, no model inference','new_subtitles':False,'requested_count':cfg.edits.count,'created_count':len(result['outputs']),'elapsed_seconds':time.monotonic()-start,'api_cost_usd':0,'claim':'Technical automated batch integrity only; not semantic/full-film/AE/artistic acceptance.'})
print(json.dumps({'outputs':len(result['outputs']),'partial':result['partial'],'durations':[v['duration'] for v in result['outputs']],'failures':result['failures'],'seconds':time.monotonic()-start},ensure_ascii=False))
