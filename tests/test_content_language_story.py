"""Real local speech, rendered captions and cache-only independent language changes."""
import hashlib
import json
from pathlib import Path

import pytest

from scripts.verify_content_languages import settings, SOURCE, SPOKEN, CAPTIONS, variant
from autotube.models import StoryConfig
from autotube.story import run_story
from studio.runtime import JobContext


def read(path):
    return json.loads(path.read_text())


def media_hashes(result):
    return [[hashlib.sha256(Path(scene['voice']['source']).read_bytes()).hexdigest(),scene['image']['sha256'],scene['clips'][0]['sha256']]
            for scene in result['plan']['scenes']]


@pytest.mark.integration
def test_real_multilingual_story_preserves_sources_and_reuses_media_for_caption_and_packaging_changes(tmp_path, monkeypatch):
    from autotube import story, illustrations, local_animation
    cfg=settings()
    ctx=JobContext(tmp_path,'language-invalidation',lambda _:None,lambda:False,lambda *_:None)
    initial=run_story(cfg,tmp_path/'initial',ctx)
    assert initial['plan']['original_script']=='\n\n'.join(SOURCE)
    assert initial['plan']['narration_script']=='\n\n'.join(SPOKEN)
    assert [row['text'] for row in read(tmp_path/'initial/captions.json')['cues']]==CAPTIONS
    hashes=media_hashes(initial)
    original=cfg.model_dump()
    def forbidden(*args,**kwargs):
        pytest.fail('Caption or packaging language changes must reuse existing speech and visuals')
    monkeypatch.setattr(story,'_local_speech',forbidden)
    monkeypatch.setattr(illustrations,'render_illustration',forbidden)
    monkeypatch.setattr(local_animation,'procedural_animation',forbidden)
    french=['Au crépuscule, le phare éclaira le rivage.','Le bateau rentra à la maison.']
    edited=cfg.model_dump()
    edited['generation_policy']='cache_only'
    edited['language_profile']['subtitle_language']='fr'
    edited['translations']['subtitles']['segments']=[variant(f'cue-{i+1:06d}',source,target) for i,(source,target) in enumerate(zip(SPOKEN,french))]
    captions=run_story(StoryConfig.model_validate(edited),tmp_path/'french',ctx)
    assert captions['cache_hits']=={'audio':2,'images':2,'motion':2}
    assert not captions.get('completed_result_reused') and captions['paid_api_calls']==0
    assert media_hashes(captions)==hashes and cfg.model_dump()==original
    cues=read(tmp_path/'french/captions.json')['cues']
    spoken=read(tmp_path/'french/spoken-cues.json')['cues']
    assert [row['text'] for row in cues]==french
    assert [(row['start'],row['end']) for row in cues]==[(row['start'],row['end']) for row in spoken]
    assert all(row['words']==[] for row in cues)
    assert read(tmp_path/'french/verification.json')['decoded'] is True
    revised_title='Der Leuchtturm am Abend'
    edited['translations']['packaging']['segments'][0]['text']=revised_title
    edited['translations']['packaging']['segments'][0]['revision']='authored-example-v2'
    packaging=run_story(StoryConfig.model_validate(edited),tmp_path/'packaging',ctx)
    assert packaging['cache_hits']=={'audio':2,'images':2,'motion':2}
    assert media_hashes(packaging)==hashes
    metadata=read(tmp_path/'packaging/metadata.json')
    assert metadata['title']==revised_title and metadata['language']=='de' and metadata['audio_language']=='en-US'
    assert read(tmp_path/'packaging/packaging-translation.json')['segments'][0]['revision']=='authored-example-v2'
    assert read(tmp_path/'packaging/verification.json')['decoded'] is True
    assert read(tmp_path/'packaging/captions.json')['cues']==cues


def test_stale_provided_narration_stops_before_any_speech_or_visual_cost(tmp_path,monkeypatch):
    from autotube import story, illustrations
    cfg=settings().model_dump()
    cfg['story_blocks'][0]['text']='Изменённый исходный сюжет.'
    cfg['script_text']='\n\n'.join(row['text'] for row in cfg['story_blocks'])
    def forbidden(*args,**kwargs):pytest.fail('Stale translation must fail before generation')
    monkeypatch.setattr(story,'_local_speech',forbidden)
    monkeypatch.setattr(illustrations,'render_illustration',forbidden)
    ctx=JobContext(tmp_path,'stale-language',lambda _:None,lambda:False,lambda *_:None)
    with pytest.raises(ValueError,match='исходн'):
        run_story(StoryConfig.model_validate(cfg),tmp_path/'output',ctx)
