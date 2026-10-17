# Accepted factual words in the actual publication payload

This checkpoint follows `a16ebe1`. An independent review found that `hashtags`
never reached YouTube's snippet, and that full source disclosure or chapter text
could exceed the description limit after media was already generated.

The implementation checks a conservative 5000 UTF-8 byte envelope before final
review/TTS: accepted body, complete source disclosure, accepted hashtags and all
possible chapter labels. It reserves timestamp space without inventing timing.
Factual metadata assembly never silently truncates accepted text. The exact
`#token` footer goes into `snippet.description`; `publication_metadata` binds all
export fields to the accepted final input/review SHA. Upload revalidates before
credentials/HTTP and freezes the full snippet in its existing journal.

Evidence:

- `regression.xml`: 117 passed / 47.1s (factual, publisher, AutoTube, publishing,
  readback). `ownership.xml`: 5 passed / 10.6s after the additional missing-proof
  guard; these groups overlap.
- `final.mp4`: actual local eSpeak/FFmpeg output from the complete translated
  narration/commentary/manual-hook scenario. Five synthetic editorial HTTP
  contracts are declared fixtures, not live factual/translation certification.
- `actual-localhost-payload.json`: the entire received JSON body of a real HTTP
  socket request. A transport maps only the adapter's expected Google host to a
  local test server; its real resolver permits only `127.0.0.1`. No external upload,
  user OAuth or paid provider is invoked.
- `metadata.json` includes original/final provenance and the exact publication
  fields. The server receives all video bytes without changes; full snippet
  readback equals the bound fields. SHA and requests are in `verification.json`.
- Changed description/tag/language, lost final proof, oversized UTF-8 description
  and oversized tags are rejected with zero additional requests. Retry performs
  readback only, with one session POST across both attempts.
- Existing finalized metadata can receive a deterministic format upgrade after
  exact proof validation, without publisher/thumbnail/review calls. A started
  upload journal prevents that upgrade; corrupted words/language are rejected.

Retained initial failures are diagnostic evidence: `initial-chapters.xml` has
75 passed / 2 failed because the first formatter added a raw single Story chapter;
the measured metadata assembler now owns chapter inclusion. `initial-localhost.xml`
has 47 passed / 1 failed because the editorial fixture's DNS monkeypatch also
replaced loopback resolution (connection refused before HTTP). The socket phase
now restores the actual resolver with an explicit loopback-only host assertion.

Reproduce from the repository with installed native FFmpeg and eSpeak:

```sh
PATH="/workspace/.system/bin:$PATH" \
FELINEMA_PUBLICATION_EVIDENCE=docs/demo/v7/factual-publication \
.venv/bin/python -m pytest -q tests/test_factual_publication_v7.py \
  tests/test_factual_spoken_v7.py tests/test_factual_publisher_v7.py \
  tests/test_factual_claims_v7.py tests/test_autotube.py \
  tests/test_publisher_readback_v7.py tests/test_publishing.py
```

No original/final proof schema or accepted input was rewritten. The project
requirements remain partial: live semantic factual quality, complete claim
coverage, sensitive routing, visual/thumbnail claims and long-form acceptance
remain separate work. This checkpoint is not a native Windows or live YouTube
acceptance result.
