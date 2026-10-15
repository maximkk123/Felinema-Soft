# Local multilingual Story verification

Four complete local fixtures were produced from two explicitly supplied story
blocks each. The input text, narration, captions and metadata are stored beside
each MP4. No external API request, publication or neural I2V generation occurred.

| Content language | Installed voice | Measured video | Actual libass fallback |
| --- | --- | --- | --- |
| Russian | `ru` | 5.458 s | DejaVu Sans Bold |
| English US | `en-us` | 6.958 s | DejaVu Sans Bold |
| Arabic | `ar` | 9.917 s | Noto Sans Arabic Bold |
| Chinese Simplified | `cmn` | 9.958 s | Noto Sans CJK SC Bold |

All outputs are 1280×720 at 24 fps. Every video and audio stream was decoded to
completion. The original narration text survived in the subtitle cues; both
blocks were retained. PCM measurement confirms non-silent generated audio. Font
character maps cover the actual text, and separate real libass logs record the
fonts selected by the renderer. The selected language is content configuration,
independent of the Russian application UI.

The original contact sheet exposed undersized Arabic/CJK automatic fallback.
`studio/subtitles.py` now compensates for the fallback font's ascent/descent
metrics; explicitly selected or imported fonts retain their chosen size. All four
fixtures were rendered again in a separate output directory using the existing
two audio, image and motion cache entries per language. No completed old video
was reused. Their current contact sheet was visually inspected: connected Arabic
glyphs and CJK render at a readable scale without missing-character boxes.

The original `before-font-contact.jpg` and `before-font-measurements.json` remain
available. Bright-pixel heights in the two full-resolution caption bands changed
from 13/16 to 27/30 px for Arabic and 18/18 to 23/23 px for Chinese; Russian
23/22 and English 23/23 px stayed unchanged. This threshold measurement shows the
specific improvement, not identical perceived typography for every script or
font. Current pixel probes, font scales and full-resolution scene JPEGs are in
`verification.json` and each language directory. Seven separate real libass
pixel tests in `tests/test_subtitle_script_size.py` also cover Hebrew and Hindi.

Audio has **not been listened to or reviewed by native speakers**. Neither PCM
energy nor successful decoding establishes pronunciation or naturalness. These
procedural illustrations are technical fixtures, not proof of arbitrary-niche
story quality, translation quality, factual accuracy, or neural animation.

Reproduce:

```bash
XDG_CACHE_HOME=/workspace/.cache .venv/bin/python scripts/verify_multilingual_story.py
```

The current font correction rerender used `--render-revision font-fallback-v2`.
Use a new revision name to render again with the same media cache after a
renderer change. Existing completed output is restored and decoded by default.

The script checks installed voices before any Story preflight. A discovered bug
was fixed in `studio/languages.py`: the voice catalogue now finds the managed or
bundled eSpeak engine even when it is absent from PATH, matching the Story renderer.
`tests/test_multilingual_story_v7.py` covers discovery, explicit override priority,
installed voice compatibility and refusal to silently switch the primary language.
The targeted suite with provider features passed 35 tests on this environment.
