"""Only artifacts consumed by this render belong to a portable job closure."""
import hashlib
import json
from pathlib import Path

import pytest

from autotube.models import StoryConfig
from autotube import story
from studio.runtime import JobContext,atomic_json
from studio.story_cache_dependencies import Capture,record


def material(root,key,content):
    directory=root/'cache/story/image'/key
    directory.mkdir(parents=True)
    (directory/'image.png').write_bytes(content)
    story._cache_manifest(directory,['image.png'],{'provider':'test_file_integrity_only'})
    return directory


def test_capture_has_no_unrelated_cache_and_nested_runs_are_isolated(tmp_path):
    first=material(tmp_path,'a'*64,b'first')
    second=material(tmp_path,'b'*64,b'second')
    material(tmp_path,'c'*64,b'private unrelated artifact')
    with Capture(tmp_path) as outer:
        assert story._cached(first,['image.png'])
        with Capture(tmp_path) as inner:
            assert story._cached(second,['image.png'])
        assert story._cached(first,['image.png'])
    assert [row['directory'] for row in outer.document()['entries']]==['image/'+'a'*64]
    assert [row['directory'] for row in inner.document()['entries']]==['image/'+'b'*64]
    assert str(tmp_path) not in json.dumps(outer.document())
    assert story._cached(second,['image.png']) # An ended capture must not acquire new entries.
    assert len(outer.document()['entries'])==1


def test_record_rejects_outside_root_or_manifest_paths_without_treating_as_cache_miss(tmp_path):
    directory=material(tmp_path,'a'*64,b'first')
    outside=material(tmp_path/'unrelated','b'*64,b'second')
    with Capture(tmp_path):
        with pytest.raises(ValueError,match='outside'):record(outside)
        manifest=json.loads((directory/'manifest.json').read_text())
        manifest['files']['../private.txt']='0'*64
        atomic_json(directory/'manifest.json',manifest)
        with pytest.raises(ValueError,match='unsafe'):story._cached(directory,['image.png'])


@pytest.mark.integration
def test_real_motion_story_and_cache_only_receipt_verify_native_manifest_bytes(tmp_path,monkeypatch):
    config=StoryConfig(script_text='The lamp glows. The gate opens.',generation_count=2,
        story_blocks=[{'block_id':'one','text':'The lamp glows.'},{'block_id':'two','text':'The gate opens.'}],
        language='en',voice='en',image_provider='demo',animation_provider='demo',animated_scene_count=2,
        clip_seconds=3,image_size_mode='custom',image_width=320,image_height=320,output_resolution='480p',orientation='square',thumbnail=False,max_video_budget_usd=0)
    ctx=JobContext(tmp_path,'original',lambda _id:None,lambda:False,lambda *_:None)
    result=story.run_story(config,tmp_path/'jobs/original',ctx)
    receipt=json.loads((tmp_path/'jobs/original/cache-inputs.json').read_text())
    assert 'cache-inputs.json' in result['files']
    groups=[row['directory'].split('/')[0] for row in receipt['entries']]
    assert groups.count('image')==2 and groups.count('motion')==2 and groups.count('prepared-script')==1
    assert sum(row['directory'].startswith('voice/') and '/phrase-cache/' not in row['directory'] for row in receipt['entries'])==2
    for row in receipt['entries']:
        directory=tmp_path/'cache/story'/row['directory']
        assert hashlib.sha256((directory/'manifest.json').read_bytes()).hexdigest()==row['manifest_sha256']
        for name,expected in row['files'].items():
            path=directory/name
            assert path.stat().st_size==expected['bytes']
            assert hashlib.sha256(path.read_bytes()).hexdigest()==expected['sha256']
    completion=json.loads((tmp_path/'jobs/original/completion.json').read_text())
    assert completion['files']['cache-inputs.json']==hashlib.sha256((tmp_path/'jobs/original/cache-inputs.json').read_bytes()).hexdigest()
    def forbidden(*_a,**_kw):pytest.fail('Cache-only generated media')
    monkeypatch.setattr(story,'_local_speech',forbidden)
    monkeypatch.setattr('autotube.local_animation.procedural_animation',forbidden)
    monkeypatch.setattr('autotube.illustrations.render_illustration',forbidden)
    rebuilt=story.run_story(config.model_copy(update={'generation_policy':'cache_only','subtitles':False}),tmp_path/'jobs/rebuilt',ctx)
    assert rebuilt['cache_hits']['images']==rebuilt['cache_hits']['motion']==rebuilt['cache_hits']['audio']==2
    assert json.loads((tmp_path/'jobs/rebuilt/cache-inputs.json').read_text())['entries']
