# Final factual text checkpoint

Scope: exact original/source/display/synthesis provenance and bounded acceptance,
not factual truth, expert review or verified live translation quality. No external
API or publication was performed. Editorial responses use explicitly synthetic
HTTP contracts; the media is real local eSpeak/FFmpeg, authored classroom content.
The source URL is an attribution fixture, not a fetched live article.

- `core-tests.xml`: 68 passed, source+final+writer contracts.
- `story-regression.xml`: 119 passed, Story/audio/pronunciation/languages/hooks/blocks.
- `full-media-tests.xml`: 15 passed after completed-replay proof validation, with
  actual MP4s, all narration/commentary PCM preserved, full AAC comparison and replay.
- `authority-tests.xml`: 10 passed / 5 deselected, targeted authority/quote checks.
- `chapter-order-tests.xml`: 1 passed / 15 deselected; measured subset cannot reorder/duplicate.
- `api-tests.xml`: 53 passed, claims/AutoTube including read-only lazy evidence.
- `browser-tests.xml`: 1 passed / 5.5s, actual API/Chromium source/display/synthesis report.
- Production build passed; existing bundle-size warning remains.
- Manual hook: 23 non-silent 0.5s output windows; minimum correlation 0.9999539422.
- Auto hook: 22 non-silent 0.5s output windows; minimum correlation 0.9999416621.
- Both whole narration tracks preserve all 479973 source PCM samples, including
  the final commentary. Source English and translated German audio remain separate.
- Each fixture has original ledger, final spoken proof, MP4 and JSON checksums.
  `translated-with-hook-full.wav` includes the complete hook and subsequent speech.
- Exactly four synthetic editorial requests (original pair + final pair), no
  extra requests during cache-only assembly. Rejection/stale evidence/current
  revocation/budget cap/changed words block media or completion as appropriate.

Reproduce:

```sh
PATH="/workspace/.system/bin:$PATH" \
FELINEMA_SPOKEN_EVIDENCE=docs/demo/v7/factual-spoken \
FELINEMA_SPOKEN_BROWSER_DATA=/tmp/felinema-spoken-browser \
.venv/bin/python -m pytest -q tests/test_factual_spoken_v7.py \
  tests/test_factual_claims_v7.py tests/test_writer_repair_v7.py
```

The optional browser seed is a blocked local episode in an isolated data directory;
its paid-operation permission is false. Start the real API against this directory,
then run `frontend/tests/factual-spoken-v7.spec.ts` with `FELINEMA_TEST_URL` set to it.
The browser loads evidence lazily from the actual API, not intercepted responses.

Initial failures are retained: fixtures needed supplied title/chapter translations
and expanded final-script hashes; metadata validation initially expected measured
chapter text in the renderer's raw description; a missing `subtitle_cues` semantic
binding was fixed; browser then found that status jobs omitted metadata entirely.
No failed verification was removed to declare success.

Remaining: live source and model quality; complete sensitive-topic classification
and specialized verifiers; actual long factual videos; visual/thumbnail claims;
restoring the separate publisher before bounded final review. The current factual
checkpoint explicitly omits late publisher generation/reservation, retains already
reviewed packaging, and blocks new words afterward. Requirement rows remain partial.
