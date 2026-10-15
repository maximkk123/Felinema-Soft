"""Creative intent and course precedence; no live API or external spending."""
import copy
import json

from fastapi.testclient import TestClient
import pytest

from autotube.models import StoryConfig
from autotube.story import demo_config, _prepared_script_identity
from studio.creative_policies import (FIELDS, CreativeSelection, apply_approved_course,
    assert_effective_snapshot, catalog, resolve_creative)


def rule(config, path, mode, **values):
    raw = config.model_dump(mode='json')
    raw['creative_selection']['policies'][path] = {'mode': mode, **values}
    return StoryConfig.model_validate(raw)


@pytest.fixture
def course():
    return {'id': 'course-one', 'version': 3, 'profile': {
        'niche': 'Coastal stories', 'language': 'ru',
        'visual_style': {'description': 'Glossy cinematic photography', 'palette': ['red'], 'lighting': 'high contrast'},
        'character_policy': 'new_per_story', 'recurring_characters': []}}


def test_pinned_style_wins_and_does_not_receive_course_palette(course):
    original = rule(StoryConfig(visual_style='Blue ink', style_profile={'palette': ['blue']}), 'visual_style', 'pinned', value='Blue ink')
    result = apply_approved_course(original, course)
    assert result.visual_style == 'Blue ink'
    assert result.style_profile == {'palette': ['blue']}
    decision = next(row for row in result.creative_selection.snapshot.decisions if row['path'] == 'visual_style')
    assert decision['source'] == 'user_constraint' and 'отклонено' in decision['reason']
    assert original.creative_selection.snapshot is None
    assert_effective_snapshot(result)


@pytest.mark.parametrize('explicit_auto', [False, True])
def test_auto_or_legacy_style_follows_frozen_course_with_reason(course, explicit_auto):
    original = StoryConfig(visual_style='A prior style')
    if explicit_auto: original = rule(original, 'visual_style', 'auto')
    result = apply_approved_course(original, course)
    assert result.visual_style == course['profile']['visual_style']['description']
    assert result.style_profile == course['profile']['visual_style']
    row = next(item for item in result.creative_selection.snapshot.decisions if item['path'] == 'visual_style')
    assert row['source'] == 'approved_course:course-one@3' and row['reason']
    course['profile']['visual_style']['description'] = 'New future style'
    assert result.visual_style != course['profile']['visual_style']['description']
    assert_effective_snapshot(StoryConfig.model_validate(result.model_dump(mode='json')))


@pytest.mark.parametrize(('path', 'current', 'lower', 'upper', 'allowed', 'rejected'), [
    ('generation_count', 24, 20, 30, 28, 5),
    ('target_duration_seconds', 1800, 1500, 2100, 1900, 60),
    ('clip_seconds', 5., 4, 8, 6., 10.),
    ('image_width', 1280, 1024, 2048, 1920, 640),
    ('fps', 24, 24, 60, 30, 15),
])
def test_numeric_ranges_keep_valid_saved_value_when_auto_outside(path, current, lower, upper, allowed, rejected):
    original = rule(StoryConfig(**{path: current}), path, 'range', minimum=lower, maximum=upper)
    changed = resolve_creative(original, {path: allowed}, source='allowed_optimizer')
    assert getattr(changed, path) == allowed
    blocked = resolve_creative(original, {path: rejected}, source='bad_optimizer')
    assert getattr(blocked, path) == current
    assert 'вне' in next(item for item in blocked.creative_selection.snapshot.decisions if item['path'] == path)['reason']


@pytest.mark.parametrize(('path', 'value', 'alternative'), [
    ('character_mode', 'none', 'recurring'), ('image_provider', 'demo', 'fal'),
    ('text_provider', 'local_rules', 'openai'), ('animation_provider', 'camera', 'fal'),
    ('output_resolution', '720p', '2160p'), ('orientation', 'landscape', 'portrait'),
    ('image_asset_ids', ['my-image'], ['another-image']), ('voice', 'ru', 'ru+f1'),
])
def test_pins_cover_actors_models_materials_and_outputs(path, value, alternative):
    config = StoryConfig(**{path: value})
    config = rule(config, path, 'pinned', value=value)
    resolved = resolve_creative(config, {path: alternative}, source='model')
    assert getattr(resolved, path) == value
    assert resolved.paid_generation_approved is False


def test_finite_model_choices_are_explicit_and_paid_permission_never_elevates():
    original = rule(StoryConfig(), 'image_model', 'range', choices=['fal-ai/flux/schnell', 'fal-ai/nano-banana-pro'])
    resolved = resolve_creative(original, {'image_model': 'fal-ai/nano-banana-pro', 'image_provider': 'fal'})
    assert resolved.image_model == 'fal-ai/nano-banana-pro'
    assert not resolved.paid_generation_approved and resolved.max_video_budget_usd == original.max_video_budget_usd


@pytest.mark.parametrize('forbidden', ['paid_generation_approved', 'max_video_budget_usd', 'budget_override_approved',
    'gemini.free_tier_confirmed', 'gemini.api_key_env', 'local_python', 'publishing.enabled', '__class__', 'story_blocks.0.text'])
def test_policy_allowlist_rejects_permissions_keys_paths_and_unknown_fields(forbidden):
    with pytest.raises(ValueError):
        CreativeSelection(policies={forbidden: {'mode': 'pinned', 'value': True}})
    with pytest.raises(ValueError): resolve_creative(StoryConfig(), {forbidden: True})


