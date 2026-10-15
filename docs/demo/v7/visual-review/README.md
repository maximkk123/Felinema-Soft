# Changed narration and retained visual sources

This evidence covers C.2.9 for existing authored blocks and source-job editing.
It implements a **human** suitability decision. No semantic AI evaluator,
provider request, extra paid operation or automatic quality claim is involved.

Scene cards capture immutable source proof under
`cache/story/visual-review-sources`. It binds the source job and block to the
original narration context, generation inputs and actual image/clip SHA256.
The context includes provided spoken translation and commentary for that block.
New `blocks.json` files bind an immutable, SHA-checked Story configuration
snapshot. A failed resume cannot make a newer draft the context of old frames.
For older edited jobs, the first hash-checked history archive containing the
same `blocks.json` supplies the source context. Missing or corrupt provenance
blocks confirmation explicitly. The generic cloud model name is ignored for
local images; imported sources are compared by actual bytes, not asset IDs.
Changing output dimensions, camera path, timing, caption style or the voice's
locale within the same language does not require a new visual decision.
Whitespace normalization alone does not declare a semantic change.

When text/context changes while the same image or clip is retained, preflight
and the worker reject execution **before preparation, TTS or generation**.
The editor shows the saved files and asks the user to confirm their suitability
or change the source/prompt. Confirmation creates a durable, hash-bound local
record. It never changes `paid_generation_approved` or a budget. A later text
change invalidates the old confirmation. A delayed response cannot confirm a
newer draft. Same-job draft/rebuild endpoints restore the known source binding
if a client removes or substitutes it.

New generation inputs or an explicitly selected different source are recorded
as new, unreviewed materials. A motion-only change cannot waive review of an
unchanged image; changing a prompt cannot waive review of an imported image.
At export, actual source hashes are compared again: a confirmation never
transfers to different output source bytes. `semantic_ai_verified` remains false.
If new generation settings return the old files, the saved report and cards
show `retained_material_unreviewed`; different files never inherit a declaration
for the old hashes. Existing older proof recipes require a new source capture.

`verification.json` and `reviewed-output.mp4` are from a real Chromium → HTTP →
worker scenario. The initial video used a checked local red rectangle and an
imported camera-motion clip. Editing narration was rejected with no new job.
After explicit review, the new video fully decoded, reused exact image/clip
hashes, replaced only the changed block's voice and retained the other voice.
The imported clip is a CPU camera fixture, not neural object motion. The
screenshot records the actual review UI. `reviewed-frame.png` was extracted
from the final MP4 and inspected: the red rectangle and new English caption are
visible. Audio naturalness has not been reviewed.

Validation artifacts:

- `tests.xml`: 11 local unit/HTTP tests including corrupt/missing source,
  symlink, block mismatch, forged receipt without a durable declaration,
  commentary/translation context and unchanged delivery/cache identity.
- `editor-tests.xml`: 34 combined review/editor/rebuild and actual Story tests.
- `source-boundary-tests.xml`: 7 checks covering legacy original/early-failed
  resume, missing/corrupt history, immutable config SHA and path confinement.
  These overlap the combined scope and are not added to its count.
- `browser.xml`: actual review scenario, including delayed real response.
- `final-browser.xml`: final actual review scenario passed; the scene-editor
  test was skipped because its separate data variable was missing.
- `scene-editor-browser.xml`: the skipped existing scene-editor scenario was
  then run with its explicit data variable, independently of the review test.
- Core Story guard test additionally forbids image/motion generators and
  verifies that approved reuse retains both blocks' media caches.

Reproduce against an isolated API, built frontend and matching worker directory:

```bash
XDG_CACHE_HOME=/workspace/.cache .venv/bin/python -m studio.api --data-dir /tmp/felinema-review --port 8903
# In frontend/:
FELINEMA_TEST_URL=http://127.0.0.1:8903 FELINEMA_VISUAL_REVIEW_DATA=/tmp/felinema-review npx playwright test tests/story-visual-review-v7.spec.ts --output=/tmp/felinema-review-browser
```

Limits: a fresh config without source proof is unreviewed, not retrospectively
matched to another job. Raw whole-script mode without authored boundaries does
not infer historical image pairing. A config copied to another workspace needs
its source proof and files for a retained-source confirmation; missing proof
fails explicitly. Newly generated automatic translations still require separate
semantic review. These limits and a user's manual declaration do not establish
universal semantic accuracy, artistic quality or native-language pronunciation.
