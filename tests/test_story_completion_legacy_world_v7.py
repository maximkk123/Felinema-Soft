"""Literal pre-chunk model/function output, rather than a mixed-era simulation."""
import copy
import json
from pathlib import Path

import pytest
from autotube.models import StoryConfig
from studio.story_completion import legacy_identity,matches


def test_literal_pre_chunk_world_completion_preserves_exact_historical_hash():
    path=Path(__file__).resolve().parents[1]/'docs/requirements/evidence/completion-world-legacy/literal-pre-chunk-config.json'
    record=json.loads(path.read_text());raw=record['raw_config'];completion=record['completion']
    assert record['source_commit']=='0e6106011ae00c6bd797b1b2b8371c1e46233f6f'
    assert set(raw['world_extraction'])=={'mode','max_source_characters','max_output_tokens','max_cost_usd'}
    assert completion['identity']=='fc2b296904f4f5c511e3285b1b824c95c1a1ab216b0ff60562bb431bd1fd1d74'
    assert legacy_identity(raw)==completion['identity']
    config=StoryConfig.model_validate(raw)
    assert matches(config,completion,raw)
    resource_change=config.model_copy(deep=True)
    resource_change.world_extraction.chunk_source_characters=9000
    resource_change.world_extraction.max_chunks=33
    resource_change.world_extraction.overlap_blocks=2
    assert matches(resource_change,completion,raw)
    revision=config.model_copy(deep=True);revision.world_extraction.analysis_revision=1
    assert not matches(revision,completion,raw)
    changed=copy.deepcopy(raw);changed['world_extraction']['max_output_tokens']+=1
    with pytest.raises(ValueError,match='связана'):matches(config,completion,changed)
