"""Finite creative delegation policies, separate from spending permissions.

Resolution is pure: no files, providers, randomness, paid reservation or key
lookup. Missing policies preserve the existing automatic/inherited behavior.
"""
from __future__ import annotations

import copy
import hashlib
import json
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, model_validator, model_serializer


# Explicit and reviewed paths only. Credentials, endpoints, tariffs, budgets,
# rights, publication permissions and executable/model paths are not delegable.
_V1_FIELDS = {
    'visual_style': 'Визуальный стиль', 'style_profile': 'Паспорт стиля',
    'character_mode': 'Режим персонажей', 'characters': 'Описание персонажей',
    'recurring_characters': 'Постоянные персонажи', 'character_lock': 'Постоянство персонажей',
    'visual_references': 'Референсы', 'image_asset_ids': 'Исходные изображения',
    'input_mode': 'Источник сценария', 'script_text': 'Полный исходный текст',
    'story_blocks': 'Авторские сюжетные блоки', 'idea': 'Замысел', 'adapt_script': 'Переписывание текста',
    'generation_count': 'Количество сцен', 'animated_scene_count': 'Количество сцен с I2V',
    'animation_block_ids': 'ID сцен с I2V', 'animation_mode': 'Режим анимации',
    'target_duration_seconds': 'Целевая длительность', 'duration_mode': 'Режим длительности',
    'duration_min_seconds': 'Минимальная длительность', 'duration_max_seconds': 'Максимальная длительность',
    'duration_tolerance_seconds': 'Допуск длительности', 'clip_seconds': 'Длина исходного клипа',
    'image_provider': 'Поставщик изображений', 'image_model': 'Модель fal изображений',
    'openai_image.model': 'Модель OpenAI изображений', 'openai_image.quality': 'Качество OpenAI изображений',
    'local_image.model_fingerprint': 'Отпечаток локальной модели изображений',
    'local_image.runtime_fingerprint': 'Отпечаток локального runtime изображений',
    'animation_provider': 'Поставщик анимации', 'animation_model': 'Модель анимации',
    'text_provider': 'Сценарист Story', 'text_model': 'Модель fal текста',
    'gemini.model': 'Модель Gemini', 'openai_text.model': 'Модель OpenAI текста',
    'local_text_model': 'Имя локального сценариста', 'tts_provider': 'Поставщик озвучки',
    'tts_model': 'Модель озвучки', 'voice': 'Голос', 'speech_speed': 'Темп речи',
    'language': 'Базовый язык', 'language_profile.script_language': 'Язык сценария',
    'language_profile.voice_locale': 'Язык и регион голоса',
    'language_profile.subtitle_language': 'Язык субтитров', 'language_profile.packaging_language': 'Язык метаданных',
    'audio.music_asset_id': 'Музыкальный материал', 'audio.music_volume': 'Громкость музыки',
    'audio.ducking': 'Приглушение музыки', 'audio.commentary': 'Авторский комментарий',
    'subtitles': 'Субтитры', 'subtitle_style': 'Оформление субтитров',
    'image_size_mode': 'Режим размеров картинки', 'image_width': 'Ширина картинки',
    'image_height': 'Высота картинки', 'animation_resolution': 'Качество исходной анимации',
    'output_resolution': 'Разрешение экспорта', 'orientation': 'Ориентация', 'fps': 'Частота кадров',
    'fit': 'Вписывание', 'thumbnail': 'Обложка', 'thumbnail_style': 'Оформление обложки',
    'camera': 'Траектория камеры', 'scene_camera': 'Камера по сценам', 'seed': 'Seed',
    'pipeline.profile_id': 'Конвейер',
}
# Stored v1 snapshots bind exactly their original field projection. Growing
# FIELDS must never rewrite or invalidate immutable jobs and archive evidence.
FIELDS = {**_V1_FIELDS, 'subtitle_delivery': 'Дорожки и экспорт субтитров'}
SNAPSHOT_FIELDS = {1: tuple(_V1_FIELDS), 2: tuple(FIELDS)}
NUMERIC = {'generation_count', 'animated_scene_count', 'target_duration_seconds', 'duration_min_seconds',
           'duration_max_seconds', 'duration_tolerance_seconds', 'clip_seconds', 'speech_speed',
           'audio.music_volume', 'image_width', 'image_height', 'fps', 'seed'}


