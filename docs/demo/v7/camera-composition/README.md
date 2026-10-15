# CPU composition and safe automatic camera

Current verification uses actual local images, the installed CPU OpenCV Haar and
Tesseract, FFmpeg outputs, local Story speech, HTTP API and Chromium. No model
downloads, cloud requests, paid generation or publication occurred.

`verification.json` records seven six-second MP4s and input/module hashes. All
videos decode completely. The central red rectangle changes from 141 to 145 px
under the selected focus and from 145 to 141 px under the next scene's reveal.
The edge chart and the unrecognized stylized Sintel face stay static. Portrait
and square use explicit pad, retaining the original composition. The installed
Matplotlib `grace_hopper.jpg` is a historical photo sample used for actual Haar
detection; the model does not identify its subject. The source photo was already
on this machine and was not downloaded. Sintel provenance is documented in
`docs/SINTEL_TEST_SOURCE_RU.md`.

The contact sheet was visually inspected: the face stays in frame, the chart's
edge label remains readable, and unknown styled content is not cropped. These
selected examples do not establish arbitrary-object or semantic safety. Current
Tesseract languages are only English/OSD; Arabic/CJK are not advertised as covered.
Haar missed the actual stylized face, as explicitly recorded in the tests.
The geometric foreground envelope works only against a nearly uniform border.
No detected regions is an unknown result, not proof that the image has no subject.

The resolver checks a conservative enclosure for the complete eased path.
Baseline crop that loses a protected region blocks rendering with an actionable
message. Automatic camera over video stays static with pad; with crop it blocks,
because still-image analysis cannot establish moving-subject coverage. Explicit
manual paths remain user choices and are not silently replaced.

`browser-story.json`/`story-output.mp4` come from a real two-block Story worker:
actual source-image hashes, CPU-selected focus/static, local English narration
and complete output decoding. The Chromium test checks block image priority,
saved-result preview, manually protected regions after reload and a delayed
**real** local analysis response after switching scenes. Response contents were
not mocked. Audio pronunciation/naturalness has not been reviewed.

Validation: `tests.xml` records 40 passing camera/API/Story-block tests;
`final-camera-tests.xml` records 17 final focused tests; `browser.xml` records
two passing browser scenarios, including the real isolated Story worker. Tests cover corrupted
cache, concurrent analysis, missing detectors, OCR timeout, hash/path/symlink
boundaries, duration/neighbours and all-frame geometric preservation. The
optional installed-photo test skips on machines without that sample/OpenCV.

Reproduce local fixtures:

```bash
XDG_CACHE_HOME=/workspace/.cache .venv/bin/python scripts/verify_camera_composition.py
.venv/bin/python -m pytest tests/test_camera_api.py tests/test_camera_analysis.py tests/test_camera.py tests/test_story_blocks_v7.py
```

For the browser scenario, start an isolated API with matching data directory,
build the frontend, then run from `frontend`:

```bash
FELINEMA_TEST_URL=http://127.0.0.1:8903 FELINEMA_CAMERA_DATA=/tmp/felinema-camera-browser-v7 npx playwright test tests/camera-composition-v7.spec.ts
```

Camera analysis is cached by input bytes, algorithm version and detector/model
fingerprints. Delivery resolution and subtitle style do not invalidate that
analysis. Actual path decisions also include aspect/fit, duration, camera
settings and the previous path. No analysis result grants paid permission.
