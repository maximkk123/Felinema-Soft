"""Actual Native MP4/worker/cache and local authorization; no live publication."""
from copy import deepcopy
import json
from pathlib import Path
import subprocess

from PIL import Image
import pytest

from studio.asset_rights import AssetRights, file_hash
from studio.media import probe
from studio.models import ProjectConfig
from studio.rights_closure import OutputBindings, publication_materials, require_attribution
from studio.runtime import ffmpeg
from studio.store import Store
from studio.worker import Worker
from test_asset_rights_v7 import declaration


@pytest.fixture
def material_project(tmp_path):
    store=Store(tmp_path/'data');assets={}
    for name in ('source','music'):
        path=store.directory/'assets'/(name+'.mp4')
        subprocess.run([ffmpeg(),'-hide_banner','-loglevel','error','-y','-f','lavfi','-i',
                        'testsrc2=s=320x180:r=24:d=1','-f','lavfi','-i','sine=frequency=330:sample_rate=48000:duration=1',
                        '-c:v','libx264','-threads','2','-pix_fmt','yuv420p','-c:a','aac','-shortest',str(path)],check=True)
        assets[name]=store.add_asset({'id':name,'name':path.name,'path':str(path),'category':'video','hash':file_hash(path),'metadata':probe(path)})
    for name in ('overlay','unused'):
        path=store.directory/'assets'/(name+'.png');Image.new('RGBA',(80,80),(200,30,10,150)).save(path)
        assets[name]=store.add_asset({'id':name,'name':path.name,'path':str(path),'category':'image','hash':file_hash(path),'metadata':probe(path)})
    config=ProjectConfig(format='16:9',resolution=360,fps=24,normalize=False,clips=[{'asset_id':'source'}],
                         music_id='music',overlays=[{'asset_id':'overlay','start':.2,'end':.8},
                                                    {'asset_id':'unused','start':2,'end':3}])
    return store,assets,config


def render_job(store,config):
    job=store.enqueue({'mode':config.mode,'kind':'export','config':config.model_dump()})
    Worker(store.directory).execute_job(job)
    complete=store.job(job['id']);assert complete['status']=='completed',complete.get('error')
    output=store.directory/'jobs'/job['id']/'output.mp4'
    return complete,output,json.loads((output.parent/'asset-usage.json').read_text())


def test_actual_use_manifest_and_binding_ignore_unused_materials_and_preserve_cache(material_project):
    store,assets,cfg=material_project
    first,output,manifest=render_job(store,cfg)
    assert manifest['coverage']=='complete' and not manifest['rights_assessed']
    assert {(r['asset_id'],r['role']) for r in manifest['uses']}=={
        ('source','source_video'),('source','source_audio'),('music','music_audio'),('overlay','overlay_before_subtitles')}
    layer=next(r for r in manifest['uses'] if r['asset_id']=='overlay')
    assert layer['output_intervals']==[[5/24,20/24]]
    bound=OutputBindings(store.directory).checked(first['id'],output)
    assert bound['output']['sha256']==file_hash(output)
    with pytest.raises(ValueError,match='Нет действующего основания'):
        publication_materials(store,first['id'],output)
    rights=AssetRights(store.directory)
    for name in ('source','music','overlay'):rights.save(assets[name],declaration(assets[name],attribution='Author '+name))
    result=publication_materials(store,first['id'],output)
    assert {r['asset_id'] for r in result['records']}=={'source','music','overlay'}
    require_attribution('Author source\nAuthor music\nAuthor overlay',result)
    with pytest.raises(ValueError,match='атрибуция'):require_attribution('Author source',result)
    second,new_output,new_manifest=render_job(store,cfg)
    assert second['result']['verification']['render_performance']['cache_hits']==1
    assert new_manifest['uses']==manifest['uses']
    assert OutputBindings(store.directory).checked(second['id'],new_output)['coverage']=='complete'


def test_missing_legacy_cache_receipt_and_forged_output_manifest_fail_closed(material_project):
    store,assets,cfg=material_project
    first,path,manifest=render_job(store,cfg)
    marker=next((store.directory/'cache/editor').glob('*.json'))
    old=json.loads(marker.read_text());old.pop('material_use');marker.write_text(json.dumps(old))
    second,output,legacy=render_job(store,cfg)
    assert second['result']['verification']['render_performance']['cache_hits']==1
    assert legacy['coverage']=='incomplete'
    with pytest.raises(ValueError,match='Неполный перечень'):OutputBindings(store.directory).checked(second['id'],output)
    (path.parent/'asset-usage.json').write_text(json.dumps(manifest|{'uses':[]}))
    with pytest.raises(ValueError,match='изменились'):OutputBindings(store.directory).checked(first['id'],path)


