# Release 0.9.1 — local regression evidence

Base: immutable `v0.9.0`, commit `2a5e6a4b57d2d2f93bb428774c4380f66e73c2e7`.
This patch changes release checks/metadata, not the Story product features from
newer development branches. These reports do not prove GitHub Actions success.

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
