"""Real imported-font upload, rendering, glyph fallback and source identity."""
import base64
import hashlib
import io
import json
from pathlib import Path
import subprocess

from fastapi.testclient import TestClient
from fontTools.ttLib import TTFont
import numpy as np
from PIL import Image
import pytest

from studio.api import create_app
from studio.media import probe, verify_video
from studio.models import Cue, ProjectConfig, Subtitles
from studio.paths import resource_root
from studio.render import execute, _quote_filter
from studio.runtime import JobContext, ffmpeg
from studio.subtitle_fonts import prepare_imported_font, ImportedLayout, sha
from studio.subtitles import write_subtitles


def imported_font(path, original='DejaVuSerif.ttf'):
    # Licensed bundled fixture, renamed in accordance with the DejaVu notice.
    with TTFont(resource_root()/'assets/fonts'/original, recalcTimestamp=False) as font:
        for record in font['name'].names:
            if record.nameID in {1,4,6,16,21}:
                record.string='FelinemaFixtureFont'.encode(record.getEncoding())
        font.save(path)
    return {'id':path.stem,'name':path.name,'path':str(path),'category':'font','hash':sha(path),'metadata':probe(path)}


def context(root, assets):
    return JobContext(root,'imported-font-test',assets.__getitem__,lambda:False,lambda *_:None)


def pixels(ass, bundle, width=720,height=720):
    result=subprocess.run([ffmpeg(),'-hide_banner','-loglevel','info','-f','lavfi','-i',f'color=black:s={width}x{height}:r=1:d=1',
        '-vf',f"ass=filename='{_quote_filter(ass)}':fontsdir='{_quote_filter(bundle.directory)}'",
        '-frames:v','1','-threads','1','-f','rawvideo','-pix_fmt','rgb24','-'],capture_output=True,check=True)
    log=result.stderr.decode('utf-8',errors='replace')
    assert 'failed to find any fallback' not in log.lower(),log
    return np.frombuffer(result.stdout,dtype=np.uint8).reshape(height,width,3),log


@pytest.fixture
def fixture(tmp_path):
    first=imported_font(tmp_path/'first.ttf')
    second=imported_font(tmp_path/'second.ttf','DejaVuSans.ttf')
    assets={a['id']:a for a in [first,second]}
    return assets,context(tmp_path/'data',assets)


@pytest.mark.parametrize('text,expected',[
    ('Café 123 — Привет!','FelinemaFixtureFont'),
    ('猫回家，灯照路。','Noto Sans CJK SC'),
    ('أرشدتها المنارة إلى البيت 123.','Noto Sans Arabic'),
    ('המגדלור האיר את הדרך הביתה.','Noto Sans Hebrew'),
    ('प्रकाश ने बिल्ली को घर दिखाया।','Noto Sans Devanagari'),
    ('Alice 123 — 猫回家 — مرحبا — שלום','Noto Sans Arabic'),
])
def test_actual_imported_and_fallback_glyphs_keep_text_timing_and_safe_area(tmp_path,fixture,text,expected):
    assets,ctx=fixture
    style=Subtitles(font_asset='first',size=54,animation='none',outline=0,shadow=0,bold=False,max_words=30,max_lines=2)
    bundle=prepare_imported_font(style,ctx)
    cue=Cue(start=0,end=3,text=text)
    write_subtitles([cue],style,tmp_path/'captions',720,720,font_bundle=bundle)
    report=json.loads((tmp_path/'captions/captions.json').read_text(encoding='utf-8'))
    assert report['cues']==[cue.model_dump()]
    assert expected in report['renderer_cues'][0]['font_families']
    assert report['imported_font']['source_sha256']==assets['first']['hash']
    frame,log=pixels(tmp_path/'captions/captions.ass',bundle)
    y,x=np.where(np.all(frame>200,axis=2))
    assert len(x)>80 and y.max()-y.min()+1>=15
    assert x.min()>24 and x.max()<696 and y.min()>530 and y.max()<690
    requested=bundle.alias if expected=='FelinemaFixtureFont' else expected
    assert f'fontselect: ({requested},' in log
    (tmp_path/'rendered.png').write_bytes(_png(frame))
    assert sha(Path(assets['first']['path']))==assets['first']['hash']


