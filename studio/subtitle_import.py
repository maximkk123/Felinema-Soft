"""Validate externally supplied word timing; never fabricate forced alignment."""
from __future__ import annotations

import json
import unicodedata

from pydantic import Field

from .models import Cue, StrictModel


class CaptionImport(StrictModel):
    document: str = Field(min_length=2,max_length=2_000_000)
    offset_seconds: float = Field(0,ge=-86400,le=86400)
    audio_duration: float | None = Field(None,gt=0,le=86400)


def _compact(text):
    return ''.join(unicodedata.normalize('NFC',text).split())


def validate_caption_import(request: CaptionImport):
    if len(request.document.encode('utf-8'))>2_000_000:
        raise ValueError('JSON превышает 2 МБ.')
    try:
        source=json.loads(request.document)
    except (json.JSONDecodeError,RecursionError) as exc:
        raise ValueError('Некорректный JSON реплик.') from exc
    kind='cue_array'
    if isinstance(source,dict):
        if 'cues' in source:
            raw=source['cues'];kind='captions_json'
        elif 'segments' in source:
            raw=source['segments'];kind='whisper_segments'
        else:
            raise ValueError('Нужен массив реплик или объект с cues / segments. Отдельные слова без реплик автоматически не группируются.')
    else:
        raw=source
    if not isinstance(raw,list) or not 1<=len(raw)<=10000:
        raise ValueError('JSON должен содержать от 1 до 10000 реплик.')
    result=[];word_count=0
    for index,value in enumerate(raw):
        if not isinstance(value,dict):
            raise ValueError(f'Реплика {index+1}: ожидается объект.')
        # Exported rich metadata and Whisper diagnostics do not become project
        # configuration. Only declared caption fields cross this boundary.
        allowed=set(Cue.model_fields)|{'block_id'}
        if kind=='whisper_segments':
            allowed|={'id','seek','tokens','temperature','avg_logprob','compression_ratio','no_speech_prob'}
        if set(value)-allowed:
            raise ValueError(f'Реплика {index+1}: неизвестные поля; используйте start, end, text, words, speaker, accent.')
        candidate={key:item for key,item in value.items() if key in Cue.model_fields}
        words=candidate.get('words',[])
        if kind=='whisper_segments' and isinstance(words,list):
            candidate['words']=[{'start':word.get('start'),'end':word.get('end'),'text':word.get('text',word.get('word'))}
                if isinstance(word,dict) and not set(word)-{'start','end','text','word','probability'} else word for word in words]
        try:
            cue=Cue.model_validate(candidate)
        except ValueError as exc:
            raise ValueError(f'Реплика {index+1}: {exc}') from exc
        if not cue.text.strip() or any(not word.text.strip() for word in cue.words):
            raise ValueError(f'Реплика {index+1}: пустой текст реплики или слова.')
        if cue.words and _compact(cue.text)!=_compact(''.join(word.text for word in cue.words)):
            raise ValueError(f'Реплика {index+1}: текст слов не совпадает с текстом реплики. Исправьте исходный JSON; текст не заменяется автоматически.')
        shifted=cue.model_dump()
        shifted.update(start=cue.start+request.offset_seconds,end=cue.end+request.offset_seconds,
            words=[{**word.model_dump(),'start':word.start+request.offset_seconds,'end':word.end+request.offset_seconds} for word in cue.words])
        cue=Cue.model_validate(shifted)
        if result and cue.start<result[-1].start:
            raise ValueError('Реплики должны идти по возрастанию начала; импорт не переставляет их автоматически.')
        if request.audio_duration is not None and cue.end>request.audio_duration+.02:
            raise ValueError(f'Реплика {index+1} выходит за длительность выбранной дорожки ({request.audio_duration:.3f} с).')
        result.append(cue);word_count+=len(cue.words)
    warnings=['Метки предоставлены пользователем. Их точность относительно звука нужно проверить прослушиванием; автоматическое выравнивание не выполнялось.']
    if any(not cue.words for cue in result):
        warnings.append('Часть реплик без словесных меток: для них доступны фразовые эффекты.')
    if request.audio_duration is None:
        warnings.append('Длительность дорожки недоступна; попадание меток в звук не проверено.')
    if any(a.end>b.start for a,b in zip(result,result[1:])):
        warnings.append('Есть пересекающиеся реплики. Проверьте совместные реплики говорящих вручную.')
    return {'cues':[cue.model_dump() for cue in result], 'report':{'format':kind,'cue_count':len(result),'word_count':word_count,
        'start':result[0].start,'end':max(cue.end for cue in result),'offset_seconds':request.offset_seconds,
        'audio_duration_checked':request.audio_duration,'timing_source':'user_supplied_unverified',
        'alignment_performed':False,'warnings':warnings}}
