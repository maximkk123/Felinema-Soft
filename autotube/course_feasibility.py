"""Read-only production checks for research-backed creative candidates."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class CourseProductionRequirements(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    media_origin: Literal['generated', 'provided', 'recording'] = 'generated'
    object_motion_required: bool = False
    narration_required: bool = True
    recurring_subject_required: bool = False
    rationale: str = Field(default='', max_length=1500)


def configuration_fingerprint(config):
    return hashlib.sha256(json.dumps(config.model_dump(mode='json'), sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def assess_course(service, channel_id, requirements=None, *, production_override=None, config_override=None):
    try:
        return _assess_course(service, channel_id, requirements, production_override=production_override, config_override=config_override)
    except (ValueError, RuntimeError) as exc:
        return {'admissible': False, 'status': 'blocked', 'reasons': [str(exc)], 'unknowns': [], 'no_generation': True}


def _assess_course(service, channel_id, requirements=None, *, production_override=None, config_override=None):
    config, channel = service.channel_config(channel_id, config_override)
    if config is None or not hasattr(config, 'production'):
        return {'admissible': False, 'status': 'unknown', 'reasons': ['Профиль производства недоступен'], 'no_generation': True}
    fingerprint = configuration_fingerprint(config)
    production = service._language_production(channel, production_override or config.production)
    if production.format not in {'story', 'faceless'} or production.mode == 'sources':
        return {'admissible': False, 'status': 'blocked', 'reasons': ['Для этой исследовательской подачи нужен настроенный Story/Faceless; запись реального мира не подключена'],
                'configuration_sha256': fingerprint, 'no_generation': True}
    from .config import effective_llm_config
    from studio.pipelines import assess_pipeline
    story = service._story(production, global_config=config).model_copy(update={'channel_id': channel_id})
    # Full quote includes the actual editorial roles. This does not reserve or
    # fabricate script text to disguise an unavailable text stage.
    quote = service.test_estimate(channel_id, production=production, config_override=config)
    if quote.get('effective_story'):
        from .models import StoryConfig
        story = StoryConfig.model_validate(quote['effective_story']).model_copy(update={'channel_id':channel_id})
    profile = effective_llm_config(config, 'writer')
    facts = assess_pipeline(story, service.data_dir, probe_runtime=True, quote=quote,
                            prepared_text_profile=profile, prepared_text_paid_approved=config.budget.paid_operations_approved)
    reasons = list(facts['reasons'])
    if requirements is not None:
        required = CourseProductionRequirements.model_validate(requirements)
        if required.media_origin == 'recording':
            reasons.append('Кандидат требует новых реальных съёмок; генеративный конвейер их не выполняет')
        selected=[]
        for index in range(story.generation_count):
            block=story.story_blocks[index] if story.story_blocks else None
            image_id=block.image_asset_id if block else None
            clip_id=block.clip_asset_id if block else None
            if not image_id and not clip_id and story.image_provider=='assets' and index<len(story.image_asset_ids):
                image_id=story.image_asset_ids[index]
            selected.append((image_id,clip_id))
        if required.media_origin == 'generated' and (story.image_provider in {'demo', 'assets'} or all(image_id or clip_id for image_id,clip_id in selected)):
            reasons.append('Кандидат требует новых сгенерированных иллюстраций; активные входы сцен не предусматривают их генерацию')
        if required.media_origin == 'provided':
            from studio.store import Store
            from PIL import Image
            store = Store(service.data_dir)
            checked=set()
            for index,(image_id,clip_id) in enumerate(selected):
                if not image_id and not clip_id:
                    reasons.append('Сцена '+str(index+1)+': собственный материал не выбран активным маршрутом производства')
                for ident,category in ((image_id,'image'),(clip_id,'video')):
                    if not ident or ident in checked:continue
                    checked.add(ident)
                    try:
                        asset = store.asset(ident)
                        path=Path(asset['path'])
                        if asset['category'] != category or not path.is_file():
                            raise ValueError('Не является доступным материалом выбранного типа')
                        with path.open('rb') as source:
                            digest=hashlib.file_digest(source,'sha256').hexdigest()
                        if digest!=asset['hash']:
                            raise ValueError('Исходные байты материала изменены')
                        if category=='image':
                            with Image.open(path) as image:image.verify()
                        else:
                            from studio.media import probe
                            if probe(path).get('duration',0)<=0:raise ValueError('Клип пуст')
                    except (LookupError, ValueError, OSError):
                        reasons.append('Собственный выбранный материал недоступен или изменён: ' + ident)
        if required.object_motion_required and facts['motion'] != 'i2v_all':
            reasons.append('Подача требует оживления объектов каждой сцены; текущий профиль не обеспечивает I2V всех сцен')
        if required.recurring_subject_required:
            characters=[ref for ref in story.visual_references if ref.role=='character']
            block_ids=[block.block_id for block in story.story_blocks] or [f'scene-{index+1:03d}' for index in range(story.generation_count)]
            if not characters or any(not any(not ref.block_ids or block_id in ref.block_ids for ref in characters) for block_id in block_ids):
                reasons.append('Для повторяющегося персонажа нужны применимые character-референсы каждой сцены; стиль не задаёт личность персонажа')
            else:
                from studio.visual_references import snapshot_reference_bindings
                from studio.store import Store
                snapshot_reference_bindings(characters,Store(service.data_dir).asset)
    if quote.get('requires_paid_approval') and not config.budget.paid_operations_approved:
        reasons.append('Платные операции AutoTube не разрешены')
    return {**facts, 'admissible': not reasons and not facts['unknowns'],
            'status': 'blocked' if reasons else facts['status'], 'reasons': list(dict.fromkeys(reasons)),
            'configuration_sha256': fingerprint, 'requirements': requirements,
            'rights_verified': False, 'artistic_quality_verified': False}


def assess_research_candidate(service, channel_id, profile, research):
    cards = research.get('evidence_cards', [])
    chosen = next((card for card in cards if card['id'] == profile.get('research_card_id')), None)
    errors = []
    if not research.get('selection_ready'):
        errors.append('Свежая выборка недостаточна для автоматического выбора')
    if not chosen or len(chosen.get('channel_ids', [])) < 2:
        errors.append('Кандидат должен ссылаться на сохранённую карточку с примерами нескольких каналов')
    if profile.get('production_requirements') is None:
        errors.append('Кандидат не указал проверяемые требования к производству')
    facts = assess_course(service, channel_id, profile.get('production_requirements'))
    if errors:
        facts.update(admissible=False, status='blocked', reasons=errors + facts['reasons'])
    return facts
