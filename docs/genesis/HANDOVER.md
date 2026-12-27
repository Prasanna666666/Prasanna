# Atlas — current handover

> **Historical record (21 Dec 2026):** the requirement and defect IDs in this document (MAC-, S3-, STAGE-3, PRD-2-, NEW-, SEC-0nn, DOC-0nn) belong to the acceptance and defect registers that were deleted. They are kept as a record and are not current requirements. Current status: `docs/REQUIREMENTS.md`.

> **Current review status: [CLOSURE_REGISTER.md](CLOSURE_REGISTER.md). This handover and the older GPT handover are dated evidence only.**

> **Owner decision (21 Dec 2026):** this is a dated record. Current status is in `docs/REQUIREMENTS.md`; the live PR is #8. Entries below the first section keep their dates and head SHAs as history, not as current state (audit A-28).

- **Current local checkpoint:** 2026-12-20
- **Historical PR snapshot below:** 2026-11-25
- **Repository:** `Prasanna666666/Prasanna`
- **Working branch:** `genesis-stage2-foundation`
- **Shared review vehicle:** [PR #8](https://github.com/Prasanna666666/Prasanna/pull/8)
- **Current status:** local candidate under verification; no final PR pass or verified Mac download
- **Branch head:** the November snapshot below is historical; confirm the exact revision only when the final PR verification is authorized
- **PR state:** open, draft, unmerged. This handover does not accept a stage or authorise release.

## Current state (2026-12-20, cleanup)

- The Docker/Ollama folders (`atlas/`, `library/`, `finance/`, `images/`), the root `up.sh` (not in repo since 20 Dec 2026)/`update.sh` (not in repo since 20 Dec 2026)/`down.sh` (not in repo since 20 Dec 2026) and their tests are removed. Historical reports for them are in `docs/legacy/`. The earlier Mac app was removed on 20 Dec 2026; on 24 Dec 2026 the owner restored native Mac, iPhone and iPad clients and the home Mac Core in scope as source candidates, not compiled or run in this repository. Status: [README.md](../../README.md) and [DECISIONS.md](DECISIONS.md) (status line at the top).
- The product is the finalized feature set in `docs/REQUIREMENTS.md` (the single source of truth for requirements and counts), not only the local website.
- Requirement counts, the code map and the Stage 3 and 4–8 document test names are checked by tests; `docs/REQUIREMENTS.md` `--verify` ran the Built rows' evidence on this tree: 730 passed, 1 skipped (20 Dec 2026).
- Hosted CI for the latest head has not been checked in this session.

## Candidate note (2026-12-19; local implementation first)

The specification baseline is consolidated in [Decisions §1A](DECISIONS.md#1a-stage-0-baseline-resolved-product-decisions-and-later-gates). This does not certify the local candidate, waive any later owner decision, establish a new PR head, or authorize release. The repo/CI facts dated 2026-11-25 below are historical. The local candidate's exact test receipt and the published PR status must be reported separately. Do not copy a historical branch or run status into a current release report.

Use the [current candidate checkpoint](../../core/docs/CURRENT_SOFTWARE_HANDOFF_SCOPE.md#current-candidate-checkpoint-19-december-2026)
for what the local work actually proves. Finish local implementation and
checks, freeze the candidate, then verify PR #8 once on that exact commit
before the separate release verification. Do not count unrun checks as
passing or substitute the legacy Docker stack for the current design. The
owner excluded all failing Apple-only work from the local milestone, including
packaged reader and model startup, device-only checks and installer verification.
The owner’s Mac is not used. Deferred release evidence is still tracked separately.

## Start here

1. [Genesis documentation index](README.md) — canonical reading order and source-of-truth rules.
2. [PRD](PRD.md) — product promise and owner-approved behaviour.
3. [UI/UX specification](UI_UX_SPECIFICATION.md) — canonical everyday experience and interaction design.
4. [Target architecture](TARGET_ARCHITECTURE.md) — system boundaries and sole delivery roadmap (§11).
5. [Use-case register](USE_CASE_REGISTER.md) — scenarios and integration capability expectations.
6. Requirement status: [`docs/REQUIREMENTS.md`](../REQUIREMENTS.md), the one source of truth.
10. [Delivery protocol](DELIVERY_PROTOCOL.md) — roles, change control and acceptance rules.

## Product baseline

Atlas is one local-first personal AI operating system: a personal smart intranet and intelligent chief of staff, not a collection of separate mini-apps. The everyday experience must remain calm, uncluttered and useful to a regular user. The persistent primary navigation is **Home, Ask Atlas, Explore and Library**; specialist capabilities open contextually rather than each becoming a permanent top-level section. Settings is a restrained utility surface.

The Mac app was dropped on 20 Dec 2026 (owner direction). On 24 Dec 2026 the owner restored native Mac, iPhone and iPad clients and the home Mac Core in scope (PRD-3-02 to PRD-3-05; see [DECISIONS.md](DECISIONS.md), status line at the top). Those native sources are not compiled or run in this repository. The local website on 127.0.0.1 is a development and alternate surface, and the product is the feature set in `docs/REQUIREMENTS.md`. Android is out of scope. Personal-data processing and inference remain owner-controlled and local; public Internet research is a separate, explicitly governed egress path and must not be confused with cloud inference. No silent cloud inference or fallback.

Atlas should unify conversation, voice, dashboard, notifications, connected knowledge, contextual Spaces, personal memory, domain capabilities, app/service integrations, automation and action history. It may research, monitor authorised sources, prepare work and execute permitted reversible actions. Approval remains limited to the exhaustive categories in PRD §4.4. Do not add generic approval prompts for routine reading, analysis, drafting or reversible local work.

Home management is a first-class capability: device state, energy and usage tracking, heating schedules, environmental readings and permitted automation. Clearly distinguish measured data from estimates and show source coverage. Personal finance/investment, health, travel, sport/statistics, news/discovery, work/projects and other domains are integrated capabilities, not separate applications.

## Evidence and stage status

The following status distinctions are mandatory:

- **Code present** means files exist in the repository. It does not prove the feature works end-to-end.
- **Tested** means named tests ran and passed at an identified commit/environment.
- **Reviewed/accepted** means the stated scope was independently reviewed and explicitly accepted at an exact commit.
- **Owner-verified** means exercised on the owner's target machine/accounts/data with owner confirmation.
- **Release-ready** requires all applicable platform, security, installation, operational and owner gates.

### Historical repository / PR facts (25 November 2026)

- PR #8 is the only open shared PR found in the current working context; it is draft and unmerged.
- Its observed head at the latest check before this handover update is `2d40ecf5bed5efee16761c7b973ad058e70d1dec`. The PR reports 285 changed paths. The branch includes macOS app sources, Core, iOS client sources, tests, contracts and canonical documentation.
- Stage 2 Core was accepted for its reviewed scope at the earlier exact head `58210223398a5715b618d1163397104efd358d49`; the PR description records 22/22 CI checks at that head. This does not automatically accept later changes or the current head.
- WP3.1 API 1.1 contract/specification was accepted for its exact scope at `800d13743f6cf4ce0ab87b4b8e098d441e459a56`; the API 1.1 contract was subsequently implemented and is served additively by WP3.4 (the 1.0 contract remains frozen). See `core/docs/CONTRACT_1_1.md`.
- WP3.2 document-only vertical path was accepted for its exact scope at `ad6e59bcb6fb5d6124ac56ea419f8330dc913e4c`. Its accepted scope and limitations remain as recorded in `core/docs/WP3_2_DOCUMENTS.md`.
- The current criterion-level matrix in `core/docs/STAGE3_ACCEPTANCE.md` records criteria 2, 7 and 8 as PARTIAL with open findings. Stage 3 itself is **not accepted**. The separate final-stage gates F-4, F-11, F-12 and F-13 remain unmet, unwaived and release-blocking. Use the acceptance matrix, not broad summary wording in older handover snapshots, for criterion status.
- Stage 4–8 code/documentation work is present on this same branch by owner direction, but it is not accepted. Presence on the branch must not be described as completed, released or owner-verified functionality; see `core/docs/STAGES_4_TO_8.md`.
- Exact source/test snapshot CI run `45577911258` is queued for `35d41c800046ca3042991134f66bece7611191cc` (16 jobs); all jobs remained queued at last check. Later commits are documentation-only. No pass is claimed until the run completes; refresh the live head before resuming.
- General-purpose browser/app automation is documented as a Stage 6 target architecture, not a Stage 3 completion claim. Playwright is a recommendation, not an adopted runtime dependency; OpenClaw is not adopted.

### Explicitly unaccepted / unverified

At minimum, the PR's own delivery statement of 25 Nov 2026 identified these outstanding items. The Mac app and its Mac-only items (Developer ID signing and notarisation, self-contained install, real TCC prompts, the Mail store on a Mac, target-Mac Keychain and LOCAL_PEERCRED checks) were dropped with the Mac app on 20 Dec 2026, so they are no longer release gates. The remaining items still apply: selected production model injection and evaluation; target-Mac performance/resource measurements; real owner-machine sandbox and real-Internet egress exercise plus owner decision to enable public search; human UI/accessibility walkthrough; real TCC prompts and Mail store; Developer ID signing/notarisation; self-contained install; and target-Mac Keychain/LOCAL_PEERCRED and lifecycle/recovery verification. Do not convert these into completed claims without new exact evidence.

The existence of iOS source files does not prove secure worldwide access, offline sync or release readiness. The existence of automation modules does not prove broad real-world app coverage or safe end-to-end execution.

## Historical next work at the 2026-11-25 review

1. **CI validation:** check run `45574340059` for code/test snapshot `5284191f013ff5f9b29a35ff237d19ead7e51ad3`; then require a new completed run for the latest PR head. Fix any failures and keep the exact run/commit in this handover.
2. **Remaining review threads:** 7 of 127 remain unresolved: three sandbox least-privilege/security residuals (release-blocking) and four code/test patches awaiting CI (exact arithmetic, API 1.1 open-map boundary, connector reversible-action compensation, full Keychain test inventory). Current review snapshot: 120 resolved, 7 unresolved; 6 unresolved anchors are outdated and 1 is current.
3. **Full conformance trace:** the canonical docs and known cross-document contradictions are substantially reconciled, but a certified row-by-row trace of every PRD requirement, all use cases, integrations, screens and all 283 changed paths is not complete. Continue from `IMPLEMENTATION_CONFORMANCE.md` (not in repo since 20 Dec 2026); do not infer coverage from file presence or old path counts.
4. **Outstanding implementation findings:** ATLAS-CORE-092, ATLAS-CORE-083/084, browser worker isolation, Action Gateway durability, egress residuals, currency precision, app cancellation/undo and accessibility patches pending CI, plus mobile/relay findings still need exact-head dispositions. See `DEFECT_REGISTER.md`.
5. Keep Stage 3 NOT ACCEPTED and Stages 4–8 not accepted. Do not merge, close the PR, waive release gates or claim owner acceptance without explicit authority.

## Change-control rules

- `TARGET_ARCHITECTURE.md` §11 is the sole delivery roadmap.
- `PRD.md` is the product/behaviour authority; `UI_UX_SPECIFICATION.md` is the visual and interaction authority; `DECISIONS.md` records owner decisions; `DELIVERY_PROTOCOL.md` governs collaboration and acceptance.
- `USE_CASE_REGISTER.md` owns scenario and integration coverage. Other documents link to it rather than maintaining competing inventories.
- `core/docs/*` records implementation contracts, technical design, tests and stage evidence. It must not silently redefine product intent.
- When code and a target document differ, record the exact difference and classify it. Do not silently weaken the product requirement to fit existing code.
- Preserve historical review evidence, decisions, commit references and user data. Correct current summaries without rewriting history.
- Every material claim includes a path, exact commit, test/evidence and limitations. If evidence is absent, say **unverified**.


## Documentation-only reconciliation commit set — 2026-11-25

The following documentation-only commits were made after the code/evidence snapshot `83eec5378fff9f26f435492104c4efa2b30d18ca`: handover reconciliation `80206365b98c850940965ce01ab2b7eaebdd3238`; canonical Genesis index `f449d9a276e811fd54c0b11b43164ab6c8691b35`; root documentation index `ce6291da2ef1538e20bc69afc1480059da91d5b2`; implementation-conformance audit framework `225b6e9d3e5e332682f45d7866b75468cb3fce9f`; PRD metadata correction `6b8e2f2fc9539dda0aa8857908164f017ee92c79`; UI/UX implementation-status and handoff correction `05d4dd535d88b8f4556689a27512f9b8444c7da3`; review-coverage live snapshot `23fee7b5f7d04898e193926fbb05a62856fd7bf9`. The captured checkpoint `80dbd8584201aafce3697f28e3ec35fb6d5f42af` was followed by further documentation-only updates; refresh the live branch head before resuming. No application source or tests were changed by this cleanup.

## Final documentation-only reconciliation checkpoint — 2026-11-25

Additional corrections after the initial index/UX pass: `PROGRAMME_AUDIT.md` and `STAGE3_HANDOVER.md` are explicitly identified as historical work-package records; `OWNER_ACCEPTANCE_CHECKLIST.md` no longer presents 2026-11-24 path counts as current; `BRANCH_HISTORY_RECONCILIATION.md` records that Stage 4–8 work was subsequently rebased onto PR #8. Latest documentation-only head: `c3679dc914e31a1f0fda7c709b45ae0119aa9096`. The latest live review snapshot is in `REVIEW_COVERAGE_RECONCILIATION.md` (not in repo since 20 Dec 2026).

The later technical-document cleanup commits were: `f8c3550faef58b34074f0c7d514b457ca8e43997` (programme audit historical status), `43fc99f6492ea58911ebba49d239ae6ce845447b` (Stage 3 handover), `a3ab530dd8229498901caa825eb844679048190a` (owner checklist), `c3679dc914e31a1f0fda7c709b45ae0119aa9096` (branch-history reconciliation), `1a35610a0f9f1c26c2e2363fd494f03e3e4cc60c` (handover checkpoint), `e9fedf9ec5024f6901e6f66d4fd8117fa9546a0a` (conformance checkpoint), `72db4262079508d09d07253604177c5c1d42ed90` (review ledger), `13bcc8e329c0bda00c8a44aa4c03ecdb9dec14af` (Stage 3 threat traceability), `4b1687cb3a25990dfcc8561405800104f14fa688` (WP3.1 proposal history label), and `80dbd8584201aafce3697f28e3ec35fb6d5f42af` (Stage 3 handover correction).

**Head discipline:** this document records evidence snapshots, not a self-referential current-HEAD hash. During local-only work use the frozen local snapshot. Confirm the live PR and exact commit for the one authorized final verification.

## Additional roadmap/decision consistency corrections — 2026-11-25

- `TARGET_ARCHITECTURE.md` §11 now distinguishes the ordered roadmap from actual authorisation/acceptance and records the owner's 2026-11-23 instruction placing Stage 4–8 work on PR #8.
- `DECISIONS.md` G-O09 now records the bounded Stage 2 acceptance at its exact historical SHA; later commits are not implicitly accepted.
- `DELIVERY_PROTOCOL.md` labels the original Stage 2 entry gates as historical rather than current blockers.
- Commits: `18002761b7190a8121639c0bc187ab5001422e87` (roadmap status), `7eb30dbac13d24f2ac8e5354c725c3683f6687f1` (decision register), `441c7b6df228c7378cc7105ef97eb1aa12e2fb00` (delivery protocol).

## API 1.1 status correction — 2026-11-25

The WP3.1 acceptance was acceptance of the contract/specification scope, not a claim that runtime routes were already served at that commit. Subsequent WP3.4 work implements and serves API 1.1 additively; `core/docs/CONTRACT_1_1.md` is the current contract/runtime status authority. Do not repeat the historical statement that API 1.1 is still specification-only or not served.

Additional documentation-only corrections in the final pass: `3706b95afd02b038d26134300c8ed568f91142c2` corrected the API 1.1 contract title/status; `6e463c714f963e3f42c3fabbc6d191d200353088` corrected the handover's API 1.1 status; `83051aea4269c4a178b371ef15fdca741cfc1a94` corrected Stage 3 handover egress/rollback wording and the PR description; `4ade8a8b526826e0d037876b113fa1220f17c818` removed the remaining Stage 3 egress-path wording conflict; `b230633b3b8d027576be42f6a6508c638e6e3a6f` aligned the handover with the criterion matrix. Review snapshot after those changes is recorded in `REVIEW_COVERAGE_RECONCILIATION.md` (not in repo since 20 Dec 2026).

## Additional package-level documentation corrections — 2026-11-25

- `STAGE-3-EXECUTION-PLAN.md`: WP3.2 coverage limitation is labelled as true at the accepted WP3.2 commit; WP3.4 API 1.1 coverage is recorded as the later change. The plan no longer says API 1.1 is unserved.
- `STAGE-2-WORK-PACKAGE.md`: historical entry gate text now records the subsequent exact-scope Stage 2 acceptance and separate Stage 3 authorisation.
- `WP3_2_DOCUMENTS.md` and `WP3_3_MAIL.md`: historical package snapshots distinguish what was true at package acceptance from later API 1.1 coverage and the implemented-but-real-store-unverified EMLX reader. Mail attachments remain unread.
- `core/docs/TRACEABILITY.md`: explicitly historical Stage 2 baseline; later grants and stages are not implied by its old rows.
- `EGRESS_GATEWAY.md`: public research is documented as a separate API 1.1 operation, not ordinary answer generation.
- `TEST_PLAN.md` and `WP3_5_CLIENT.md`: older Linux/reference-client snapshots are no longer presented as the current app/CI state.
- `OWNER_ACCEPTANCE_CHECKLIST.md`: distinguishes native framework CI coverage from synthetic `.emlx` fixtures and the unverified real Mail store.
- Commits: `08b973d7d3e6213c2ec63ad14dd0e8780a73733a`, `bd4d0bd05a8b03f9d8454a1e396d8c0405301e07`, `cefb48de9a0177c8f5bd035330ab9fdc2bbfa020`, `30a665987e54c119f01ac5bfe8455125cf2b96de`, `35e16243b6a3ddc43bae2dbdb24984f9c9869d9a`, `7cf97cbf1574b81d0084c2d40c200743fa664a8b`, `58b7e2de4b203977e437338f33928856484fdda4`, `2418e38f958d8be1600bf16711bd6b1800c020b1`, `36a8379f253e321103148d88e8aaa46752fb04e5`, and `408add907fb0b5a33151c52c66a1e8a213ff51f3`.

The final historical-evidence cleanup also labelled `core/docs/DESIGN.md` as a Stage 2 snapshot and corrected its hosted-macOS Keychain evidence note (`e1815bbc983f21f4d9d0cac448ab15f719bd5dc1`); the latest review snapshot is recorded in `REVIEW_COVERAGE_RECONCILIATION.md` (not in repo since 20 Dec 2026) (`fe8a34efc8db686afe1ae7b2efaffb1f471f4115`).

## Final granular documentation pass — 2026-11-25

- Reconciled the G-021 Finance/Health policy across `LOW_LEVEL_DESIGN.md`, `MEMORY_PRIVACY_KNOWLEDGE.md` and the implementation evidence: owner-authorised, purpose-bound, revocable local-model access is permitted for both domains; Finance arithmetic/balances remain deterministic and code-checked; private content is excluded from public web, cloud inference, logs and unrelated tasks. The owner decision in `DECISIONS.md` remains authoritative.
- Corrected stale UI map statements: Ask includes microphone dictation and answer read-aloud, though not full live voice conversation; phone pairing is present; in-app backup/restore remains absent.
- Updated the LLD's old pre-implementation rule to a historical process note and aligned its Finance trust-zone description with G-021.
- These edits are documentation-only. They do not change the implementation, acceptance state or review-thread resolution.
- Commits: `2268d0fdd01720727fca07bc8b4328ee85f7834b` (LLD/G-021), `5ef65f7f186b4e5aa783d19f39de170f8a108059` (memory/privacy), `aa9ba19d1f3c6d71da733a664df3169e42b305f6` (UI map), `1713785c432e6a967cd163964c3d69aa1c639788` (LLD process/trust-zone correction).
- Live PR snapshot at `1713785c432e6a967cd163964c3d69aa1c639788`: open/draft/unmerged; 282 changed paths; 127 review threads (21 resolved, 106 unresolved; 40 unresolved outdated, 66 unresolved current; 52 threads outdated overall, 75 current overall). CI run 45564148620 was queued; combined status had no entries. No CI pass is claimed.

## Final technical-document reconciliation checkpoint — 2026-11-25

- Updated current technical records to match G-021, the served API 1.1 routes, the hosted macOS/Swift evidence, current connector/egress residual risks, actual Finance-versus-Health ingestion, actual backup/key inventory, Core child-process lifecycle, and present UI/remote-phone limitations. Historical package plans and rollback instructions are now explicitly scoped as historical where appropriate.
- Corrected OpenAPI 1.1 operation-level security exceptions for the unsigned first-owner enrolment and device-pairing offer-code operations (`security: []`); the root default remains signed-request security.
- Added current residual-risk disclosure for ATLAS-SEC-014, ATLAS-EGRESS-077/078/079/091, connector undo/transport, and relay/iOS/unpair-cache issues. No runtime source or tests were changed; the OpenAPI 1.1 contract file was updated.
- Latest observed head: `d877a4ec3ce02244a070eb1dbbdaf021e6988de0`. PR #8 remains open/draft/unmerged; 282 changed paths; 127 review threads (21 resolved, 106 unresolved; 73 unresolved outdated and 33 unresolved current; 85 outdated and 42 current overall). Exact-head workflow query returned no run and combined status had no entries. No CI pass is claimed.
- `IMPLEMENTATION_CONFORMANCE.md` (not in repo since 20 Dec 2026) records the initial evidence-based comparison and remaining work. The full row-by-row PRD/use-case/screen/path/thread audit is not complete.
## Code-review reconciliation checkpoint — 2026-11-25

- Verified and resolved specific review findings for app Core lifecycle, live-socket preservation, EMLX regular-file replacement identity, and exact private-name/short-phrase egress fingerprints. Regression tests are present for each; owner UI/Mail/real-Internet validation remains separate.
- Five current unresolved review threads remain, all in source/test files: exact arithmetic precision (P1), API free-text object-map schema coverage, connector undo falsely reporting success, OpenAPI path-count test naming, and native Keychain test fixture cleanup. Do not treat these as documentation-only issues.
- Stage 3 P1/P2 findings ATLAS-CORE-092, ATLAS-EXACT-106 and ATLAS-CORE-083/084 remain open; egress residuals and Stage 4–8 security/device blockers are recorded in the conformance report.
- Latest PR snapshot: head `533a2460f3f013690a862d029488dc42d9611fb4`; 282 changed paths; 127 review threads (44 resolved, 83 unresolved; 78 unresolved outdated, 5 unresolved current). CI run 45565642702 is queued and combined status has no entries.

## Final documentation inventory checkpoint — 2026-11-25

- Canonical active documentation was reconciled across the product requirements, architecture/LLD, decisions, privacy/network policy, ingestion/intelligence, UI/UX specification/map, API 1.1 contract/OpenAPI, Stage 2/3 records, Stage 4–8 developer report, provider/runtime/egress/connector/storage/rollback/owner-acceptance records, review ledger and handover.
- Historical Stage 2/3 package snapshots, proposal documents, Linux-only test reports and branch/chat archives are explicitly identified as historical or superseded where they could otherwise be mistaken for current capability/status. The baseline audit and old rollback procedures are not current implementation instructions.
- Latest live PR snapshot: head `d66cb24907d77746a96814f0865dead0448b363e`; 282 changed paths; 127 review threads (44 resolved, 83 unresolved; 78 unresolved outdated, 5 unresolved current). Exact-head CI run 45566805549 is queued; no pass is claimed.
- The active canonical documentation is substantially reconciled, but this is not a certification of every historical chat/archive artifact or all 282 implementation paths. The five current unresolved review threads are source/test findings listed in `IMPLEMENTATION_CONFORMANCE.md` (not in repo since 20 Dec 2026).


## Final PR description and CI checkpoint — 2026-11-25

- Corrected the shared PR #8 description so it no longer overstates egress as a complete no-private-data guarantee. It now records the exact addressed private-name/short-phrase bypass, residual 1–3-character/paraphrase and stale-passage/DNS/truncation/URL gaps, and that the separate research API is not ordinary answer generation. The Stage 3 app is described as a target, not as already owner-tryable.
- Immediately before this handover note, the live PR head was `0c8f63118a1c286aa55da270afc30aebc4b20838`; 282 changed paths; PR #8 open/draft/unmerged; 127 review threads (44 resolved, 83 unresolved; 78 outdated unresolved, 5 current unresolved). CI run 45567148195 was queued and combined status had no entries. No pass is claimed.
- This note is itself a documentation-only follow-on. Refresh the live head and exact-head CI before resuming; do not rely on the snapshot SHA above as the branch's new HEAD.


## Branch-wide rollback and recovery note — 2026-11-25

- Added `core/docs/BRANCH_ROLLBACK_AND_RECOVERY.md` and linked it from the Core README, Stage 3 handover and owner acceptance checklist. It explicitly distinguishes source rollback, installed app rollback, Core database restore, Keychain, derived indexes/models, paired-device state and external side effects.
- This is an inventory/warning document, not an approved disaster-recovery runbook. No complete owner-Mac restore drill, backup policy/destination decision or acceptance has been completed. The historical `core/docs/ROLLBACK.md` must not be used as a current branch-wide rollback procedure.


## Current work log — 2026-11-25 (continuation)

- Reconciled the remaining active status contradictions in Stage 3 acceptance, macOS provider evidence, egress, connector profile, plug-in guide, enrolment, API 1.1 contract/OpenAPI, owner checklist, historical proposal/traceability records and rollback documentation. Added `core/docs/BRANCH_ROLLBACK_AND_RECOVERY.md` and linked it from the Core README, Stage 3 handover and owner checklist.
- Implemented code/test patches for exact terminating-decimal construction, reversible connector action prior-state validation/undo failure, API 1.1 open-object-map allowlist/authority descriptions, the OpenAPI path-count test name and full production Keychain test inventory. Regenerated `atlas-contracts.1.1.schema.json` from the updated delta. These patches are not yet CI-validated.
- Replied to and resolved 120 of 127 review threads after checking the current source/tests or correcting the corresponding documentation. Seven remain: three macOS sandbox residual-risk threads, plus the four code/test patches awaiting CI.
- Last live snapshot recorded above: PR #8 head `ebe870b5862cbf11b5c80ef23e4869fd5228fe97`, 283 changed paths, 127 threads (120 resolved, 7 unresolved; 6 outdated unresolved, 1 current). CI run 45574340059 was queued on prior code/test snapshot `5284191f013ff5f9b29a35ff237d19ead7e51ad3`; no exact-head CI pass is claimed.


## Latest implementation continuation — 2026-11-25

- Added complete first-pass conformance matrices: `PRD_CONFORMANCE.md` (not in repo since 20 Dec 2026) maps PRD sections/principles to implementation; `USE_CASE_CONFORMANCE.md` (not in repo since 20 Dec 2026) maps UC-001–055 and UC-L01–L30 with current gaps. These are evidence-based first passes, not certification of every changed path or owner acceptance.
- Fixed app cancellation's stale task-ID race using `SubmissionCancellation`; Stop requests received before Core returns an ID are applied to that newly created task. Failed Undo now preserves the retry affordance and shows an error unless Core confirms success. Added helper tests.
- Hardened the macOS accessibility UI test: removed the unsafe pixel-extrema contrast exemption and replaced fixed sleep with a bounded wait for the expected first-run or Home screen.
- Latest observed PR head `67c7ee475db4188b0460a48807a8f0210c78a7d9`; 285 changed paths; 127 review threads (120 resolved, 7 unresolved: 3 sandbox residuals and 4 code/test patches awaiting CI). Exact-head CI run 45576209883 queued, 16 jobs. Refresh the live head and CI before resuming.


## Latest audit continuation — 2026-11-25

- Added `PRD_CONFORMANCE.md` (not in repo since 20 Dec 2026) (PRD principles/sections to implementation) and `USE_CASE_CONFORMANCE.md` (not in repo since 20 Dec 2026) (UC-001–055 plus UC-L01–L30). Together with `IMPLEMENTATION_CONFORMANCE.md` (not in repo since 20 Dec 2026), these are the restartable requirement-to-code audit set. The matrices identify major absent capabilities including governed memory, home energy, sports/Statsguru, personalised news, investment cockpit, general agentic workflows, full Health ingestion, app automation, persistent conversation history, bulk operations, location triggers, OCR/attachments and production-ready iOS remote access.
- Updated the Core README to describe current Core/API/runtime and acceptance boundaries; corrected app and iOS READMEs; corrected the backup.py module inventory; documented branch-wide recovery limits; and recorded the owner-authorised bounded implementation exception in DELIVERY_PROTOCOL.md.
- Additional app fixes: Stop requested before Core returns the new task ID is queued against that new task; failed Undo preserves the action handle and shows an error unless Core confirms done. Added helper tests. Accessibility UI test now waits for Welcome/Home and no longer suppresses contrast failures using pixel extrema. Exact-head CI pending.
- Latest source/test snapshot observed: `35d41c800046ca3042991134f66bece7611191cc`; latest PR head before this note: `2d40ecf5bed5efee16761c7b973ad058e70d1dec`; PR #8 open/draft/unmerged; 285 changed paths; 127 review threads (120 resolved, 7 unresolved: 3 sandbox least-privilege residuals, 4 code/test findings awaiting CI). CI run 45577911258 is queued with 16 jobs; no pass claimed.
- Remaining work is not cosmetic: exact-head CI and failure triage; a defensible least-privilege macOS sandbox; ATLAS-CORE-092, ATLAS-CORE-083/084, ATLAS-SEC-016, ATLAS-ACT-019, ATLAS-CONN-025, egress residuals, currency semantics, and remote-phone defects; AppModel integration/owner UX verification; and final row-by-row audit of every changed path. Stage 3 remains NOT ACCEPTED; Stage 4–8 not accepted.


## Final restart checkpoint — 2026-11-25

- Live PR #8 head at checkpoint: `2d40ecf5bed5efee16761c7b973ad058e70d1dec`; open, draft, unmerged; 285 changed paths; 127 review threads (120 resolved, 7 unresolved: 3 sandbox residuals, 4 source/test patches awaiting CI; 6 unresolved anchors outdated, 1 current).
- Latest source/test snapshot: `35d41c800046ca3042991134f66bece7611191cc`. The later commit `2d40ecf...` only updates repository instructions; no application/runtime code or tests changed after the source/test snapshot.
- Exact source/test snapshot CI run `45577911258` is queued with 16 jobs. All jobs are still queued; no pass/failure is yet available. Do not close the four pending code/test threads until the run completes and the exact job results are inspected.
- The 285-path inventory is classified: 65 documentation/README paths (28 core docs, 33 Genesis docs, four project READMEs), 132 Core source/test paths, 61 macOS app source/test/project paths, 7 iOS source/test/project paths, 14 Core contract/client/bench/eval/tool/config paths, 2 shared-kit paths, 3 scripts and 3 root/workflow/config files. This is a path-family inventory, not a claim that all 285 files have had line-by-line semantic review.
- Canonical active documentation has been reconciled and all registered use cases have a first-pass matrix. Historical archives remain historical. The full 285-path source/test semantic audit, AppModel-level integration tests, owner walkthrough and release acceptance remain incomplete.
- Restart instructions: refresh PR head/threads/CI; inspect run 45577911258 and all 16 jobs; fix failures; re-run on the resulting source/test head; re-review the four code/test findings; keep three sandbox findings open until a defensible least-privilege design or explicit residual-risk decision; continue ATLAS-CORE-092/083/084, SEC-016, ACT-019, CONN-025, egress, currency and mobile findings. Stage 3 remains NOT ACCEPTED; Stages 4–8 remain not accepted.


## Post-checkpoint source-comment reconciliation — 2026-11-25

- Latest observed PR head: `3a366d80ef9d58bafd92e0fe12238a0f07424ba7`; 285 changed paths; 127 review threads (120 resolved, 7 unresolved). PR remains open/draft/unmerged.
- The last behavior-bearing source/test snapshot remains `35d41c800046ca3042991134f66bece7611191cc`, with CI run `45577911258` queued (16 jobs, no job has started at last check). Later source-path commits only corrected module comments in sandbox.py and backup.py to remove overclaims and include the model-record/designation Keychain exclusions; no runtime behavior or tests changed. Later remaining commits are documentation/PR-description updates.
- The run covers all behavior-bearing source/test changes, including the sandbox comment clarification. The only later source-path change is a backup.py module-docstring correction (no runtime logic or tests); subsequent changes are documentation/PR-body updates. The run is not a completed pass and is not an exact hash match for the latest branch head. If CI completes, inspect every job and record this boundary; if a fresh exact-head run is available, prefer it.
- Current open review findings remain the same seven: three sandbox least-privilege/Mach-proxy residuals and four code/test findings awaiting CI. No review thread is resolved on the basis of a queued run.


## Restart pointer after final documentation sync — 2026-11-25

- Last live PR check before this note: head `96705c42504eca36a4d04aeee76561a3e5c36c60`; PR #8 open/draft/unmerged; 285 changed paths; 127 review threads (120 resolved, 7 unresolved: 3 sandbox residuals, 4 code/test findings awaiting CI).
- Behavior-bearing source/test snapshot: `35d41c800046ca3042991134f66bece7611191cc`. The only later source-path change is a backup.py module-docstring correction; no runtime logic/tests changed after the snapshot. Exact CI run `45577911258` is queued with all 16 jobs still queued; no pass is claimed.
- This final handover update is documentation-only and advances the branch head. On resume, refresh PR #8 live before doing anything; do not assume this recorded SHA is still HEAD.
- The active canonical docs, PRD matrix, all 85 use-case scenarios and the defect/review ledgers are now indexed. The remaining work is substantive: wait for CI, fix/triage failures, resolve four code/test threads only after evidence, keep three sandbox threads open until least-privilege risk is resolved, and continue the open Core/browser/Action Gateway/connector/mobile/owner-Mac gates. Full semantic review of every source/test path and owner acceptance are not complete.


## Development execution protocol — 2026-12-06

Owner directed finalisation of development throughput improvements. Follow [DELIVERY_PROTOCOL.md §11](DELIVERY_PROTOCOL.md#11-development-throughput-improvement--2026-12-06), finalised in `3e9df93b6b50998acf985340a51fe0edea8a9e4b`. On restart, refresh live PR/CI and criterion evidence before relying on older snapshots; reconcile status drift, then resume bounded work on outstanding acceptance blockers. Preserve the single shared PR and all existing acceptance gates. Record each session's exact checkpoint and next action. Process adoption and throughput gains are not yet verified.

## Stage 3 egress remediation — 2026-12-06

- Base `8aace01326020ba41bb38b28cdd327d067a54974` is the draft PR #8 head at the start of this package. GitHub's comparison to `22e3915a9a4805652efc30532d754374a10766da` shows only `DELIVERY_PROTOCOL.md` and `HANDOVER.md` changed. [The preceding software revision passed all 17 hosted jobs](https://github.com/Prasanna666666/Prasanna/actions/runs/47626313279).
- F-11 remediation covers ATLAS-EGRESS-091, ATLAS-EGRESS-078 and ATLAS-EGRESS-079. Review `core/src/atlas_core/service.py`, `core/src/atlas_core/egress.py`, and their signed API and synthetic transport regressions in `core/tests/test_research.py` and `core/tests/test_egress.py`. The changes reuse the existing task checkpoints, grant bindings and API 1.1 contract. [The defect register](DEFECT_REGISTER.md) records the disposition and tests for each finding.
- The [Stage 3 matrix](../../core/docs/STAGE3_ACCEPTANCE.md) now reflects the reviewed software disposition of criterion 8 and closure of ATLAS-CORE-092. The [owner checklist](../../core/docs/OWNER_ACCEPTANCE_CHECKLIST.md#target-mac-verification-sequence) records how to gather the target-Mac evidence once the candidate and developer gates are ready.
- Linux Python 3.12 with system Chromium completed the full Core run with 1,890 passes and 14 skips. Its sole failure was the tracked source inventory. After `python scripts/progress.py --update`, all 29 tracker and Stage 3 matrix tests passed. The targeted Core run for research, egress, contracts, arithmetic and connectors passed 376 tests. Core and repository package lint and type checks passed.
- Continue with the total request deadline (ATLAS-EGRESS-077) and the approved scope for sandbox hardening. The package needs independent review and CI at its exact head. Use the existing PR. Keep F-4, F-11, F-12 and F-13 open until verified and accepted.

## Stage 3 egress deadline — 2026-12-06

- Base `3f0b1c623c58c3c536a5f8d927b061eae3390548` was pushed to PR #8, with [exact-head CI](https://github.com/Prasanna666666/Prasanna/actions/runs/47652230979). This package addresses ATLAS-EGRESS-077 in `core/src/atlas_core/egress.py` and `core/tests/test_egress.py` with the existing URL and destination checks as dependencies. DNS, connection, TLS, headers, body reads and redirects share one network deadline. The transport connects to the address the gateway validated and verifies TLS for the original host.
- The DNS deadline and redirect budget regressions failed on the parent. On Linux Python 3.12, all 159 targeted network, grant, architecture and acceptance tests passed. Ruff and mypy passed. These tests use synthetic networking. Exact-head hosted and independent verification still apply, and real-network and target-Mac verification remain F-11 gates.
- Next, inspect exact-head CI and independently review the two egress packages against the F-11 matrix. Continue the least-privilege model sandbox work before arranging the target-Mac exercise. The [owner checklist](../../core/docs/OWNER_ACCEPTANCE_CHECKLIST.md#target-mac-verification-sequence) records the first-install, data access, model and recovery checks.
- The first package, `3f0b1c6`, passed the complete local Core run with 1,891 passes and 14 skips. Its JUnit report passed the artefact scan. The full run of deadline candidate `4498279` exposed a conflict with the Core's no-public-listener architecture check. The follow-up uses the existing outbound `socket.create_connection` primitive with the validated numeric IP and retains the original deadline. All 124 targeted egress, device, architecture and acceptance tests, Ruff and mypy passed.

## Packaged first-owner verification — 2026-12-06

- Base `ace3c1c09bd7f8843178a4052f835603c8805b3f` passed all 17 exact-head hosted jobs, including the five Apple-platform jobs. The full Linux Core suite reported 1,896 passed and 14 macOS-specific skips. [Hosted CI](https://github.com/Prasanna666666/Prasanna/actions/runs/47653322193)
- The `app` job now runs the relocated bundle with a clean runner profile for PRD-2-01. It checks first enrolment, a signed owner request, a clean stop, and a fresh signed request with the same owner after relaunch. The check reads public identity and replay evidence and leaves the existing artefact privacy scans in place. The Linux harness check verified the expected sequence and refusal to count a previous launch's signed requests.
- Check the new exact-head `app` job for first-owner and restart evidence. The target-Mac verification, standalone runtime and model installation, and Developer ID signing gates still apply.
- At `330c986be97d2a156368629daa058a6742c58e59`, the moved app started Core and timed out before enrolment in the [hosted app job](https://github.com/Prasanna666666/Prasanna/actions/runs/47665500193/job/146132400656). The installed wheel reproduced the failure on Linux. Its API 1.1 enrolment validation raised `FileNotFoundError` because it had no schema files. The Core wheel now carries the canonical contracts, and the macOS packaging script loads both API versions from its installed Python before it signs the app. A local `--target` install and a moved clean venv both loaded the packaged schemas. All 240 source contract tests passed, and 24 enrolment and restart tests passed against the installed wheels. The CI source trace now follows the dedicated launch harness.

## Standalone Core runtime in the Mac bundle — 2026-12-07

- Base `de33deb56980cfdbce13c6d19463d5f1b8d16dd6` passed all 17 jobs on both triggers. The relocated package enrolled the owner and authenticated with the same identity after restart. [Pull request run](https://github.com/Prasanna666666/Prasanna/actions/runs/47666361893) · [Push run](https://github.com/Prasanna666666/Prasanna/actions/runs/47666355233)
- The F-13 package now embeds CPython 3.13.18 from the checksum-pinned Astral 20261201 archives and relocates SQLCipher's native dependencies. Builds stage and check the new bundle before replacing an earlier output. The smoke check requires a bundle-local Python executable and base prefix, both contract versions, an operational SQLCipher backend, and the two-launch owner check. The Apple Silicon archive passed its SHA-256 and local Mach-O checks. The hosted app job is the native build and launch check for these changes.
- G-O12 distribution acceptance, Developer ID signing, approved model installation, target-Mac verification and sandbox hardening remain release gates. Pick up with the exact packaged app job and verify both CI triggers before relying on its results.
- The first standalone build at `0a15eaa9ca60b3a7f9344e6a8c08d8d2091e6aff` reached the native audit, which rejected the SwiftPM toolchain's search path. The follow-up deletes the selected Xcode's Swift runtime search path from the staged executable and retains the native dependency check. The regression checks that system and unrelated search paths are untouched. [First hosted build](https://github.com/Prasanna666666/Prasanna/actions/runs/47789601070/job/146528272432)

## Mac deployment compatibility — 2026-12-07

- The hosted app job at base `93bf8ed888ac0b600d2216c518c4ce6778f9b937` still rejected a Swift build-machine search path. SwiftPM also adds the `swift-6.2/macosx` compatibility path below macOS 26. The build now removes that path from the app and copies any compatibility library referenced there into the app's Frameworks directory. Tests cover both search-path variants and leave unrelated paths for the audit to reject. [Hosted failure](https://github.com/Prasanna666666/Prasanna/actions/runs/47790386263/job/146530885579)
- The Homebrew binaries' Mach-O headers set their minimum to the version that built the bottle, above the package's macOS 14 minimum on current runners. The package now builds checksum-pinned SQLCipher 4.21.0 with CommonCrypto and a macOS 14 target. The build checks each embedded Mach-O minimum and the relocated smoke test verifies the actual codec provider. The pinned arm64 Python archive passed the local Mach-O minimum check, and Linux generated SQLCipher's amalgamation from the pinned source with the configured feature flags.
- The hosted app job still needs to build and run the complete bundle. The minimum-version audit records binary metadata. The target-Mac verification remains part of F-13.

## Model import records and signed manifest revisions — 2026-12-07

- F-11 model verification package based on `93bf8ed888ac0b600d2216c518c4ce6778f9b937`. A synthetic regression showed that a valid replacement manifest could specify a new digest for same-size weights under the same model ID while the recorded file identities still matched. In that case the old weights passed verification without a digest check.
- The HMAC now binds each record to the signed entry as well as the file identities. A changed entry or an authentic legacy record triggers a full digest check before loading. A successful recheck records the current entry atomically. Model and intelligence tests passed on Linux with synthetic weights, including unchanged-entry fast loads, digest refusal, tampered records and legacy migration.
- The standalone model patch passed the full Linux Core suite with 1,902 tests and 14 platform-specific skips. The JUnit privacy scan reported zero sentinel hits, and Core lint, formatting and type checks passed. The combined candidate needs its own hosted results in PR #8. Signed production model installation and least-privilege model isolation remain final acceptance gates.

## Offline model registration — 2026-12-07

- The F-13 package is based on `0010f62bbfa1869808f1f9b23b63f210491c4017`. The existing maintenance CLI now verifies and registers an already-placed model using the same signed manifest loader as the Mac host. It requires the Core data-folder lock and the installation's existing Keychain record key. It uses no downloader or new network operation.
- The targeted Linux run passed 135 tests with eight native skips. It verifies registration through the command, loading with the production manifest loader and refusals for invalid signatures and digests, unsafe model IDs, missing keys, other installations and a running Core. The hosted Keychain test now checks the same registration command between two real Core launches and looks for the model's availability on restart. That native assertion still needs a macOS run. Follow the [offline model registration procedure](../../core/docs/MODEL_RUNTIME.md#registering-an-approved-model-offline) when an approved model and release key are available. The packaged MLX runtime, signed production model inputs and target hardware evidence remain open.
- The full Linux Core suite for the registration change passed 1,912 tests with 14 platform-specific skips and zero JUnit sentinel hits. The base `0010f62` passed 1,904 Linux tests with 14 platform-specific skips and zero JUnit sentinel hits. Its 12 hosted Linux checks passed on both triggers. [PR run](https://github.com/Prasanna666666/Prasanna/actions/runs/47796542737) · [Push run](https://github.com/Prasanna666666/Prasanna/actions/runs/47796530955)

## SQLCipher binding for the packaged app — 2026-12-07

- The hosted build at `0010f62` passed the native link and minimum-version audit. Its preflight rejected the SQLCipher codec provider. The current upstream `sqlcipher3` build compiles a private SQLCipher and OpenSSL even when the build supplies a library path. The app now uses checksum-pinned `sqlcipher3` 0.5.4, whose default build links the supplied SQLCipher library. The audit requires that specific link before relocating it. [Hosted failure](https://github.com/Prasanna666666/Prasanna/actions/runs/47796542737/job/146551598303)
- The package preflight and relocated launch check now create, encrypt and reopen a synthetic database using the CommonCrypto provider. The hosted app job remains the verification of the full candidate on macOS.
- On Linux the pinned Python extension linked the locally compiled SQLCipher 4.21.0 shared library and passed the encrypted database round trip with Linux's OpenSSL provider. The packaging and model checks passed 57 tests, and the Python and shell checks passed.
- The hosted build at `8235b87` confirmed that the pinned binding uses its shared-library build and then stopped at the header include. The upstream macOS setup replaces `CFLAGS` with its Clang setting. The app supplies the include path through `CPPFLAGS` and keeps the deployment version on the compile and link commands. [Hosted compiler failure](https://github.com/Prasanna666666/Prasanna/actions/runs/48756886943/job/149886510647)
- The updated command built the dynamic binding with an empty `CFLAGS` and the header path in `CPPFLAGS` against the pinned Linux CPython 3.13.18 distribution. The extension linked the compiled SQLCipher 4.21.0 library and reopened a synthetic encrypted database. Both hosted Linux runs passed at `51d94b1`. [PR run](https://github.com/Prasanna666666/Prasanna/actions/runs/48757816000) · [Push run](https://github.com/Prasanna666666/Prasanna/actions/runs/48757805849)
- Both hosted app jobs at `51d94b1` passed the native audit, the packaged CommonCrypto round trip and the relocated first-owner and restart checks. Each bundle and launch scan reported zero sentinel hits, and GitHub uploaded both development builds. The hosted macOS PR suite also passed the real-Keychain model-registration test. [PR app job](https://github.com/Prasanna666666/Prasanna/actions/runs/48757816000/job/149889693347) · [Push app job](https://github.com/Prasanna666666/Prasanna/actions/runs/48757805849/job/149889657971)
- All 17 checks passed on both triggers at `51d94b1`. The macOS PR job reported 226 Swift tests and 1,923 Core tests passed, with four Core skips. The exact local Linux run passed 1,913 tests with 14 platform-specific skips and zero JUnit sentinel hits. [PR run](https://github.com/Prasanna666666/Prasanna/actions/runs/48757816000) · [Push run](https://github.com/Prasanna666666/Prasanna/actions/runs/48757805849)

## Apple Silicon inference in the Mac bundle — 2026-12-11

- The build resolves Apple Silicon MLX and MLX-LM wheels for the app's macOS minimum and installs from the build's wheel cache. The test model stays outside the bundle. The hosted app job is configured to launch the relocated app and then load the pinned public test model through its bundled Python and sandboxed worker. The model's generated text is kept out of the logs.
- The Apple Silicon MLX 0.32.5 and MLX Metal 0.32.5 wheels passed SHA-256 checks. A local macOS 14 wheel resolution inspected 33 Mach-O slices and found no build-machine links or minimum above macOS 14. The downloaded wheel set was 81.2 MiB compressed and 302.9 MiB unpacked. Measure the final bundle on the build Mac and run the hosted packaged-worker check. Signed production models, target-Mac verification and the confinement verdict remain release gates.

## Notarised distribution archive — 2026-12-11

- The prior signing script created its output ZIP before notarisation and stapled only the unpacked app. It now submits a temporary archive, verifies the app's stapled ticket and Gatekeeper assessment, and replaces the final ZIP with an archive of the stapled app. Tests exercise success and preservation of the previous ZIP on a rejected assessment using command fixtures. Production signing and clean-machine verification need the real Developer ID and target Mac. [Proposed distribution ADR](ADR-G-O12-MAC-DISTRIBUTION.md)
- The combined MLX and archive source/test candidate at `89c7fd2` passed 1,916 Core tests on Linux with 14 platform-specific skips and zero JUnit sentinel hits. The app job on the next PR head exercises the packaged MLX worker.

## Hosted package and restore drill — 2026-12-11

- The Apple Silicon development build at `42744b057ae5c3e7b68394d9ed823b1593fe06c9` passed all 17 jobs on [push](https://github.com/Prasanna666666/Prasanna/actions/runs/48762987328) and [PR](https://github.com/Prasanna666666/Prasanna/actions/runs/48763000261). The relocated app used bundled Python and SQLCipher, retained its owner authentication after restart, and ran the small public MLX test model in the isolated worker. The [uploaded development archive](https://github.com/Prasanna666666/Prasanna/actions/runs/48762987328/artifacts/16509769784) is not Developer ID signed or notarised.
- Restore fixes for ATLAS-BACKUP-080/081 use an owned disposable directory for the drill and validate the on-disk KDF and decrypted key-bundle shapes. The tests cover preserving an owner-provided empty directory, refusing a nonempty directory, and returning content-free errors for malformed metadata and key bundles. Six focused backup/marker cases, Core Ruff and mypy passed locally on Linux. The full integration suite needs hosted CI because the local executor denies the Core's Unix socket; verify the exact candidate there before closing findings. The real target-Mac restore remains unverified.
- Continue on this draft PR: finish developer-side confinement and remaining independent review. The approved signed production model and real-Mac installation, permissions, Mail, accessibility, performance and recovery checks remain release gates. Use the [owner checklist](../../core/docs/OWNER_ACCEPTANCE_CHECKLIST.md); do not conflate an archive upload with product acceptance.

## Current state (20 Dec 2026)
- **One requirements source (owner direction, 20 Dec 2026):** `docs/REQUIREMENTS.md` is the only requirements document. Counts are generated from it by `scripts/requirements_status.py`. The acceptance register, tracker, conformance matrices and status files were deleted as redundant.
- Live PR and hosted CI status: `core/docs/PR_AND_CI_STATUS.md`.
- The internet-binding guard (`tests/test_devices.py`) now has a narrow, checked exception for the three token-protected loopback bridges. It requires each to bind only `127.0.0.1` on a Core-chosen port. The guard's other checks are unchanged.
- Open: the rows formerly numbered R21–R34 (PRD addendum, `genesis/PRD.md` (not in repo since 20 Dec 2026)) are now the MAIL, DSK, BRW, CON, WEB and SRC rows in `docs/REQUIREMENTS.md`. They are built and tested here on synthetic data. The acceptance register that scored them was deleted on 20 Dec 2026.
