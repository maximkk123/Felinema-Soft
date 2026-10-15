"""Versioned, explicit pronunciation aliases; never rewrite authored/display text.

All current adapters accept ordinary text. Native IPA/SSML dictionaries are not
implemented, and therefore require an explicit alias/unchanged fallback.
"""
from __future__ import annotations
import hashlib
import json
import re
from typing import Literal
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from .languages import normalize_locale, base_language


class PronunciationEntry(BaseModel):
    model_config = ConfigDict(extra='forbid', validate_assignment=True)
    id: str = Field(pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$')
    version: int = Field(default=1, ge=1, le=1000000, strict=True)
    term: str = Field(min_length=1, max_length=200)
    value: str = Field(min_length=1, max_length=400)
    locale: str | None = None
    case_sensitive: bool = True
    match_mode: Literal['word','substring'] = 'word'
    kind: Literal['alias', 'ipa'] = 'alias'
    unsupported: Literal['error', 'alias', 'unchanged'] = 'error'
    fallback_alias: str = Field(default='', max_length=400)

    @field_validator('locale')
    @classmethod
    def locale_code(cls, value):
        return normalize_locale(value) if value else None

    @field_validator('term', 'value', 'fallback_alias')
    @classmethod
    def plain_text(cls, value):
        if any(ord(char) < 32 for char in value) or any(token in value for token in ('<', '>', '[[', ']]')):
            raise ValueError('Словарь принимает обычный текст без SSML, команд eSpeak и управляющих символов.')
        if value and value != value.strip():
            raise ValueError('Уберите пробелы в начале и конце записи произношения.')
        return value

    @model_validator(mode='after')
    def explicit_fallback(self):
        if self.kind == 'ipa' and self.unsupported == 'alias' and not self.fallback_alias:
            raise ValueError('Для fallback alias явно задайте текст замены.')
        return self


class PronunciationDictionary(BaseModel):
    model_config = ConfigDict(extra='forbid', validate_assignment=True)
    id: str = Field(default='story', pattern=r'^[A-Za-z0-9][A-Za-z0-9_-]{0,79}$')
    version: int = Field(default=1, ge=1, le=1000000, strict=True)
    entries: list[PronunciationEntry] = Field(default_factory=list, max_length=200)

    @model_validator(mode='after')
    def unique_entries(self):
        if len({entry.id for entry in self.entries}) != len(self.entries):
            raise ValueError('ID записей словаря должны быть уникальными.')
        signatures = [(entry.term if entry.case_sensitive else entry.term.casefold(), entry.locale, entry.case_sensitive) for entry in self.entries]
        if len(set(signatures)) != len(signatures):
            raise ValueError('Одинаковые термины одного locale должны иметь одну запись.')
        return self


def digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(',', ':')).encode()).hexdigest()


def capabilities(provider, model):
    return {'provider': provider, 'model': model, 'plain_text_alias': provider in {'local', 'fal', 'openai', 'elevenlabs'},
            'native_ipa': False, 'native_ssml': False, 'native_dictionary': False,
            'method': 'application_plain_text_alias', 'quality_verified': False,
            'note': 'Текстовые замены перед TTS; нативный словарь фонем/SSML не реализован. Произношение требует прослушивания.'}


def apply_pronunciation(text, dictionary, *, locale, provider, model):
    """Apply non-cascading longest matches, retaining exact source/span provenance."""
    if dictionary is not None and not isinstance(dictionary, PronunciationDictionary):
        dictionary = PronunciationDictionary.model_validate(dictionary)
    locale = normalize_locale(locale)
    report = {'source_text': text, 'synthesis_text': text, 'locale': locale, 'dictionary':
              {'id': dictionary.id, 'version': dictionary.version} if dictionary else None,
              'matches': [], 'warnings': [], 'capabilities': capabilities(provider, model), 'effective_identity': None}
    if not dictionary or not dictionary.entries:
        return report
    candidates = []
    for entry in dictionary.entries:
        if entry.locale and not (entry.locale == locale or (entry.locale == base_language(locale))):
            continue
        pattern = (r'(?<!\w)' if entry.match_mode=='word' and entry.term[0].isalnum() else '') + re.escape(entry.term).replace(r'\ ', r'\s+') + (r'(?!\w)' if entry.match_mode=='word' and entry.term[-1].isalnum() else '')
        for match in re.finditer(pattern, text, 0 if entry.case_sensitive else re.IGNORECASE):
            specificity=0 if entry.locale==locale else 1 if entry.locale else 2
            candidates.append((match.start(), -len(match.group()), specificity, entry.id, match, entry))
    at = 0; output = []; effective = []
    for start, _, _, _, match, entry in sorted(candidates, key=lambda row: row[:4]):
        if start < at:
            continue
        replacement = entry.value
        method = 'alias'
        if entry.kind == 'ipa':
            if entry.unsupported == 'error':
                raise ValueError(f'Термин «{entry.term}»: нативные IPA-фонемы не поддерживаются адаптером {provider}/{model}; выберите явный fallback.')
            method = 'explicit_' + entry.unsupported
            replacement = entry.fallback_alias if entry.unsupported == 'alias' else match.group()
            report['warnings'].append(f'{entry.id}: IPA не отправляется; применён {method}.')
        binding = {'id': entry.id, 'version': entry.version, 'term': entry.term, 'kind': entry.kind,
                   'value': entry.value, 'locale': entry.locale, 'method': method, 'replacement': replacement,
                   'case_sensitive': entry.case_sensitive, 'match_mode':entry.match_mode}
        effective.append(binding)
        report['matches'].append({**binding, 'source_start': start, 'source_end': match.end(), 'source': match.group()})
        output.extend((text[at:start], replacement)); at = match.end()
    output.append(text[at:]); report['synthesis_text'] = ''.join(output)
    if effective:
        report['effective_identity'] = {'dictionary_id': dictionary.id, 'entries': sorted({digest(item):item for item in effective}.values(), key=lambda item:item['id'])}
    return report


def voice_pronunciation(config, text):
    return apply_pronunciation(text, config.pronunciation, locale=config.language, provider=config.tts_provider, model=config.tts_model)


def pronunciation_identity(config, text):
    value = voice_pronunciation(config, text)['effective_identity']
    return {'pronunciation': value} if value else {}


def protect_phrase_terms(text, phrases, report):
    """Keep a multi-word alias within one measured TTS phrase; never cut its term."""
    if not report['matches']:
        return phrases
    positions=[]; at=0
    for phrase in phrases:
        start=text.find(phrase, at)
        if start < 0:
            raise ValueError('Не удалось сохранить границы произношения после сегментации.')
        positions.append((start,start+len(phrase)));at=start+len(phrase)
    result=[];start=None
    for index,(left,right) in enumerate(positions):
        if start is None:start=left
        crosses=any(item['source_start']<right<item['source_end'] for item in report['matches'])
        if not crosses or index==len(positions)-1:
            result.append(text[start:right]);start=None
    return result


def conservative_characters(config, amount):
    """Bound unknown generated/translated input without assuming absent terms."""
    dictionary=config.pronunciation
    if not dictionary:return amount
    ratio=1.
    for entry in dictionary.entries:
        value=entry.value if entry.kind=='alias' else entry.fallback_alias if entry.unsupported=='alias' else entry.term
        ratio=max(ratio,len(value)/len(entry.term))
    import math
    return math.ceil(amount*ratio)