class PropertyPolicy(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    mode: Literal['auto', 'pinned', 'range'] = 'auto'
    value: JsonValue = None
    minimum: float | None = Field(default=None, strict=True)
    maximum: float | None = Field(default=None, strict=True)
    choices: list[JsonValue] | None = Field(default=None, min_length=1, max_length=100)

    @model_validator(mode='after')
    def shape(self):
        supplied = self.model_fields_set
        if self.mode == 'auto' and supplied - {'mode'}:
            raise ValueError('Авто не содержит закреплённого значения или диапазона.')
        if self.mode == 'pinned':
            if 'value' not in supplied or supplied - {'mode', 'value'}:
                raise ValueError('Закрепление требует только явного значения.')
        if self.mode == 'range':
            if 'value' in supplied:
                raise ValueError('Диапазон не содержит закреплённого значения.')
            if self.choices is not None:
                if supplied - {'mode', 'choices'}:
                    raise ValueError('Выберите конечный список либо числовые границы.')
                if len({canonical(item) for item in self.choices}) != len(self.choices):
                    raise ValueError('Допустимые значения не должны повторяться.')
            elif self.minimum is None or self.maximum is None or self.minimum > self.maximum:
                raise ValueError('Нужны обе согласованные границы диапазона.')
        return self

    @model_serializer
    def serialized(self):
        return {'mode': self.mode, **({'value': self.value} if self.mode == 'pinned' else
                {'choices': self.choices} if self.choices is not None else
                {'minimum': self.minimum, 'maximum': self.maximum} if self.mode == 'range' else {})}


class EffectiveCreativeProfile(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    version: Literal[1, 2] = 2
    policy_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    effective_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    snapshot_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    values: dict[str, JsonValue]
    decisions: list[dict[str, JsonValue]]
    layers: list[str] = Field(default_factory=list)


class CreativeSelection(BaseModel):
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    version: Literal[1] = 1
    policies: dict[str, PropertyPolicy] = Field(default_factory=dict, max_length=len(FIELDS))
    snapshot: EffectiveCreativeProfile | None = None

    @model_validator(mode='after')
    def finite_paths(self):
        if set(self.policies) - FIELDS.keys():
            raise ValueError('Недопустимое творческое свойство: ' + ', '.join(sorted(set(self.policies) - FIELDS.keys())))
        return self


class CreativeLayer(BaseModel):
    """Explicit short/long overrides; omitted values continue inheritance."""
    model_config = ConfigDict(extra='forbid', allow_inf_nan=False)
    values: dict[str, JsonValue] = Field(default_factory=dict, max_length=len(FIELDS))
    policies: dict[str, PropertyPolicy] = Field(default_factory=dict, max_length=len(FIELDS))

    @model_validator(mode='after')
    def valid_paths(self):
        unknown = (set(self.values) | set(self.policies)) - FIELDS.keys()
        if unknown: raise ValueError('Недопустимые свойства профиля выпуска: ' + ', '.join(sorted(unknown)))
        for path, value in self.values.items(): _typed(path, value)
        return self


def canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def digest(value):
    return hashlib.sha256(canonical(value).encode()).hexdigest()


def get_value(value, path):
    for part in path.split('.'):
        value = value[part]
    return value


def set_value(value, path, selected):
    parts = path.split('.')
    for part in parts[:-1]:
        value = value[part]
    value[parts[-1]] = copy.deepcopy(selected)


def _field(path):
    from autotube.models import StoryConfig
    model = StoryConfig
    for part in path.split('.'):
        field = model.model_fields[part]
        model = field.annotation
    return field


def _typed(path, value):
    # JSON arrays are the wire representation of typed tuples (camera points).
    # Strict JSON validation preserves scalar types without rejecting them.
    result = TypeAdapter(_field(path).rebuild_annotation()).validate_json(canonical(value), strict=True)
    if path in {'image_model', 'animation_model', 'text_model'}:
        from .providers import get_model, ProviderError
        try: get_model(result)
        except ProviderError as exc: raise ValueError(str(exc)) from None
    return TypeAdapter(_field(path).rebuild_annotation()).dump_python(result, mode='json')


def _permitted(path, rule, value):
    if rule.mode == 'auto': return True
    if rule.mode == 'pinned': return value == _typed(path, rule.value)
    if rule.choices is not None: return any(value == _typed(path, item) for item in rule.choices)
    return type(value) in {int, float} and rule.minimum <= value <= rule.maximum


def validate_creative_selection(config):
    """Schema boundary; also called before money or media by automatic paths."""
    values = config.model_dump(mode='json')
    for path, rule in config.creative_selection.policies.items():
        if rule.mode == 'pinned': _typed(path, rule.value)
        elif rule.mode == 'range':
            if rule.choices is not None:
                for item in rule.choices: _typed(path, item)
            else:
                if path not in NUMERIC:
                    raise ValueError('Для ' + path + ' задайте конечный список допустимых значений.')
                for bound in (rule.minimum, rule.maximum):
                    _typed(path, int(bound) if bound.is_integer() else bound)
        if not _permitted(path, rule, get_value(values, path)):
            raise ValueError('Текущее значение нарушает закрепление/диапазон: ' + path)


def policy_values(config):
    return {path: rule.serialized() for path, rule in config.creative_selection.policies.items()}


def _snapshot(**payload):
    payload = {'version': 2, **payload}
    return EffectiveCreativeProfile(**payload, snapshot_sha256=digest(payload))


def _intersect_rule(path, parent, child):
    if parent is None or parent.mode == 'auto': return child
    if child is None or child.mode == 'auto': return parent
    if parent.mode == 'pinned':
        if not _permitted(path, child, parent.value):
            raise ValueError('Профиль выпуска конфликтует с родительским закреплением: ' + path)
        return parent
    if child.mode == 'pinned':
        if not _permitted(path, parent, child.value):
            raise ValueError('Закрепление выпуска выходит за родительский диапазон: ' + path)
        return child
    if parent.choices is not None or child.choices is not None:
        candidates = child.choices if child.choices is not None else parent.choices
        allowed = [value for value in candidates if _permitted(path, parent, value) and _permitted(path, child, value)]
        if not allowed: raise ValueError('Разрешённые значения профилей не пересекаются: ' + path)
        return PropertyPolicy(mode='range', choices=allowed)
    minimum, maximum = max(parent.minimum, child.minimum), min(parent.maximum, child.maximum)
    if minimum > maximum: raise ValueError('Диапазоны профилей не пересекаются: ' + path)
    return PropertyPolicy(mode='range', minimum=minimum, maximum=maximum)


def resolve_layer(config, layer, *, source):
    """Apply a narrower child layer without weakening parent hard constraints."""
    from autotube.models import StoryConfig
    config = config if isinstance(config, StoryConfig) else StoryConfig.model_validate(config)
    layer = layer if isinstance(layer, CreativeLayer) else CreativeLayer.model_validate(layer)
    rules = dict(config.creative_selection.policies)
    for path, child in layer.policies.items(): rules[path] = _intersect_rule(path, rules.get(path), child)
    raw = config.model_dump(mode='json')
    # Explicit new pins have an actual chosen value. New stricter ranges need an
    # explicit admissible value if the inherited value lies outside their bounds.
    for path, policy in rules.items():
        if policy.mode == 'pinned': set_value(raw, path, _typed(path, policy.value))
        elif not _permitted(path, policy, get_value(raw, path)):
            selected = layer.values.get(path, get_value(raw, path))
            if not _permitted(path, policy, selected):
                raise ValueError('Укажите допустимое значение внутри пересечения профилей: ' + path)
            set_value(raw, path, selected)
    raw['creative_selection'] = {'version': 1, 'policies': {path: rule.serialized() for path, rule in rules.items()}, 'snapshot': None}
    result = resolve_creative(StoryConfig.model_validate(raw), layer.values, source=source)
    layers = list(config.creative_selection.snapshot.layers) if config.creative_selection.snapshot else ['base_profile']
    prior = result.creative_selection.snapshot.model_dump(mode='json', exclude={'snapshot_sha256', 'layers'})
    result.creative_selection.snapshot = _snapshot(**prior, layers=[*layers, source])
    return result


def inherit_profile(parent, child, *, source):
    """Existing full Story presets keep their noncreative permission settings."""
    from autotube.models import StoryConfig
    parent = parent if isinstance(parent, StoryConfig) else StoryConfig.model_validate(parent)
    child = child if isinstance(child, StoryConfig) else StoryConfig.model_validate(child)
    if not parent.creative_selection.policies: return child
    value = child.model_dump(mode='json')
    layer = {'values': {path: get_value(value, path) for path in FIELDS}, 'policies': policy_values(child)}
    selected = resolve_layer(parent, layer, source=source)
    for path in FIELDS: set_value(value, path, get_value(selected.model_dump(mode='json'), path))
    value['creative_selection'] = selected.creative_selection.model_dump(mode='json')
    return StoryConfig.model_validate(value)


def resolve_creative(config, proposals=None, *, source='saved_user_settings'):
    """Apply allowed auto proposals, retaining pinned values and range bounds.

    Rejected automatic proposals keep the saved in-range value with a reason;
    they never widen a range, truncate text or adjust budgets/permissions.
    """
    from autotube.models import StoryConfig
    config = config if isinstance(config, StoryConfig) else StoryConfig.model_validate(config)
    validate_creative_selection(config)
    proposals = proposals or {}
    if set(proposals) - FIELDS.keys():
        raise ValueError('Автоматическое решение содержит неподдерживаемые поля.')
    current = config.model_dump(mode='json')
    rules = config.creative_selection.policies
    pinned_source = any(rules.get(path) and rules[path].mode == 'pinned' for path in ('script_text', 'story_blocks'))
    if pinned_source and any(path in proposals and proposals[path] != current[path] for path in ('script_text', 'story_blocks', 'input_mode', 'adapt_script')):
        raise ValueError('Закреплённый полный сценарий нельзя заменить автоматическим выпуском; выберите другой пресет или явно снимите закрепление.')
    prior = config.creative_selection.snapshot
    same_policy = prior is not None and prior.policy_sha256 == digest(policy_values(config))
    prior_rows = {item['path']: item for item in prior.decisions} if same_policy else {}
    decisions = []
    for path in FIELDS:
        before = get_value(current, path)
        rule = rules.get(path, PropertyPolicy())
        if path not in proposals:
            previous = prior_rows.get(path)
            decisions.append(copy.deepcopy(previous) if previous and previous.get('effective') == before else
                             {'path': path, 'mode': rule.mode if path in rules else 'inherited', 'source': 'saved_user_settings',
                              'effective': before, 'reason': 'Явное закрепление пользователя.' if rule.mode == 'pinned' else 'Сохранённое значение; нового автоматического предложения нет.'})
            continue
        proposed = _typed(path, proposals[path])
        permitted = _permitted(path, rule, proposed)
        effective = proposed if permitted else before
        set_value(current, path, effective)
        decisions.append({'path': path, 'mode': rule.mode, 'source': source if permitted else 'user_constraint',
                          'effective': effective, 'proposed': proposed,
                          'reason': ('Разрешённое автоматическое решение: ' + source) if permitted else
                                    'Автоматическое предложение отклонено: сохранено закрепление пользователя.' if rule.mode == 'pinned' else
                                    'Автоматическое предложение вне разрешённого диапазона; сохранено допустимое значение.'})
    # Cross-field validators preserve authored count/full text, voice language,
    # image dimensions and existing approvals. No partial mutation escapes.
    current['creative_selection'] = {'version': 1, 'policies': policy_values(config), 'snapshot': None}
    resolved = StoryConfig.model_validate(current)
    all_values = {path: get_value(resolved.model_dump(mode='json'), path) for path in FIELDS}
    for row in decisions: row['effective'] = all_values[row['path']]
    layers = list(prior.layers) if prior else ['saved_user_settings']
    if proposals and (not layers or layers[-1] != source): layers.append(source)
    snapshot = _snapshot(policy_sha256=digest(policy_values(resolved)), effective_sha256=digest(all_values), values=all_values, decisions=decisions, layers=layers)
    return resolved.model_copy(update={'creative_selection': resolved.creative_selection.model_copy(update={'snapshot': snapshot})})


def assert_effective_snapshot(config):
    validate_creative_selection(config)
    snapshot = config.creative_selection.snapshot
    if snapshot is None: return
    fields = SNAPSHOT_FIELDS[snapshot.version]
    if set(config.creative_selection.policies) - set(fields):
        raise ValueError('Правило относится к новой версии творческого профиля; явно пересчитайте настройки перед запуском.')
    values = {path: get_value(config.model_dump(mode='json'), path) for path in fields}
    if snapshot.policy_sha256 != digest(policy_values(config)) or snapshot.effective_sha256 != digest(values) or snapshot.values != values or snapshot.snapshot_sha256 != digest(snapshot.model_dump(mode='json', exclude={'snapshot_sha256'})):
        raise ValueError('Замороженный творческий профиль не соответствует заданию; явно пересчитайте настройки перед запуском.')


def apply_approved_course(config, course, *, language=None, scheduled=False, instruction=''):
    """The same frozen course mapping for forecasts and actual episodes."""
    profile = course['profile']
    visual = profile['visual_style']
    proposals = {'visual_style': visual['description'], 'style_profile': visual,
                 'character_mode': profile.get('character_policy', 'auto'),
                 'recurring_characters': profile.get('recurring_characters', []),
                 'language': language or profile['language']}
    if scheduled:
        proposals.update(input_mode='idea', script_text='', story_blocks=[],
                         idea=json.dumps({'approved_channel_course': profile, 'episode_instruction': instruction}, ensure_ascii=False)[:8000])
    # Pinning the visible style also protects its structured style bible. A
    # course palette/light override would otherwise bypass the visible pin.
    rules = config.creative_selection.policies
    if rules.get('visual_style') and rules['visual_style'].mode == 'pinned' and 'style_profile' not in rules:
        proposals.pop('style_profile')
    return resolve_creative(config, proposals, source='approved_course:' + str(course.get('id', 'unknown')) + '@' + str(course.get('version', 'unknown')))


def catalog():
    from autotube.models import StoryConfig
    defaults = StoryConfig().model_dump(mode='json')
    return [{'path': path, 'label': label, 'numeric': path in NUMERIC,
             'value': get_value(defaults, path), 'schema': TypeAdapter(_field(path).rebuild_annotation()).json_schema()}
            for path, label in FIELDS.items()]


def register_creative_policy_api(app):
    from fastapi import Body

    @app.get('/api/story/creative-policies')
    def fields():
        return {'version': 1, 'fields': catalog(), 'permissions_unchanged': True}

    @app.post('/api/story/creative-policies/preview')
    def preview(body: dict = Body(...)):
        if set(body) - {'config', 'proposals', 'source', 'course', 'layers'}:
            raise ValueError('Неизвестные поля предпросмотра творческого профиля.')
        from autotube.models import StoryConfig
        base = StoryConfig.model_validate(body['config'])
        layers = body.get('layers', [])
        if not isinstance(layers, list) or len(layers) > 3: raise ValueError('Не более трёх явных уровней профиля.')
        for layer in layers:
            if set(layer) != {'source', 'settings'}: raise ValueError('Некорректный уровень профиля.')
            base = resolve_layer(base, layer['settings'], source=str(layer['source'])[:300])
        if body.get('course'):
            result = apply_approved_course(base, body['course'])
        else:
            result = resolve_creative(base, body.get('proposals'), source=str(body.get('source', 'explicit_preview'))[:300])
        return {'config': result.model_dump(mode='json'), 'profile': result.creative_selection.snapshot.model_dump(mode='json'),
                'no_generation': True, 'permissions_unchanged': True}
