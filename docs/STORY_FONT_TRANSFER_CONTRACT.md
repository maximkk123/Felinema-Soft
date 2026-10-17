# Imported Story font transfer — implementation contract

Status: implemented and verified in the bounded Story-font transport scope.
Actual backend and Chromium evidence: `requirements/evidence/font-transfer/`.
This extends the existing native revision ZIP. Main/releases remain owned by
the root agent; full-project migration and live artistic acceptance remain open.

## Exact closure

An optional font closure is limited to the existing
`config.subtitle_style.font_asset`. The source asset must exist under its native
asset root, pass the existing TTF/OTF probe and 30 MiB limit, and match its stored
SHA. Export requires explicit inclusion of source font bytes. Preserve the source
asset ID, original name, exact bytes, source hash, probed family, exact embedded
license facts (OpenType name IDs 13/14), original font bundle identity, and the
complete digest manifest used by the native fallback resolver. Include exact
bundled license text bytes. Missing embedded licensing evidence is identified as
unknown; a license fact is not a new grant of redistribution or publication rights.
No network download, installed-system-font substitution or automatic purchase occurs.

The completed result may contain `subtitle-fonts.zip`. Accept only this exact
native output name as a nested archive. Validate its bounded size, entries,
duplicates, traversal, encryption, compression ratio, manifest and every SHA;
foreign filenames are never executed or extracted outside private staging. The
working alias/font bytes and selected fallback/license files must equal the
reproducible native local font bundle before promotion. A different bundled
font version is an explicit mismatch, never permission to regenerate paid media.

## Local authority and immutable history

Original font IDs remain unchanged in original configuration, artifact-bound
C2.9 baseline and source completion. Import creates a distinct local font asset,
verifies its source bytes, and persists a separate original→local mapping with
the accepted archive/closure digest. Do not install a foreign asset ID or path,
overwrite a colliding local asset, rewrite old config files, or transfer human
approval, scheduler state, spending or publication rights.

A durable local import intent precedes the asset/mapping and visible job. Native
rebuild issues its own persisted receipt bound to unique child external_id,
source revision/config/context and font closure digest. Copied public
execution_context cannot issue this authority. Retry after interrupted promotion
must converge without replacing changed local material.

A narrow verified asset resolver feeds only `prepare_imported_font`. Ordinary
asset lookup is unchanged. It validates the locally accepted mapping/receipt,
the current local asset ID/hash/type and source bytes before any completion
shortcut or render. The runtime alias cache remains derived and can be rebuilt
locally only from the verified source and exact bundled manifest. The expected
bundle digest is rechecked before returning cached video or producing output.

Use the numeric completion migration's shared matcher with original raw config
bytes and the actual verified FontBundle. Native/completed SHA checks and the
artifact-bound baseline remain intact. The imported active job remains
cache_only, paid=false, budget_override=false, publish=never.

The UI must retain the original font selection while displaying the corresponding
verified local font metadata. A gallery preview must use an explicit job-bound
resolver; it must not guess a global alias for a foreign ID. Import acceptance
displays the source/font license facts without claiming new rights or artistic
quality. Any unsupported path is an explicit refusal, never a silent default font.

## Required verification

Create a real completed Story with a renamed licensed fixture TTF and mixed
Latin/Cyrillic/CJK/Arabic cues. Export → fresh import → immediate native cache-only
rebuild must keep full WAV/image/media hashes, original config/baseline/font ID,
exact font/bundle identity, rendered logical text and expected fallback fonts.
Every TTS/image/I2V/editorial call is forbidden during replay. Verify the output
MP4 and downloaded ASS/font bundle through actual decoding/rendering.

Reject changed font bytes, unrelated local asset IDs, missing license/bundle files,
wrong nested ZIP manifest/SHA, traversal/duplicates/oversized expansion, mismatched
fallback resources and copied public receipts. Cover crash/retry with durable
origin, preserve unrelated local assets, and perform an actual fresh browser
import/rebuild plus preview. Re-export must retain original history and use a new
local mapping/receipt. Paid/live visual quality and native Windows remain separate
acceptance work; the scoped transport checkpoint cannot close the entire spec.