def test_revocation_and_source_or_output_replacement_never_inherit_authority(material_project):
    store,assets,cfg=material_project
    job,output,manifest=render_job(store,cfg);rights=AssetRights(store.directory)
    for asset in assets.values():rights.save(asset,declaration(asset))
    assert publication_materials(store,job['id'],output)['records']
    rights.save(assets['music'],declaration(assets['music'],1,state='revoked'))
    with pytest.raises(ValueError,match='revoked'):publication_materials(store,job['id'],output)
    rights.save(assets['music'],declaration(assets['music'],2))
    Path(assets['overlay']['path']).write_bytes(b'changed source')
    with pytest.raises(ValueError,match='изменились'):publication_materials(store,job['id'],output)
    output.write_bytes(output.read_bytes()+b'changed output')
    with pytest.raises(ValueError,match='изменились'):OutputBindings(store.directory).checked(job['id'],output)


def test_copied_manifest_and_mp4_do_not_create_server_binding(material_project):
    store,assets,cfg=material_project
    _,output,_=render_job(store,cfg)
    fake=store.enqueue({'mode':'general','kind':'export','config':cfg.model_dump()})
    folder=store.directory/'jobs'/fake['id'];folder.mkdir()
    (folder/'output.mp4').write_bytes(output.read_bytes())
    (folder/'asset-usage.json').write_bytes((output.parent/'asset-usage.json').read_bytes())
    store.finish_job(fake['id'],'completed',result={'output':'output.mp4','outputs':[{'filename':'output.mp4'}]})
    with pytest.raises(ValueError,match='Нет серверной привязки'):OutputBindings(store.directory).checked(fake['id'],folder/'output.mp4')


def test_muted_music_and_outside_layers_do_not_acquire_required_declarations(material_project):
    store,assets,cfg=material_project;cfg.music_volume=0
    cfg.overlays[0].opacity=0
    job,output,manifest=render_job(store,cfg)
    assert {r['asset_id'] for r in manifest['uses']}=={'source'}
    AssetRights(store.directory).save(assets['source'],declaration(assets['source']))
    assert len(publication_materials(store,job['id'],output)['records'])==1


def test_manual_text_does_not_receive_implicit_font_or_text_permission(material_project):
    store,assets,cfg=material_project
    cfg.overlays=[{'text':'Authored words','start':0,'end':1}]
    job,output,manifest=render_job(store,cfg)
    assert manifest['coverage']=='incomplete'
    assert 'manual_overlay_text_and_font_license_adapter_missing' in manifest['missing']
    with pytest.raises(ValueError,match='Неполный перечень'):OutputBindings(store.directory).checked(job['id'],output)


def test_edited_segment_receipt_cannot_omit_source_and_gain_fresh_worker_authority(material_project):
    store,assets,cfg=material_project
    render_job(store,cfg)
    marker=next((store.directory/'cache/editor').glob('*.json'))
    value=json.loads(marker.read_text());value['material_use']['uses']=[];value['material_use']['missing']=[]
    marker.write_text(json.dumps(value))
    job,output,manifest=render_job(store,cfg)
    assert job['result']['verification']['render_performance']['cache_hits']==1
    assert {r['asset_id'] for r in manifest['uses']}=={'music','overlay'}
    assert manifest['coverage']=='incomplete'
    with pytest.raises(ValueError,match='Неполный перечень'):
        OutputBindings(store.directory).checked(job['id'],output)


