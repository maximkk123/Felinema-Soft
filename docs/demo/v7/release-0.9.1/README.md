# Release 0.9.1 — local regression evidence

Base: immutable `v0.9.0`, commit `2a5e6a4b57d2d2f93bb428774c4380f66e73c2e7`.
This patch fixes release checks/metadata and exact reference PTS decoding. It
does not incorporate Story product features from newer development branches. These reports do not prove GitHub Actions success.

## Reproduction

Ubuntu's installed eSpeak honours `ESPEAK_DATA_PATH`. The existing cloud setup's
wrapper resets that variable to its installed data directory; that masked the
fixture leak. For this regression, a local executable shim runs the actual
native `/workspace/.system/root/usr/bin/espeak-ng`, supplies its shared-library
path, and sets its default data directory **only if the caller variable is
absent**. It preserves an inherited invalid path, as the system executable does.
No synthesized speech or readiness response is mocked.

With `FELINEMA_ESPEAK` and `ESPEAK_DATA_PATH` initially absent, the native engine
reports 134 voices. Before the patch, running the packaged-environment test
followed by desktop API, pipeline readiness, local hook voice and native zoom
produced **3 failed, 2 passed** (`native-espeak-before-tests.xml`). The fixture
left its temporary voice data directory in the process environment. Real voice
selection/readiness failed afterwards; native zoom passed on local FFmpeg 7.1.

After the fix, the following scoped suite passed **87 tests, 0 skips, 17.71 s**
(`native-espeak-after-tests.xml`) in the same native-engine environment:

```text
pytest -q tests/test_desktop.py tests/test_desktop_api_dispatch_v7.py
  tests/test_pipelines_v7.py tests/test_pipeline_review_v7.py
  tests/test_niche_discovery_review.py
  tests/test_editor_features.py::test_real_local_hook_voice_is_measured_and_mixed
  tests/test_factual_claims_v7.py::test_real_local_render_and_durable_claim_report
  tests/test_hook_languages_v7.py tests/test_native_zoom_motion.py
  tests/test_release_publication.py tests/test_release_version.py
```

The packaged-environment regression now explicitly verifies both previously
absent and already configured variables and checks complete restoration after
production `configure_environment` runs. The runtime voice/readiness checks
remain strict. Receipts test redaction, size bounds, no captured-log copying,
immutable publishing and concurrent provenance writes.

`python scripts/check_version.py --tag v0.9.1` and frontend `npm run build` passed.
The frontend retains the existing Vite bundle-size advisory. With a dedicated
`FELINEMA_DATA` under `/tmp`, `python -m desktop.app --headless-check` passed:
version 0.9.1, live worker, FFmpeg and ffprobe available. A full Ubuntu 24.04
run with the CI dependency set and FFmpeg 6, exact-tag GitHub Actions, and native
Windows validation are separate required checks; these local results do not
replace them. The `v0.9.0` Actions receipt reported 73 failures / 6 skips out of
1257, and source publication was skipped. The local reproduction isolates the
voice leak but does not assert it accounts for every one of those failures.

## Ubuntu 24.04 / FFmpeg 6 zoom result

The independent container reproduced the original zoom assertion failure on
FFmpeg `6.1.1-3ubuntu5`; `ubuntu-zoom-before-tests.xml` retains the failed result.
The ordinary H.264 marker's rightmost threshold-red pixel changed from x=470 to
x=469, area changed 1654→1625 (−1.75%), and centroid x changed by −0.177 pixels.
Its 37×37 interior stayed entirely red. The original 1% area assertion would
also have failed after the exact-bounds assertion.

The same production `execute` and complete filter graph, with only the codec's
CRF set to 0 in the test, produced **byte-identical first and last RGB frames**:
`482d554809cb9f7185fbc5885b9253b49350fe823daf6692e67d827620b6e52d`.
Lossless endpoint area was exactly 1672 at both ends; bounds were identical.
The midpoint still had >35% marker growth and substantial visible motion.
`ubuntu-zoom-encoder-measurements.json` records measured area, bounds, centroid,
full-frame hashes and MP4 hashes for both outputs. This isolates encoder
quantization from the production motion/timeline, which was not changed.

The test now runs both actual outputs. Lossless endpoints must match every
pixel. Normal production H.264 retains duration/movement/peak-growth checks and
allows at most one boundary pixel, at most one edge's worth of marker area,
an intact marker core and centroid error ≤0.25px. No test is skipped or mocked.
Both tests passed in Ubuntu 24.04 / FFmpeg 6 (`ubuntu-zoom-after-tests.xml`).

Reproduction after the patch, using a Python 3.12 environment with locked dev,
vision and asr extras plus native FFmpeg/eSpeak:

```sh
python -m pytest tests/test_native_zoom_motion.py -q \
  --junitxml=zoom-tests.xml --basetemp=zoom-evidence
```

The two temporary directories retain the complete production H.264 outputs.
The CRF0 override is local to the lossless test and never changes application
export quality, video/audio duration, or the production cache implementation.

## First complete Ubuntu pass and bundled subtitle fonts

The complete Ubuntu snapshot at `ac474de` returned **1251 passed, 6 failed,
2 skipped / 453.77 s**, retained as `ubuntu-full-before-tests.xml`. This is a
failed run, not a full-release verification. One failure was the manually
assembled snapshot's initially missing `frontend/dist`; after adding the built
frontend, its exact boundary test passed (`ubuntu-boundary-built-frontend-tests.xml`).
One was the old lossy zoom assertion documented above. Two concerned rounded
reference timestamps; their separate production fix is documented in
`../REFERENCE_PTS_PRECISION.md`. The remaining two were Arabic pixel bounds.

The subtitle test's FFmpeg invocation omitted `fontsdir`, although production
preview/export already supply `assets/fonts`. Ubuntu has no system Noto package;
libass's actual diagnostic showed:

```text
fontselect: (Noto Sans Arabic, 700, 0) -> /usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf, 0, DejaVuSans-Bold
```

The test measured bundled Noto but rendered another font using Noto's font-cell
correction. Production rendering did not have that mismatch. The corrected test
passes the same bundled directory and quoted paths as production, retaining
**every** original pixel-bound, visible-height, line-spacing and line-count
assertion. It additionally requires the first actual font selection for the
requested Arabic/CJK/Hebrew/Devanagari family to match and forbids unresolved
fallback. A later fallback for punctuation is valid: Noto Hebrew does not cover
U+002E, which libass resolves using DejaVu. An intermediate overly broad guard
incorrectly disallowed that valid punctuation fallback; its failed report is
retained as `ubuntu-font-guard-punctuation-before-tests.xml`.

Final checks: **15 passed / 20.90 s / 0 skips** on Ubuntu, including all seven
strict pixel tests, five real multilingual production style previews and three
complete multilingual local videos. Local FFmpeg 7: **7 passed / 1.49 s**.
The corresponding `*-subtitle-fonts-after-tests.xml` files preserve the results.
No production font sizes, wrapping thresholds or subtitle text were changed.

The first full run's two optional skips were recorded, not suppressed:
installed Matplotlib photo/OpenCV fixture unavailable; isolated Diffusers runtime
unavailable. Neither authorizes a model download nor establishes neural quality.
A fresh complete run on the combined final release commit is still required.
