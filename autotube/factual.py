"""Dated evidence integrity, never an assertion of independent factual truth.

A supplied excerpt is an attributed snapshot. Its capture time does not prove
when the underlying observation was valid. Models and users cannot set a
``verified`` flag to authorize sensitive production.
"""
from __future__ import annotations

from datetime import date, datetime, timezone
import hashlib
import json
from pathlib import Path
from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator


class EvidenceModel(BaseModel):
    model_config = ConfigDict(extra='forbid', frozen=True, allow_inf_nan=False)


def digest(value) -> str:
    raw = value if isinstance(value, str) else json.dumps(value, ensure_ascii=False, sort_keys=True)
    return hashlib.sha256(raw.encode('utf-8')).hexdigest()


class SourceSnapshot(EvidenceModel):
    id: str = Field(pattern=r'^[A-Za-z0-9_-]{1,64}$')
    title: str = Field(min_length=1, max_length=300)
    url: str | None = Field(default=None, max_length=2048)
    asset_id: str | None = Field(default=None, max_length=100)
    asset_sha256: str | None = Field(default=None, pattern=r'^[0-9a-f]{64}$')
    excerpt: str = Field(min_length=1, max_length=32000)
    excerpt_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    observed_at: str
    data_as_of: str | None = None
    date_basis: str = Field(default='', max_length=2000)
    method: Literal['user_supplied', 'tavily_excerpt'] = 'user_supplied'

    @field_validator('url')
    @classmethod
    def public_url(cls, value):
        if value is None:
            return value
        parsed = urlsplit(value)
        if parsed.scheme not in {'http', 'https'} or not parsed.hostname or parsed.username or parsed.password:
            raise ValueError('Evidence URL must be HTTP(S) without credentials; no URL is fetched here')
        return value

    @field_validator('observed_at')
    @classmethod
    def timezone_required(cls, value):
        parsed=datetime.fromisoformat(value.replace('Z','+00:00'))
        if parsed.tzinfo is None or parsed.utcoffset() is None:
            raise ValueError('observed_at requires an explicit timezone')
        return parsed.isoformat()

    @field_validator('data_as_of')
    @classmethod
    def valid_data_date(cls,value):
        return date.fromisoformat(value).isoformat() if value is not None else None

    @model_validator(mode='after')
    def consistent(self):
        if not self.title.strip() or not self.excerpt.strip():
            raise ValueError('Source title and exact excerpt must not be blank')
        if not self.url and not self.asset_id:
            raise ValueError('Source needs an attributed URL or an imported asset')
        if bool(self.asset_id) != bool(self.asset_sha256):
            raise ValueError('Imported evidence requires asset_id and asset_sha256 together')
        if digest(self.excerpt) != self.excerpt_sha256:
            raise ValueError('Source excerpt digest does not match its exact UTF-8 text')
        if self.data_as_of is not None and (not self.date_basis.strip() or self.date_basis not in self.excerpt):
            raise ValueError('Known data_as_of requires an exact date-basis quote from the excerpt')
        return self


class EvidenceCitation(EvidenceModel):
    source_id: str = Field(pattern=r'^[A-Za-z0-9_-]{1,64}$')
    quote: str = Field(min_length=1, max_length=16000)
    excerpt_start: int = Field(ge=0)
    excerpt_end: int = Field(gt=0)


class Claim(EvidenceModel):
    id: str = Field(pattern=r'^[A-Za-z0-9_-]{1,64}$')
    kind: Literal['fact', 'estimate', 'hypothesis']
    quote: str = Field(min_length=1, max_length=16000)
    script_start: int = Field(ge=0)
    script_end: int = Field(gt=0)
    scene_index: int = Field(ge=0)
    support: Literal['supported', 'unsupported', 'contradicted']
    citations: tuple[EvidenceCitation, ...] = Field(default_factory=tuple, max_length=20)
    qualification: str = Field(default='', max_length=2000)


class ClaimBundle(EvidenceModel):
    schema_version: Literal[1] = 1
    script_sha256: str = Field(pattern=r'^[0-9a-f]{64}$')
    claims: tuple[Claim, ...] = Field(min_length=1, max_length=1000)


