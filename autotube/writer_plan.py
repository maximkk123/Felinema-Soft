"""One bounded call plan for writing and forecasting; no provider calls here.

Token/word conversion is a conservative planning allowance, not a tokenizer or
an artistic-quality score. Actual provider truncation remains a hard failure.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
import math

from .config import effective_llm_config


@dataclass(frozen=True)
class WriterPlan:
    version: int
    model: str
    provider: str
    max_output_tokens: int
    scene_count: int
    target_seconds: float
    words_per_minute: int
    bounded: bool
    outline_page_size: int
    outline_calls: int
    parts_per_scene: int
    target_part_seconds: float
    target_part_words: int
    request_count: int

    def to_dict(self):
        return asdict(self)


def writer_plan(config, settings):
    profile = effective_llm_config(config, 'writer')
    tokens = profile.max_output_tokens
    if tokens < 128:
        raise ValueError('Writer needs at least 128 output tokens for a structured story part; increase the explicit limit before generation')
    # Reserve space for JSON, heading, visual instruction and punctuation. The
    # ratio deliberately leaves room for languages with more tokens per word.
    overhead = min(384, tokens // 2)
    word_capacity = max(1, int((tokens - overhead) / 3.5))
    seconds_capacity = min(120.0, word_capacity * 60 / settings.speech_speed)
    scene_count = settings.generation_count
    duration = settings.duration_min_seconds if settings.duration_mode == 'minimum' else settings.target_duration_seconds
    complete_tokens = 256 + scene_count * 128 + duration * settings.speech_speed / 60 * 3.5
    bounded = duration > 120 or scene_count > 12 or complete_tokens > tokens
    parts = max(1, math.ceil(duration / scene_count / seconds_capacity)) if bounded else 1
    page_size = max(1, min(scene_count, (tokens - min(256,tokens // 4)) // 160))
    outline_calls = math.ceil(scene_count / page_size) if bounded else 0
    calls = outline_calls + scene_count * parts if bounded else 1
    if calls > 2000:
        raise ValueError('Writer plan exceeds 2000 bounded calls; raise the explicit output limit or revise the duration before generation')
    return WriterPlan(1, profile.model, profile.provider, tokens, scene_count, duration,
                      settings.speech_speed, bounded, page_size, outline_calls, parts,
                      duration / scene_count / parts,
                      round(duration / scene_count / parts * settings.speech_speed / 60), calls)


def writer_request_count(config, settings):
    return writer_plan(config, settings).request_count


def generated_role_counts(config, settings, *, novelty_calls=1):
    """Maximum allowed calls, not charges for repairs that were never performed."""
    plan = writer_plan(config, settings)
    retries = config.editorial_review.max_retries
    # Initial topic + the complete originality plan per attempt + a new topic for a
    # rejected overall plot. Specific scene repairs do not need that new topic.
    result = {'editor': (1 + novelty_calls) * (1 + retries), 'director': 1,
              'writer': plan.request_count + retries * max(plan.request_count, plan.scene_count * plan.parts_per_scene)}
    if config.editorial_review.enabled:
        result.update(researcher=1 + retries, quality=1 + retries)
    return result
