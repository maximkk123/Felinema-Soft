# Saved production pipeline: real UI → local video

`frontend/tests/story-pipelines-v7.spec.ts` uses Chromium, the real HTTP API,
SQLite-backed templates and the real worker. Responses are not invented.
One genuine preview response is delayed to verify that changing the chosen
profile discards the old response. No cloud generation, paid operation,
subscription or publication occurs.

The first scenario selects P7, reviews the proposal, applies it, compares
explicitly allowed candidates, saves two immutable template versions, applies
one version and returns to P7. Settings survive reload. It then clicks the actual
Story creation button and runs the local worker. A second project configuration
selects P8 and changes its explicit authored animation ID to `authored-middle`.
That block has an imported MP4; it remains `user_clip`, not AI-generated I2V.
The other two blocks use local camera motion. The imported clip itself was
rendered by the CPU camera fixture. It does not prove generated object motion.

`verification.json` records the saved job configurations, frozen selection
snapshots, scene cards, source hashes, provenance and full decode results.
`P7.mp4` and `P8.mp4` are actual 854×480, 24fps, approximately 7.83-second videos
with local eSpeak narration. Natural duration follows the complete provided
text. All audio/video streams decode, audio is non-silent and starts/ends align
within 1 ms. Audio naturalness and semantic pronunciation have not been reviewed.
The contact sheet was visually inspected: all three source images remain framed;
the imported middle clip appears in the expected block. This is a short local
execution test, not 4K/30-minute or live-provider quality acceptance.

The second browser scenario tests the finite cheapest proposal, explicit
acceptance of its saved snapshot, moving I2V selection between exactly two
scenes, and projections for 5/10/20/30 minutes with 20/30 scenes. Projections
create no jobs and leave the authored script unchanged. Unknown resources and
prices remain visible. A forecast does not prove long-video throughput.

Run against an isolated API with the same data directory used by the worker:

```bash
# At repository root, in another terminal:
XDG_CACHE_HOME=/workspace/.cache .venv/bin/python -m studio.api --data-dir /tmp/felinema-pipeline-ui --port 8903
# Build once, then from frontend/:
FELINEMA_TEST_URL=http://127.0.0.1:8903 FELINEMA_PIPELINE_DATA=/tmp/felinema-pipeline-ui npx playwright test tests/story-pipelines-v7.spec.ts
```

Input files are the checked local camera PNG/MP4 in
`docs/demo/v7/camera-composition`; no media download is needed.