class FactualPolicy(EvidenceModel):
    schema_version: Literal[1] = 1
    category: Literal['general', 'children', 'medical', 'financial', 'legal', 'political', 'news', 'other_sensitive'] = 'general'
    source_mode: Literal['search', 'provided'] = 'search'
    sources: tuple[SourceSnapshot, ...] = Field(default_factory=tuple, max_length=40)
    provided_claims: ClaimBundle | None = None
    visual_disclosure: Literal['synthetic_illustration', 'reconstruction', 'documentary_sources'] = 'synthetic_illustration'
    disclosure_text: str = Field(default='', max_length=2000)

    @model_validator(mode='after')
    def unique_sources(self):
        if len({source.id for source in self.sources}) != len(self.sources):
            raise ValueError('Source IDs must be unique within the evidence bundle')
        if self.source_mode == 'search' and (self.sources or self.provided_claims):
            raise ValueError('Select provided mode to use an explicit immutable source/claim bundle')
        return self


def source_rows(policy: FactualPolicy, data_dir: Path | None = None) -> list[dict]:
    rows = []
    for source in policy.sources:
        if source.asset_id:
            if data_dir is None:
                raise ValueError('Imported source integrity requires the media library')
            from studio.store import Store
            asset = Store(data_dir).asset(source.asset_id)
            if not asset or not Path(asset['path']).is_file():
                raise ValueError('Imported evidence asset is missing: ' + source.id)
            # Hash actual bytes, never trust old database metadata alone.
            with Path(asset['path']).open('rb') as stream:
                actual = hashlib.file_digest(stream, 'sha256').hexdigest()
            if actual != source.asset_sha256:
                raise ValueError('Imported evidence asset changed: ' + source.id)
        rows.append(source.model_dump(mode='json') | {'content': source.excerpt})
    return rows


def factual_readiness(production, review, *, data_dir=None) -> dict:
    """Shared pre-spend gate; read-only and independent of an LLM's assertion."""
    policy = production.factual
    errors = []
    if policy.category != 'general':
        errors.append('Sensitive category '+policy.category+' requires a specialized verification route; this installation has none. Candidate is blocked before editorial or media charges.')
    if not production.fiction:
        if not review.enabled:
            errors.append('Factual AutoTube requires enabled source and script review before generation; disabling review cannot authorize unsupported claims')
        if production.format in {'story','faceless'} and production.mode!='sources' and policy.visual_disclosure=='documentary_sources':
            errors.append('Generated Story/Faceless imagery cannot be labeled documentary source footage; select illustration or reconstruction')
        if production.format in {'story','faceless'} and (production.story.get('adapt_script') or not production.story.get('script_text')):
            # Generated AutoTube scripts are reviewed before rendering. The
            # separate Story adapter may otherwise replace narration afterward.
            if production.story.get('adapt_script'):
                errors.append('Factual narration cannot be adapted after its source review; supply final text or use the reviewed AutoTube writer')
        if production.format in {'story','faceless'} and production.mode!='sources':
            story=production.story
            if story.get('hook',{}).get('mode','off')!='off' or story.get('audio',{}).get('commentary'):
                errors.append('Factual hook/commentary must be included in the reviewed final script; separate post-review additions are not supported yet')
            from studio.language_profiles import resolve_languages, needs_translation
            languages=resolve_languages(story.get('language_profile',{}),story.get('language','ru'))
            if any(needs_translation(languages['script_language'],languages[key]) for key in ('voice_locale','subtitle_language','packaging_language')) or any(story.get('translations',{}).get(key,{}).get('segments') for key in ('narration','subtitles','packaging')):
                errors.append('Factual translated narration/captions/packaging need their own final-language review; provide the reviewed script in its final language')
            if (story.get('pronunciation') or {}).get('entries'):
                errors.append('Factual pronunciation substitutions require a review of the effective spoken text; move that text into the reviewed script first')
        if policy.source_mode == 'provided':
            if not policy.sources:
                errors.append('Provided factual mode needs at least one attributed source snapshot')
            else:
                try:
                    source_rows(policy, data_dir)
                except (ValueError, LookupError, OSError) as exc:
                    errors.append(str(exc))
            script = production.story.get('script_text', '')
            if policy.provided_claims and (not script or production.story.get('input_mode')=='idea'):
                errors.append('A supplied claim ledger requires its exact final script; it cannot authorize a newly generated episode')
            if policy.provided_claims and script:
                try:
                    blocks=production.story.get('story_blocks',[])
                    scenes=[{'narration':block['text']} for block in blocks] if blocks else None
                    validate_claims(policy.provided_claims, script, source_rows(policy, data_dir),scenes)
                except (ValueError, LookupError, OSError) as exc:
                    errors.append(str(exc))
    return {'ready': not errors, 'errors': errors, 'source_mode': policy.source_mode,
            'category': policy.category, 'truth_guarantee': False,
            'scope': 'Attribution, exact text/hash/date integrity and mandatory review; not independent verification of truth or completeness'}


