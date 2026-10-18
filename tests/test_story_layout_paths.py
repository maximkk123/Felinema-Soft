"""Real media regressions for Windows speech paths and opening overlay layout."""
from pathlib import Path
import wave

from PIL import Image, ImageChops
import pytest

from autotube.models import StoryConfig
from autotube.story import _local_speech, _story_hook_style, _voice_executable
from studio.branding import BrandingConfig, render_brand_overlay
from studio.models import Cue, Subtitles
from studio.runtime import JobContext, ffmpeg
from studio.paths import resource_root
from studio.subtitles import write_subtitles


def context(path):
    return JobContext(path, 'layout-path-regression', lambda _: None, lambda: False, lambda *_: None)


def render_hook(path, size, style):
    write_subtitles([Cue(start=0, end=4, text='Кому адресовано неотправленное письмо?')], style, path, *size)
    ctx = context(path)
    output = path / 'hook.png'
    fonts = str(resource_root() / 'assets' / 'fonts').replace('\\', '/').replace(':', '\\:').replace("'", "\\'")
    # libass is the final video renderer too. Inspect at full pop-animation size.
    ctx.run([ffmpeg(), '-v', 'error', '-y', '-filter_threads', '1', '-f', 'lavfi',
             '-i', f'color=black:s={size[0]}x{size[1]}:d=2:r=1', '-vf', f"ass=captions.ass:fontsdir='{fonts}'",
             '-ss', '1', '-frames:v', '1', '-threads', '1', str(output)], cwd=path)
    return Image.open(output).convert('L').point(lambda v: 255 if v > 25 else 0)


@pytest.mark.parametrize('size', [(1280, 720), (720, 1280)])
@pytest.mark.parametrize('position', ['top_left', 'top_right'])
def test_actual_hook_pixels_do_not_overlap_active_brand(tmp_path, size, position):
    brand = BrandingConfig(enabled=True, channel_name='Истории у маяка', position=position)
    config = StoryConfig(branding=brand)
    style, layout = _story_hook_style(config, size, start=0, end=4)
    assert style.size == 60 and style.animation == 'pop' and style.background
    assert layout['brand_label_box'] is not None
    brand_path = render_brand_overlay(size, brand, tmp_path / 'brand.png')
    brand_mask = Image.open(brand_path).getchannel('A').point(lambda v: 255 if v else 0)
    hook_mask = render_hook(tmp_path / 'fixed', size, style)
    assert hook_mask.getbbox() is not None
    assert ImageChops.multiply(brand_mask, hook_mask).getbbox() is None
    if size == (1280, 720):
        # This exact long opening previously touched either top corner label.
        old_mask = render_hook(tmp_path / 'before', size, Subtitles(position='top', size=60, background=True, animation='pop'))
        assert ImageChops.multiply(brand_mask, old_mask).getbbox() is not None


@pytest.mark.parametrize('update', [
    {'enabled': False}, {'opacity': 0}, {'template': 'none'}, {'template': 'lower_third'},
    {'position': 'bottom_right'}, {'channel_name': ''}, {'start': 5}, {'end': 1},
])
def test_hook_keeps_original_layout_when_brand_is_absent_elsewhere_or_inactive(update):
    brand = BrandingConfig(enabled=True, channel_name='Истории у маяка').model_copy(update=update)
    style, layout = _story_hook_style(StoryConfig(branding=brand), (1280, 720), start=1, end=4)
    assert style.margin == Subtitles().margin
    assert layout['brand_label_box'] is None


def test_actual_espeak_streams_audio_from_deep_cache_and_absolute_executable(tmp_path, monkeypatch):
    executable = _voice_executable()
    if not executable:
        pytest.skip('Installed eSpeak required for actual Windows path regression')
    # A configured relative executable must still work after switching cwd.
    # Windows CI may keep the repository and eSpeak on different drives.
    # Resolve a relative executable from its own directory instead of relpath(C:, D:).
    monkeypatch.chdir(Path(executable).parent)
    monkeypatch.setenv('FELINEMA_ESPEAK', './' + Path(executable).name)
    assert Path(_voice_executable()).is_absolute()
    directory = tmp_path
    while len(str(directory / 'phrase-000.txt')) < 220:
        directory /= 'deep-voice-cache'
    directory.mkdir(parents=True, exist_ok=True)
    output = directory / 'phrase-000.wav'
    ctx = context(tmp_path)
    actual_run = ctx.run
    commands = []

    def record_run(command, **kwargs):
        commands.append((command, kwargs))
        return actual_run(command, **kwargs)

    ctx.run = record_run
    _local_speech('Это проверка полного пути к голосу.', output, StoryConfig(), ctx)
    speech_command, options = commands[0]
    assert Path(speech_command[0]).is_absolute()
    assert '--stdin' in speech_command and '--stdout' in speech_command
    assert '-f' not in speech_command and '-w' not in speech_command
    assert options['stdin_file'] == output.with_suffix('.txt')
    assert options['stdin_file'].read_bytes() == 'Это проверка полного пути к голосу.\n'.encode('utf-8')
    assert len(str(output.with_suffix('.txt'))) > 199
    with wave.open(str(output), 'rb') as audio:
        assert audio.getnframes() > audio.getframerate()
        assert any(audio.readframes(audio.getnframes()))
