from pathlib import Path
import hashlib

from PIL import Image, ImageChops

from studio.brand_kits import CONCEPTS, BrandArtConfig, SAFE, render_kit
from studio.branding import BrandingConfig


def test_six_compositions_are_distinct_even_with_identical_colors_and_have_safe_text(tmp_path):
    shapes=[]
    for item in CONCEPTS:
        directory=tmp_path/item['id']
        result=render_kit(directory,BrandingConfig(channel_name='Океан и звёзды',tagline='Наблюдать. Понимать. Рассказывать.'),BrandArtConfig(concept=item['id']))
        with Image.open(directory/'banner-no-text.png') as image:
            shapes.append(hashlib.sha256(image.convert('L').resize((128,72)).tobytes()).hexdigest())
            assert image.size==(2560,1440)
        assert all(box[0]>=SAFE[0] and box[1]>=SAFE[1] and box[2]<=SAFE[2] and box[3]<=SAFE[3] for box in result['banner']['text_boxes'])
        for filename,size in [('preview-mobile.jpg',(1546,423)),('preview-desktop.jpg',(1280,212)),('preview-tv.jpg',(1280,720)),('avatar.png',(800,800))]:
            with Image.open(directory/filename) as image:assert image.size==size
        with Image.open(directory/'avatar-circle.png') as image:
            assert image.getpixel((0,0))[3]==0 and image.getpixel((400,400))[3]==255
        assert (directory/'branding.json').is_file()
        assert result['youtube_changes_applied'] is False
    assert len(set(shapes))==6


def test_user_source_changes_composite_and_avatar_original_is_unchanged(tmp_path):
    source=tmp_path/'source.png';Image.new('RGB',(900,600),'#2088CC').save(source)
    original=source.read_bytes()
    config=BrandingConfig(channel_name='Our own picture')
    render_kit(tmp_path/'plain',config)
    result=render_kit(tmp_path/'custom',config,BrandArtConfig(concept='atlas'),background=source,avatar=source,source_identity={'background':{'sha256':hashlib.sha256(original).hexdigest()}})
    assert source.read_bytes()==original
    with Image.open(tmp_path/'custom/avatar.png') as image:assert image.getpixel((400,400))==(32,136,204)
    assert (tmp_path/'custom/banner.png').read_bytes()!=(tmp_path/'custom/banner-no-text.png').read_bytes()
    assert result['sources']['background']['sha256']==hashlib.sha256(original).hexdigest()
