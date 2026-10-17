# Sealed factual Story transfer — implementation contract

Status: implemented bounded checkpoint for completed factual Story and repeated
transfer of an unchanged locally rebuilt sealed result.
The existing revision ZIP now transfers immutable source/final-spoken/publisher
proof and permits immediate native cache-only replay in a fresh store. Courses,
edited history, prior manual approvals,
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

Native dispatch/lineage correction (2026-10-17): the original source fixture now
uses actual `AutoTubeService._dispatch`, including historical channel/budget/course/
network context. Its exact known fields must match the frozen episode snapshot;
none become active permissions in the imported job. A copied public execution_context
is insufficient: native rebuild alone issues a persisted `story_factual_lineage`
nonce tied to unique external_id, source revision/config/context hashes and child
preparation identity. An interrupted enqueue reuses its receipt; copied contexts
with another job ID, source changes and missing receipts fail before providers.
Parent→child→grandchild real cache-only replay is tested.

Final focused suite: 35 passed / 107.45s; native-dispatch browser: 1 passed / 13.3s.
`tests/support/factual_story_archive_fixture.py --directory <fresh-fixture-root>`
builds the real source data and source-info.json without prior manual state. Start
its source API with `<fresh-fixture-root>/source`, set FELINEMA_FACTUAL_BROWSER_FIXTURE
to the fixture root, and give the browser a distinct empty target API/data directory.
The helper contains no real credentials or upstream API calls. A prior source folder
is refused. Root browser runner owns group orchestration.

Repeated transfer preserves ordered `factual_history` entries, each explicitly
`external_history_not_authenticated`. The source closure/episode IDs and every proof
byte retain their original digest. Export checks its native local receipt chain and
completed origin artifact; import checks the carried history and source receipt as
inert evidence, then issues a new local import intent and a new native child nonce.
Historical nonces are never installed into the destination lineage table. History
has a bounded length, rejects repeated archive hashes and cannot refer to another
factual closure. The current origin is recorded together with all previous origins
in `factual-archive-origin.json`, covered by the new local completion.

Native rebuild attaches a C2.9 source binding even before a human approval exists.
The archive preserves such `approved_for=null` bindings in immutable configurations
and transfers their exact context/text hashes, image/motion inputs and verified media
through a separately digested source projection. Original machine paths are omitted;
media is content addressed. This projection is external history, not a hash-equivalent
replacement for the original native payload and not an approval. Its original source
ID → projection digest mapping is fixed by the local durable import intent. Native
source lookup keeps its original strict hash check; only an absent native source can
use this explicit external resolver. Missing/changed media or a rehashed projection
without the exact local receipt fails closed. Changed words with retained images
still require local human review. Existing human approvals remain unsupported.

For the browser re-export scenario, run the same fixture builder with `--reexport`.
It renders the original native source, imports and rebuilds it once into
`first-transfer/` with every provider call forbidden, and writes that completed child
to `source-info.json`. Start the source API using the returned `source_data`, then use
the same browser spec against a third, empty store. The UI displays the count of
previous external origins before import. No original episode, local human approval,
paid permission or publication right is created in either destination.

Re-export verification: final 19 focused cases /118.85s plus 2 crash/retry and
human-approval refusal cases /56.55s; broader factual/standalone/C2.9 regression
97 passed /581.69s (overlapping coverage, not additive unique counts). Actual
Chromium second export and third-store replay: 1 passed /77.146s. Native WAV and
spoken proof were preserved, all provider calls forbidden, full MP4 audio/video
decode passed. Production frontend build passed. Evidence, retained initial
failures, actual portable ZIP/video and browser report are under
`docs/requirements/evidence/factual-reexport/`. This verifies the stated local
transport contract, not live source truth, AI-animation quality or native Windows.
