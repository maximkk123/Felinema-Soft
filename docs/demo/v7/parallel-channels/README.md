# Two real local channels: concurrency, cancellation and restart

`scripts/verify_parallel_channels.py` starts the actual HTTP API and independent
worker processes against a new isolated data directory. It saves two manual
channel profiles, starts both through the AutoTube test endpoint and measures the
finished output. It uses installed eSpeak and procedural animation; no rendering
or enqueue functions are mocked.
The two jobs run concurrently inside one worker's pool. A second worker process
is started only after the first has stopped, preserving the single-owner lock.

| Channel | Output | Captions | Measured duration |
| --- | --- | --- | --- |
| `ru-landscape` | Russian, 1280×720, 24 fps | Yellow, bottom | 10.625 s |
| `en-portrait` | English US, 1080×1920, 24 fps | Cyan, top | 25.417 s |

The recorded sequence passed:

1. Both jobs were observed in `running` at the same time.
2. The Russian channel's future name and subtitle color were changed while the
   jobs were running. Its queued job retained the original profile; the English
   channel profile remained byte-for-byte equivalent after serialization.
3. The Russian job was cancelled during rendering while the English job was
   still running. The English job completed successfully.
4. Both API and worker processes were stopped and restarted. The edited future
   profile survived, while both frozen job configurations remained unchanged.
5. Retrying the cancelled AutoTube episode resumed the **same job ID**. Its two
   audio blocks, one image and one motion clip came from the existing cache.
6. Both MP4s decoded completely with audio, correct dimensions and separate
   captions. The completed English MP4's SHA-256 did not change during the Russian
   retry. Exactly two jobs remained; no duplicate was enqueued.

`events.json`, frozen episode snapshots, before/after profiles, job records,
process logs and `verification.json` provide the checks. The contact sheet was
visually inspected: the two orientations, caption colors and positions remain
distinct. Both complete MP4s are stored in their channel directories.

The fixture uses two supplied scripts and no API budget. It does not prove paid
budget competition, automatic niche quality, translated subtitle timing, OAuth,
publication or Windows behavior. Audio pronunciation was not audited by native
speakers. Both episodes retained permanent `publish_policy=never`; the automatic
scheduler remained off.

Reproduce from the repository:

```bash
XDG_CACHE_HOME=/workspace/.cache .venv/bin/python scripts/verify_parallel_channels.py
```

The script creates a new temporary data directory on every run and stops only its
own processes. It preserves that directory for checkpoint inspection. The current
run's path is recorded in `verification.json`.