def test_actual_lut_webcam_gameplay_and_ad_dependencies_keep_final_clock(material_project):
    from studio.models import Banners,Effects
    store,assets,cfg=material_project
    for name in ('webcam','gameplay'):
        assets[name]=store.add_asset(assets['source']|{'id':name,'name':name+'.mp4'})
    path=store.directory/'assets'/'identity.cube'
    path.write_text('LUT_3D_SIZE 2\n0 0 0\n1 0 0\n0 1 0\n1 1 0\n0 0 1\n1 0 1\n0 1 1\n1 1 1\n')
    lut=store.add_asset({'id':'lut','name':path.name,'path':str(path),'hash':file_hash(path),'category':'lut','metadata':{}})
    cfg.effects=Effects(lut_id='lut')
    cfg.overlays=[]
    cfg.banners=Banners(template='reaction',webcam_id='webcam',gameplay_id='gameplay',audio_source='webcam',
        gameplay_volume=.2,ad={'enabled':True,'asset_id':'overlay','at':.5,'image_duration':.25,'gameplay':'continue'})
    job,output,manifest=render_job(store,cfg)
    assert manifest['coverage']=='complete'
    rows={(r['asset_id'],r['role']):r for r in manifest['uses']}
    assert set(rows)=={('source','source_video'),('lut','color_lut'),('webcam','webcam_video'),('webcam','source_audio'),
        ('gameplay','continuous_gameplay_video'),('gameplay','continuous_gameplay_audio'),('overlay','advertisement_video'),('music','music_audio')}
    assert rows['source','source_video']['output_intervals']==[[0,.5],[.5,.75],[.75,1.25]]
    assert rows['music','music_audio']['output_intervals']==[[0,.5],[.75,1.25]]
    assert rows['gameplay','continuous_gameplay_audio']['output_intervals']==[[0,1.25]]
    assert rows['overlay','advertisement_video']['output_intervals']==[[.5,.75]]


def test_actual_mask_is_recorded_only_at_composed_overlap(material_project):
    from PIL import ImageDraw
    store,assets,cfg=material_project
    path=store.directory/'assets'/'mask.png';im=Image.new('RGB',(320,180),'white');ImageDraw.Draw(im).ellipse((60,10,260,170),fill='black');im.save(path)
    store.add_asset({'id':'mask','name':path.name,'path':str(path),'hash':file_hash(path),'category':'image','metadata':probe(path)})
    cfg.clips=[{'asset_id':'source'},{'asset_id':'source'}];cfg.source_volume=0
    cfg.transition='author_mask';cfg.transition_duration=.25;cfg.mask_transition={'asset_id':'mask','channel':'luma'}
    job,output,manifest=render_job(store,cfg)
    assert manifest['coverage']=='complete'
    mask=[r for r in manifest['uses'] if r['role']=='transition_mask']
    assert len(mask)==1 and mask[0]['asset_id']=='mask' and mask[0]['output_intervals']==[[.75,1]]


def test_actual_file_subtitles_bind_imported_font_alias_and_identify_fallback(material_project):
    from studio.models import Subtitles
    store,assets,cfg=material_project;cfg.overlays=[];cfg.music_id=None
    path=store.directory/'assets'/'captions.srt';path.write_text('1\n00:00:00,000 --> 00:00:00,900\nHello world\n',encoding='utf-8')
    store.add_asset({'id':'captions','name':path.name,'path':str(path),'hash':file_hash(path),'category':'subtitle','metadata':{}})
    font=Path('assets/fonts/DejaVuSans.ttf').resolve()
    store.add_asset({'id':'font','name':font.name,'path':str(font),'hash':file_hash(font),'category':'font','metadata':{'type':'font'}})
    cfg.subtitles=Subtitles(enabled=True,source='file',asset_id='captions',font_asset='font')
    job,output,manifest=render_job(store,cfg)
    assert manifest['coverage']=='complete'
    assert {r['role'] for r in manifest['uses']}=={'source_video','source_audio','subtitle_text','subtitle_font'}
    rendered=json.loads((output.parent/'captions.json').read_text())['renderer_cues'][0]
    assert rendered['render_font_families']==['Feln'+file_hash(font)[:26]]
    # A different-script bundled fallback is explicit unknown provenance; an
    # imported font with the same display family never grants its permission.
    path.write_text('1\n00:00:00,000 --> 00:00:00,900\nHello 世界\n',encoding='utf-8')
    store.add_asset({'id':'captions-fallback','name':path.name,'path':str(path),'hash':file_hash(path),'category':'subtitle','metadata':{}})
    cfg.subtitles.asset_id='captions-fallback'
    _,_,mixed=render_job(store,cfg)
    assert mixed['coverage']=='incomplete' and 'bundled_font_license_adapter_missing' in mixed['missing']
