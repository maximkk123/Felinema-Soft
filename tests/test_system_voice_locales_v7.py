"""Native command/locale contracts; does not claim native OS execution."""
import base64
from types import SimpleNamespace

import pytest

from studio.system_voices import macos_voice_candidates,sapi_culture_selector


LISTING='''Eddy (English (US))  en_US  # Hello.
Eddy (English (UK))  en_GB  # Hello.
Milena                ru_RU  # Привет.
'''


def test_regional_native_voice_lookup_keeps_region_and_complete_voice_name():
    assert macos_voice_candidates(LISTING,'en-US')==['Eddy (English (US))']
    assert macos_voice_candidates(LISTING,'en-AU')==[]
    assert macos_voice_candidates(LISTING,'en')==['Eddy (English (US))','Eddy (English (UK))']
    assert sapi_culture_selector('en-US')=="$_.VoiceInfo.Culture.Name -ieq 'en-US'"
    assert sapi_culture_selector('en')=="$_.VoiceInfo.Culture.TwoLetterISOLanguageName -ieq 'en'"


@pytest.mark.parametrize('system',['Windows','Darwin'])
def test_story_native_fallback_uses_requested_locale_contract(tmp_path,monkeypatch,system):
    from autotube import story
    from autotube.models import StoryConfig
    monkeypatch.setattr(story,'_voice_executable',lambda:None)
    monkeypatch.setattr(story.platform,'system',lambda:system)
    if system=='Windows':monkeypatch.setattr(story.shutil,'which',lambda name:'/system/powershell.exe')
    calls=[]
    def run(command,**kwargs):calls.append(command);return SimpleNamespace(stdout=LISTING.encode())
    cfg=StoryConfig(language='en-US',voice='auto',generation_count=1,script_text='A harbor.')
    story._local_speech('A harbor.',tmp_path/'voice.wav',cfg,SimpleNamespace(run=run))
    if system=='Windows':
        script=base64.b64decode(calls[0][-1]).decode('utf-16-le')
        assert "Culture.Name -ieq 'en-US'" in script and 'TwoLetterISOLanguageName' not in script
    else:
        assert calls[1][:3]==['say','-v','Eddy (English (US))']
