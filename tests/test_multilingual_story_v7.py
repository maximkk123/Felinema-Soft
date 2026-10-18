"""Language discovery contracts; complete local media proofs are generated separately."""
from pathlib import Path

import pytest

from studio.languages import espeak_executable, local_voices, normalize_locale, validate_voice
from studio.subtitles import fallback_font
from studio.providers import ProviderError


def test_local_catalog_discovers_managed_engine_before_story_preflight(monkeypatch):
    monkeypatch.delenv('FELINEMA_ESPEAK',raising=False)
    monkeypatch.setattr('studio.languages.shutil.which',lambda _:None)
    managed=Path('/workspace/.system/bin/espeak-ng')
    monkeypatch.setattr(Path,'is_file',lambda path:path==managed)
    assert espeak_executable()==str(managed.resolve())


def test_packaged_engine_discovery_resolves_actual_fixture_file(tmp_path,monkeypatch):
    engine=tmp_path/'desktop/bin/espeak-ng.exe'
    engine.parent.mkdir(parents=True)
    engine.write_bytes(b'engine discovery fixture')
    monkeypatch.delenv('FELINEMA_ESPEAK',raising=False)
    monkeypatch.setattr('studio.languages.shutil.which',lambda _:None)
    monkeypatch.setattr('studio.paths.resource_root',lambda:tmp_path)
    is_file=Path.is_file
    cloud_fallback=Path('/workspace/.system/bin/espeak-ng')
    monkeypatch.setattr(Path,'is_file',lambda path:False if path==cloud_fallback else is_file(path))
    assert espeak_executable()==str(engine.resolve())


def test_explicit_voice_engine_has_priority(monkeypatch,tmp_path):
    explicit=tmp_path/'my-engine';explicit.write_bytes(b'fixture')
    monkeypatch.setenv('FELINEMA_ESPEAK',str(explicit))
    monkeypatch.setattr('studio.languages.shutil.which',lambda _:None)
    assert espeak_executable()==str(explicit)


@pytest.mark.parametrize('locale,voice,text,family',[
    ('ru','ru','Кот вернулся домой.','DejaVu Sans'),
    ('en-US','en-us','The cat returned home.','DejaVu Sans'),
    ('ar','ar','عادت القطة إلى البيت.','Noto Sans Arabic'),
    ('zh-CN','cmn','小猫回到了家。','Noto Sans CJK SC'),
])
def test_real_installed_voice_matches_content_language(locale,voice,text,family):
    if not espeak_executable():pytest.skip('An installed eSpeak engine is required')
    if not any(item['id']==voice for item in local_voices()):pytest.skip('Requested test voice is not installed')
    selected=validate_voice('local','espeak-ng',locale,voice)
    assert selected['voice']==voice and selected['locale']==normalize_locale(locale)
    assert fallback_font(text)==family


def test_unavailable_voice_never_switches_primary_language(monkeypatch):
    monkeypatch.setattr('studio.languages.local_voices',lambda:[{'id':'en-us','locale':'en-US'}])
    with pytest.raises(ProviderError,match='не меняется автоматически'):
        validate_voice('local','espeak-ng','ar','ar')
