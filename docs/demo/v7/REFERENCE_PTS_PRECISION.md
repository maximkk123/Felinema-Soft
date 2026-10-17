# Exact reference timestamps across FFmpeg versions

The Ubuntu 24.04 / FFmpeg 6.1.1 reproduction exposed two real timestamp failures:
`showinfo` prints `pts_time` with limited significant digits. For example, the
source frame at 65/24 seconds was reported as 2.70833. This changed measured
reference evidence even though the decoded PNG was the correct source frame.

The analyzer now reads integer PTS and the input rational time base from the
same showinfo filter instance. It rejects missing/invalid clocks instead of
guessing precision. Scene-change timestamps use the same path. Analysis identity
is version 3, so new analysis does not silently reuse rounded version 2 results;
existing immutable approved profiles remain readable.

Verification: all 24 reference/precision tests passed on the local FFmpeg 7 runtime
(16.29 s) and Ubuntu 24.04 with FFmpeg 6.1.1 (15.98 s). These include actual CFR,
VFR, nonzero source-clock, rotation/SAR, scene cuts, cache integrity, full Story
narration and cache-only rebuild. Regression cases also cover long timestamps,
negative PTS, filter reconfiguration and unknown clocks. Existing precision
assertions were not relaxed. JUnit reports are adjacent to this document.

This verifies timestamp handling and local media behavior, not live semantic
model interpretation, full-film editorial quality or paid-provider acceptance.
