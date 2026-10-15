"""Persisted project/channel intent and frozen course execution boundaries."""
import copy
import json

from fastapi.testclient import TestClient
import pytest

from autotube.config import Channel, Production
from autotube.models import StoryConfig
from autotube.service import AutoTubeService
from autotube.story import demo_config
from studio.api import create_app
from studio.creative_policies import assert_effective_snapshot
from studio.store import Store


def settings(mode='pinned'):
    value = demo_config().model_dump(mode='json')
    value.update(visual_style='Blue ink on rice paper', generation_count=2,
                 script_text='Кот открыл дверь.\n\nВ гавани зажёгся маяк.', story_blocks=[],
                 animation_provider='camera', thumbnail=False, output_resolution='480p', target_duration_seconds=8)
    value['creative_selection'] = {'policies': {'visual_style': {'mode': mode, **({'value': value['visual_style']} if mode == 'pinned' else {})},
                                              'generation_count': {'mode': 'range', 'minimum': 2, 'maximum': 4}}}
    return value


@pytest.mark.parametrize('mode', ['pinned', 'auto'])
def test_active_course_payload_preserves_user_pin_or_applies_auto_before_workflow(tmp_path, mode):
    service = AutoTubeService(tmp_path, lambda _: pytest.fail('Not enqueued here'), lambda: [], lambda _: None)
    config = service.config(); config.mode = 'live'
    config.production = Production(story=settings(mode))
    config.channels[0].production = config.production.model_copy(deep=True)
    config.editorial_review.enabled = False
    service.save_config(config.model_dump())
    candidate = service.courses.propose('main')['candidate']
    course = service.courses.approve('main', candidate['id'], candidate['version'])['active']
    config, channel = service.channel_config('main')
    episode = service._insert_episode('main', 'manual:policy', 'custom', config, config.production)
    frozen = json.loads(episode['config'])
    expected = 'Blue ink on rice paper' if mode == 'pinned' else course['profile']['visual_style']['description']
    payload = service._payload(episode)
    assert payload['config']['visual_style'] == expected
    assert payload['config']['script_text'] == settings(mode)['script_text']
    selected = StoryConfig.model_validate(payload['config']); assert_effective_snapshot(selected)
    assert selected.creative_selection.snapshot.values['visual_style'] == expected
    assert not selected.paid_generation_approved and service.budget_summary()['reserved_usd'] == 0
    # A later channel edit cannot mutate the earlier frozen episode/course.
    service.save_channel({'production': Production(story=settings('auto')).model_dump()}, 'main')
    assert json.loads(episode['config']) == frozen
    assert service._payload(episode)['config']['visual_style'] == expected
    service.close()


def test_illegal_policy_fails_before_economy_or_editorial_call(tmp_path, monkeypatch):
    service = AutoTubeService(tmp_path, lambda _: pytest.fail('No enqueue'), lambda: [], lambda _: None)
    config = service.config(); config.mode = 'live'; config.production = Production(story=settings())
    config.channels[0].production = config.production.model_copy(deep=True)
    service.save_config(config.model_dump())
    config, _ = service.channel_config('main')
    episode = service._insert_episode('main', 'manual:bad-policy', 'custom', config, config.production)
    frozen = json.loads(episode['config'])
    frozen['production']['story']['creative_selection']['policies']['paid_generation_approved'] = {'mode': 'pinned', 'value': True}
    episode['config'] = json.dumps(frozen)
    monkeypatch.setattr(service, '_economy_preflight', lambda *_, **__: pytest.fail('Illegal policy reached spend forecast'))
    with pytest.raises(ValueError, match='творческое свойство'): service._payload(episode)
    assert service.budget_summary()['reserved_usd'] == 0
    service.close()


