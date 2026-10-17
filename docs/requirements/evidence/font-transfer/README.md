# Completed Story font transport checkpoint

This verifies a bounded extension of the existing native Story revision ZIP.
The source is a licensed bundled DejaVu Serif fixture renamed to
`FelinemaFixtureFont`, with actual eSpeak voice, procedural scene images/clips,
FFmpeg/libass and Linux Chromium. It does not certify live AI motion, editorial
truth, 4K artistic quality, arbitrary fonts or native Windows/macOS.

Verified behavior:

- Explicit source TTF/OTF inclusion, exact original ID/name/font bytes/family,
  embedded license record bytes and complete bundled-font/license manifest.
  Embedded licensing facts do not grant new redistribution permissions.
- Original → first fresh installation → native cache-only child → second ZIP →
  second fresh installation → native cache-only child. Ordered external origins,
  new local asset IDs/DB nonces, preserved config/baseline/source completion and
  exact narration/ASS/font ZIP SHA. Old source stores are not needed at replay.
- Source/font/fallback/license SHA and local receipt are checked before cached
  completion/preview. Copied public contexts and receipts do not issue authority.
  Actual local font duplicates are reused by SHA; colliding foreign original IDs
  and changed local files are preserved. Crash/retry is convergent, not rollback.
- Nested downloadable font ZIP rejects traversal, duplicate paths, symlinks,
  excessive compression, missing licensing material and wrong reproduced bytes.
  Self-consistent unsigned hashes cannot make invalid TTF bytes a valid font.
- Native mixed Latin/CJK/Arabic glyph pixels are identical before/after closure
  recreation; fallback logs identify the actual bundled CJK/Arabic families.
- Factual source/final-spoken/publisher proof and font receipts coexist. Five
  initial synthetic editorial contract replies are explicit fixtures; replay
  makes zero editorial or media-generation calls and retains exact full voice.

Current test results (disjoint focused cases):

| Report | Result |
| --- | --- |
| `backend-final.xml` | 38 passed / 104.91 s |
| `additional-final.xml` | 3 passed / 19.55 s: changed source before completion, content deduplication, changed local bytes on retry |
| `factual-final.xml` | 1 passed / 13.55 s: real combined factual/font replay |
| `format-final.xml` | 1 passed / 7.04 s: self-consistent malformed font archive |
| `native-regression.xml` | 142 passed / 293.77 s |
| `browser-final.xml` | 1 passed / 23.2 s including runner startup; actual scenario 22.2 s |

The production frontend build passed. Independent read-only review by
`claims_finish` covered source/proof/nested ZIP/authority/promotion boundaries;
no confirmed blocking finding was reported in that scope. This was a code review,
not an independent repeat of the rendering/browser tests.

Initial evidence is retained: baseline refusal before source transport existed,
the first native replay, erroneous test keyword/status assumptions, refusal of
an identical font repeated in the effective creative snapshot, incomplete factual
fixture setup, and the first browser's wrong Russian section-label locator.
Production guards were preserved; a narrowly scoped original-ID allowance now
recognizes the same font inside the immutable effective profile. The factual
fixture uses normal creative resolution and episode reconciliation before export.

`browser/completed-font-story.zip` is the actual downloaded project. It contains
licensed fixture font bytes and exact native caches. `fresh-cache-only.mp4` was
fully decoded with audio; `animated-preview.mp4` was separately fully decoded.
`mixed-script-preview.png` and `font-gallery.png` show actual libass fallback.
`browser/report.json` records source/archive/mapping/media hashes, cache hits and
zero generator calls. Imported history is marked externally supplied and
unauthenticated, never new human approval or spending/publication permission.

Reproduction:

```sh
.venv/bin/python -m pytest -q tests/test_story_font_archives_v7.py
.venv/bin/python tests/support/font_story_archive_fixture.py --directory /tmp/new-font-fixture
npm --prefix frontend run build
```

Start one ordinary `python -m studio.api --data-dir <fixture>/source --port <A>`
and a second API with an empty data directory on port B. Do not start automatic
workers; the Playwright case runs the real native worker with all providers and
media generators forbidden. Set `FELINEMA_TEST_URL`,
`FELINEMA_TRANSFER_TARGET_URL`, `FELINEMA_TRANSFER_TARGET_DATA` and
`FELINEMA_FONT_BROWSER_FIXTURE`; run
`npx playwright test tests/story-font-archives-v7.spec.ts` from `frontend/`.

Remaining migration scope: courses, edited revision history, previous human C2.9
approvals, world-extraction approval lineage, other image/audio/world assets,
foreign model paths and changing the imported original font ID. Unsupported
cases refuse explicitly, retaining their source evidence and existing files.