def _png(frame):
    result=io.BytesIO();Image.fromarray(frame).save(result,format='PNG');return result.getvalue()


def test_same_family_bytes_get_distinct_alias_and_actual_measurements(tmp_path,fixture):
    assets,ctx=fixture
    bundles=[prepare_imported_font(Subtitles(font_asset=key),ctx) for key in assets]
    assert bundles[0].family==bundles[1].family and bundles[0].alias!=bundles[1].alias
    assert bundles[0].identity!=bundles[1].identity
    widths=[ImportedLayout(bundle,60).getlength('Wide WWW, narrow iii.') for bundle in bundles]
    assert abs(widths[0]-widths[1])>5
    for bundle in bundles:
        with TTFont(bundle.directory/('imported-'+bundle.source_sha256+'.ttf')) as font:
            assert font['name'].getDebugName(1)==bundle.alias


def test_original_source_guard_and_derived_cache_repair(tmp_path,fixture):
    assets,ctx=fixture;style=Subtitles(font_asset='first')
    before=prepare_imported_font(style,ctx)
    derived=before.directory/('imported-'+before.source_sha256+'.ttf')
    correct=sha(derived);derived.write_bytes(b'corrupt derived copy')
    unexpected=before.directory/'untracked-font.ttf';unexpected.write_bytes(Path(assets['second']['path']).read_bytes())
    after=prepare_imported_font(style,ctx)
    assert sha(derived)==correct and after.identity==before.identity and not unexpected.exists()
    Path(assets['first']['path']).write_bytes(Path(assets['second']['path']).read_bytes())
    with pytest.raises(ValueError,match='Байты.*изменились'):
        prepare_imported_font(style,ctx)


def test_unsupported_glyph_is_not_a_successful_tofu_render(fixture):
    _,ctx=fixture
    bundle=prepare_imported_font(Subtitles(font_asset='first'),ctx)
    with pytest.raises(ValueError,match='U\\+10FFFF'):
        ImportedLayout(bundle,42).getlength('\U0010ffff')


def test_real_upload_preview_and_export_cjk_are_distinct_and_preserve_assets(tmp_path):
    asset=imported_font(tmp_path/'uploaded.ttf')
    app=create_app(tmp_path/'api-data');client=TestClient(app)
    headers={'X-Felinema':'1'}
    upload=client.post('/api/assets',headers=headers,files={'file':('font.ttf',Path(asset['path']).read_bytes(),'font/ttf')})
    assert upload.status_code==200 and not upload.json()['errors']
    font=upload.json()['assets'][0]
    previews=[]
    for text in ['猫回家','灯照路']:
        result=client.post('/api/subtitles/preview',headers=headers,json={'text':text,'format':'1:1','resolution':720,
            'config':{'font_asset':font['id'],'animation':'none','bold':False,'outline':0,'shadow':0,'size':72}})
        assert result.status_code==200,result.text
        previews.append(base64.b64decode(result.json()['image'].split(',',1)[1]))
    assert previews[0]!=previews[1]
    for index,data in enumerate(previews):(tmp_path/f'api-preview-{index}.png').write_bytes(data)
    image=tmp_path/'black.png';Image.new('RGB',(720,720),'black').save(image)
    source={'id':'source','path':str(image),'hash':sha(image),'metadata':probe(image)}
    assets={'source':source,font['id']:app.state.store.asset(font['id'])};ctx=context(tmp_path/'render-data',assets)
    outputs=[]
    for index,text in enumerate(['猫回家','灯照路']):
        cfg=ProjectConfig(mode='general',format='1:1',resolution=720,fps=24,clips=[{'asset_id':'source','end':1}],
            subtitles=Subtitles(enabled=True,font_asset=font['id'],animation='none',bold=False,outline=0,shadow=0,size=72,
                                cues=[Cue(start=0,end=1,text=text)]))
        result=execute(cfg,'export',tmp_path/f'export-{index}',ctx)
        path=tmp_path/f'export-{index}'/result['output'];verify_video(path)
        raw=subprocess.run([ffmpeg(),'-v','error','-i',str(path),'-frames:v','1','-f','rawvideo','-pix_fmt','rgb24','-threads','1','-'],capture_output=True,check=True).stdout
        outputs.append(raw)
        frame=np.frombuffer(raw,dtype=np.uint8).reshape(720,720,3)
        mask=np.all(frame>200,axis=2)
        y,x=np.where(mask);assert x.min()>24 and x.max()<696 and y.max()<690
        preview_mask=np.all(np.array(Image.open(io.BytesIO(previews[index])).convert('RGB'))>200,axis=2)
        assert np.logical_and(mask,preview_mask).sum()/np.logical_or(mask,preview_mask).sum()>.95
        if index:assert result['verification']['render_performance']['cache_hits']==1
    assert outputs[0]!=outputs[1]
    assert sha(Path(assets[font['id']]['path']))==font['hash']