def test_project_channel_roundtrip_isolation_and_frozen_render_config(tmp_path):
    with TestClient(create_app(tmp_path), headers={'X-Felinema': '1'}) as client:
        project = client.post('/api/projects', json={'name': 'Pinned Story', 'mode': 'story', 'config': settings()})
        assert project.status_code == 200, project.text
        ident = project.json()['id']
        saved = client.get('/api/projects/' + ident).json()
        assert saved['config']['creative_selection']['policies']['visual_style']['value'] == settings()['visual_style']
        config = client.get('/api/autotube/config').json()
        config['channels'][0]['production'] = Production(story=settings()).model_dump(mode='json')
        config['channels'].append(Channel(id='independent', production=Production(story=settings('auto'))).model_dump(mode='json'))
        response = client.put('/api/autotube/config', json={'config': config})
        assert response.status_code == 200, response.text
        reloaded = client.get('/api/autotube/config').json()
        assert reloaded['channels'][0]['production']['story']['creative_selection']['policies']['visual_style']['mode'] == 'pinned'
        assert reloaded['channels'][1]['production']['story']['creative_selection']['policies']['visual_style']['mode'] == 'auto'
        queued = client.post('/api/story/run', json=saved['config'])
        assert queued.status_code == 200, queued.text
        frozen = queued.json()['config']
        assert_effective_snapshot(StoryConfig.model_validate(frozen))
        updated = copy.deepcopy(saved['config']); updated['creative_selection']['policies']['visual_style'] = {'mode': 'auto'}; updated['visual_style'] = 'Later red ink'
        assert client.put('/api/projects/' + ident, json={'name': 'Changed future preset', 'mode': 'story', 'config': updated}).status_code == 200
        assert client.get('/api/jobs/' + queued.json()['id']).json()['config'] == frozen
    # Estimate preflight may initialize the existing ledger; no paid operation
    # or reservation may be inserted by policy save/preview/enqueue.
    import sqlite3
    with sqlite3.connect(tmp_path / 'provider-ledger.sqlite3') as db:
        assert db.execute('SELECT COUNT(*) FROM operations').fetchone()[0] == 0


def test_pipeline_recipe_and_approved_fallback_cannot_override_pinned_model():
    from studio.pipelines import recipe
    value = settings(); value['creative_selection']['policies']['image_model'] = {'mode': 'pinned', 'value': value['image_model']}
    original = StoryConfig.model_validate(value)
    with pytest.raises(ValueError, match='image_model'): recipe(original, 'P4')
    with pytest.raises(ValueError, match='image_model'):
        StoryConfig.model_validate(original.model_dump() | {'image_model': 'fal-ai/nano-banana-pro'})


def test_channel_output_profiles_freeze_separate_short_and_long_without_losing_base_pin(tmp_path):
    service = AutoTubeService(tmp_path, lambda _: None, lambda: [], lambda _: None)
    config = service.config(); config.production = Production(story=settings())
    own = settings('auto'); own['visual_style'] = 'Different channel default'
    config.channels[0].production = Production(story=own, story_output_profiles={
        'short': {'values': {'orientation': 'portrait', 'target_duration_seconds': 30}},
        'long': {'values': {'orientation': 'landscape', 'target_duration_seconds': 300}},
    })
    service.save_config(config.model_dump())
    effective, _ = service.channel_config('main')
    assert effective.production.story['visual_style'] == settings()['visual_style']
    short = service._insert_episode('main', 'manual:short', 'short', effective, effective.production)
    long = service._insert_episode('main', 'manual:long', 'long', effective, effective.production)
    short_story = json.loads(short['config'])['production']['story']; long_story = json.loads(long['config'])['production']['story']
    assert short_story['orientation'] == 'portrait' and short_story['target_duration_seconds'] == 30
    assert long_story['orientation'] == 'landscape' and long_story['target_duration_seconds'] == 300
    assert short_story['visual_style'] == long_story['visual_style'] == settings()['visual_style']
    assert_effective_snapshot(StoryConfig.model_validate(short_story)); assert_effective_snapshot(StoryConfig.model_validate(long_story))
    service.close()
