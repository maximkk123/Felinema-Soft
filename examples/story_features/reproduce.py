"""Real free multilingual MP4/ASS examples. No text/image/video AI is claimed.

Run: .venv/bin/python examples/story_features/reproduce.py --output /workspace/story-feature-validation/samples
"""
import argparse,json,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[2]))
from autotube.models import StoryConfig
from autotube.story import run_story
from studio.models import Subtitles
from studio.subtitle_styles import StyleStore,render_style_preview
from studio.thumbnail import ThumbnailConfig,templates,render_thumbnail
from studio.branding import BrandingConfig,render_brand_kit
from studio.runtime import JobContext,ffmpeg

SAMPLES=[('ru','ru','story','Кот вышел к морю. На маяке появился свет, и кот вернулся домой.'),('en','en','faceless','The cat walked down to the sea. A light appeared at the lighthouse, and the cat returned home.'),('es','es','faceless','El gato camina cerca del mar. Ve una luz junto al faro y vuelve a casa.'),('zh','cmn','story','小猫走进森林。它看见灯光，然后回到家中。'),('ar','ar','faceless','القطة الصغيرة تمشي نحو البحر. ثم تعود إلى المنزل.')]

def main():
    parser=argparse.ArgumentParser();parser.add_argument('--output',type=Path,required=True);args=parser.parse_args();root=args.output.resolve()
    ctx=JobContext(root,'multilingual-samples',lambda _:None,lambda:False,lambda *event:print(*event,flush=True))
    for language,voice,mode,text in SAMPLES:
        config=StoryConfig(mode=mode,title={'ru':'Кот и маяк','en':'The lighthouse cat','es':'El gato y el faro','zh':'小猫回家','ar':'القطة الصغيرة'}[language],language=language,voice=voice,script_text=text,generation_count=2,animation_provider='camera' if mode=='faceless' else 'demo',output_resolution='480p',target_duration_seconds=10,clip_seconds=3,subtitle_style=Subtitles(preset='storybook'),thumbnail_style=ThumbnailConfig(template_id='storybook'))
        folder=root/language;result=run_story(config,folder,ctx)
        ctx.run([ffmpeg(),'-nostdin','-v','error','-y','-ss','1.5','-i',str(folder/'output.mp4'),'-frames:v','1',str(folder/'frame.png')])
        (folder/'result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2))
    store=StyleStore(root)
    for item in store.catalog():
        render_style_preview(store.apply(item['id']),root/'styles'/item['id'],ctx,language='ru',animated=True)
    for item in templates():render_thumbnail(None,root/'thumbnails'/(item['id']+'.jpg'),ThumbnailConfig.model_validate(item['config']),title='Кот и свет маяка')
    render_brand_kit(root/'brand',BrandingConfig(enabled=True,channel_name='Истории у моря',show_play_symbol=True))
    (root/'README.txt').write_text('Real local eSpeak voice + procedural demo or explicit camera motion. No AI image-to-video; no paid API calls. Captions phrase-aligned from measured narration. Preview sample word timing is synthetic by design and labelled. Human voice-quality review is not claimed.\n')
if __name__=='__main__':main()