def test_story_font_change_reuses_full_voice_images_and_guards_completed_source(tmp_path,fixture,monkeypatch):
    from autotube.models import StoryConfig
    from autotube.story import run_story
    assets,ctx=fixture
    config=StoryConfig(script_text='The cat saw a bright light. Then the cat returned home.',generation_count=2,
        language='en',voice='en',animation_provider='camera',output_resolution='480p',thumbnail=False,
        subtitle_style=Subtitles(font_asset='first',animation='none',size=52))
    first=run_story(config,tmp_path/'story-first',ctx)
    images=[scene['image']['sha256'] for scene in first['plan']['scenes']]
    voice=sha(tmp_path/'story-first'/'narration.wav')
    from autotube import illustrations
    monkeypatch.setattr(illustrations,'render_illustration',lambda *_args,**_kwargs:pytest.fail('Font change regenerated an image'))
    changed=config.model_copy(update={'generation_policy':'cache_only','subtitle_style':config.subtitle_style.model_copy(update={'font_asset':'second'})})
    second=run_story(changed,tmp_path/'story-second',ctx)
    assert [scene['image']['sha256'] for scene in second['plan']['scenes']]==images
    assert sha(tmp_path/'story-second'/'narration.wav')==voice
    assert second['cache_hits']['audio']==2 and second['cache_hits']['images']==2
    verify_video(tmp_path/'story-second'/'output.mp4')
    assert 'subtitle-fonts.zip' in second['files']
    restored=run_story(changed,tmp_path/'story-second',ctx)
    assert restored['completed_result_reused'] is True
    Path(assets['second']['path']).write_bytes(b'changed original font')
    with pytest.raises(ValueError,match='Байты.*изменились'):
        run_story(changed,tmp_path/'story-second',ctx)


def test_downloaded_ass_font_bundle_reproduces_pixels_without_runtime_cache(tmp_path,fixture):
    import zipfile
    from dataclasses import replace
    _,ctx=fixture
    style=Subtitles(font_asset='first',animation='none',bold=False,size=60)
    bundle=prepare_imported_font(style,ctx)
    files=write_subtitles([Cue(start=0,end=2,text='Alice 猫回家 مرحبا')],style,tmp_path/'export',720,720,font_bundle=bundle)
    assert 'subtitle-fonts.zip' in files
    first,_=pixels(tmp_path/'export/captions.ass',bundle)
    extracted=tmp_path/'download';extracted.mkdir()
    with zipfile.ZipFile(tmp_path/'export/subtitle-fonts.zip') as archive:
        assert all('/' not in name and '\\' not in name for name in archive.namelist())
        assert not any(name.endswith('.lock') for name in archive.namelist())
        archive.extractall(extracted)
    metadata=json.loads((extracted/'font-manifest.json').read_text(encoding='utf-8'))
    assert metadata['source_sha256']==bundle.source_sha256
    assert all(sha(extracted/name)==digest for name,digest in metadata['files'].items())
    assert 'path' not in metadata
    second,_=pixels(tmp_path/'export/captions.ass',replace(bundle,directory=extracted))
    assert np.array_equal(first,second)


