"""Reproducible multipart writer fixture -> real offline speech and MP4.

The writer replies are authored fixtures, not an inference or live API claim.
Video remains outside Git; this script saves compact hashes and coverage proof.
"""
from __future__ import annotations
import hashlib,json,subprocess,sys,wave
from pathlib import Path

import numpy as np

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT))
from autotube.config import LLMConfig,Production
from autotube.models import StoryConfig
from autotube.service import AutoTubeService
from autotube.story import run_story
from autotube.workflows import Workflow
from autotube.writer_plan import writer_plan
from studio.runtime import JobContext,ffmpeg


PARTS=[
"At dusk, Mara closed the small workshop above the harbor and noticed that the lighthouse had gone dark. The fishing boat carrying her brother was still beyond the outer reef. Without the familiar sweep of light, the narrow entrance looked exactly like the dangerous channel beside it. Mara took a lantern from the wall and crossed the wet square toward the tower. She did not know why its lamp had stopped, but she knew the keeper had gone to help a neighbor. The tower key was waiting under the blue stone where he always left it.",
"Inside the tower, the air smelled of salt and old metal. Mara climbed the stairs carefully, keeping one hand against the cold wall. At the top, she found that the lamp still burned behind its glass. The trouble was in the mechanism that turned the reflector. A broken leather belt lay beside the wheel. She tried to turn the wheel by hand, but it stopped whenever she released it. Through the window she could see a single white light approaching the reef. Her brother was closer now, and the tide was carrying his boat toward the wrong channel.",
"Mara searched the keeper's cupboard for a spare belt. She found a wooden box of tools, a folded chart, and a coil of thin rope. None of them could replace the worn leather. Then she remembered the sturdy strap on her workshop bag. It was long enough to reach around both wheels, but its buckle would catch on the frame. She removed the buckle with the keeper's pliers and joined the ends with two short pieces of wire. The repair looked awkward. She checked every turn slowly before allowing the heavy reflector to move under its own weight.",
"The first bright sweep crossed the water, but the repaired belt slipped on the second turn. Mara tightened the wire and braced the smaller wheel with a wooden wedge. This time the light moved steadily. Far below, the boat changed direction. It was still too close to the reef, and the ordinary light could not show her brother which side of the entrance was safe. Mara opened the narrow window and raised her lantern above the sill. She covered it twice with her coat, using the signal they had practiced together when they were children on this same shore.",
"For a moment, nothing changed. Then the white light on the boat blinked twice in answer. Her brother had seen her. Mara kept the lantern high and watched the boat turn slowly toward the deeper water. The engine sounded faint against the wind. She waited until its light passed the red harbor marker and the hull was hidden safely behind the stone wall. Only then did she step back from the window. Her hands were shaking, and a little wax had spilled onto her sleeve. The reflector continued its quiet circuit above her, carrying the repaired beam across the sea.",
"When the keeper returned, Mara showed him the broken belt and the temporary repair. He checked the wire, stopped the mechanism, and fitted the proper spare that he kept in a drawer beneath his desk. At the foot of the tower, her brother was waiting with a basket from the boat. He had brought bread for their supper and a warm coat for her walk home. Neither of them said much. As they crossed the square together, the lighthouse swept over the workshop roof. Mara looked up once, saw the steady light, and finally allowed herself to smile."
]


