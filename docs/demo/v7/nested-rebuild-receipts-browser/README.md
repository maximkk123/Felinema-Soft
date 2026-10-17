# Nested source rebuild — 17 October 2026

A real regression rejected Faceless before enqueue because the factual receipt
hook received the outer ProjectConfig. Both receipt guards now receive its
executed StoryConfig. The original source job/context remains intact.

- `../nested-rebuild-receipts-tests.xml`: 9 Python checks, 18.51s, including
  real Story/Faceless media rebuilds, original parent bindings, clamped paid
  permission/channel/episode, and either receipt guard refusing enqueue.
- `../nested-rebuild-factual-guard-tests.xml`: 1 actual sealed factual
  import/rebuild proof guard, 34.92s: copied public lineage, missing server
  receipt, or changed parent revision cannot authorize a child.
- `../nested-rebuild-receipts-browser-tests.xml`: 2 Chromium cases, 39.2s,
  using real API/worker on isolated port 8941. Scene cards survive reload;
  manual caption edit and 720p source rebuild complete.

`faceless.json` and `autotube.json` record source/result IDs, full native media
SHA, complete MP4 decode, matching spoken caption words, 2/2/2 cache hits, zero
API operations and unchanged AutoTube episode pointer. Both MP4s are 720×720,
3.5 seconds, local eSpeak plus procedural images/motion. The screenshots show
that actual UI state. Procedural lighthouse imagery does not prove a narrated
cat appears or establish artistic quality. No live model, OAuth mutation or
publication was used.

The optional test-only `FELINEMA_NESTED_EVIDENCE_DIR` keeps earlier evidence
unchanged. The implementation changes no receipt verification rules.
