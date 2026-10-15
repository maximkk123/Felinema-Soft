# Current local camera verification

Reproduce with `.venv/bin/python scripts/verify_camera.py` from the repository.

Fresh outputs: `zoom-in.mp4`, `zoom-out.mp4`, `pan-right.mp4`,
`camera-over-existing-ltx.mp4`, and `mixed.mp4`. The last two reuse an existing
repository LTX clip; they do not claim new I2V generation or new cloud access.
Every source file and SHA256 is recorded in `verification.json`.

The first/middle/end contact sheet was visually inspected: the lighthouse grows
with zoom-in, shrinks with zoom-out, and moves across the pan. Existing LTX object
motion remains visible beneath the independently applied camera. No provider
requests were issued. The source aspect ratio is preserved with explicit padding
where a different output shape is requested.

Six additional actual exports cover 1920×1080 at 24 fps, 1080×1920 at 30 fps,
1080×1080 at 60 fps, 3840×2160 at 24 fps, 2160×3840 at 30 fps, and 2160×2160 at 60 fps. Each is an eight-frame
probe, not a long-form render benchmark. All measured dimensions and durations
matched; peak child RSS was 578596 KiB (about 565 MiB) in this run.

`tests/test_camera.py` also measures object-width changes in encoded test frames
and different pan/custom trajectories. It checks safe auto behavior: without
protected-region evidence, the image remains static; protected regions outside
the proposed crop force a static safe composition.

`ui-profiles.png` is from the current Chromium persistence test. It verifies
profile/trajectory persistence and server validation, without launching paid
generation or publication. The screenshot alone does not prove rendering.
The latest browser run also used a persisted project policy of 2 requests/minute
and 1 concurrent request. It asserted that these actual local limits appeared
from the estimate API while an unknown tariff kept generation disabled. The
policy fixture initialized SQLite only and sent no provider request.

Not verified here: Windows, full-length 4K memory/throughput, live Gemini/OpenAI,
new I2V output, or artistic/business-content quality. See `docs/GEMINI_RU.md` for
the separate credential, price and network blockers.
