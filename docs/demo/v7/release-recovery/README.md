# Immutable v0.9.2 source recovery

The original source job `39077197940`, attempt 1, reported 1278 tests, 2 skips,
zero failures and publication failure. Its tag is still bound to
`dbd4ae1340d77613c17225e2f4ffa805ed0facb1`. The original publication failure has
not yet been diagnosed. A clean local test or an upload command is not proof
of an actual GitHub release.

The separate `release-recovery.yml` workflow runs only on its explicitly named
`codex/release-recovery-v092` branch or manual dispatch. It reads authenticated
GitHub Actions metadata for this exact original run and stores only finite
step/failure categories on `codex/release-receipts`; raw logs, environment,
arbitrary step names and subprocess arguments are not committed.

The checked-artifact job downloads `release-source-39077197940` from that run
and checks out the exact original source commit. It does not build new bytes.
It validates all manifest assets, the original JUnit SHA, passed source job,
clean original checkout and current remote tag. A source manifest copied from
another checkout, a changed report, unknown permission or a moved tag refuses
before publication.

The initial `.github/release-recovery-v092.json` selection was `inspect`. The resulting
`v0.9.2/recovery-artifact-<run>-<attempt>.json` receipt reports the actual checked
manifest SHA. Only a subsequent explicitly committed request with `mode=retry`
and that exact `approved_manifest_sha256` can resume publication. Inspection
and every original evidence check run again before that retry. Existing assets
must match byte-for-byte; they are never overwritten. No tag is created or moved.

Actual inspection run `39078877519` succeeded. After independent root review and
the user's Release instruction, the exact manifest
`f72550470cf771e976d4894026a3cf5a2f978d1c2109c029c638af72ca2e7ef1` was selected
in a separate commit. Actual recovery run `39079205146` confirmed successful
publication with final same-ID/visible/asset/tag readback. Both actual receipts
are preserved beside this document. The tracked request is reset to `inspect`
so later pushes cannot repeat publication incidentally. Root owns activation.

After upload, the publisher confirms the same release ID is visible as a
prerelease, rereads all expected assets with exact size/digest/state, and checks
the remote tag again. Failure leaves an incomplete result and a bounded error
receipt; it does not claim success. Windows packages are outside this source
recovery workflow and retain their separate runtime acceptance requirements.

Local evidence: `retry-tests.xml` (59 passing), `independent-review.xml`
(43 passing, overlapping subset). Tests use real local Git and artifact bytes
with a recording GitHub transport. Actual source publication is instead evidenced
by `actual-publication-39079205146.json` and the linked GitHub Actions run.
