# Release integration recheck

`frontend/tests/features.spec.ts -g '100 channel|local voice'`: **2 passed, 33.3 s**, real Chromium against local API and shared render worker. Report: `../features-release-integration.xml`.

The prior 100-profile scenario inherited `editorial_review.enabled=true` from another fixture. The recorded quote contained only one paid stage: `autotube_research_search`, Tavily, $0.05. Keeping the test button disabled without consent was correct. The local scenario now explicitly sets local production, no editorial review or API roles, checks a zero quote and absence of paid consent, and restores the original workspace configuration afterward. It still verifies 100 isolated local profiles, versioned course approval, calendar calculation, selection of 12 profiles, a real completed worker episode and browser playback. This does not assert 100 live OAuth connections.

The voice/thumbnail scenario now chooses the existing noir composition among six concepts. It retains real local audio, template-response race protection and persisted thumbnail text. It additionally checks the actual PNG MIME type, SHA256, 2560×1440 browser decode, avatar/banner asset binding and the same saved banner after reload. Original channel setup/configuration are restored in `finally`. The proxy form check remains; no proxy credential or external account is created.

Prior failing traces and screenshots remain in `/tmp/felinema-release-playwright-general-fixes/`; earlier JUnit reports were not replaced by this separate report. Saved screenshots here show the successful local checks. No live API generation, OAuth mutation or publication was performed.
