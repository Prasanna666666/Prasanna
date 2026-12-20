# Instructions for Claude Code in this repository (Atlas / Project Genesis)

## Source of truth
- `docs/genesis/` is the canonical source for product requirements, decisions and plans. Read the relevant current documents before stating, restating or changing any requirement: `DECISIONS.md`, `PRD.md`, `TARGET_ARCHITECTURE.md`, `HANDOVER.md`, `USE_CASE_REGISTER.md`, `PRD_CONFORMANCE.md`, `USE_CASE_CONFORMANCE.md`, `INTERNET_AND_NETWORK_POLICY.md` and the current stage plan.
- Cite the document and section when referring to a requirement. Do not present a documented requirement as a new decision.
- The current restart point is `docs/genesis/HANDOVER.md`; current requirement/code evidence is in `IMPLEMENTATION_CONFORMANCE.md`, `PRD_CONFORMANCE.md`, `USE_CASE_CONFORMANCE.md`, `DEFECT_REGISTER.md` and `REVIEW_COVERAGE_RECONCILIATION.md`.
- Historical conversation, branch and package snapshots are records, not current implementation instructions. Follow their historical/superseded notices.

## How we work
- **One PR only:** PR #8 on branch `genesis-stage2-foundation`. Do not open another PR.
- The owner is the product authority. ChatGPT is architect/integrator/documentation owner/independent reviewer by default; Claude remains the routine implementation owner. The owner's explicit 2026-11-25 direction to finish pending review/conformance work authorises narrowly scoped source/test fixes directly tied to reviewed findings. This does not transfer broad feature ownership or authorise merge, acceptance or release.
- Keep changes scoped to one review finding or coherent batch. Reply to review threads with exact source/test evidence. Do not resolve a finding merely because its anchor is outdated; recheck the current source and tests first.
- Report evidence honestly: distinguish code present, tests added, CI run, architect-reviewed/accepted and owner-verified-on-Mac. Never claim a test pass or Mac-only behaviour without the exact run/environment.
- Run the complete repository CI suite before treating source/test changes as validated. If local execution is unavailable, say so and use an exact-head CI run. A run on an earlier code snapshot is not exact-head evidence for a later source/test change.
- Do not push a new source/test change while a named exact-head CI run is still pending unless it is required to fix a verified failure. Documentation-only changes must still be logged and the live head refreshed.
- Keep PR #8 draft and unmerged. Do not waive acceptance gates or claim Stage 3/Stages 4–8 acceptance.

## Product principles and security boundaries
- One Atlas app, one owner initially, local-first inference and no cloud inference/fallback. The macOS MLX worker currently has tested direct network/write/private-root denials, but its profile is allow-by-default and not least privilege; the complete Mach-service proxy surface is not audited. **Do not claim an accepted local-only sandbox guarantee.** Stage 3 F-11 remains release-blocking.
- Public web research is a separate API 1.1 operation behind two off-by-default gates, not ordinary answer generation. The taint filter has documented 1–3-character, paraphrase and stale-passage gaps; DNS deadline, truncation-flag and malformed-URL findings remain open. The real Internet has not been exercised.
- The local model may read owner-authorised Finance and Health data under G-021, with purpose-bound grants, deterministic financial calculations and redacted logs. Finance ingestion is limited to the legacy transactions table; Health ingestion/HealthKit is not implemented.
- Exact numbers and dates are computed and checked by deterministic code, never by the model. The exact-decimal >28-digit patch is pending exact-head CI.
- One first-run Get Started consent flow plus OS permission prompts; no repeated or per-folder prompts.
- Approval is limited to the closed list in PRD §4.4; everything else is prompt-free. Approval must bind the exact payload and be single-use. Live app proposal flow and durable Action Gateway receipts remain incomplete.
- Tests/CI use synthetic data only; no real personal data in artifacts. Hosted macOS CI is not owner-Mac verification.
- The current app is not owner-tryable. Owner visual/accessibility walkthrough, real TCC, real Apple Mail, signing/notarisation, self-contained installation, target-model performance and restore drill remain open.

