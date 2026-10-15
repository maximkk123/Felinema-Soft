"""Pure locale matching for optional native system TTS fallbacks."""
from __future__ import annotations

import re

from .languages import base_language, normalize_locale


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