@pytest.mark.parametrize(('path', 'policy'), [
    ('generation_count', {'mode': 'pinned', 'value': '24'}),
    ('generation_count', {'mode': 'range', 'minimum': 1.5, 'maximum': 30}),
    ('generation_count', {'mode': 'range', 'minimum': True, 'maximum': 30}),
    ('generation_count', {'mode': 'range', 'minimum': 1, 'maximum': 10}),
    ('generation_count', {'mode': 'range', 'minimum': 1, 'maximum': 201}),
    ('visual_style', {'mode': 'range', 'minimum': 1, 'maximum': 10}),
    ('visual_style', {'mode': 'range', 'choices': []}),
    ('visual_style', {'mode': 'pinned'}),
    ('visual_style', {'mode': 'auto', 'value': 'extra'}),
    ('fps', {'mode': 'range', 'choices': [24, 24]}),
])
def test_invalid_policy_rejected_at_schema_boundary(path, policy):
    with pytest.raises(ValueError): StoryConfig(creative_selection={'policies': {path: policy}})


def test_full_authored_text_and_count_are_never_truncated_for_range_or_schedule(course):
    config = demo_config().model_dump(mode='json')
    config.update(script_text='Первая полная реплика.\n\nВторая полная реплика.', generation_count=2,
                  story_blocks=[{'block_id': 'first', 'text': 'Первая полная реплика.'}, {'block_id': 'last', 'text': 'Вторая полная реплика.'}])
    original = rule(StoryConfig.model_validate(config), 'generation_count', 'range', minimum=1, maximum=5)
    with pytest.raises(ValueError, match='совпадать'):
        resolve_creative(original, {'generation_count': 1})
    pinned = rule(original, 'script_text', 'pinned', value=original.script_text)
    with pytest.raises(ValueError, match='полный сценарий'):
        apply_approved_course(pinned, course, scheduled=True)
    assert original.script_text == config['script_text'] and len(original.story_blocks) == 2


def test_effective_snapshot_detects_mutation_and_preserves_decision_source(course):
    selected = apply_approved_course(StoryConfig(), course)
    again = resolve_creative(selected)
    assert again.creative_selection.snapshot == selected.creative_selection.snapshot
    edited = selected.model_copy(update={'visual_style': 'tampered'})
    with pytest.raises(ValueError, match='Замороженный'): assert_effective_snapshot(edited)
    # Intent changes alone do not ask the writer to rewrite the same input.
    pinned = rule(StoryConfig(), 'visual_style', 'pinned', value=StoryConfig().visual_style)
    assert _prepared_script_identity(pinned) == _prepared_script_identity(StoryConfig())


def test_local_http_preview_validates_types_before_job_or_ledger(tmp_path):
    from studio.api import create_app
    with TestClient(create_app(tmp_path), headers={'X-Felinema': '1'}) as client:
        response = client.get('/api/story/creative-policies')
        assert response.status_code == 200 and {row['path'] for row in response.json()['fields']} == FIELDS.keys()
        config = rule(demo_config(), 'visual_style', 'pinned', value=demo_config().visual_style).model_dump(mode='json')
        preview = client.post('/api/story/creative-policies/preview', json={'config': config, 'proposals': {'visual_style': 'wrong'}})
        assert preview.status_code == 200 and preview.json()['no_generation']
        assert preview.json()['config']['visual_style'] == config['visual_style']
        config['creative_selection']['policies']['generation_count'] = {'mode': 'range', 'minimum': 1, 'maximum': 0}
        refused = client.post('/api/story/run', json=config)
        assert refused.status_code in {400, 422}
        assert client.get('/api/jobs').json() == []
    assert not (tmp_path/'provider-ledger.sqlite3').exists()


def test_layer_precedence_keeps_parent_pin_and_intersects_ranges(course):
    from studio.creative_policies import inherit_profile, resolve_layer
    base = rule(StoryConfig(visual_style='Global ink'), 'visual_style', 'pinned', value='Global ink')
    base = rule(base, 'generation_count', 'range', minimum=20, maximum=30)
    channel = StoryConfig(visual_style='Channel suggestion')
    inherited = inherit_profile(base, channel, source='channel_profile:main')
    assert inherited.visual_style == 'Global ink'
    short = resolve_layer(inherited, {'values': {'generation_count': 22, 'orientation': 'portrait'},
        'policies': {'generation_count': {'mode': 'range', 'minimum': 15, 'maximum': 25}}}, source='output_profile:short')
    assert short.generation_count == 22 and short.orientation == 'portrait'
    selected_rule = short.creative_selection.policies['generation_count']
    assert selected_rule.minimum == 20 and selected_rule.maximum == 25
    episode = resolve_layer(short, {'values': {'generation_count': 27}}, source='episode_override')
    assert episode.generation_count == 22
    chosen = apply_approved_course(episode, course)
    assert chosen.visual_style == 'Global ink' and chosen.generation_count == 22
    assert_effective_snapshot(chosen)
    with pytest.raises(ValueError, match='родительским закреплением'):
        resolve_layer(base, {'policies': {'visual_style': {'mode': 'pinned', 'value': 'Conflicting pin'}}}, source='channel')
    with pytest.raises(ValueError, match='не пересекаются'):
        resolve_layer(base, {'policies': {'generation_count': {'mode': 'range', 'minimum': 1, 'maximum': 10}}}, source='short')


def test_layer_cannot_change_permission_or_drop_full_text():
    from studio.creative_policies import resolve_layer
    with pytest.raises(ValueError):
        resolve_layer(StoryConfig(), {'values': {'paid_generation_approved': True}}, source='episode_override')
    config = rule(StoryConfig(script_text='Every original sentence stays here.'), 'script_text', 'pinned', value='Every original sentence stays here.')
    with pytest.raises(ValueError, match='полный сценарий'):
        resolve_layer(config, {'values': {'script_text': ''}}, source='short')
