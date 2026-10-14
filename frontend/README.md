# Felinema desktop interface

React 19.2, TypeScript and Vite. The native desktop window and the local browser use the same production bundle and loopback API. Six independent workspaces retain their own unsaved configuration in local storage; saved projects, assets, job artifacts, channels, courses and billing data are persisted by the Python backend.

## Build and acceptance

```sh
npm ci
npm run build
FELINEMA_TEST_URL=http://127.0.0.1:8765 npm run test:e2e
```

Tests require a running Felinema API and worker. The browser suite imports a generated Unicode-named video, exports and seeks actual media, saves/restores projects, creates free narrated Story and AutoTube outputs, and exercises the new galleries, hook selection, channel course approval, calendar calculation and source-free Faceless path. All media generation in the suite is explicitly procedural/local; the suite never invokes paid AI services or publishes to YouTube.

Use a fresh disposable acceptance data directory for each full media run: the originality guard intentionally rejects a previously reserved identical Story plot. The channel fixture preserves existing stable channel IDs and restores configuration after its test, but creates retained test episode/course history and local custom presets.

On Linux, `/usr/bin/chromium` is used by default; set `FELINEMA_CHROMIUM` to change it. To record the suite with the installed FFmpeg:

```sh
FELINEMA_TEST_URL=http://127.0.0.1:8765 \
FELINEMA_EVIDENCE_DIR=/workspace/felinema-features-evidence \
node tests/capture-features.mjs
```

The recorder uses real browser interactions, retains the complete acceptance JSON, and produces H.264 / yuv420p / faststart `interface-test.mp4` only when every case passes. The recording has no audio track and includes visible context resets between independent tests.

## Main modules

- `Editor.tsx`, `FilmControls.tsx`: source-based editing, selection, batch controls, semantic indexing and native/AE settings.
- `Story.tsx`, `LanguageVoice.tsx`: shared standalone Story and generated Faceless forms; source image size, native animation resolution and final export quality are separate.
- `SubtitleGallery.tsx`, `ThumbnailGallery.tsx`, `HookControls.tsx`: actual backend-rendered previews and reusable style/hook controls.
- `AutoTube.tsx`, `ChannelWorkspace.tsx`: production tools and up to 100 independent local channel profiles, eight channel sections, explicit course approval and test runs that prohibit publication.
- `MonthlyBudget.tsx`, `AccountPlans.tsx`, `ProviderCatalog.tsx`: calendar-based what-if calculation, shared subscription/credit/model quotas across selected channels, versioned estimate save/load and explicit application to one channel.
- `NetworkPanel.tsx`, `ChannelOnboarding.tsx`: network profile assignment and local branding preparation with the separate official YouTube creation/OAuth steps.

A local profile is not proof that a real YouTube channel exists. CPU LTX is explicitly experimental. Export at 4K can upscale lower-resolution source animation; the interface displays both settings. API rates marked unverified are not presented as guaranteed charges. Account terms and prepaid balances are entered by the user; the form does not buy subscriptions or query account balances. Each channel currently edits one production format in the calculator. `BrandingControls.tsx` exposes the renderer’s text, colors, font, position, opacity and timeline interval; it does not claim support for an arbitrary uploaded overlay logo. Story hook API voices inherit the selected Story TTS provider/model.

The additive API reconciliation panel has a focused rendering contract check using explicit amount/null fixtures (no account spending):

```sh
FELINEMA_TEST_URL=http://127.0.0.1:8765 node tests/check-budget-reconciliation.mjs
```

Targeted follow-up persistence checks (no generation, paid requests or publication):

```sh
FELINEMA_TEST_URL=http://127.0.0.1:8765 npm run test:e2e -- tests/advanced-settings.spec.ts
```

These two tests use the real server validators and durable project/scenario storage. They cover two-channel shared quota accounting, immutable save/reload, annual-vs-monthly and credit-vs-unit validation, explicit single-channel application, hook voice parameters and Story branding save/reload. Use a disposable test data directory.
