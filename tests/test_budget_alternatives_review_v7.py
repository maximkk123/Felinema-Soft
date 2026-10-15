"""Budget proposals preserve legacy inputs and isolate unusable candidates."""
from copy import deepcopy

import pytest

from studio.budget import economical_alternatives
from studio.language_profiles import resolve_languages


def scenario(**fields):
    config = {'input_mode': 'script', 'script_text': 'A lighthouse lights the shore.',
              'generation_count': 2, 'target_duration_seconds': 60,
              'language': 'en', 'paid_generation_approved': False, **fields}
    return {'month': '2026-10', 'channels': [{'channel_id': 'legacy', 'formats': [{'config': config}]}]}


@pytest.mark.parametrize('profile,expected', [({}, 'en'), ({'voice_locale': 'en-GB'}, 'en-GB')])
def test_omitted_local_voice_uses_effective_locale_without_mutating_source(tmp_path, profile, expected):
    source = scenario(language_profile=profile)
    original = deepcopy(source)
    result = economical_alternatives(source, data_dir=tmp_path)
    assert source == original
    assert len(result['variants']) == 6 and not result['automatic_apply']
    for candidate in result['variants']:
        config = candidate['scenario']['channels'][0]['formats'][0]['config']
        assert config['language'] == 'en'
        assert resolve_languages(config.get('language_profile'), config['language']) == resolve_languages(profile, 'en')
        assert not config['paid_generation_approved']
        if config.get('tts_provider', 'local') == 'local':
            assert config['voice'] == expected
    current = next(v for v in result['variants'] if v['id'] == 'current')
    assert current['calculation'] is not None


def test_explicit_mismatched_voice_is_not_rewritten_and_one_bad_recipe_does_not_abort_all(tmp_path):
    source = scenario(voice='ru')
    result = economical_alternatives(source, data_dir=tmp_path)
    assert len(result['variants']) == 6
    for name in ('current', 'local'):
        candidate = next(v for v in result['variants'] if v['id'] == name)
        assert candidate['scenario']['channels'][0]['formats'][0]['config']['voice'] == 'ru'
        assert not candidate['applicable'] and not candidate['within_budget']
        assert candidate['limitations']
    assert source['channels'][0]['formats'][0]['config']['voice'] == 'ru'
