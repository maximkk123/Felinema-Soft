from pathlib import Path
import hashlib,json,os
import pytest
from pydantic import ValidationError
from autotube.models import StoryConfig
from autotube.story import demo_config,run_story,estimate_story,split_script
from studio.models import Subtitles,Cue
from studio.subtitles import write_subtitles
from studio.subtitle_styles import StyleStore,render_style_preview
from studio.thumbnail import ThumbnailStore,ThumbnailConfig,render_thumbnail
from studio.branding import BrandingConfig,render_brand_kit
from studio.runtime import JobContext
from studio.media import probe


def ctx(path): return JobContext(path,'features',lambda _:None,lambda:False,lambda *_:None)

def test_shared_style_library_custom_version_and_favorites(tmp_path):
    store=StyleStore(tmp_path)
    catalog=store.catalog()
    assert len(catalog)>=30 and len({json.dumps(i['style'],sort_keys=True) for i in catalog})==len(catalog)
    assert {'clean','bold_shorts','karaoke','word_pop','phrase_pop','cinematic','documentary','storybook','neon','box','typewriter','minimal_lower_third'} <= {item['id'] for item in catalog}
    assert len({item['behavior_family'] for item in catalog})>=12
    changed=store.apply('neon',{'enabled':True,'cues':[{'start':0,'end':1,'text':'Текст'}]})
    assert changed.glow>0 and changed.cues[0].text=='Текст'
    saved=store.save('Мой неон',changed.model_dump())
    saved2=store.save('Мой неон 2',{**changed.model_dump(),'size':60},saved['id'])
    assert saved2['version']==2
    store.favorite(saved['id'],True)
    assert [x['id'] for x in store.catalog(favorites=True)]==[saved['id']]
    assert StyleStore(tmp_path).get(saved['id'])['style']['size']==60


def test_karaoke_never_invents_word_alignment(tmp_path):
    write_subtitles([Cue(start=0,end=3,text='Три настоящих слова')],Subtitles(preset='karaoke'),tmp_path,720,1280)
    data=json.loads((tmp_path/'captions.json').read_text(encoding='utf-8'))
    assert data['word_timing_source']=='unavailable_phrase_fallback'
    assert any('timestamps' in w for w in data['warnings'])
    assert r'\kf' not in (tmp_path/'captions.ass').read_text(encoding='utf-8')
    with pytest.raises(ValueError,match='timestamps'):
        write_subtitles([Cue(start=0,end=3,text='Три слова')],Subtitles(preset='karaoke',word_timing_fallback='error'),tmp_path,720,1280)


@pytest.mark.parametrize('language',['ru','en','es','zh','ar'])
def test_real_multilingual_style_preview_uses_same_ass(tmp_path,language):
    path=render_style_preview(StyleStore(tmp_path).apply('typewriter'),tmp_path/language,ctx(tmp_path),language=language,animated=False)
    assert path.is_file() and path.stat().st_size>2000
    metadata=json.loads((path.parent/'captions.json').read_text(encoding='utf-8'))
    assert metadata['renderer']=='libass'
    assert metadata['cues']
    if language=='ar': assert any('связного письма' in w for w in metadata['warnings'])


def test_eight_thumbnail_families_are_distinct_and_brand_safe_area(tmp_path):
    store=ThumbnailStore(tmp_path); hashes=[]
    for item in store.catalog():
        output=tmp_path/(item['id']+'.jpg')
        meta=render_thumbnail(None,output,ThumbnailConfig.model_validate(item['config']),title='История кота')
        assert (meta['width'],meta['height'])==(1280,720) and meta['bytes']<2*1024*1024
        hashes.append(hashlib.sha256(output.read_bytes()).hexdigest())
    assert len(set(hashes))==8
    kit=render_brand_kit(tmp_path/'brand',BrandingConfig(enabled=True,channel_name='Сказки моря'))
    assert (tmp_path/'brand'/'banner-safe-area.png').is_file()
    assert kit['api_cost_usd']==0


def test_partial_animation_estimate_and_hard_whole_video_budget():
    config=StoryConfig(script_text='Слово '*1000,generation_count=20,animated_scene_count=5,animation_provider='fal',image_provider='fal',clip_seconds=4)
    estimate=estimate_story(config)
    assert estimate['animated_scene_count']==5
    assert estimate['generated_animation_seconds']==20
    assert estimate['image_count']==20
    with pytest.raises(ValidationError): StoryConfig(max_video_budget_usd=2.01)


def test_cjk_scene_split_keeps_characters():
    text='小猫走进森林。它看见灯光，然后回到家中。'
    chunks=split_script(text,4)
    assert len(chunks)==4 and ''.join(chunks)==text


@pytest.mark.parametrize('mode,language,voice,text',[('faceless','es','es','El gato camina cerca del mar. Luego vuelve a casa.'),('story','zh','cmn','小猫走进森林。它看见灯光，然后回到家中。'),('faceless','ar','ar','القطة الصغيرة تمشي نحو البحر. ثم تعود إلى المنزل.')])
def test_real_sourcefree_multilingual_local_video(tmp_path,mode,language,voice,text):
    if Path('/workspace/.system/bin/espeak-ng').is_file():
        os.environ.setdefault('FELINEMA_ESPEAK','/workspace/.system/bin/espeak-ng')
    from studio.languages import espeak_executable
    if not espeak_executable(): pytest.skip('Requires installed multilingual eSpeak NG voices')
    config=StoryConfig(mode=mode,language=language,voice=voice,script_text=text,generation_count=2,animation_provider='camera' if mode=='faceless' else 'demo',output_resolution='480p',target_duration_seconds=10,clip_seconds=3,subtitle_style=Subtitles(preset='storybook'),thumbnail_style=ThumbnailConfig(template_id='storybook'))
    result=run_story(config,tmp_path/'output',ctx(tmp_path))
    media=probe(tmp_path/'output'/'output.mp4')
    assert media['has_audio'] and media['width']==854 and media['duration']>1
    assert result['plan']['mode']==mode and not result['plan']['is_ai_i2v']
    assert result['estimate']['total']==0


@pytest.mark.parametrize('duration_mode',['within','extend'])
def test_real_hook_branding_and_caption_timeline(tmp_path,duration_mode):
    from studio.models import HookConfig
    config=demo_config().model_copy(update={'generation_count':2,'output_resolution':'480p','hook':HookConfig(mode='manual',text='Кот у маяка',duration=1,duration_mode=duration_mode),'branding':BrandingConfig(enabled=True,channel_name='Felinema тест'),'thumbnail':False})
    result=run_story(config,tmp_path/'output',ctx(tmp_path))
    assert result['plan']['hook']['selected']['text']=='Кот у маяка'
    assert (tmp_path/'output'/'brand-overlay.png').is_file()
    if duration_mode=='extend':
        captions=json.loads((tmp_path/'output'/'captions.json').read_text(encoding='utf-8'))
        assert captions['cues'][0]['text']=='Кот у маяка'
        assert result['plan']['scenes'][0]['start']==1
