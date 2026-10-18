"""Explicit, nonpublishing tests of one saved candidate, never the active course."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path

from pydantic import BaseModel, ConfigDict, Field

from .course_feasibility import assess_course, configuration_fingerprint
from .models import StoryConfig


class CandidateRequest(BaseModel):
    model_config = ConfigDict(extra='forbid', strict=True)
    candidate_id: str = Field(min_length=1, max_length=64)
    version: int = Field(ge=1)


class CandidateTestRequest(CandidateRequest):
    quote_sha256: str = Field(pattern=r'^[a-f0-9]{64}$')
    approved_cost_usd: float | None = Field(default=None, ge=0, allow_inf_nan=False)


def _digest(value):
    return hashlib.sha256(json.dumps(value, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


class CoursePreview:
    def __init__(self, service):
        self.service = service

    def _prepare(self, channel_id, candidate_id, version):
        service = self.service
        # Keep the exact stored settings for the final transaction CAS. A save
        # during readiness/quoting invalidates dispatch even in another process.
        with service.db() as db:
            settings_json = db.execute("SELECT value FROM settings WHERE key='config'").fetchone()[0]
        candidate = service.courses.state(channel_id)['candidate']
        if not candidate or candidate['id'] != candidate_id or candidate['version'] != version:
            raise ValueError('Candidate changed; reload the current version before estimating or starting')
        config, channel = service.channel_config(channel_id)
        production = service._language_production(channel, config.production)
        if production.format not in {'story', 'faceless'} or production.mode == 'sources':
            raise ValueError('Candidate samples require a configured Story/Faceless production profile')
        from studio.creative_policies import apply_approved_course
        story = service._story(production, global_config=config)
        count = min(4, story.generation_count)
        updates = {'target_duration_seconds': min(30, story.target_duration_seconds), 'generation_count': count}
        if story.duration_mode=='minimum':
            updates['duration_min_seconds']=min(30,story.duration_min_seconds)
            production.target_duration_seconds=updates['duration_min_seconds']
        if story.story_blocks:
            blocks = story.story_blocks[:count]
            updates.update(story_blocks=[block.model_dump() for block in blocks],
                           script_text='\n\n'.join(block.text for block in blocks), duration_mode='natural')
        if story.input_mode=='script' and not story.adapt_script:
            updates.update(duration_mode='minimum',duration_min_seconds=1,target_duration_seconds=1)
            production.target_duration_seconds=1
        story = StoryConfig.model_validate(story.model_dump() | updates)
        story = apply_approved_course(story, candidate, language=channel.language, instruction=production.master_prompt)
        production.story = story.model_dump()
        references = []
        from studio.store import Store
        store = Store(service.data_dir)
        for reference in candidate['evidence'].get('references', []):
            if 'asset_id' not in reference:
                continue
            asset = store.asset(reference['asset_id'])
            expected = reference.get('observed', {}).get('hash')
            path = Path(asset['path'])
            with path.open('rb') as source:
                actual = hashlib.file_digest(source, 'sha256').hexdigest()
            if not expected or actual != expected or asset['hash'] != expected:
                raise ValueError('Candidate reference bytes changed; import and review a new proposal')
            references.append({'asset_id': asset['id'], 'sha256': expected, 'name': asset['name'], 'category': asset['category']})
        quote = service.test_estimate(channel_id, production=production, config_override=config)
        readiness = assess_course(service, channel_id, candidate['profile'].get('production_requirements'),
                                  production_override=production, config_override=config)
        result = quote | {'candidate_id': candidate_id, 'candidate_version': version,
                          'configuration_sha256': configuration_fingerprint(config),
                          'candidate_sha256': _digest({'profile': candidate['profile'], 'evidence': candidate['evidence']}),
                          'references': references, 'readiness': readiness, 'preview': True,
                          'no_generation': True, 'course_approved': False,
                          'limitations': ['Local/provided images demonstrate the configured pipeline; they do not verify generated artistic style or future episode quality.']}
        # Runtime reports may contain fresh timestamps. Bind the accepted cost,
        # chosen pipeline and immutable inputs, not a clock tick from a probe.
        result['quote_sha256'] = _digest({'candidate_sha256': result['candidate_sha256'],
            'candidate_id': candidate_id, 'version': version, 'configuration_sha256': result['configuration_sha256'],
            'estimated_usd': quote['estimated_usd'], 'editorial_stages': quote['editorial_stages'],
            'pipeline_id': quote.get('pipeline_comparison', {}).get('selected_id'),
            'within_budget': quote['within_budget'], 'readiness': {key: readiness.get(key) for key in ('admissible','reasons','unknowns')},
            'references': references})
        return result, candidate, config, production, settings_json

    def quote(self, channel_id, candidate_id, version):
        return self._prepare(channel_id, candidate_id, version)[0]

    def run(self, channel_id, candidate_id, version, quote_sha256, approved_cost_usd=None):
        from .service import process_lock
        lock_path=self.service.directory / ('course-preview-'+hashlib.sha256(channel_id.encode()).hexdigest()+'.lock')
        with process_lock(lock_path) as acquired:
            if not acquired:
                raise ValueError('A candidate test is already being submitted; reload its saved result')
            return self._run(channel_id,candidate_id,version,quote_sha256,approved_cost_usd)

    def _run(self, channel_id, candidate_id, version, quote_sha256, approved_cost_usd=None):
        quote, candidate, config, production, settings_json = self._prepare(channel_id, candidate_id, version)
        if quote['quote_sha256'] != quote_sha256:
            raise ValueError('Candidate estimate is outdated; review a new estimate before starting')
        if not quote['within_budget'] or not quote['readiness']['admissible']:
            raise ValueError('Candidate test is not ready: ' + '; '.join(quote['readiness']['reasons'] + quote['readiness'].get('unknowns', []) + quote['readiness_errors']))
        if quote['requires_paid_approval']:
            if not config.budget.paid_operations_approved:
                raise ValueError('Paid operations are not approved; no request sent')
            if approved_cost_usd is None or not math.isfinite(approved_cost_usd) or approved_cost_usd < quote['estimated_usd']:
                raise ValueError('Explicitly approve this candidate estimate before starting')
            if approved_cost_usd > quote['hard_cap_usd']:
                raise ValueError('Approved test amount exceeds the channel per-video hard cap')
        config.publishing.enabled = False
        # Identical retries resume the same episode, including after a lost HTTP
        # response; a changed candidate/profile needs a fresh explicit estimate.
        episode = self.service._insert_episode(channel_id, 'test:course:' + quote_sha256, 'custom', config, production,
            course_override=candidate, expected_candidate=(candidate_id, version, settings_json))
        job=self.service.get_job(episode['job_id']) if episode.get('job_id') else None
        submitted=(dict(job,episode_id=episode['id']) if job else self.service._dispatch(episode))
        return submitted | {'test': True, 'preview': True, 'publishing': 'never',
            'scheduler_started': False, 'estimate': quote, 'course_id': candidate_id,
            'course_version': version, 'course_approved': False}
