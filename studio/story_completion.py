"""Versioned completion identity, separate from every paid media cache key.

Legacy hashes are accepted only against a complete original config whose bytes
are bound by the completion or native archive. Never guess numeric variants.
"""
from __future__ import annotations

import copy
import hashlib
import json
import re
from types import SimpleNamespace

LEGACY_VERSION = 'verified-story-v7-3-hook-sample-clock'
VERSION = 'verified-story-v7-4-canonical-numbers'
PERMISSIONS = {'generation_policy', 'paid_generation_approved', 'budget_override_approved',
               'max_video_budget_usd', 'llm_reserve_usd', 'safety_margin'}


def _digest(value):
    return hashlib.sha256(json.dumps(value,ensure_ascii=False,sort_keys=True,separators=(',',':')).encode('utf-8')).hexdigest()


def _projection(value, font_bundle=None):
    value=copy.deepcopy(value)
    for key in PERMISSIONS:value.pop(key,None)
    extraction=value.pop('world_extraction',{'mode':'off'})
    if extraction['mode']!='off':
        # Match the existing world semantic identity; chunk resource ceilings
        # cannot invalidate a completed video or rewrite its historical hash.
        value['world_extraction']={key:extraction[key] for key in ('mode','max_output_tokens')}
        if extraction.get('analysis_revision'):value['world_extraction']['analysis_revision']=extraction['analysis_revision']
    if value.get('subtitle_delivery') is None:value.pop('subtitle_delivery',None)
    if value.get('subtitle_style') and value['subtitle_style'].get('font_asset'):
        value['subtitle_font_identity']=font_bundle.identity if font_bundle else 'unresolved-imported-font'
    value['gemini']={key:value['gemini'][key] for key in ('model','max_output_tokens')}
    value['openai_text']={key:value['openai_text'][key] for key in ('model','max_output_tokens')}
    value['openai_image']={key:value['openai_image'][key] for key in ('model','quality','background','output_format')}
    for key in ('approved','budget_usd','request_estimate'):value['hook'].pop(key,None)
    return value


def identity(config,font_bundle=None):
    # Pydantic serializes declared float fields consistently even when their
    # default was the Python integer 1. Do not normalize arbitrary cache JSON.
    value=json.loads(config.model_dump_json())
    return _digest({'completion_version':VERSION,'config':_projection(value,font_bundle)})


def legacy_identity(config_or_raw,font_bundle=None):
    value=config_or_raw if isinstance(config_or_raw,dict) else config_or_raw.model_dump()
    return _digest({'completion_version':LEGACY_VERSION,'config':_projection(value,font_bundle)})


def matches(config,completion,original_raw_config,font_bundle=None,*,original_font_identity=None):
    """Caller verifies the original bytes/SHA; this verifies their exact recipe.

    False means an explicit different recipe. Corrupt, unsupported or unbound
    old history is an error, not permission to generate replacement media.
    """
    from autotube.models import StoryConfig
    if not isinstance(original_raw_config,dict):raise ValueError('Нет исходной конфигурации готового результата.')
    original=StoryConfig.model_validate(original_raw_config)
    version=completion.get('identity_version',LEGACY_VERSION)
    original_font=font_bundle
    if original.subtitle_style and original.subtitle_style.font_asset:
        recorded=completion.get('font_bundle_identity') if version==VERSION else original_font_identity
        if recorded is not None:
            if not isinstance(recorded,str) or not re.fullmatch(r'[a-f0-9]{64}',recorded):
                raise ValueError('Исходная идентичность шрифта completion повреждена.')
            original_font=SimpleNamespace(identity=recorded)
        elif version==VERSION:raise ValueError('Нет исходной идентичности шрифта completion.')
    if version==LEGACY_VERSION:
        expected=legacy_identity(original_raw_config,original_font)
    elif version==VERSION:
        expected=identity(original,original_font)
    else:raise ValueError('Версия доказательства готового Story не поддерживается.')
    if completion.get('identity')!=expected:
        raise ValueError('Исходная конфигурация не связана с сохранённым completion identity.')
    return identity(original,original_font)==identity(config,font_bundle)
