"""Native voice locale matching and Unicode-safe streamed speech files."""
from __future__ import annotations

from io import BytesIO
import re
import wave

from .languages import base_language, normalize_locale


def espeak_text_input(text: str) -> bytes:
    # eSpeak 1.52 --stdin drops the final input byte, assuming it is a newline.
    # Preserve the final character even when the phrase ends in Cyrillic.
    return (text if text.endswith('\n') else text+'\n').encode('utf-8')


def write_streamed_wave(output, data: bytes) -> None:
    """Replace eSpeak stdout's unknown-length WAV header with measured lengths."""
    try:
        with wave.open(BytesIO(data),'rb') as source:
            channels,width,rate=source.getnchannels(),source.getsampwidth(),source.getframerate()
            frames=source.readframes(source.getnframes())
        if not frames or len(frames) % (channels*width):
            raise ValueError('Локальный голос создал пустой или неполный WAV.')
    except (wave.Error,EOFError) as exc:
        raise ValueError('Локальный голос не создал корректный WAV.') from exc
    with wave.open(str(output),'wb') as target:
        target.setnchannels(channels)
        target.setsampwidth(width)
        target.setframerate(rate)
        target.writeframes(frames)


def sapi_culture_selector(locale: str) -> str:
    locale=normalize_locale(locale)
    # A requested region is an exact voice choice, never an implicit accent
    # fallback. The normalized locale contains no PowerShell punctuation.
    field='Name' if '-' in locale else 'TwoLetterISOLanguageName'
    return "$_.VoiceInfo.Culture."+field+" -ieq '"+locale+"'"


def macos_voice_candidates(listing: str, locale: str) -> list[str]:
    locale=normalize_locale(locale)
    candidates=[]
    for line in listing.splitlines():
        match=re.match(r'^\s*(.+?)\s+([A-Za-z]{2,3}(?:[_-][A-Za-z0-9]{2,8})*)\s*(?:#.*)?$',line)
        if not match:continue
        voice,language=match.groups()
        try:language=normalize_locale(language.replace('_','-'))
        except ValueError:continue
        if language==locale or ('-' not in locale and base_language(language)==locale):
            candidates.append(voice.strip())
    return candidates
