# ADR G-O12 · Mac distribution and updates

**Status** Proposed for owner decision. This draft records the packaging and lifecycle choices for review under G-O12. [Decision register](DECISIONS.md)

## Proposed distribution

Distribute `Atlas.app` directly as a ZIP with a stapled Developer ID notarisation ticket. Build and verify each supported architecture on macOS. The first target for release qualification is the owner's Apple Silicon Mac. Record the exact commit, architecture, minimum macOS version, archive SHA-256, compressed and installed sizes, signing identity, notarisation result and target-Mac verification. Keep the approved model files and their signed manifest as a separate installation so updating the app does not rewrite the model store. [Owner acceptance checklist](../../core/docs/OWNER_ACCEPTANCE_CHECKLIST.md)

The app starts and owns a single Core child. The bundle carries CPython, the API contracts and SQLCipher. Apple Silicon builds also carry the MLX runtime. The build checks native library references and macOS deployment versions. The hosted app job is configured to move the bundle, check encryption using its packaged database library, enrol one owner, check a fresh authenticated request after restart and run a public test model inside the worker. The inference worker remains behind the Core's existing policy and confinement. Qualifying the selected model and its isolation remains release work. [Mac build](../../app/README.md) · [Model runtime](../../core/docs/MODEL_RUNTIME.md)

Use the signing script to sign nested code and the outer app, submit a temporary archive, then staple the ticket to the app. It verifies the ticket and Gatekeeper assessment before creating the distribution ZIP from the stapled app. Qualify the hardened-runtime entitlements for each process and verify offline launch from the resulting download on a clean Mac. The development bundle uses ad-hoc signing. [Signing script](../../scripts/sign_and_notarize.sh)

## Proposed update boundary

Keep updates owner-initiated. Verify both the Developer ID signature of the app and an Ed25519-signed release manifest binding the archive digest, size, version and supported data schemas. Pin the release trust key in the signed installation and manage the model manifest key separately. The owner still needs to choose the distribution endpoint and key custody. [Updater](../../core/src/atlas_core/updater.py)

Before enabling one-click updates, connect archive verification to the actual Finder launch path and a health check of the new version. Take and verify a data backup before installation. Stage the new app beside the current one and retain a previous runnable version. Permit rollback only when the target version understands the current data schemas. Exercise a failed launch, interrupted installation, successful retry and explicit rollback on the target Mac. [Recovery boundary](../../core/docs/BRANCH_ROLLBACK_AND_RECOVERY.md)

## Compatibility evidence and remaining work

- The current updater refuses ZIP symlinks. The pinned CPython archive contains `python/bin/python3` pointing to `python3.13`. A ZIP fixture representing that internal link is rejected by `_safe_extract` with `unsafe_artefact`. Verify the actual signed distribution archive through the update flow before enabling it. An archive that preserves internal bundle links needs a reviewed extraction design and tests that protect the staging directory and signed app layout. [Packaging script](../../scripts/package_mac.sh) · [Updater](../../core/src/atlas_core/updater.py)
- The existing updater verifies manifest signatures, archive digests and schema compatibility. It switches version pointers under its own install root and accepts a health-check callback. The current native launcher starts the Core from the bundle that Finder launched. An end-to-end update needs to connect those two paths and prove that Finder launches the selected version after restart. [App launcher](../../app/Sources/AtlasApp/AtlasApp.swift) · [Updater tests](../../core/tests/test_updater.py)
- Release acceptance needs an approved distribution and trust-key decision, a signed and notarised bundle, selected signed model files, a production confinement verdict, and verification on the owner's Mac. [Final-stage gates](../../core/docs/STAGE3_ACCEPTANCE.md#final-stage-gates-carried-forward-mandatory-before-an-owner-tryable-release-none-passed)