def test_mismatched_source_asset_is_rejected_before_caption_write(tmp_path,fixture):
    _,ctx=fixture
    bundle=prepare_imported_font(Subtitles(font_asset='first'),ctx)
    with pytest.raises(ValueError,match='выбранного материала'):
        write_subtitles([Cue(start=0,end=1,text='Same family')],Subtitles(font_asset='second'),
                        tmp_path/'mismatched',720,720,font_bundle=bundle)
    assert not (tmp_path/'mismatched').exists()


def test_cached_gallery_previews_revalidate_original_bytes(tmp_path):
    from studio.subtitle_styles import StyleStore
    asset=imported_font(tmp_path/'uploaded.ttf')
    app=create_app(tmp_path/'api-data');client=TestClient(app);headers={'X-Felinema':'1'}
    font=client.post('/api/assets',headers=headers,files={'file':('font.ttf',Path(asset['path']).read_bytes(),'font/ttf')}).json()['assets'][0]
    style={'font_asset':font['id'],'animation':'none','bold':False,'size':50}
    draft={'style':style,'language':'zh','text':'猫回家','format':'1:1'}
    first=client.post('/api/subtitle-styles/preview',headers=headers,json=draft)
    assert first.status_code==200,first.text
    second=client.post('/api/subtitle-styles/preview',headers=headers,json=draft)
    assert second.json()==first.json()
    saved=StyleStore(tmp_path/'api-data').save('Imported CJK',style)
    url=f"/api/subtitle-styles/{saved['id']}/preview?format=png&language=zh"
    image=client.get(url);assert image.status_code==200,image.text if image.status_code!=200 else ''
    assert client.get(url).content==image.content
    Path(app.state.store.asset(font['id'])['path']).write_bytes(b'original asset changed')
    for response in [client.post('/api/subtitle-styles/preview',headers=headers,json=draft),client.get(url)]:
        assert response.status_code==400,response.text
        assert 'Байты импортированного шрифта изменились' in response.json()['detail']


def test_imported_font_word_highlight_keeps_real_word_intervals(tmp_path,fixture):
    from studio.models import Word
    _,ctx=fixture
    bundle=prepare_imported_font(Subtitles(font_asset='first'),ctx)
    cue=Cue(start=0,end=2,text='Alice 猫回家',words=[Word(start=0,end=1,text='Alice'),Word(start=1,end=2,text='猫回家')])
    style=Subtitles(font_asset='first',word_mode='highlight',animation='none',bold=False,size=60,accent_color='#FF0000',color='#FFFFFF')
    write_subtitles([cue],style,tmp_path/'words',720,720,font_bundle=bundle)
    report=json.loads((tmp_path/'words/captions.json').read_text())
    assert report['cues']==[cue.model_dump()]
    assert [(row['start'],row['end']) for row in report['renderer_cues']]==[(0,1),(1,2)]
    ass=(tmp_path/'words/captions.ass').read_text()
    assert '\\1c&H000000FF' in ass and '\\fnNoto Sans CJK SC' in ass
    pixels(tmp_path/'words/captions.ass',bundle)


@pytest.mark.parametrize('width,height',[(3840,2160),(2160,3840)])
def test_imported_fallback_actual_4k_landscape_and_portrait(tmp_path,fixture,width,height):
    _,ctx=fixture
    style=Subtitles(font_asset='first',size=64,animation='none',bold=False,outline=0,shadow=0,max_words=30)
    bundle=prepare_imported_font(style,ctx)
    cue=Cue(start=0,end=2,text='Alice 123 — 猫回家 — مرحبا بالعالم')
    write_subtitles([cue],style,tmp_path/'4k',width,height,font_bundle=bundle)
    frame,log=pixels(tmp_path/'4k/captions.ass',bundle,width,height)
    y,x=np.where(np.all(frame>200,axis=2))
    assert y.max()-y.min()+1>=50
    assert x.min()>width*.03 and x.max()<width*.97
    assert y.min()>height*.8 and y.max()<height*.97
    assert 'fontselect: (Noto Sans CJK SC,' in log and 'fontselect: (Noto Sans Arabic,' in log
    (tmp_path/'rendered-4k.png').write_bytes(_png(frame))