def main():
    work=Path('/workspace/felinema-v7-evidence/bounded-writer')
    docs=ROOT/'docs/demo/v7/bounded-writer'
    work.mkdir(parents=True,exist_ok=True);docs.mkdir(parents=True,exist_ok=True)
    service=AutoTubeService(work/'data',lambda _:None,lambda:[],lambda _:None)
    config=service.config();config.language='en'
    # Role dispatcher is replaced below by the explicitly authored fixture.
    config.llm=LLMConfig(model='authored-multipart-fixture',max_output_tokens=768,reservation_usd_per_call=0,base_url='http://127.0.0.1:1/v1')
    config.editorial_review.max_retries=0
    settings=StoryConfig(language='en',voice='en-us',tts_provider='local',text_provider='local_rules',
        input_mode='idea',idea='An original authored fixture about repairing a lighthouse.',script_text='',
        generation_count=3,target_duration_seconds=180,duration_mode='range',duration_min_seconds=120,duration_max_seconds=240,
        image_provider='demo',animation_provider='demo',output_resolution='720p',thumbnail=False,max_video_budget_usd=0)
    config.production=Production(format='story',story=settings.model_dump())
    config.channels[0].production=config.production
    service.save_config(config.model_dump())
    episode=service._insert_episode('main','manual:bounded-fixture-v1','custom',config,config.production)
    workflow=Workflow(service,episode,config,config.production)
    plan=writer_plan(config,settings)
    # 768 tokens limits a part to about forty seconds: each scene has two parts.
    assert plan.parts_per_scene==2 and plan.request_count==7
    calls=[]
    def fixture(role,prompt):
        data=json.loads(prompt.split('\n',1)[1]);calls.append(role)
        if role=='editor':return {'title':'The lighthouse repair','topic_key':'sister repairs belt signals fishing boat around reef','angle':'An original authored technical fixture'}
        if role=='director':return {'scenes':[{'scene_index':i,'visual_query':f'Lighthouse story block {i+1}','motion':'The painted light and water move.'} for i in range(3)]}
        assert role=='writer'
        if 'part_index' not in data:
            return {'title':'The lighthouse repair','scenes':[{'scene_index':i,'heading':['The dark tower','The repair','The safe return'][i],
                'summary':['Mara discovers the broken belt.','She repairs the mechanism and signals the boat.','Her brother reaches the harbor; the keeper replaces the belt.'][i],
                'visual_query':'An illustrated lighthouse at dusk'} for i in range(3)]}
        index=data['scene_index']*2+data['part_index']
        if index:assert PARTS[index-1] in (data['current_scene_prior_narration'] or data['completed_scenes'][-1]['narration'])
        assert data['final_episode_part']==(index==5)
        return {'heading':['The dark tower','The repair','The safe return'][index//2],'narration':PARTS[index],'visual_query':'An illustrated lighthouse at dusk'}
    workflow.roles.run=fixture
    script,text=workflow.generated_script()
    assert text=='\n\n'.join(PARTS)
    accepted=StoryConfig.model_validate(settings.model_dump()|{'input_mode':'script','script_source':'generated','title':script.title,'script_text':text,
        'story_blocks':[{'block_id':f'scene-{i+1:03d}','heading':scene.heading,'text':scene.narration,'visual_prompt':scene.visual_query,'motion_prompt':scene.motion_prompt} for i,scene in enumerate(script.scenes)]})
    result=run_story(accepted,work/'result',JobContext(work/'data','bounded-writer-fixture-v1',lambda _:None,lambda:False,lambda *_:None))
    output=work/'result/output.mp4'
    subprocess.run([ffmpeg(),'-v','error','-xerror','-i',str(output),'-map','0:v:0','-map','0:a:0','-f','null','-'],check=True)
    cues=json.loads((work/'result/captions.json').read_text())['cues']
    assert ' '.join(cue['text'] for cue in cues)==' '.join(text.split())
    assert result['plan']['narration_script']==text and result['plan']['original_script']==text
    with wave.open(str(work/'result/narration.wav')) as audio:
        pcm=np.frombuffer(audio.readframes(audio.getnframes()),dtype='<i2').astype(float)
        rms=float(np.sqrt(np.mean(pcm*pcm)))
    assert rms>100 and 120<=result['duration']<=240 and result['paid_api_calls']==0
    before=len(calls);workflow.generated_script();assert len(calls)==before
    report={'writer_source':'authored role fixture; no trained model or external HTTP',
        'output':str(output),'output_sha256':hashlib.sha256(output.read_bytes()).hexdigest(),
        'script_sha256':hashlib.sha256(text.encode()).hexdigest(),'source_parts':6,'scenes':3,
        'all_parts_preserved':True,'ending_preserved':text.endswith(PARTS[-1]),'captions_complete':True,
        'duration_seconds':result['duration'],'configured_duration_range':[120,240],
        'audio_rms_pcm16':round(rms,2),'full_av_decode':True,'replay_new_role_calls':0,
        'paid_api_calls':0,'published':False,'artistic_or_live_quality_verified':False}
    for name,value in [('verification.json',report),('writer-plan.json',plan.to_dict()),('script.json',script.model_dump())]:
        (docs/name).write_text(json.dumps(value,ensure_ascii=False,indent=2)+'\n')
    print(json.dumps(report,ensure_ascii=False))


if __name__=='__main__':main()