def validate_claims(bundle: ClaimBundle, script: str, sources: list[dict], scenes=None) -> dict:
    if bundle.script_sha256 != digest(script):
        raise ValueError('Claim ledger does not match the entire current script SHA256')
    if len({claim.id for claim in bundle.claims}) != len(bundle.claims):
        raise ValueError('Claim IDs must be unique')
    known = {source['id']: source for source in sources}
    spans = []
    if scenes is None:
        spans = [(0, len(script))]
    else:
        texts = [scene['narration'] for scene in scenes]
        if '\n\n'.join(texts) != script:
            raise ValueError('Claim scenes must reproduce the complete current script without omission')
        offset = 0
        for text in texts:
            spans.append((offset, offset + len(text)))
            offset += len(text) + 2
    unsupported = []
    for claim in bundle.claims:
        if not claim.script_start < claim.script_end <= len(script) or script[claim.script_start:claim.script_end] != claim.quote:
            raise ValueError('Claim '+claim.id+' has a stale or invented script quote/span')
        if claim.scene_index >= len(spans) or not spans[claim.scene_index][0] <= claim.script_start < claim.script_end <= spans[claim.scene_index][1]:
            raise ValueError('Claim '+claim.id+' points outside its actual narration scene')
        for citation in claim.citations:
            source = known.get(citation.source_id)
            if source is None:
                raise ValueError('Claim '+claim.id+' cites an unknown source')
            excerpt = source.get('excerpt', source.get('content', ''))
            if not citation.excerpt_start < citation.excerpt_end <= len(excerpt) or excerpt[citation.excerpt_start:citation.excerpt_end] != citation.quote:
                raise ValueError('Claim '+claim.id+' has a stale or invented evidence quote/span')
        if claim.kind in {'estimate', 'hypothesis'} and (not claim.qualification.strip() or claim.qualification not in claim.quote):
            raise ValueError('Estimate/hypothesis '+claim.id+' requires its qualification in the actual spoken quote')
        if claim.support != 'supported' or (claim.kind != 'hypothesis' and not claim.citations):
            unsupported.append(claim.id)
    return {'schema_version': 1, 'script_sha256': digest(script), 'sources_sha256': digest(sources),
            'claims': [claim.model_dump(mode='json') for claim in bundle.claims],
            'unsupported_claim_ids': unsupported, 'integrity_checked': True, 'truth_guarantee': False,
            'coverage': 'Declared important claims; reviewer must assess omissions across the full script'}


def dated_search_sources(sources: list[dict], *, observed_at: str) -> list[dict]:
    """Capture time never becomes data_as_of; source dates remain unknown."""
    result = []
    for item in sources:
        source = SourceSnapshot(id=item['id'], title=item.get('title') or item['url'], url=item['url'],
            excerpt=item['content'], excerpt_sha256=digest(item['content']), observed_at=observed_at,
            data_as_of=None, method='tavily_excerpt')
        result.append(source.model_dump(mode='json') | {'content': source.excerpt})
    return result