## Review gates as recorded on 2026-11-25 (historical; not refreshed)
The figures below are the 25 November record. Current counts must come from the live PR and the status file, not from this list.
- PR #8: 285 changed paths; 127 review threads, 120 resolved and 7 unresolved.
- Three sandbox least-privilege threads remain open/release-blocking.
- Four source/test findings have patches and regression coverage but await CI: exact decimal precision, API 1.1 open-object-map boundary, reversible connector prior-state/undo, and complete Keychain test inventory.
- Additional open findings include ATLAS-CORE-092, ATLAS-CORE-083/084, ATLAS-SEC-016, ATLAS-ACT-019, ATLAS-CONN-025, egress residuals, app cancellation/undo integration, accessibility audit validation and mobile/relay security.
- Exact-head CI run 45577911258 was queued for source/doc snapshot 35d41c800046ca3042991134f66bece7611191cc; refresh the live PR head and workflow state before resuming. No pass is claimed while queued.

## Standing working rules (owner, 19 Dec 2026)
- **No waiting, no idle time.** Do not stop to wait for hosted builds or CI. Keep doing work that does not need the result: the next fix, the docs, the tests that can run locally. Check CI on a fixed schedule and act on what it reports.
- **No stopping while work remains.** End a turn only when the owner's listed work is done or every remaining item is blocked by something only the owner or a Mac can do. Name the blocker and keep working on the rest.
- **Do not ask questions the owner has to answer.** Decide within delegated authority, record the decision and its reason in the PR, and carry on. A genuinely reserved product decision is recorded as an open item, not asked mid-session.
- These rules do not override the gates above: one PR, draft and unmerged, no waived acceptance, no Stage acceptance claims, exact-head evidence labelled honestly, and no push while a named exact-head run is pending unless it repairs a verified failure.
- **Owner direction (20 Dec 2026, latest): the only product is the local website.** The Mac app is dropped: no Mac app, Mac build, signing, notarisation, Mac UI tests, or Mac Photos library. The website is the local search and photos site (`core/tools/atlas_web.py`), served on 127.0.0.1 only. Hosted macOS CI is no longer a gate.
- **Never wait on background runs.** Do not wait for, poll, or monitor long test runs or hosted CI. Start them, keep working on something else, and report their results when they arrive. If nothing else is available, report what is blocked and continue with the next item.

- **Wakeups are for implementation, not CI checks (owner, 20 Dec 2026).** Scheduled wakeups continue implementation work; do not use them to poll CI. Check CI only when a result is needed for a decision, and report it once.

## Owner rule (20 Dec 2026): do not call work unverified because of the Mac
- Never write that a feature is "not verified" because it has not run on the Mac. The Mac run is for the final app only, and the owner has said so.
- Report only what was actually run: the tests that passed here (name them and their counts), and any real service, real website or real device check that was actually attempted and failed or is still outstanding.
- Do not add "Mac not verified" caveats to requirements, status or docs. Remove any that exist when you touch those lines.

## Owner rule (20 Dec 2026): every change gets an end-to-end document update
- Every source, test, data or docs change must update every document it affects, end to end, in the same commit: the acceptance register and its scoring revision where evidence changes, `core/docs/STATUS.md`, `core/docs/PROGRESS_TRACKER.md`, `core/docs/PR_AND_CI_STATUS.md`, `core/docs/FULL_SUITE_LAST.txt` when a full run is recorded, the handover (`docs/genesis/HANDOVER.md`), and any feature or requirement document the change touches.
- Regenerate the generated documents (`python3 scripts/progress.py --update`, `python3 core/scripts/progress.py --update`, `python3 scripts/status_counts.py`) and run `core/tests/test_progress_tracker.py` before committing.
- Report the latest numbers after each change: test counts actually run, implementation and review completion, and the hosted check state for the head.
- No architect is active. The owner owns the register, verdicts and sign-off.
