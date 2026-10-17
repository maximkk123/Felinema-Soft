# Sealed factual Story transfer — implementation contract

Status: implemented bounded checkpoint for original completed factual Story.
The existing revision ZIP now transfers immutable source/final-spoken/publisher
proof and permits immediate native cache-only replay in a fresh store. Courses,
re-export of already imported sealed history, edited history, prior manual approvals,
automatic world extraction and external Story media/font/world assets remain unsupported.
This is not completion of whole-project migration or live factual/visual acceptance.

Original episode/channel/asset IDs stay unchanged inside hashed documents. The
archive adds an immutable, versioned factual closure to the existing revision ZIP:
selected frozen episode/config/production; original script/review-input/researcher/
quality/claim-ledger/quality_report/factual-render-binding; final-spoken input,
review-input/researcher/quality/claim-ledger/quality_report/accepted; v2 configured
publisher request/response/proof; final original metadata/publication_metadata;
actual bytes of every referenced source asset and the existing exact native Story
cache closure. Source-mode search includes its saved source excerpts; no source URL
is fetched by import. v1 keeps its original policy without a publisher checkpoint.

Foreign scheduler state, episodes, live channel settings, queue jobs, credentials,
spend ledger and publication permissions are not installed. Historical public
configuration is inert provenance. Hash integrity does not authenticate a reviewer,
prove factual truth, or confer local human approval; external origin remains explicit.

A locally installed import receipt identifies a sealed proof view and a separate
mapping from original source asset IDs to verified local bytes. `source_rows` and
readiness use an optional verified resolver; ordinary native callers retain their
current behavior. Existing final-input, exact Unicode spans, claim/source hashes,
request identities and original/final acceptance validators must execute unchanged.

The bound read-only Workflow view returns only verified checkpoints. Any missing
checkpoint fails before network/model/credential/reservation access. Writes become
exact-equality checks against immutable originals. Direct checkpoint writes in
`factual_spoken` (input, accepted, publisher request/proof) use the same helper.
Actual new render files and metadata belong to the new local job. A local export
snapshot may be built from unchanged accepted words without another review; it still
has no publication permission.

The active imported job is always cache_only, paid=false, budget_override=false,
publish=never. Original episode/channel labels can remain native cache identity inputs,
but sealed replay never resolves them as ownership of foreign scheduler rows. Same-job
edits must not turn sealed replay into a source of new payment authority. Missing media,
changed meaning, or unsupported preparation requires a new explicit local revision.

Artifact-bound C2.9 baseline is kept byte-for-byte with original media SHA. A new local
source binding is not a claim that an external automated reviewer was a human. Prior
manual approvals and automatic world-extraction approval/history remain explicitly
unsupported until separate provenance mappings exist; they cannot be silently dropped.

Validation must cover a completed factual flow with real eSpeak/image/motion/FFmpeg,
then native ZIP export → empty-store import → immediate cache-only rebuild. Editorial
HTTP response fixtures are clearly labelled and never used as live quality evidence.
Require zero new editorial/publisher/search/TTS/image/I2V requests, identical full
spoken/display/caption/packaging words and original proof bytes, unchanged source and
media hashes, no foreign episode/channel rows or spending authority, rejected missing/
tampered proof and asset bytes, preserved Unicode/date bounds, crash/retry and existing
local work, native factual regression, a fresh-store browser run and full media decode.

Verified 2026-10-17: 26 focused backend cases / 68.15 seconds, plus saved-search
closure replay / 26.11 seconds (one selected test with three real source fixtures).
Actual Chromium export/download/fresh import/immediate native worker replay passed
in 13.5 seconds. Providers/search/TTS/image/motion calls were made fatal during the
replay. Original and final spoken proof, caption/packaging content and publication
metadata stayed exact; imported scheduler episode count was zero. Full H.264/AAC
audio/video decoding passed. Evidence: `docs/requirements/evidence/factual-transfer/`.
Initial unsupported baseline and three expanded-test fixture mistakes remain recorded.
Native regression is recorded separately in `native-regression.xml`. Editorial/source
search response fixtures are synthetic; real upstream search/model quality, native
Windows, paid 4K and artistic object-motion quality remain unverified here.
