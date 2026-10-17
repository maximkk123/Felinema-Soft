# Publisher before the final factual review

Checkpoint after `362ada4`: the configured publisher is restored, with one already
quoted request before the same final researcher/quality pair. This is technical
provenance and bounded execution; no live factual truth or translation quality is
certified. All editorial provider responses are declared HTTP contract fixtures.
Actual local eSpeak/FFmpeg media and the API/browser are executed without mocked
media or intercepted application API responses. No publication/external API spend.

Verified:

- `contracts.xml`: 81 passed (publisher, claims, writer and AutoTube).
- `ascii-media.xml`: 16 passed with `LC_ALL=C PYTHONUTF8=0 PYTHONCOERCECLOCALE=0`;
  default encoding verified as `ANSI_X3.4-1968`, actual German JSON/audio preserved.
- `publisher-guards.xml`: 8 passed: locked variants, chapter count, unknown settings,
  dropped tags, unsupported publisher assertion rejection, changed cap between
  roles, cache-only missing checkpoint, and original v1 quote compatibility.
- `language-regression.xml`: 24 passed, including real rendered packaging source/accepted
  content separation and ContentLanguages/profile/multilingual compatibility.
- `browser.xml`: 1 passed / 11.3s, including its own actual MP4 pytest seed beforeAll.
- Production TypeScript/Vite build passed; existing bundle-size warning remains.
- Each auto/manual fixture includes full English source, full German narration and
  full hook+narration PCM, MP4, original ledger, final source/display/synthesis proof.
  All 479973 commentary+narration PCM samples match. Every non-silent half-second
  AAC output window is compared (22/23 windows, minimum correlation >0.99994).
- Publisher produces a distinct German description plus hashtag; actual
  `reconcile → _finish_metadata` reaches ready with those exact accepted words.
  Exactly five contract requests: original pair, publisher, final pair. No late
  publisher or replay requests. Changing saved publisher response blocks rebuild.
- eSpeak uses the standard configured/platform resolver; no Linux-only executable
  path and no skip were introduced to the backend media proof. Native Windows
  execution remains a separate CI/runtime check.

The first extended contract run retained two test-only failures in
`initial-75-tests.xml`: the test expected a different rejection message and raised
its target cost before its hard cap. Production guards rejected correctly; fixture
ordering/assertions were corrected. `initial-50-tests.xml` was already successful.

Backend reproduction:

```sh
PATH="/workspace/.system/bin:$PATH" \
FELINEMA_SPOKEN_EVIDENCE=docs/demo/v7/factual-publisher \
.venv/bin/python -m pytest -q tests/test_factual_publisher_v7.py \
  tests/test_factual_spoken_v7.py tests/test_factual_claims_v7.py \
  tests/test_writer_repair_v7.py tests/test_autotube.py
```

Self-seeding browser requires a **new isolated API data directory for every run**.
Start the API with `--data-dir <new-directory> --port <free-port>`, then from frontend:

```sh
FELINEMA_TEST_URL=http://127.0.0.1:<free-port> \
FELINEMA_SPOKEN_BROWSER_DATA=<same-new-directory> \
npx playwright test tests/factual-spoken-v7.spec.ts
```

Set `FELINEMA_PYTHON` only if the repository venv/default Python is not the intended
interpreter. `FELINEMA_ESPEAK` is supported by the normal voice resolver. Chromium
uses the runner's `FELINEMA_CHROMIUM` setting. beforeAll requires `status.jobs=[]`
before any fixture write; invokes precisely the actual manual-hook media pytest
case; compares its receipt episode ID and spoken SHA against the real API; then
checks source/display/synthesis and pre-review publisher state in the UI. The file
is deliberately skipped without the isolated data-dir variable; the full browser
runner must invoke this scenario separately rather than seed a shared/user database.
No manual seed command is needed. An already used directory fails without deleting
or overwriting episodes. Child fixture basetemp is confined beneath that directory.

Remaining requirements stay partial: specialized sensitive verification, complete
claim coverage, live semantic quality, long factual videos and visual/thumbnail
claims. Frozen provenance and a model's acceptance are not a truth certificate.
