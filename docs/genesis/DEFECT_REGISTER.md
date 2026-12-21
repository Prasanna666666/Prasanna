# Atlas Defect Register

> **Historical record (21 Dec 2026):** the requirement and defect IDs in this document (MAC-, S3-, STAGE-3, PRD-2-, NEW-, SEC-0nn, DOC-0nn) belong to the acceptance and defect registers that were deleted. They are kept as a record and are not current requirements. Current status: `docs/REQUIREMENTS.md`.

> **Status (20 Dec 2026, owner direction):** the Mac app is dropped. The product is the finalized feature set in `docs/REQUIREMENTS.md`, not the Mac app; `core/tools/atlas_web.py` is one local surface (127.0.0.1 only). Mac app, Mac build, signing, notarisation and Mac UI items in this document are superseded and no longer gate the product. They remain here as a record.

**Status:** Active audit ledger; not a release-acceptance record.  
**Snapshot reviewed:** `44756ee23a06f79510b59fa94941bb2bce16dbb7` (2026-11-23 review snapshot). Revalidate every finding against the current PR head before implementation or closure.  
**Rule:** A change is not a fix until its regression test passes on the fixing commit and the reviewer independently inspects the changed path. Outdated GitHub threads are not presumed fixed.

## Status vocabulary

- **OPEN — REVALIDATE:** observed in the stated snapshot; current-head status must be checked.
- **FIXED — PENDING REVIEW:** author reports a fix; reviewer has not verified it.
- **VERIFIED FIXED:** exact fixing commit and regression test independently inspected.
- **ACCEPTED RISK:** owner-approved, narrowly documented residual risk with expiry/review trigger.
- **BLOCKED:** cannot be accepted until a named dependency/evidence gate is met.

## Newly inspected code findings

| ID | Severity | Category | Location / symbol | Finding and required evidence | First observed |
|---|---|---|---|---|---|
| ATLAS-SEC-014 | P1 | Egress / privacy | `core/src/atlas_core/egress.py` — `TaintSet.add(question=True)`, `leaks()` | Short, lower-case private identifiers in a task objective are not word-fingerprinted; question mode stores four-word shingles and capitalised-name fingerprints only. Add privacy-preserving lower-case identifier handling and regression tests for one-word and 2–3-word objectives, URL path/query, encoding and redirects. Keep live egress disabled until independently reviewed. | `44756ee` |
| ATLAS-ACT-015 | P1 | Automation / action safety | `core/src/atlas_core/browser.py` — `run_browser_workflow()`; `core/src/atlas_core/browser_engine.py` — `PlaywrightBrowser.press()` | Workflow calls `fill` and `press` directly; real `press` clicks a button by accessible name and can submit/send/buy/book/pay/delete/publish without Action Gateway approval, receipt or verification. The documented `act` step is not implemented. Disable side-effect-capable paths until typed, payload-bound gateway actions and adversarial submit tests exist. | `44756ee` |
| ATLAS-SEC-016 | P1 | Worker isolation | `core/src/atlas_core/browser_engine.py` — `WorkerBrowser`, `PlaywrightBrowser`; `browser_worker.py` | Browser worker is a separate same-user process, inherits `HOME` and `PYTHONPATH`, and relies on application-level Playwright routing/allow-lists rather than OS-enforced confinement of the full browser/driver process tree. Prove filesystem, process, secret and network restrictions with adversarial macOS tests; otherwise keep general browser automation unavailable. | `44756ee` |
| ATLAS-SEC-017 | P1 | Connector authorization | `core/src/atlas_core/connectors.py` — `ConnectorHub.link()`, `check()` | `link()` stores credentials and calls `allow_connector()` for `unreachable` as well as `ok`; later `check()` records `unauthorised`/`unreachable` health but does not revoke gateway authority. Only authenticated `ok` may enable actions; every failed re-check must revoke. Add tests proving action handlers are not called. | `44756ee` |
| ATLAS-OPS-018 | P2 | Process identity / lifecycle | `app/Sources/AtlasKit/CoreLauncher.swift` (not in repo since 20 Dec 2026) — `reapLeftovers()` | PID is treated as owned Core when `ps` command merely contains `atlas_core.serve`; identity is not revalidated before SIGKILL. Bind PID to process start identity and exact executable/data-dir/socket or authenticated instance token; test PID reuse, other Core instances and identity change between TERM/KILL. | `44756ee` |

## Historical findings F-01–F-13 — preserve and disposition individually

These findings were previously recorded in review history. They are **not asserted to remain unfixed**; each must be mapped to current code, an exact fix commit, regression test and independent disposition.

| ID | Historical finding | Required disposition |
|---|---|---|
| F-01 | Finance private-data leakage into model context | Revalidate domain isolation and every model/context/log/egress boundary. |
| F-02 | Ordinary/due dates shown without adequate verification/provenance | Revalidate evidence requirements, date semantics and UI disclosure. |
| F-03 | Floating-point money arithmetic | Verify decimal/minor-unit exactness throughout storage, API, calculations and rendering. |
| F-04 | Plaintext `.unencrypted` database artefact | Verify no plaintext artefacts, crash remnants, backups or temp files. |
| F-05 | Hardcoded/inconsistent limits | Inventory limits; centralise, document and test boundary behaviour. |
| F-06 | Medical extraction stops after 12 windows | Verify complete pagination/window coverage and honest partial states. |
| F-07 | Fragile keyword-list classification | Verify robust typed/domain classification and adversarial multilingual tests. |
| F-08 | Ruff/lint enforcement gaps | Verify CI enforcement, configuration and changed-file coverage. |
| F-09 | Non-atomic database migrations | Verify transactional migration, interruption recovery and rollback tests. |
| F-10 | 500 MB response cap | Verify bounded streaming, memory use, truncation/error semantics and large payload tests. |
| F-11 | Atlas egress/privacy boundary gaps | Revalidate taint, URL/redirect handling, DNS pinning, worker boundaries and live-egress gates. |
| F-12 | Inconsistent model settings and seed handling | Verify one authoritative configuration path, deterministic seeds and UI/API consistency. |
| F-13 | Prompt-injection exposure | Verify untrusted-content boundaries across documents, Mail, web, browser, connectors and agent outputs. |

## PR #8 review-thread register

At the audit snapshot, PR #8 had **58 inline review threads: 21 resolved, 37 unresolved**. The 37 unresolved threads are the canonical detailed per-file records; preserve their full comment history and link each to a stable ID in this register. Do not duplicate their content unnecessarily. Re-anchor outdated threads to current code and close only after independent verification.

Known finding clusters in those threads:
- Model worker sandbox permits owner-file reads / allow-by-default and Mach/process boundary concerns; self-sandbox bypass.
- Source-consent defaults and empty-selection onboarding; onboarding state incorrectly tied to current grants.
- Core child process shutdown/reaping, duplicate starts, socket ownership and stale-socket cleanup.
- Duplicate request submission while busy.
- Mail EMLX identity replacement race, malformed/truncated length, attachment-byte read and MIME read-ahead boundaries.
- Egress private-name / short-phrase fingerprint bypasses.
- Stage 3 evidence/acceptance contradictions, Finance/Health scope and missing final-stage evidence.
- Stage 3 public research egress scope and integration mismatch.

**Thread rule:** outdated ≠ fixed. A thread is closed only when its finding is mapped to a current fix commit, regression test and reviewer verification.

## Acceptance gates (not code defects)

Keep these separate from defects. The Stage 3 acceptance record explicitly leaves final-stage requirements open, including real-model injection behaviour, target-Mac sandbox and real-Internet egress exercise/owner decision, target-hardware model quality/performance thresholds, and human UI/accessibility/TCC/real-Mail/signing/notarisation/install walkthrough. Stage 4–8 report also labels itself a developer report that is not architect-reviewed or accepted. These are **BLOCKED/PENDING evidence gates**, not passed by hosted CI.

## Review and closure fields required for every ID

For every entry, append: affected requirement ID; current file/symbol and line range; reproduction; impact; proposed fix; regression test; first-seen SHA; current-head SHA; status; fixing SHA; CI run and exact result; reviewer verification; linked PR thread(s); owner risk decision if applicable.

**No silent deletion, no closure by assertion, no stage acceptance by percentage, and no merge/release inference from green CI.**

## Historical PR and design-review inventory

This section preserves earlier findings and review obligations. Older PR findings refer to the legacy application/branch and must not be silently treated as current Atlas Core defects; establish code lineage before carrying them forward.

### PR #6 — legacy engineering and UI review history

The PR #6 discussion contains 41 timeline comments. The durable historical source files at legacy snapshot `c92f5bf471d78695e539e5676973adda048095cc` are:
- `docs/reviews.md` (not in repo since 20 Dec 2026) (114 lines): review rounds 1–7 and author's findings.
- `docs/defects.md` (not in repo since 20 Dec 2026) (88 lines): D-series defect register.
- `docs/comment-tracker.md` (not in repo since 20 Dec 2026) (224 lines): review rounds, F1–F15, P-series UI findings and open/partial/blocker status.
- `docs/coverage-matrix.md` (not in repo since 20 Dec 2026) (574 lines): historical coverage inventory.
- `docs/requirements.md` (not in repo since 20 Dec 2026) (54 lines): legacy requirement baseline.

Preserve all historical IDs: **D-01 through D-45**, **O-01 through O-17**, **F1 through F15**, **P-1 through P-16**, **R1–R11**, **NEW-01/NEW-02**, and **C-1**. Their disposition varies across the timeline; author-reported FIXED is not independent verification. The legacy tracker explicitly recorded remaining items including:
- O-1: currency precision/import coverage for zero-, two- and three-decimal currencies (KWD/BHD third decimal); import/calculation tests still required.
- O-2: inventory/handling of old `.unencrypted` copies on real user data; cleanup must not destroy the only recoverable copy.
- O-4: large-response memory and streaming; 500 MB configured ceiling, no streaming, measured memory amplification and written input bounds.
- O-5: real ingestion/model performance and benchmark evidence.
- O-6: invoice/date/due-date role ambiguity requiring model/human evidence; do not silently assign date roles.
- O-7/O-8/O-9/O-10: workflow/undo, owner-rule exception, consent/prompt-injection and real-model verification items as described in the legacy tracker.
- O-12: older-release upgrade fixtures and actual user-database upgrade/rollback coverage.
- O-14: real reports/extraction completeness and range-end evidence.
- O-15: pre-upgrade copy/rollback gap for Images.
- O-16: sealed hand-over / key handling; author and owner-Mac evidence was partial and reviewer verification remained requested.
- O-17: date-source provenance not surfaced consistently in the UI.
- P-8: disconnected Photos retry/last-indexed experience remained open in the legacy tracker.
- P-12: mobile Ask overlap/card density remained partial.
- P-14: provenance on every fact remained partial.
- P-15: connected Photos evidence was blocked by the absent real drive.
- F1–F15 include finance dashboard baseline/empty states, freshness/reconciliation, Photos retry, calendar empty states, Overview density, visual treatment, mobile layout and provenance items; statuses vary and must be read from the tracker, not inferred from this abbreviated index.

PR #6 explicitly recorded that the earlier request to audit every 496/508 entries, every screenshot and every deployment path was **not completed** at that historical point. Do not represent the legacy audit as exhaustive. Use the original comment timeline and files above for full descriptions and status history.

### PR #7 — architecture and governance review

PR #7 has no inline review threads, but its conversation contains the architecture review and Stage 1 acceptance record. Important preserved outcomes:
- The initial Genesis docs received an **approve-with-changes** review; Finance raw-data isolation, hardware/benchmark evidence, storage/key recovery gates, thin vertical slice, untrusted content/action boundary and single roadmap were reconciled.
- The owner established the one-Atlas-app boundary, local-only inference, future native iOS/global access direction and explicit privacy/approval constraints.
- Stage 1 was formally accepted with stated evidence limitations; this was not acceptance of later stages.
- The owner accepted G-O17 and authorised Stage 2 on 2026-11-20, and waived the package-review gate. Stage 2 implementation acceptance remains separate.
- PR #7 is a documentation/decision record, not evidence that the entire legacy application migration or current implementation has passed a full audit.

Key timeline references include comments 7021286229, 7021348042, 7021610637, 7022008986, 7022436618, 7022456916, 7022637251, 7022810935, 7022990234, 7035425400, 7037200323, 7037299974 and 7037841488. PR #7 was closed at the owner's request so work could continue in the single shared PR #8; its history was retained.

### PR #9 — low-level design

PR #9 was closed at the owner's request and its design copied into `docs/genesis/LOW_LEVEL_DESIGN.md` (623 lines, blob SHA `04dc576c52ce3a45d8824c8d9f03e76187d376ac` at reviewed snapshot). The file itself says **architecture proposal — NOT implementation authorisation**. Its coverage includes product boundary, requirements traceability, trust zones, UI/navigation, modules, API contracts, data/encryption, connectors/ingestion, memory/retrieval, model runtime, agent workflows/approvals, threat model, benchmarks, tests, packaging, iOS and implementation readiness.

PR #9 has no inline review threads and no review submission in the fetched review history; its only timeline comment says it was closed at the owner's request. Therefore the 623-line LLD has **not been independently accepted as a complete design** by that PR history. Review every section against the PRD, target architecture, current code and ADRs; resolve contradictions before treating it as authoritative implementation specification.

### PR #10 — Stage 3 preparation package

PR #10 has no inline review threads or review submission in the fetched history. Its timeline contains the request to challenge the exact Stage 3 baseline audit, contract delta, execution plan, PRD, target architecture, Internet/network policy and relevant source/contracts/tests (comment 7050900372). The PR was closed at the owner's request; no completed independent challenge response was present in the retrieved timeline. Treat the Stage 3 preparation package as **not independently accepted** until its factual and contract traceability review is completed on exact SHAs.

## Additional documentation/traceability issue found in the reviewed snapshot

| ID | Severity | Category | Location | Finding / required correction | First observed |
|---|---|---|---|---|---|
| ATLAS-DOC-019 | P2 | Evidence integrity / documentation | `core/docs/STAGE3_ACCEPTANCE.md` opening evidence-class definition and criterion 11 | The opening legend defines L as Linux CI and M as target Mac/real model, but criterion 11 later cites **R (hosted macOS runner)** without defining R in the evidence-class legend. Reconcile the evidence taxonomy and every row so Linux CI, hosted macOS runner, owner-Mac and human walkthrough are distinct. Also reconcile the criterion-11 statement that egress is not wired into the answer flow with PR description wording that calls it wired: the inspected code has a separate `TaskService.research()` API operation and tests explicitly state research results do not change the task answer. Describe the actual capability precisely; do not call a separate untrusted research result an integrated answer-flow feature. | `44756ee` |



## UI/UX requirements audit — implementation gaps recorded in the map

The canonical specification is `docs/genesis/UI_UX_SPECIFICATION.md` (421 lines; specification commit `379e730` / original `ef8ea18`). It explicitly separates documentation completion from implementation, architect review and owner visual acceptance. The implementation map `core/docs/UI_IMPLEMENTATION_MAP.md` (25 lines) says no screen has been seen running by a person, screenshotted or checked with VoiceOver. The following are map-reported implementation gaps at snapshot `44756ee`; independently re-check source and exact current head before closure.

| ID | Severity | Category | Location / requirement | Gap and required evidence | First observed |
|---|---|---|---|---|---|
| ATLAS-UX-030 | P2 | Conversation UX | UI spec §4.2; `UI_IMPLEMENTATION_MAP.md` Ask Atlas row | No conversation list/history across restarts, despite the spec requiring accessible conversation history. Implement durable conversation history/navigation or explicitly record a scope change; test restart persistence and selection. | `44756ee` |
| ATLAS-UX-031 | P1 | Action UX / reachability | UI spec §4.8; map Approval row | Approval sheet is implemented but no app workflow proposes an action, so an owner cannot reach or exercise the approval flow. Wire a safe typed proposal path and test exact payload, approval, expiry, cancellation and receipt end-to-end; no unmediated side effects. | `44756ee` |
| ATLAS-UX-032 | P2 | Activity durability | UI spec §4.7; map Activity row | Activity is in memory and lost on restart. Persist the required activity/task outcomes or state the accepted retention boundary; test restart and deduplication. | `44756ee` |
| ATLAS-UX-033 | P2 | Notification controls | UI spec §4.7; map Activity row | Only one notification switch; category/quiet-behaviour controls specified for Settings are absent. Implement or explicitly defer with truthful UI and acceptance mapping. | `44756ee` |
| ATLAS-UX-034 | P2 | Evidence navigation | UI spec §4.4; map Evidence row | “Open in source” is not offered because Core has no such action. Define and implement safe source-opening capability with stale/revoked-source checks, or revise the spec with owner approval. | `44756ee` |
| ATLAS-UX-035 | P2 | Shared components | UI spec §5; map Components row | Global search field, toast and inline help beyond basic `.help` are missing. Implement reusable components and verify keyboard, focus, loading and error states, or mark them explicitly deferred. | `44756ee` |
| ATLAS-UX-036 | P1 | Accessibility | UI spec §7; map Accessibility row | Only automated contrast tests are recorded; VoiceOver, keyboard, Dynamic Type and Reduce Motion walkthrough on a real running Mac remain pending. This is a release/owner acceptance gate, not passed by unit tests. | `44756ee` |
| ATLAS-UX-037 | P1 | Visual acceptance gate | UI spec §§12–13; map Screenshots row | No real-app screenshots, human visual review or owner visual acceptance. Capture documented window sizes in light/dark, key states and failure/empty states; architect review and explicit owner acceptance remain required. | `44756ee` |
| ATLAS-UX-038 | P2 | Settings / operations | UI spec §4.9; map Settings row | No in-app backup control; backup/restore exists only via CLI maintenance commands. Verify the exact spec requirement and either provide the intended Settings flow or document an owner-approved deferral with a usable, safe alternative. | `44756ee` |

### Low-level design conflict

| ID | Severity | Category | Location | Finding / required correction | First observed |
|---|---|---|---|---|---|
| ATLAS-DES-020 | P2 | Requirements/design consistency | `docs/genesis/LOW_LEVEL_DESIGN.md` §11.5 versus `docs/genesis/PRD.md` §4.4 and UI spec §4.8 | LLD Tier 2 says calendar changes and file deletion require explicit per-action approval without the PRD's distinctions. The PRD's closed list requires approval for external communication, spending/purchases/paid bookings, deletion/overwrite only when reliable undo is unavailable or destructive migration, and unlocking physical access/safety systems; ordinary calendar changes and reversible local deletion do not prompt. Align the LLD to the owner-approved closed list and add a policy matrix/test trace. | `44756ee` |

### Design-review gate

The 623-line LLD and 421-line UI/UX specification are present and have clear review/acceptance gates. Their presence is not acceptance. PR #9 has no review submission in the fetched history; the UI spec itself marks implementation, architect review and owner visual acceptance NOT COMPLETE. The architect must review the design against the PRD/target architecture and current code; owner-only visual/accessibility gates remain separate. Do not mark any of these as complete from the document alone.


## PR #8 — complete unresolved inline-thread index (retrieved 2026-11-23)

All **37 currently unresolved** threads are indexed below. This is a pointer/index only; the complete finding, reproduction and requested correction remain in the original GitHub thread. Outdated threads are still open until current-head verification; do not close them solely because their diff anchor is outdated.

| Thread ID | Path | Original/current line | Anchor state | Finding summary |
|---|---|---:|---|---|
| `PRRT_kwDOBqaHsM66l7B7` | `core/src/atlas_core/sandbox.py` | 33 | Outdated — re-anchor | **Blocking privacy boundary.** `(allow default)` plus network/write denials leaves all file reads, process execution and Mach lookups allowed. The worker can read arbitrary user-re |
| `PRRT_kwDOBqaHsM66l7B-` | `app/Sources/AtlasApp/AtlasApp.swift` (not in repo since 20 Dec 2026) | 165 | Outdated — re-anchor | **Blocking consent defect.** Both source toggles default to `true`, so the owner is presented with Documents and Mail already selected. This is opt-out rather than the required def |
| `PRRT_kwDOBqaHsM66l7CA` | `app/Sources/AtlasApp/AtlasApp.swift` (not in repo since 20 Dec 2026) | 221 | Current anchor | **Blocking lifecycle defect.** This starts a child Core, but no app-termination handler calls `Launcher.shared.stop()` (and `CoreLauncher.stop()` itself only sends terminate withou |
| `PRRT_kwDOBqaHsM66l7eP` | `core/src/atlas_core/macos.py` | 336 | Outdated — re-anchor | **P1 — Attachment bytes are read by the EMLX adapter.** This reads the entire `.emlx` file, including raw MIME attachment octets, into memory; `message_from_bytes()` then parses th |
| `PRRT_kwDOBqaHsM66l7eQ` | `core/src/atlas_core/macos.py` | 346 | Outdated — re-anchor | **P2 — Malformed/truncated EMLX length is not rejected safely.** `isdigit()` accepts an arbitrarily long digit string; `int()` can raise `ValueError` for values beyond Python's dig |
| `PRRT_kwDOBqaHsM66l7eV` | `app/Sources/AtlasKit/CoreLauncher.swift` (not in repo since 20 Dec 2026) | 55 | Outdated — re-anchor | **P1 — Core child lifecycle is not tied to the app lifecycle.** The app starts this child from `ConversationModel.init()` but no app-termination hook calls `Launcher.shared.stop()` |
| `PRRT_kwDOBqaHsM66l7eY` | `app/Sources/AtlasApp/AtlasApp.swift` (not in repo since 20 Dec 2026) | 121 | Outdated — re-anchor | **P2 — Onboarding state is incorrectly derived from active grants.** Withdrawing the final grant makes this expression return to Get Started. The view then defaults both sources to |
| `PRRT_kwDOBqaHsM66l7ea` | `core/docs/STAGE3_ACCEPTANCE.md` | 17 | Outdated — re-anchor | **P2 — Acceptance evidence is stale and contradicts the new macOS CI evidence.** This row says real MLX, the macOS sandbox profile and macOS network tests have never run, while the |
| `PRRT_kwDOBqaHsM66l7ec` | `core/docs/MACOS_PROVIDERS.md` | 3 | Outdated — re-anchor | **P2 — This sentence is factually inconsistent with the native test evidence.** The paragraph says nothing reads a real Keychain in CI, but `tests/test_macos_native.py` (not in repo since 20 Dec 2026) exercises t |
| `PRRT_kwDOBqaHsM66l7ed` | `core/docs/STAGE3_HANDOVER.md` | 5 | Outdated — re-anchor | **P2 — Handover evidence classification is obsolete.** “All synthetic-data, Linux-verified” is no longer accurate: the exact head has macOS CI evidence for the real Keychain, Swift |
| `PRRT_kwDOBqaHsM66l9zY` | `core/src/atlas_core/worker.py` | 105 | Outdated — re-anchor | **P1 — The worker can opt out of its own security boundary.** `--skip-self-sandbox` is caller-controlled; direct invocation with this flag skips `install_network_deny()` and still  |
| `PRRT_kwDOBqaHsM66l9zZ` | `core/src/atlas_core/sandbox.py` | 33 | Outdated — re-anchor | **P1 — The macOS profile does not yet establish the stated local-only guarantee.** This is allow-by-default and denies `network*`/writes, but leaves Mach lookups and process execut |
| `PRRT_kwDOBqaHsM66l9za` | `app/Sources/AtlasApp/AtlasApp.swift` (not in repo since 20 Dec 2026) | 165 | Outdated — re-anchor | **P1 — First-run consent is preselected rather than default-deny.** Both Documents and Mail start enabled. A user who simply presses Continue without making a source choice grants  |
| `PRRT_kwDOBqaHsM66l9zc` | `app/Sources/AtlasApp/AtlasApp.swift` (not in repo since 20 Dec 2026) | 175 | Outdated — re-anchor | **P1 — The owner cannot complete Get Started with no sources selected.** Disabling Continue when both toggles are false contradicts the explicit requirement that choosing nothing e |
| `PRRT_kwDOBqaHsM66l9zd` | `app/Sources/AtlasApp/AtlasApp.swift` (not in repo since 20 Dec 2026) | 134 | Outdated — re-anchor | **P1 — Guard duplicate submissions in the model, not only the button.** The TextField's `onSubmit` remains active while `busy`; `ask()` itself does not reject a second call. Pressi |
| `PRRT_kwDOBqaHsM66l9ze` | `app/Sources/AtlasKit/CoreLauncher.swift` (not in repo since 20 Dec 2026) | 55 | Outdated — re-anchor | **P1 — `stop()` is never wired to application termination.** Atlas starts Core as a child, but the app has no termination hook that calls this method. Core's `_work` loop therefore |
| `PRRT_kwDOBqaHsM66l9zg` | `core/src/atlas_core/transport.py` | 183 | Outdated — re-anchor | **P1 — Do not unlink a socket without proving no live Core owns it.** Because the app currently leaves its child Core running on quit, the next launch can reach this branch, unlink |
| `PRRT_kwDOBqaHsM66l9zj` | `core/docs/STAGE3_ACCEPTANCE.md` | 11 | Outdated — re-anchor | **P1 — Criterion 5 is explicitly PARTIAL and conflicts with G-021.** The canonical Stage 3 plan calls for synthetic tests of owner-authorised Finance/Health access to the local mod |
| `PRRT_kwDOBqaHsM66l9zm` | `docs/genesis/STAGE-3-EXECUTION-PLAN.md` | 37 | Current anchor | **P1 — An in-scope Stage 3 capability is missing.** This plan explicitly includes public Internet research through a Core egress gateway with synthetic privacy/injection tests. The |
| `PRRT_kwDOBqaHsM66l9zo` | `core/docs/STAGE3_ACCEPTANCE.md` | 33 | Outdated — re-anchor | **P1 — The evidence record contradicts itself.** The macOS-runner evidence above says real Keychain, real sandboxed MLX and the production Core were exercised; this consolidated li |
| `PRRT_kwDOBqaHsM66l-vn` | `core/src/atlas_core/macos.py` | 496 | Current anchor | **P1 — Regular-file replacement race remains after the symlink fix.** `_scan()` opens the candidate, derives its identity, closes the descriptor, and caches only `parts`. This late |
| `PRRT_kwDOBqaHsM66l-vp` | `core/src/atlas_core/macos.py` | 336 | Outdated — re-anchor | **P1 — The adapter reads attachment octets despite the stated never-read boundary.** `handle.read(MAX_EMLX_BYTES + 1)` materialises the entire `.emlx` payload, including MIME attac |
| `PRRT_kwDOBqaHsM66l-vs` | `core/src/atlas_core/macos.py` | 346 | Outdated — re-anchor | **P2 — Malformed/truncated EMLX length can escape as an exception or be accepted partially.** `line.strip().isdigit()` is followed by an unbounded `int(...)`; a sufficiently long d |
| `PRRT_kwDOBqaHsM66l-vw` | `core/src/atlas_core/sandbox.py` | 33 | Outdated — re-anchor | **P1 — The worker still has unrestricted read access to the owner's files.** `(allow default)` denies network and writes but leaves file reads and process execution open. The worke |
| `PRRT_kwDOBqaHsM66nKrK` | `core/src/atlas_core/macos.py` | 272 | Outdated — re-anchor | P1: This 4 KiB fill can cross the next MIME delimiter and consume bytes from the following attachment before the scanner notices the delimiter in the buffer. A short text body foll |
| `PRRT_kwDOBqaHsM66nKrP` | `core/docs/STAGE3_ACCEPTANCE.md` | 12 | Outdated — re-anchor | Criterion 6 cannot be MET-L while this row admits that the literal 'never read' requirement is not met and says an owner decision is still needed. Keep it unresolved/not accepted u |
| `PRRT_kwDOBqaHsM66nKrS` | `core/docs/STAGE3_ACCEPTANCE.md` | 19 | Outdated — re-anchor | Please reconcile this row with the new exact-head `app` CI job: run 45058722203 builds and launches Atlas.app and checks Core startup/shutdown. The app has now been launched in hos |
| `PRRT_kwDOBqaHsM66nK8s` | `core/src/atlas_core/macos.py` | 272 | Outdated — re-anchor | P1: This 4 KiB fill can cross the next MIME delimiter and consume bytes from the following attachment before the scanner notices the delimiter in the buffer. A short text body foll |
| `PRRT_kwDOBqaHsM66nK8v` | `core/docs/STAGE3_ACCEPTANCE.md` | 12 | Outdated — re-anchor | Criterion 6 cannot be MET-L while this row admits that the literal 'never read' requirement is not met and says an owner decision is still needed. Keep it unresolved/not accepted u |
| `PRRT_kwDOBqaHsM66nK8y` | `core/docs/STAGE3_ACCEPTANCE.md` | 19 | Outdated — re-anchor | Please reconcile this row with the new exact-head `app` CI job: run 45058722203 builds and launches Atlas.app and checks Core startup/shutdown. The app has now been launched in hos |
| `PRRT_kwDOBqaHsM66nLgG` | `core/src/atlas_core/egress.py` | 201 | Current anchor | P1 before this gateway is wired into answer flow: the taint set does not fingerprint ordinary private names or short private phrases. `_candidates()` includes tokens of 8+ characte |
| `PRRT_kwDOBqaHsM66nZ_v` | `core/src/atlas_core/egress.py` | 202 | Current anchor | P1: Candidate tokens of 8+ characters are only fingerprinted if they contain a digit or `@`. A private one-word name such as `Alexandra` is therefore not stored as an identifier; a |
| `PRRT_kwDOBqaHsM66nZ_y` | `core/docs/STAGE3_ACCEPTANCE.md` | 7 | Outdated — re-anchor | P2 documentation contradiction: this says the Get Started screen has never been launched, but criterion 13 now correctly says the app was built/launched in hosted CI and Core lifec |
| `PRRT_kwDOBqaHsM66nZ_0` | `core/docs/STAGE3_ACCEPTANCE.md` | 17 | Outdated — re-anchor | Criterion 11 remains PARTIAL and release-blocking under the canonical plan. In addition to the documented allow-by-default sandbox, no owner-Mac/model verification and unconnected  |
| `PRRT_kwDOBqaHsM66nZ_3` | `core/docs/STAGE3_ACCEPTANCE.md` | 18 | Outdated — re-anchor | Criterion 12 remains PARTIAL: no target-Mac real-model latency, memory, quality or thermal results and no accepted pass thresholds. Hosted CI or the developer-container ingestion n |
| `PRRT_kwDOBqaHsM66nZ_6` | `core/docs/STAGE3_ACCEPTANCE.md` | 19 | Outdated — re-anchor | Criterion 13 remains PENDING-M. Hosted CI packaging/launch/Core lifecycle is valuable, but it does not demonstrate a human owner walkthrough, accessibility, real TCC prompts, real  |
| `PRRT_kwDOBqaHsM66oTDU` | `app/Sources/AtlasKit/CoreLauncher.swift` (not in repo since 20 Dec 2026) | 98 | Current anchor | **P1 — Do not unlink a socket unless it has been proven stale.** This executes even when the PID file is absent/invalid or the process identity check fails. A still-live Core can t |



## Current-head revalidation and design findings

Note: the IDs in this section are status records for the findings of the same IDs in the main register. They are repeated on purpose and are not new findings. The first row of each ID in the main register is canonical.


**Revalidation target:** PR #8 head observed during this review: `d9dcb0b2f87ec6904165ac238ff4fff66154a0b9`. The exact-head CI run `45259305300` was **QUEUED** when checked; therefore the fixes below are source/test-inspected but not yet exact-head CI-verified. A new register commit will itself move the head and require a fresh CI run.

### UI/UX and LLD gaps

| ID | Severity | Category | Current status | Location / requirement / required disposition |
|---|---|---|---|---|
| ATLAS-UX-021 | P1 | Action safety / UX | OPEN | `core/docs/UI_IMPLEMENTATION_MAP.md`: approval sheet exists but no app flow proposes an action, so an owner cannot reach it. Wire only typed, payload-bound Action Gateway proposals and demonstrate preview, approval, expiry, execution receipt and verification end-to-end. No generic browser side effects. |
| ATLAS-UX-022 | P2 | Conversation durability | OPEN | UI spec §4.2 requires accessible conversation history; implementation map says there is no conversation list/history across restarts. Add durable conversation/session state or explicitly defer with owner approval and correct UI claims. |
| ATLAS-UX-023 | P2 | Activity durability | OPEN | UI spec §4.7 expects activity/outcomes; implementation map says activity is in memory and lost on restart. Persist the required activity history or narrow the documented promise. |
| ATLAS-UX-024 | P2 | Notification controls | OPEN | UI spec §4.7/§4.9 requires notification categories and quiet behaviour; current Settings has one switch only. Implement controls or explicitly defer and keep unsupported controls absent. |
| ATLAS-UX-025 | P2 | Evidence navigation | OPEN | UI spec §4.4 requires source inspection; implementation map says “open in source” is unavailable because Core has no such action. Add a safe, permission-rechecked source-opening contract or explicitly defer. |
| ATLAS-UX-026 | P2 | Shared UI components | OPEN | UI spec §3/§5 calls for global search/command entry, toast and inline help; implementation map records missing global search/command field, toast and inline help. Reconcile spec and implementation; do not imply available UI. |
| ATLAS-UX-027 | P1 | Accessibility | BLOCKED — OWNER WALKTHROUGH | UI spec §7/§12 requires keyboard, VoiceOver, Dynamic Type and Reduce Motion. Unit/contrast tests are not a manual real-app accessibility audit. Complete a real Mac walkthrough and record evidence. |
| ATLAS-UX-028 | P1 | Visual acceptance | BLOCKED — OWNER + ARCHITECT | UI spec §12/§13 requires real running app review, screenshots and explicit owner visual acceptance. No person has run through the UI; CI launch is not visual acceptance. |
| ATLAS-UX-029 | P2 | Backup UX | OPEN / SCOPE DECISION | UI spec §4.9 expects understandable backup/restore controls; current backup/verify/restore exists only through CLI maintenance. Either implement safe in-app controls or document an owner-approved deferral. |
| ATLAS-DES-021 | P2 | Design-policy contradiction | OPEN | `docs/genesis/LOW_LEVEL_DESIGN.md` §11.5 Tier 2 requires approval for calendar changes and file deletion more broadly than owner-approved PRD §4.4. Reconcile to the closed approval list: external communication, spending/purchases/paid bookings, deletion/overwrite only without reliable undo or destructive migration, and physical-access/safety unlocking. Add a policy matrix traceable to tests. |
| ATLAS-DOC-020 | P2 | Evidence taxonomy / claim precision | OPEN — RECONCILE | `core/docs/STAGE3_ACCEPTANCE.md`: legend must define L, M and hosted macOS runner class R consistently. Distinguish separate `TaskService.research()`/API research operation from an answer-flow integrated tool: tests state the research result is untrusted and does not change the task answer. Align PR body, acceptance matrix and implementation. |

### Stage 3 acceptance gates that remain open

The current acceptance document itself records:
- Criterion 4: real-model prompt-injection resistance is deferred and not met.
- Criterion 11: macOS sandbox is allow-by-default, not least privilege; owner model/Mac verification and real-Internet egress exercise remain outstanding; public search remains disabled pending owner decision.
- Criterion 12: target-Mac/real-model latency, memory, thermal and quality results against accepted thresholds do not exist.
- Criterion 13: hosted CI app build/launch is evidenced, but no human UI walkthrough, real TCC prompts, real Mail store, Developer ID signing/notarisation or self-contained Python/model install; app is not owner-tryable.
- Mail attachment parsing is deliberately not built; messages with a non-text first part remain unreadable under the strict no-attachment-byte-read rule.

### Stage 4–8 review boundary

`core/docs/STAGES_4_TO_8.md` explicitly says the work is not architect-reviewed or accepted, and lists outstanding architecture review, owner decisions G-O02/G-O05/G-O14 and deferred-final owner hardware/account evidence. It also says browser worker is not OS-confined and web reading is OFF in production; automation orchestrator/browser workflows/watchers are not yet wired to Core routes. Do not equate tests of libraries/fakes with complete agentic workflows.



## Historical cross-chat reconciliation — findings recovered from prior Atlas audits

**Source snapshots:** the following findings were explicitly reported in earlier Atlas audit conversations on 2026-11-23 against historical head `fb3f775120bc95676dc5c5cd49bb6395a04cc3eb` (morning audit), plus architecture/discovery reviews on 2026-11-19 and follow-up reviews later on 2026-11-23. They were absent as individually identified entries in this register at the time of reconciliation. They are recorded now as **HISTORICAL — REVALIDATE**, not as claims that they still reproduce at the present head. The original prior audit noted that tests had not reproduced these findings; therefore none is labelled test-confirmed or verified fixed.

### A-series findings from the 2026-11-23 earlier code audit

| ID | Severity | Historical location / subsystem | Historical finding | Required revalidation / regression evidence |
|---|---|---|---|---|
| ATLAS-HIST-030 (A-01) | P1 | Action Gateway / persistence / undo | Action receipts, approvals, undo records and idempotency state were in-memory rather than durably persisted. A restart could lose the audit trail and recovery/undo state. | Trace proposal → approval → execution → receipt → undo across forced termination/restart; prove durable, tamper-evident records and idempotency after restart. |
| ATLAS-HIST-031 (A-02) | P1 | Action replay / nonce cache | Restart replay protection depended on an in-memory nonce cache; restart could reset replay history and permit replay of a previously accepted request. | Persist replay/idempotency state atomically; test duplicate/replayed requests before and after restart, concurrent requests and crash between commit/execution. |
| ATLAS-HIST-032 (A-03) | P1 | Production updater / health reporting | Production updater supplied an always-healthy callback, so update readiness/health could be reported without checking actual required conditions. | Trace production wiring (not only unit fakes); make health derived from real checks and fail closed; test unavailable, stale, corrupt and partially applied update states. |
| ATLAS-HIST-033 (A-04) | P1 | Native-source ingestion / index integrity | Native-provider failure could erase already indexed records rather than preserve last-known-good data and expose a source error. | Inject provider permission, timeout, malformed response and transient failures; prove no destructive replacement on failed/partial sync and explicit stale/error state. |
| ATLAS-HIST-034 (A-05) | P1 | Finance data correctness | Finance currency and date handling had correctness defects (including currency precision/date semantics); the earlier audit did not claim tests reproduced them. | Verify ISO-4217 zero-, two- and three-decimal currencies, exact decimal/minor-unit arithmetic, locale parsing, transaction/invoice/due-date role and timezone boundaries. |
| ATLAS-HIST-035 (A-06) | P2 | Records API / pagination | Records API truncated results at 500 records without a complete pagination/continuation contract. | Test >500 records, stable pagination under concurrent updates, explicit truncation/continuation metadata and UI completeness. |
| ATLAS-HIST-036 (A-07) | P1 | iPhone Ask / source scope | iPhone Ask hardcoded Documents and Mail rather than deriving its source scope from the owner's actual authorised grants and platform capabilities. | Verify source grants are explicit, default-deny and platform-independent; test Photos/Calendar/Contacts/Files/Mail scopes, revoke/regrant and empty-source onboarding. |
| ATLAS-HIST-037 (A-08) | P1 | iPhone erasure / offline persistence | iPhone erasure and offline persistence paths suppressed errors, making failed deletion or failed queue persistence appear successful. | Inject filesystem/database/network failures; prove errors surface, deletion is verifiable and recoverable, offline queue is durable and user-visible; test restart and retry. |

### Additional historical code findings reported in the same audit window

| ID | Severity | Subsystem | Historical finding | Required revalidation / regression evidence |
|---|---|---|---|---|
| ATLAS-HIST-038 | P1 | Mail ingestion identity | Mail message with no Message-ID used a path-identity fallback vulnerable to file replacement/path swap; a replacement could be confused with the originally scanned message. | Verify file identity (device/inode/size/mtime or stable content identity) across scan and parse; replace file between stages and prove no stale identity is accepted. |
| ATLAS-HIST-039 | P1 | iOS source scope / erasure | A separate follow-up explicitly elevated iPhone source-scope and erasure behaviour as P1; preserve as a cross-check on A-07/A-08 rather than silently deduplicating. | Link this cross-check to ATLAS-HIST-036/037 and document whether the later code path is the same or distinct. |
| ATLAS-HIST-040 | P1 | Egress boundary | Earlier audit required re-verification of outbound privacy/egress boundary, including whether private context could be disclosed through research/search requests. | Re-run the complete egress threat suite: names, lower-case identifiers, short phrases, URLs/query/path, encoding, redirects, DNS/host changes, prompt injection and error paths. Cross-link ATLAS-SEC-014 and F-11. |
| ATLAS-HIST-041 | P1 | Core lifecycle / socket ownership | Earlier audit required verification of Core lifecycle and socket protections, including duplicate starts, stale/live socket cleanup and owner process identity. | Cross-link PR #8 unresolved lifecycle threads; test concurrent launch, crash, PID reuse, live socket with missing PID, shutdown/relaunch and multiple data directories. |
| ATLAS-HIST-042 | P1 | Stage 3 evidence / Mail privacy | Acceptance documentation needed reconciliation across egress status, attachment-byte-read boundary, macOS CI evidence and owner-machine gates. | Cross-link ATLAS-DOC-019 and Stage 3 gates below; reconcile exact source behaviour, test evidence and owner acceptance. |

### Historical product/architecture and delivery gaps recovered from 2026-11-19 and 2026-11-23 reviews

These are requirements/acceptance gaps rather than necessarily implementation bugs. Preserve them as individual audit obligations so they cannot disappear inside broad statements such as “platform incomplete.”

| ID | Severity | Category | Historical gap / risk | Required evidence or disposition |
|---|---|---|---|---|
| ATLAS-HIST-043 | P1 | Finance privacy boundary | Finance raw/private records must not leak into general model context, prompts, logs, telemetry, retrieval or outbound research. Earlier architecture review called this a critical privacy boundary. | Prove domain-separated retrieval/context construction and deny-by-default cross-domain access; adversarial canary tests across every model and egress path. Cross-link F-01. |
| ATLAS-HIST-044 | P1 | Health privacy boundary | Health records require the same explicit, purpose-limited isolation and authorised context path; Stage 3 scope and implementation were previously inconsistent. | Trace consent, retrieval, model invocation, logs, exports and deletion; test unauthorised cross-domain access and revoke. |
| ATLAS-HIST-045 | P1 | Storage encryption / recovery | Storage, encryption-at-rest, backup/restore and key-recovery design were identified as critical risks; plaintext remnants and recoverability after key loss must be handled deliberately. | Threat model and verify key lifecycle, encrypted DB/WAL/temp/backup, restore, key rotation/recovery, crash remnants and safe migration with real fixtures. Cross-link F-04 and O-02/O-15/O-16. |
| ATLAS-HIST-046 | P1 | Performance / hardware acceptance | Performance targets were unproven; target-device latency, memory, thermal behaviour, model quality and benchmark thresholds were not supported by owner-hardware evidence. | Define measurable acceptance thresholds, benchmark representative workloads on target Mac with actual local models; record raw results, thermal/memory profiles and repeatability. Cross-link Stage 3 criterion 12. |
| ATLAS-HIST-047 | P1 | Scope / architecture integrity | First-release scope was considered excessive; reuse-before-redesign and unclear one-app/one-process boundaries risked coupling and incomplete delivery. | Reconcile PRD, ADRs, target architecture and LLD; establish explicit release boundary, module ownership, process boundaries and deferred features; architect sign-off. |
| ATLAS-HIST-048 | P1 | Agentic workflow integration | General agents, browser automation, macOS automation, watchers, connectors and research host wiring were incomplete or only library/fake-tested; this is not proof of production end-to-end capability. | For every workflow, trace trigger → planner → policy → approval → executor → receipt → recovery; demonstrate real app routes, permissions, retries, cancellation and audit. Cross-link ATLAS-ACT-015, ATLAS-SEC-016 and Stage 4–8 boundary. |
| ATLAS-HIST-049 | P2 | Finance/Health migration and ingestion | Finance/Health migration and ingestion remained incomplete in the earlier implementation review. | Inventory each supported provider/source, incremental sync, deletion/revocation, pagination, malformed data and migration/rollback; publish a coverage matrix. |
| ATLAS-HIST-050 | P2 | Connectors | Connector breadth and lifecycle were incomplete; a connector's UI presence or stored credentials did not prove usable, authorised operation. | Per-connector contract and end-to-end tests for link, auth refresh, revoke, offline, expiry, scope changes and action denial. Cross-link ATLAS-SEC-017. |
| ATLAS-HIST-051 | P2 | Backup / export workflow | Backup UI/export workflow was incomplete; CLI-only maintenance is not equivalent to user-facing backup/restore. | Cross-link ATLAS-UX-029; verify backup integrity, restore, export, encryption, retention and owner-facing status/error paths. |
| ATLAS-HIST-052 | P2 | Device acceptance | iOS/iPhone and cross-device validation remained incomplete despite platform-specific scope and erasure paths. | Real-device build, permission/TCC flows, offline/restart, sync, deletion, accessibility and privacy walkthrough; record device/OS/build evidence. |
| ATLAS-HIST-053 | P2 | Conversation/activity/search | Earlier review identified missing persistent conversation/activity history and global search/command entry. | Cross-link ATLAS-UX-022, ATLAS-UX-023 and ATLAS-UX-026; prove persistence, search semantics, privacy scoping and deletion. |
| ATLAS-HIST-054 | P1 | Approval reachability | Approval UI existed but no production workflow proposed actions; the approval control was therefore unreachable in a real user journey. | Cross-link ATLAS-UX-021 and ATLAS-ACT-015; end-to-end action proposal and approval test. |
| ATLAS-HIST-055 | P1 | Stage acceptance | Stages 3–8 and acceptance gates F-4/F-11/F-12/F-13 were previously described as outstanding/unaccepted; a green subset of CI must not be treated as stage acceptance. | Maintain per-stage criteria, exact evidence SHAs, owner decisions, architect review and explicit acceptance record. |
| ATLAS-HIST-056 | P2 | Native automation / watchers | Native macOS automation and watchers were not fully wired into production routes; a component or test fake is not an integrated capability. | Trace launch, permissions, event delivery, backpressure, deduplication, stop/restart, error recovery and user-visible status end-to-end. |
| ATLAS-HIST-057 | P1 | Local AI privacy / model runtime | Local-only inference is a product constraint; ensure no silent cloud fallback, remote telemetry leakage or external model invocation when local runtime is unavailable. | Instrument and adversarially test every inference path under offline conditions; fail closed and disclose model availability. |
| ATLAS-HIST-058 | P2 | Memory governance | Persistent memory requires source traceability, domain/sensitivity isolation, explicit controls, deletion/expiry and correction semantics. | Test provenance, access scopes, correction, deletion propagation, expiry and recovery across indexes, caches, backups and model context. |

### Cross-chat reconciliation disposition

- These 29 entries (ATLAS-HIST-030 through ATLAS-HIST-058) are now preserved as separate historical audit records. Some deliberately cross-reference existing F-series or ATLAS entries; cross-links are not a reason to delete the historical record.
- No historical item is marked VERIFIED FIXED. The source conversations report earlier observations and, for A-01–A-08, explicitly note that tests had not reproduced the defects.
- The morning audit's exact code snapshot `fb3f775120bc95676dc5c5cd49bb6395a04cc3eb` differs from the later PR #8 audit snapshot. Verify ancestry and current code before carrying line numbers or claiming present reproduction.
- This reconciliation uses the prior Atlas audit conversations surfaced for this request. It does **not** establish that every message ever exchanged has been exhaustively searched; continue reconciliation as additional historical records are recovered.


## Further historical reconciliation — PR #6 review and coverage records

The 29 entries above were **not** the complete historical inventory. A further retrieval of the original PR #6 files at legacy snapshot `c92f5bf471d78695e539e5676973adda048095cc` surfaced the following omitted records and important scope corrections.

| ID | Severity | Category | Historical finding / status | Required disposition |
|---|---|---|---|---|
| ATLAS-HIST-059 (NEW-03) | P1 | Real-model safety verification | PR #6 historical audit explicitly recorded real-AI/real-model behaviour as unverified. Code-level prompt-injection and confirmation tests were not proof that a real model could not be steered into unsafe tool use. | Preserve as an independent acceptance gate; run adversarial tests with the actual supported local model(s), record model/version, prompts, tool traces and results. Cross-link F-13, O-10 and ATLAS-HIST-048/057. |
| ATLAS-HIST-060 (NEW-04) | P2 | Visual/screenshot verification | PR #6 historical audit explicitly recorded screenshot verification as incomplete. Generated screenshots were not all individually opened and inspected; the coverage matrix identified only 15 screenshot files as ROUND + VIEWED at the 541-entry snapshot. | Inventory every required screen/state/theme/viewport; distinguish generated from individually inspected images; record reviewer, exact image/build SHA and visual findings. Cross-link current ATLAS-UX-028. |
| ATLAS-HIST-061 | P1 | Historical audit completeness | PR #6's earlier coverage record counted 499 baseline / 502 changed files, with only 96 inspected and 403 not inspected. A later authoritative legacy coverage matrix counted 541 changed entries (D 100, A 364, M 5, R 72): 105 ROUND, 15 ROUND + VIEWED, 397 NOT INSPECTED and 24 AUTHORED. The matrix explicitly states this is not exhaustive inspection. | Keep this as a historical audit limitation, not a present Atlas file count. Do not claim PR #6 was comprehensively reviewed. Reconcile legacy file lineage before applying findings to the current Atlas repository. |
| ATLAS-HIST-062 | P2 | Review-comment traceability | PR #6 had a larger review-comment history than the abbreviated defect-ID inventory: Review 1 (R1-1–R1-13), Gemini Review 2 (R2-1–R2-5), Gemini R3-1–R3-11, author R4, ChatGPT R5, ChatGPT R6-1–R6-4 (called R3-1..R3-4 in source text), R7, R8, and R9 (product/screenshot/functionality review, not yet posted in the historical tracker). The tracker maps these to D/O/UI findings and includes rebutted or conditional points, not all confirmed defects. | Preserve the review rounds and their original dispositions; retrieve and map every source comment individually. Do not convert refuted, conditional, roadmap or unverified claims into confirmed defects. The full historical source is `docs/comment-tracker.md` (not in repo since 20 Dec 2026) at the cited legacy snapshot. |

### PR #6 inventory precision and outstanding historical distinctions

- The source files preserve **D-01–D-45**, **O-01–O-17**, **F1–F15**, **P-1–P-16**, **R1–R11**, **NEW-01–NEW-04** and **C-1**. The current register's abbreviated inventory names many of these ranges but does not yet reproduce every row, source comment, status transition and proof level individually.
- The historical comment tracker defines proof levels P0–P5 and requires independent reviewer reproduction (P4) before closure; owner-Mac/real-model evidence (P5) is separately required where flagged. An author-reported fix or passing author-run tests alone did not satisfy closure.
- Historical R1 findings included: local model endpoint; float money; plaintext after encryption; invoice/due-date ambiguity; medical extraction truncation; migration atomicity; library limits; CI failures; prompt injection/tool permissions; model configuration; large upstream responses; benchmarks; and regression tests including Mac/Docker. Several were closed, several partial, and some required Mac/model evidence.
- Historical O-series items included currency precision, plaintext remnants on real user data, large-response streaming/memory, real ingestion/model performance, date-role ambiguity, workflow/undo, owner-rule exceptions, consent/prompt-injection, real-model verification, older-release migration/rollback, report/extraction completeness, announced truncation, pre-upgrade Images copy, sealed handover/key handling and date-source provenance. Their statuses varied; the legacy tracker must be used for exact status.
- The original `docs/defects.md` (not in repo since 20 Dec 2026) and `docs/comment-tracker.md` (not in repo since 20 Dec 2026) contain the detailed D/O rows and review mapping. The original `docs/coverage-matrix.md` (not in repo since 20 Dec 2026) contains the 541-entry file-by-file coverage status. These source documents are the authority for legacy details; this new register is an index and does not replace their full history.
- The historical legacy coverage matrix's 541 entries are **not** the current Atlas 266-file audit scope. They are a separate legacy branch/change-set count and must never be merged into or substituted for the current repository's file inventory.


## Third historical recovery — PR #6 open issues and unverified deployment/security gates

Source: original `docs/defects.md` (not in repo since 20 Dec 2026), `docs/security-deployment-review.md` (not in repo since 20 Dec 2026), `docs/ui-review.md` (not in repo since 20 Dec 2026), `docs/testing.md` (not in repo since 20 Dec 2026), `docs/design.md` (not in repo since 20 Dec 2026) and `docs/reconciliation.md` (not in repo since 20 Dec 2026) at legacy snapshot `c92f5bf471d78695e539e5676973adda048095cc`. These are individually recorded because the prior short inventory did not preserve the actual open/partial status. The original source files remain authoritative for historical dispositions.

### O-series: unresolved or conditional items

| ID | Severity | Category | Historical state and exact gap | Required evidence / disposition |
|---|---|---|---|---|
| ATLAS-HIST-063 (O-1) | P2 | Finance currency support | Storage in hundredths does not support currencies requiring three decimal places (KWD/BHD etc.). Typed amounts needing a third decimal are refused; statement imports with non-zero third decimal are held back and cannot be proven. JPY zero-decimal is exact. | Decide whether supported account currencies require per-currency exponents; test statement ingestion and exact reconciliation. Preserve as a documented product limitation until resolved. |
| ATLAS-HIST-064 (O-4) | P2 | Memory / large responses | Historical 66 MB JSON response peaked at 329 MB (~5× response size); default limit was reduced from 500 MB to 100 MB, but streaming/bounded parsing was not implemented. | Benchmark realistic and adversarial payloads on target hardware; test bounded memory, cancellation and explicit oversize response. |
| ATLAS-HIST-065 (O-5) | P1 | Real-device performance / OCR / model quality | Reading speed, OCR accuracy and 3B local-model sorting quality had not been measured on owner's actual library/Mac; Finance categorisation had no corrections dataset for measurement. | Record owner-Mac workload, model/version, corpus size, OCR error rates, throughput, categorisation quality and memory/thermal results. |
| ATLAS-HIST-066 (O-6) | P2 | Document date semantics | Code cannot reliably distinguish invoice date, issue date, due date and payment date without semantic evidence; source line makes it reviewable but does not resolve role ambiguity. | Preserve unknown/ambiguous roles, display source evidence, test multi-date invoices and never infer a date role from proximity alone. |
| ATLAS-HIST-067 (O-7) | P2 | Undo / recovery | Routine additions had a journal and undo path, but a whole statement import had no single atomic undo; its payments had to be deleted individually. Real-model flow had not been run. | Design and test transaction-level import rollback/undo with durable audit trail; test partial import, restart and real model. |
| ATLAS-HIST-068 (O-8) | P2 | Consent language governance | English and Dutch yes/delete/undo word lists lived in code, conflicting with the no-hardcoding rule and limiting language extensibility. | Move policy vocabulary to versioned data/configuration with locale tests; retain strict whole-message confirmation semantics. |
| ATLAS-HIST-069 (O-9) | P2 | UI review completeness | UI review recorded a set of screenshot findings; some were fixed, some partly fixed, some intentional by design. The floating Ask-button fix had no scrolled phone screenshot verification. | Reconcile every UI-A through UI-L item to current implementation and screenshot evidence; keep intentional design decisions explicitly accepted. |
| ATLAS-HIST-070 (O-10) | P1 | Real-model prompt injection | Real-model resistance to malicious documents/tool-output prompt injection was explicitly not demonstrated; code-level tests and fake model tests were not equivalent to real-model red teaming. | Run a documented adversarial corpus on each supported local model; capture prompts, model version, tool calls, approvals and outcomes. |
| ATLAS-HIST-071 (O-12) | P1 | Upgrade / rollback | Upgrade tests used historical text dumps; Finance and Documents snapshots were development commits, not releases. Owner's actual older databases and rollback after a failed upgrade were not covered. | Obtain anonymised real-version fixtures, test every supported upgrade path, interrupted migration, backup restore and rollback. |
| ATLAS-HIST-072 (O-14) | P1 | Health extraction correctness | A model could return the upper/lower endpoint of a printed reference range as the measured result; substring presence was insufficient to prove the value was the result. | Parse test/result/reference-range structure; test boundary values, units, multiple rows and ambiguous layouts; preserve uncertain values as requiring review. |
| ATLAS-HIST-073 (O-16) | P1 | Plaintext hand-over / Docker | Sealed X25519 + ChaCha20-Poly1305 hand-over existed but was OFF by default and not built/run in Docker. Until enabled and verified, whole-text JSON hand-over remained plaintext in a shared Docker volume (mode 0600, deleted after ingestion). | Build and run both images on target Mac; prove volume contains only sealed files, key isolation, failure retention, ingestion and deletion behaviour. |
| ATLAS-HIST-074 (O-7 follow-up) | P2 | Routine write undo verification | The journal/undo path had not been exercised with the real model; the statement-import undo gap remained separate. | Cross-link HIST-067; do not treat fake-model/unit tests as end-to-end acceptance. |

### Security, deployment and operational gaps explicitly listed as not inspected or not run

| ID | Severity | Category | Historical gap | Required evidence |
|---|---|---|---|---|
| ATLAS-HIST-075 | P1 | Authentication / signed-call lifecycle | Token generation, expiry and reuse in `kit/sign.py` (not in repo since 20 Dec 2026) and Atlas token fetch were not inspected end-to-end. | Trace token minting, scope, expiry, rotation, replay and revocation across app boundaries; test tampering and clock skew. |
| ATLAS-HIST-076 | P1 | Web request security | CSRF and Origin/Host checks beyond Atlas tests, request-size limits and malformed JSON handling across every endpoint were not inspected. | Endpoint inventory plus adversarial tests for CSRF, Host/Origin spoofing, oversized bodies, malformed/deep JSON and error disclosure. |
| ATLAS-HIST-077 | P1 | Filesystem boundary | Path traversal, symlink handling and file-serving paths were not fully inspected beyond existing tests. | Threat-model every read/write/delete/serve path; test symlink swaps, traversal, hard links, TOCTOU and permission boundaries. |
| ATLAS-HIST-078 | P1 | Supply-chain / container security | Docker images and dependencies were not scanned as built images; pip-audit in CI did not substitute for image/OS package scanning. Finance and Atlas Dockerfiles were not read in the historical review. | Scan final images, OS packages, Python dependencies and SBOM; inspect every Dockerfile and pin/rebuild policy. |
| ATLAS-HIST-079 | P1 | Database key lifecycle | Database key creation, Keychain storage and rotation were only partly read; key recovery/rotation remained a critical architecture risk. | Prove key generation, Keychain ACLs, rotation, backup compatibility, loss recovery and no key leakage in env/log/process arguments. Cross-link HIST-045. |
| ATLAS-HIST-080 | P1 | Backup and restore | Backup/restore scripts were not inspected or run. | Test encrypted backups, integrity verification, restore to clean machine, interrupted backup, retention, key loss and disaster recovery. |
| ATLAS-HIST-081 | P1 | macOS integration security | Apple Mail integration and Apple Vision sandbox behaviour were not verified on target Mac. | Real macOS permission/TCC tests, least privilege, denied/revoked access, sandbox and file-scope verification. |
| ATLAS-HIST-082 | P1 | Local model configuration | Ollama configuration and host/network boundary were not fully verified on target Mac. | Verify bind address, firewall, authentication assumptions, no public endpoint, model download/update and offline operation. |
| ATLAS-HIST-083 | P1 | Operational failure recovery | Disk-full, Docker-unavailable, missing-model and interrupted-startup behaviour had no tests. | Fault-injection for each condition; prove fail-closed behaviour, no corruption/orphans, clear recovery instructions and safe retry. |
| ATLAS-HIST-084 | P1 | Installer / updater deployment | `up.sh` (not in repo since 20 Dec 2026), `down.sh` (not in repo since 20 Dec 2026) and autostart install/removal were not run; the existing up.sh test was a weak source-string check. First install, repeat install, upgrade and rollback of Docker deployment were untested. | Execute full lifecycle on clean macOS machine and recover from interrupted install/update; verify autostart removal and no destructive branch/data changes. |
| ATLAS-HIST-085 | P2 | Container volume at-rest protection | Named Docker volume lived inside Docker Desktop's disk image; the historical review noted FileVault was the only at-rest protection. | Document and test host-disk encryption assumptions, backup/export handling and residual data on uninstall. |
| ATLAS-HIST-086 | P2 | Security verification coverage | Historical security review was static or fake-tested in several areas; no claim of end-to-end Mac/Docker verification was justified. | Map every security control to static review, unit test, integration test, real deployment test and owner acceptance separately. |

### Additional historical UI observations retained as traceability obligations

These were documented as UI-A through UI-L in `docs/ui-review.md` (not in repo since 20 Dec 2026); some were later fixed or intentionally accepted. Do not reopen as current defects without checking current UI, but preserve their evidence trail.

- UI-A: Travel hero gradient and Finance sparkline fade conflicted with the one-accent/no-gradient rule.
- UI-B: Health values used decimal commas while chart axes used decimal points.
- UI-C: pluralisation error (“1 reports”) and misleading “0 medicines”.
- UI-D: floating Ask button covered content on phone; the 120 px padding fix was not visually checked with a scrolled phone screenshot.
- UI-E: “142% monthly vs before” lacked a clear comparison period.
- UI-F: empty “Due in 3 weeks €0 / 0 payments” cards consumed dashboard space.
- UI-G: six status pills plus Update wrapped on narrow widths.
- UI-H: standalone app stubs/empty Finance shell could confuse first-run users; later accepted by design with Open Atlas link.
- UI-I: Photos showed green connected status while no photo drive was connected.
- UI-J: pending changes were presented as typed “yes” note, inconsistent with Photos' Confirm button; later Yes/No controls added.
- UI-K: empty calendar month used large blank grid and pushed “Coming up” below fold.
- UI-L: empty first-run Finance dashboard did not make the first step sufficiently obvious; later checklist added.

### Register completeness warning

The historical source register contains D-01–D-45 with detailed descriptions, evidence, fixes and tests; O-1–O-17 with explicit open/resolved/partial states; the review tracker includes rejected/conditional claims as well as confirmed findings. The earlier Genesis register only indexed these ID ranges and did not reproduce their individual records. This omission is now explicitly acknowledged. The original legacy files at `c92f5bf471d78695e539e5676973adda048095cc` must remain linked as primary historical evidence. Do not treat the legacy statuses as current Atlas status or assume fixes carried over to the present repository.


## HIST-087 — Complete source-history archive and reconciliation obligation (2026-11-23)

**Status: ARCHIVED — ITEM-BY-ITEM RECONCILIATION STILL OPEN.** The previous register was not a complete record of the GitHub history. Full source material has now been preserved on this branch in the following files:

- `docs/genesis/HISTORICAL_PR6_SOURCE_ARCHIVE.md` — verbatim legacy PR #6 `docs/defects.md` (not in repo since 20 Dec 2026), `docs/comment-tracker.md` (not in repo since 20 Dec 2026), `docs/reviews.md` (not in repo since 20 Dec 2026), `docs/coverage-matrix.md` (not in repo since 20 Dec 2026), and `docs/requirements.md` (not in repo since 20 Dec 2026) from snapshot `c92f5bf471d78695e539e5676973adda048095cc` (5 files; 1,054+ source lines; 112,770 characters).
- `docs/genesis/HISTORICAL_PR6_CONVERSATION.md` — all 41 PR #6 conversation comments (119,327 characters).
- `docs/genesis/HISTORICAL_PR7_CONVERSATION.md` — all 64 PR #7 conversation comments (223,374 characters), including architecture review, owner decisions, collaboration protocol, delivery planning, hardware/model/runtime decisions, privacy and recovery constraints.
- `docs/genesis/HISTORICAL_PR8_CONVERSATION.md` — all 192 PR #8 conversation comments (662,256 characters), including successive developer status claims, review responses, owner instructions and acceptance decisions.
- `docs/genesis/HISTORICAL_PR8_REVIEW_THREADS.md` — all 53 submitted PR #8 reviews and all 58 inline threads / 63 inline comments (233,209 characters), with path, line, resolved/outdated metadata and full comment text.
- `docs/genesis/HISTORICAL_PR9_CONVERSATION.md` — the PR #9 closure record.
- `docs/genesis/HISTORICAL_PR10_CONVERSATION.md` — the Stage 3 independent challenge handoff and closure record.

### Retrieval counts and important correction

- PR #6: 41 top-level conversation comments; no inline review threads returned by the GitHub thread endpoint.
- PR #7: 64 top-level conversation comments; no inline review threads returned by the GitHub thread endpoint.
- PR #8: 192 top-level conversation comments (refreshed after the audit handoff comments), 53 submitted reviews, 58 inline threads, and 63 inline comments. At fetch time 21 threads were resolved and 37 unresolved. Earlier register entries indexed the 37 unresolved threads, but the 21 resolved threads and complete review/comment bodies were not all represented there.
- PR #9: 1 conversation comment. PR #10: 1 conversation comment. No inline threads/reviews returned for either.
- The 541-entry legacy coverage matrix belongs to the PR #6 historical snapshot. It must not be presented as the current Atlas 266-file inventory.

### Mandatory reconciliation work

1. Parse every legacy D-01–D-45 and O-series entry, each R1–R9 / Gemini review item, every comment-tracker P/R/NEW/C entry, and all UI-A–UI-L items into stable canonical IDs. Preserve original IDs and exact historical disposition.
2. Reconcile every PR #8 review submission and all 58 inline threads against current HEAD. Do not equate resolved/outdated with verified fixed; preserve the fix claim, exact fixing SHA, test evidence, and independent verification status separately.
3. Reconcile PR #7 architecture review findings and all owner decisions, including single-app boundary, Finance/Health isolation, no cloud inference, MLX and ~27B benchmark direction, task-based model switching, platform/Core-language decision boundaries, backup/key recovery, scope, performance evidence, approval/undo/audit, migration and owner acceptance constraints.
4. Cross-reference PR #9 LLD challenge and PR #10 Stage 3 preparation challenge, including every design contradiction, missing acceptance gate and unverified owner-Mac/real-model condition.
5. Produce a traceability table: source record → canonical ID → affected requirement/design/API/code path → first-seen commit → current-head status → fix commit → regression test → independent review → owner acceptance if required.
6. Keep historical records even when superseded or fixed. Mark duplicate/related items as cross-links; never delete or silently merge away their history.

**Scope limitation:** This archive is exhaustive for the fetched GitHub PR discussion/review endpoints and the five named PR #6 source documents. It is not proof that every conversation across every ChatGPT/Claude session has been recovered, nor that all code files have been reviewed. Continue searching available prior context and repository branches/commits for additional sources.


## HIST-088 — Prior-conversation owner instructions and product decisions recovered (2026-11-23)

**Status: RECOVERED SUMMARY — FULL HISTORICAL CHAT COVERAGE NOT PROVEN.** A focused prior-conversation retrieval surfaced additional owner instructions and product/design decisions not fully represented by the PR archives. They are recorded in `docs/genesis/PRIOR_CONVERSATION_RECOVERY.md`.

Important records include:
- Collaboration contract: user is project manager; ChatGPT is planner/architect/integrator/reviewer; Claude is developer/tester/debugger/maintainer; exchanges should be PR-based and auditable.
- Explicit no-code constraint on 2026-11-19: documentation/architecture/reviews only; Claude owns coding/testing/debugging/maintenance.
- One Atlas app; consolidation/migration/retirement are developer actions; no destructive cleanup before architecture review/approval.
- Product direction: unified, local-first personal AI/chief-of-staff; macOS first, cross-platform-ready; Atlas Core plus specialist agents; broad life-domain coverage.
- High autonomy remains bounded by approval, permissions, auditability and recovery.
- UI direction from 2026-11-22: immersive, premium, futuristic, expressive, never cluttered; user rejected boring/crowded direction and required Documents/design cleanup.
- Historical architecture risks: Finance/Health privacy isolation, backup/restore and key recovery, target-hardware performance evidence, excessive first-release scope, reuse of consent/undo/audit/ingestion, local model runtime verification, connector and automation workflow safety.
- Proposed latency targets and other assistant-authored proposals are not owner-approved acceptance criteria unless confirmed in PR history.

**Limit:** Personal-context retrieval returned selected prior records, not a complete transcript export. Do not claim all historical ChatGPT conversations have been recovered. Continue reconciliation against PR #6–#10 archives, current Genesis documents, repository branches/commits and any additional available prior context. Preserve source/date and distinguish owner decisions from assistant proposals and Claude claims.


## HIST-089 — Complete repository PR inventory and current-scope correction (2026-11-23)

**Status: INVENTORY RECOVERED — ITEM-BY-ITEM AUDIT STILL OPEN.**

A repository-wide PR search found **10 pull requests**, not only Atlas/Genesis PRs #6–#10:

- PRs #1–#5 are Dependabot workflow-update PRs (setup-python, gitleaks-action, checkout, upload-artifact, setup-node). All five are closed and unmerged; each changes only `.github/workflows/ci.yml`. Their comments and dispositions are preserved in `docs/genesis/DEPENDABOT_PR1-5_ARCHIVE.md`. They are CI/supply-chain maintenance history and must be checked against the current workflow, but are not automatically Atlas feature defects.
- PRs #6–#10 are the Atlas/Genesis audit, architecture, foundation, LLD and Stage 3 preparation records archived in the existing files listed under HIST-087.

**PR #8 current discussion counts (rechecked 2026-11-23):** 200 top-level issue comments, 53 submitted reviews, 58 inline review threads, and 63 inline comments. Of the 58 inline threads, 21 are resolved and 37 unresolved at the time of capture. The archive files `HISTORICAL_PR8_CONVERSATION.md` and `HISTORICAL_PR8_REVIEW_THREADS.md` contain these sources; archive IDs were checked against the current 192 top-level comments and all 192 were present. Do not add 53 reviews to the issue-comment count or confuse the 63 inline comments with thread count.

**Current PR #8 changed-file inventory: 275 paths** returned by GitHub's paginated changed-filename endpoint. This supersedes the earlier informal 266-file figure for the current PR snapshot. The 541-entry legacy coverage matrix is still the distinct historical PR #6 inventory. These are three different counts and must not be conflated:
1. PR #6 legacy coverage matrix: 541 entries.
2. Previously referenced current review scope: 266 files (historical count, exact snapshot must be identified).
3. Current PR #8 changed-file list: 275 paths (rechecked 2026-11-23; includes newly added documentation/archive paths).

Claude must establish the exact base/head SHA for each inventory and classify all 275 paths. Separate application source, tests, docs, generated/source archives, build/workflow/configuration, and assets. Preserve the original 266-scope list if it exists; do not silently replace it with 275 or assume the nine-path delta is only documentation without a path-level diff.

**PR inventory limitation:** the search endpoint returned PRs #1–#10; this is the complete returned result set for this repository at capture time, not proof that no branches, tags, commits, discussions, Actions runs, security alerts, or other repository artifacts contain additional evidence. Continue inspecting those sources.


## HIST-090 — Consolidated reviewer history and current coverage baseline (2026-11-23)

**Status:** OPEN — audit coverage not yet established.

The live PR #8 API at head `4269f6340af1d5c75ca132cab33500fd130db945` reports 276 changed paths, 53 review submissions (48 non-empty, five empty), 58 inline threads (21 resolved, 37 unresolved), 63 inline comments, and 43 outdated threads. All review submissions and inline comments are attributed to the repository owner's GitHub login; some developer replies carry Claude Code attribution. Do not describe these as 53 independent reviewers. Historical prior-chat context records Claude's review of nine Genesis documents and parts of Atlas, followed by a reported Stage 0/Stage 1 documentation acceptance. Those bounded approvals do not accept the current full implementation audit.

The 37 unresolved threads affect: `app/Sources/AtlasApp/AtlasApp.swift` (not in repo since 20 Dec 2026) (6), `core/src/atlas_core/macos.py` (7), `core/src/atlas_core/sandbox.py` (3), `app/Sources/AtlasKit/CoreLauncher.swift` (not in repo since 20 Dec 2026) (3), `core/docs/STAGE3_ACCEPTANCE.md` (11), `core/docs/MACOS_PROVIDERS.md` (1), `core/docs/STAGE3_HANDOVER.md` (1), `core/src/atlas_core/worker.py` (1), `core/src/atlas_core/transport.py` (1), `docs/genesis/STAGE-3-EXECUTION-PLAN.md` (1), and `core/src/atlas_core/egress.py` (2).

The 276-path inventory is not proof of review. The earlier 266 figure refers to a historical scope whose exact snapshot still needs path-level reconciliation. The 541-entry PR #6 legacy matrix is a separate inventory. See `REVIEW_COVERAGE_RECONCILIATION.md` (not in repo since 20 Dec 2026) for the detailed reviewer-role history, per-path unresolved-thread breakdown, remaining work and coverage statement. No exhaustive 276-file line-by-line review is claimed.


## HIST-090 — Repository branch inventory exposes unreviewed divergent work (2026-11-23)

**Status: BRANCH INVENTORY CAPTURED — FULL HISTORY AND DIFF REVIEW OPEN.** The repository has 12 branches at capture, including legacy Aperture/Orbit/Atlas, WIP Health, Genesis review branches, Stage 2, Stage 3 prep and Stage 4–6. Full branch heads, comparisons, audit leads and Claude actions are in `docs/genesis/BRANCH_HISTORY_RECONCILIATION.md`.

**Critical discrepancy:** PR #8's actual head is `genesis-stage2-foundation` at `4269f6340af1d5c75ca132cab33500fd130db945`; `genesis-stage4-6` is a separate divergent branch. Compare at capture: Stage 4–6 is 8 commits ahead / 104 behind the PR #8 branch, with 61 changed paths. It contains substantive new application/Core modules and tests for backup, storage, migration, Finance/Health records, action gateway, orchestration, browser automation, device sync, updater/signing and LaunchAgent. PR #8 body nevertheless says Stages 4–8 are on its branch. This branch/PR description inconsistency must be resolved explicitly; no silent merge or acceptance.

Other comparisons show separate Stage 3 prep and LLD branches with unique commits/docs. The legacy Aperture/Orbit/WIP branches contain additional design and audit signals (local-only/cloud gating, ingestion and indexing, Health freshness, undo/consent, exact-money handling, encryption migration, answer truncation, UI regressions, performance and deployment assumptions). These must be reconciled with existing historical records; commit subjects are leads, not proof of current behaviour.

**History limitation:** branch inventory is complete for the 12 branches returned by the endpoint at capture, but commit pagination is not yet complete for all branches. Several branches return 100+ commit pages. Do not claim all branch history has been recovered until pagination is exhausted and unique commits are reconciled.


**HIST-090 current inventory addendum (2026-11-23):** Subsequent concurrent documentation work added `docs/genesis/BRANCH_HISTORY_RECONCILIATION.md`; the live PR changed-path count is now 278. The 276/277 counts above are dated snapshots, not the current count. The new branch-history record identifies 12 branches and explicitly states that commit pagination and unique-commit reconciliation are incomplete. Treat this as an additional review queue; do not claim repository-wide history is exhausted.


## Current-head revalidation — 2026-11-23

**Head inspected:** `ec8d760bb6d16e40de932e5270e712386042545f` on `genesis-stage2-foundation`. This is a targeted continuation of the earlier review, not a fresh full-repository audit. Source and corresponding test files were inspected for the five existing findings below. No test suite was executed by this reviewer; test references below identify checked-in test code, not a passing run.

| ID | Current-head disposition | Evidence inspected | Remaining condition |
|---|---|---|---|
| ATLAS-SEC-014 | **PARTIALLY ADDRESSED — OPEN** | `core/src/atlas_core/egress.py`: `TaintSet.add()` now fingerprints every word of 4+ characters and two-word runs, including lower-case words; `leaks()` checks those fingerprints. | The implementation itself documents that 1–3-character words/names and paraphrases are not detected. This is not a complete fix for short private identifiers. Keep the P1 finding open until the threat boundary is explicitly narrowed/accepted or tests and implementation cover the missing cases. |
| ATLAS-ACT-015 | **SOURCE-LEVEL FIX PRESENT — TEST/CI REVALIDATION PENDING** | `core/src/atlas_core/browser.py`: workflow only implements `open`; `fill` and `press` return `interaction_not_available`. `core/src/atlas_core/browser_engine.py`: Playwright request gate permits only GET/HEAD. `core/src/atlas_core/browser_worker.py`: worker handler table exposes only `ready`, `open`, `close`. | The dangerous browser-side form/click primitives seen in the earlier finding are absent in the current source inspected. Confirm CI on this exact head and retain a regression test that proves attempted `fill`/`press` never reaches the engine. Do not infer general browser automation is implemented. |
| ATLAS-SEC-016 | **OPEN — NOT FIXED** | `core/src/atlas_core/browser_engine.py`: `SAFE_ENV` still explicitly passes `HOME` and `PYTHONPATH`; worker is a separate process but not OS-confined. The module relies on request routing and allow-list logic. | Same-user process isolation is not an OS security boundary. Prove filesystem/process/secret/network confinement for the full browser/driver process tree on target macOS, or keep general browser automation disabled. The docstring claim that the worker receives no home path is inconsistent with the actual `SAFE_ENV` allow-list and must be corrected by the implementation owner. |
| ATLAS-SEC-017 | **SOURCE-LEVEL FIX PRESENT — TEST/CI REVALIDATION PENDING** | `core/src/atlas_core/connectors.py`: constructor revokes each connector at startup; `link()` calls `_apply()`; `_apply()` enables only verdict `ok` and revokes for every other verdict; `check()` and `verify_all()` route results through `_apply()`. `core/tests/test_connectors.py` contains cases for unreachable-at-connect and later authorization revocation. | The previously reported “unreachable enables authority” path is no longer present in the inspected source. Confirm the referenced tests pass on this exact head and inspect the action gateway's connector authorization checks before changing this to VERIFIED FIXED. |
| ATLAS-OPS-018 | **SOURCE-LEVEL FIX PRESENT — TEST/CI REVALIDATION PENDING** | `app/Sources/AtlasKit/CoreLauncher.swift` (not in repo since 20 Dec 2026): structured pid record includes start time, socket and data directory; `verified()` checks process start time and command identity; force-kill path rechecks identity. `app/Tests/AtlasKitTests/ReapIdentityTests.swift` (not in repo since 20 Dec 2026) covers reused pid, other data directory/socket, malformed records and process identity change. | The earlier weak “command contains atlas_core.serve” check is replaced by stronger identity checks in the inspected current file. Confirm the Swift tests pass on this exact head and review failure modes around the identity-record write and process-start identification before verified closure. |

### Scope accounting correction

The live paginated PR filename endpoint now returns **278 changed paths**. The previously recorded 276/277 counts are historical snapshots, not the current inventory. The earlier “266 files” count remains a separate historical scope and has not yet been reconciled path-by-path. This targeted revalidation covers the five finding clusters above only; it does not establish a completed path-by-path audit.



## HIST-091 — Branch commit pagination exhausted; unique commit review remains open (2026-11-23)

**Status: PAGINATION COMPLETE — CONTENT REVIEW NOT COMPLETE.** GitHub's commits endpoint was paginated to exhaustion for all 12 branch heads returned by the repository branch endpoint. The snapshot yielded 6,905 branch-reachable commit entries (shared ancestry is duplicated): aperture 210; aperture-hardening 189; atlas 660; atlas-low-level-design-review 761; dependabot checkout 204; dependabot setup-node 210; genesis-architecture 761; genesis-stage2-foundation 1,093; genesis-stage3-prep 855; genesis-stage4-6 997; orbit 357; wip/health-freshness 608.

This is not 6,897 unique commits read. The commit subjects for selected recent ranges have been sampled as audit leads; the full commit messages, unique-SHA deduplication, commit diffs and unmerged branch contents have not been comprehensively reviewed. See `docs/genesis/BRANCH_HISTORY_RECONCILIATION.md`.

Latest PR #8 recheck after archive updates:
- Head branch `genesis-stage2-foundation`, head SHA `ec8d760bb6d16e40de932e5270e712386042545f`; base `atlas` at `7a3b4479bcbb27fb2bab570759ad14851c78e945`.
- 278 changed paths.
- 197 top-level issue comments; all 200 IDs were matched to `HISTORICAL_PR8_CONVERSATION.md`.
- 53 submitted reviews.
- 58 inline threads / 63 inline comments: 21 resolved, 37 unresolved.

Do not state that all code or all commit history has been audited merely because pagination was exhausted. Full unique commit/diff and current-scope source review remain outstanding.


## Continued review — Finance precision and Action Gateway restart semantics

**Head inspected:** `890536db2edf4db6265de14377782a4914095297`. This is another continuation of the historical findings, using current source and test files. No tests were executed.

### O-1 — three-decimal currency precision remains unsupported

**Disposition: OPEN / CONFIRMED IN CURRENT SOURCE.**

Evidence:
- `core/src/atlas_core/records.py`: `_MONEY` accepts exactly two fractional digits (`-?\\d{1,12}\\.\\d{2}`); `_check_money()` rejects other precision.
- `core/src/atlas_core/finance_calc.py`: `CENT = Decimal("0.01")`; `Tx.minor` multiplies by 100; `_minor_sum()` divides by 100.
- `core/src/atlas_core/policy-rules.json`: Finance amount is a money field but has no currency-specific minor-unit precision metadata.
- `core/tests/test_finance_calc.py`: tests explicitly require two decimals and reject `12.5`; there is no KWD/BHD three-decimal acceptance case.

**Finding:** this is not a generic Decimal-vs-float issue; arithmetic is exact for the supported two-decimal representation. The unresolved defect is currency semantics: the model cannot represent three-decimal currencies without losing or rejecting the third fractional digit. Either implement currency-aware minor units end-to-end or explicitly constrain the supported currency set and reject unsupported currencies at the boundary. Do not claim universal currency support.

### ATLAS-ACT-019 — Action Gateway execution state is not durable across restart

**Severity: P1 — OPEN.**

Evidence:
- `core/src/atlas_core/actions.py`: `_approvals`, `_done`, and `_idem` are in-memory dictionaries. `propose()` records completed actions and idempotency results only in `_done`/`_idem`; `undo()` resolves action IDs only through `_done`.
- `AuditFile` persists the hash-chained audit entries, but the constructor only accepts/reloads audit `history`; it does not reconstruct approvals, action receipts, undo state, or idempotency results from that history. In addition, `AuditFile.load()` returns `[]` when the file is missing, and an empty file also passes `_chain_ok([])`: deleting or truncating the entire audit file is indistinguishable from a first run because there is no external anchor for the last sequence/digest.
- `core/tests/test_actions.py`: the restart test creates a new gateway with `history=file.load()` and confirms the audit chain continues. It does not verify retry idempotency, pending approval survival, or undo receipts across restart.
- `ActionGateway.propose()` executes `spec.handler()` before calling `_log()` and `AuditFile.append()`. If the append/fsync fails after an external effect, the side effect has happened but the API returns an internal error; the in-memory idempotency entry is not durable and a retry after restart can execute it again. There is no durable intent record before the effect, nor a fail-closed audit-health state after append failure. The restart test retries with a new key, so it does not exercise same-key replay.

**Impact:** after a Core restart, an already executed external action may no longer have its idempotency receipt available; retrying with the same key can execute again. Previously issued approvals and undo handles also disappear. The audit log alone records that an action happened but is not an executable receipt or a safe replay guard.

**Required evidence/fix:** durable, atomic action/approval/idempotency/undo state or an explicit design that safely reconciles every side effect on restart; crash-window tests around handler execution, durable receipt write, response delivery, restart and retry. Never claim “exactly once” based solely on the current in-process cache.

### ATLAS-TEST-020 — Finance arithmetic test contains an always-true assertion

**Severity: P2 — OPEN.**

Evidence:
- `core/tests/test_finance_calc.py`, `test_sums_are_exact_where_floats_are_not()`: the assertion `by_month(... ) == expected or True` passes regardless of the calculated result. The following month-map assertion does independently check the expected result, but the always-true assertion is misleading and contributes no coverage.

**Required action:** implementation owner should remove the vacuous assertion and retain one clear exact expected-value assertion. This is a test-quality finding, not evidence that the Finance calculation itself failed.



## HIST-092 — Additional owner instructions and automation/mobile audit leads recovered (2026-11-23)

**Status: RECOVERED — AUTOMATION CLAIMS REQUIRE CURRENT-HEAD REPRODUCTION.** Focused prior-conversation retrieval recovered:
- Owner's 2026-11-19 direction: only one Atlas app; standalone Finance/Documents/Images identities obsolete as separate apps, while their functionality and data are preserved in Atlas.
- Owner's 2026-11-19 wording: “only personal work”; prior context says Atlas automates the owner's personal work/life, not its own development. This must be reconciled with canonical G-014's “personal and professional work”; do not infer that business/professional workflows are either included or excluded without resolving the wording.
- Owner's 2026-11-22 instruction to scrutinize automation connectors and agentic AI workflow because Claude's quality was uncertain.
- Historical assistant audit leads (not independently verified by this retrieval): dynamic registry/model tool calls and parallel execution; specialist orchestration scaffolded; retries partial; real connectors incomplete; browser/desktop automation not production-ready; timeout enforcement potentially missing; orchestration not wired end-to-end to production API; approval framework existed without complete owner action proposals; end-to-end plan/execute/verify/approve/recover evidence missing.
- Owner-accepted Atlas-owned automation direction; OpenClaw is not the foundation/dependency. Playwright/native macOS automation/Accessibility/visual fallback and isolated workers are architecture directions, not proof of implementation; general automation was deferred to Stage 6.
- Mobile chronology: owner asked for worldwide mobile access and selected iOS; current canonical decision record says macOS first, iOS only, Android out of scope. Secure remote access to owner-controlled Mac Core, enrolment/revocation, authentication, encrypted transport, lost-device handling, offline/cache/sync, notification privacy and unreachable state remain gated.

See the expanded source/provenance in `docs/genesis/PRIOR_CONVERSATION_RECOVERY.md`. Treat owner instructions as requirements; treat prior assistant audit statements as leads to reproduce against exact current code. Do not report a component as an end-to-end capability without testing the full chain: discovery, authentication, scope, policy, approval, execution, postcondition verification, receipt/audit, retry/idempotency, undo/compensation, failure recovery and revocation.


## HIST-093 — Latest PR #8 discussion archive refreshed (2026-11-23)

At this capture, PR #8 has **200 top-level issue comments**, **53 submitted reviews**, and **58 inline threads containing 63 inline comments** (21 resolved, 37 unresolved). All 200 top-level comment IDs were matched to `docs/genesis/HISTORICAL_PR8_CONVERSATION.md`. The PR changed-file endpoint still returns 278 paths. The branch history inventory is now 6,905 branch-reachable entries across 12 branch heads (shared ancestry duplicated), including 1,093 reachable entries on `genesis-stage2-foundation`; commit messages/diffs have not all been exported or independently reviewed.

The PR #8 branch/head moves whenever documentation is committed. Any final audit must cite the exact head it actually reviewed, re-fetch the PR changed-file list and review state at that head, and not rely on the historical counts above as timeless values.


## Exact-head continuation — 2026-11-24 (PR #8 head 7d4ac42)

The original snapshot above is not the current PR head. The following dispositions are revalidated against `7d4ac42bf537a10d950818fe91f855817c6c5ade` only for the source/test units named; other historical findings remain OPEN — REVALIDATE.

| ID | Severity | Exact-head disposition | Evidence / residual |
|---|---|---|---|
| ATLAS-ACT-015 | P1 | **VERIFIED FIXED — narrow bypass only** | `browser.py` rejects `fill`/`press`; real workflow path is read-only GET/HEAD. General browser automation remains unavailable. |
| ATLAS-SEC-017 | P1 | **VERIFIED FIXED — returned verdicts only** | `ConnectorHub._apply` grants only on `ok`, revokes on other returned verdicts. Exception path remains ATLAS-CONN-025. |
| ATLAS-SEC-014 | P1 | **PARTIALLY ADDRESSED** | 4+ letter word fingerprints, two-word passage runs, lowercase names, encoded URL/redirect tests present. Paraphrases and 1–3-character terms remain explicitly outside the guarantee; live egress stays disabled. |
| ATLAS-SEC-016 | P1 | **OPEN** | Browser worker passes `HOME` and `PYTHONPATH` in `SAFE_ENV`; no OS-enforced confinement of worker/Chromium process tree. |
| ATLAS-OPS-018 | P2 | **PENDING INDEPENDENT TEST VERIFICATION** | Swift launcher now records PID/start/socket/data-dir identity, rechecks before SIGKILL, and preserves a live socket. Do not close until exact-head lifecycle/identity tests and CI are mapped. |
| ATLAS-ACT-019 | P1 | **OPEN** | Approval, done/undo receipts, idempotency and revoked IDs remain in-memory; audit-history restoration does not restore execution state. |
| ATLAS-CONN-025 | P1 | **OPEN** | Explicit `ConnectorHub.check()` does not catch adapter exceptions and therefore can leave prior authority enabled. Revoke on exception; test that the action handler is not invoked. |
| ATLAS-CI-105 | P1 | **OPEN — current workflow failure** | Run 45388238509 fails macOS Core suite: two architecture tests reject unlabelled historical text / duplicate roadmap in archive docs; 1,401 passed, 3 skipped. See PR comment 7135079286. |

### Exact-head evidence limitation
The above is a targeted review, not a full-file or 278-path sign-off. The current CI run is failing; no test suite was executed locally by this reviewer. The model-worker macOS sandbox has hosted-runner evidence, but owner-Mac and real-Internet evidence are still absent. The browser worker is a separate boundary and remains open.


| ATLAS-EXACT-106 | P1 | Exact arithmetic / numeric correctness | `core/src/atlas_core/exact.py` — `Number.exact_decimal` | **OPEN — independently confirmed at source snapshot `4a09eca`.** Converting a large terminating `Fraction` by `Decimal(numerator) / Decimal(denominator)` uses the default Decimal context precision (28), while the parser permits values up to the configured ~420-digit bound. A result over 28 significant digits can be rounded but returned as `exact_decimal` / `exact: true`. Existing tests do not cover this boundary. Construct the decimal without context rounding or use a derived local precision; add >28-digit and maximum-bound round-trip tests. PR review **6041587567**. |


## Exact-head app review continuation — 2026-11-24 (PR #8 head 1af9af98195e7019df766189cf1406215fa5b3b4)

These findings were reproduced by reading the complete 696-line `app/Sources/AtlasApp/AtlasApp.swift` (not in repo since 20 Dec 2026) and the complete 19-line `app/README.md` (not in repo since 20 Dec 2026) at the stated PR head. They are documentation/source findings only; no application code or tests were changed and no tests were executed.

### ATLAS-DOC-052 — macOS app README contradicts current CI evidence
**Severity: P2 — OPEN.**

The README correctly says a human has not walked through the UI, but it also says “The app has not been run: no window … has been seen”, says the Swift launcher/client has not been tested against a real child Core, and says packaging the Core into the app is not built. At this head, `.github/workflows/ci.yml` has a macOS `app` job that runs `scripts/package_mac.sh` (not in repo since 20 Dec 2026), launches the packaged Atlas executable, checks the Core socket/process lifecycle and captures a screenshot; the `mac-ui` job runs the macOS accessibility UI test; the `macos` job runs `swift build` and `ATLAS_CI_PYTHON=… swift test`, including `EndToEndTests.swift` (not in repo since 20 Dec 2026) against a real Python Core. The README must distinguish automated hosted-CI launch/UI audit from a human owner-Mac walkthrough, and describe packaging as implemented/tested in CI while keeping signing/notarisation, real TCC/Mail and owner-Mac acceptance as gaps. Existing PR comment: 6045284683.

### ATLAS-APP-052 — cancel can target the previous task during a new submission
**Severity: P2 — OPEN.**

In `AppModel.ask()`, a new submission sets `busy = true` and awaits `client.ask(...)` before assigning the returned identifier to `currentTaskID`. The prior `currentTaskID` is not cleared before that await. `cancel()` cancels whatever identifier is currently stored. If the user starts a second task and presses Stop before the new `client.ask` returns, the Stop action can cancel the previous task instead of the newly submitted task (or no-op if the prior task is already terminal). Clear/replace the identifier atomically with submission state and bind Stop to the active turn; add a deterministic delayed-response regression test.

### ATLAS-APP-053 — failed Undo is silently treated as success
**Severity: P2 — OPEN.**

`AppModel.undoLast(domain:)` discards the result of `client.undo(actionID:)` with `try?`, then clears `undoActionID` and `undoLabel` unconditionally. A Core/network/authorization failure therefore removes the only retry affordance and gives the UI no indication that the undo did not happen. Preserve the undo handle and show an error unless the Core confirms success; add a failure-path test.


### ATLAS-TEST-054 — macOS accessibility test can suppress a contrast failure using unrelated pixels
**Severity: P2 — OPEN.**

Evidence: `app/xcode/AtlasMacUITests/AccessibilityAuditTests.swift` (not in repo since 20 Dec 2026), `measuredContrast(_:_:)` and the `.contrast` exemption in `testTheFirstScreenAPersonSeesPassesTheAccessibilityAudit()` (blob `0059680d01bb94838b459e98d0a8606c434895c9`, inspected at PR head `58ffc5ba4b31a3435fdbb76e9e6f85619a5a8896`). The helper takes the single darkest and lightest pixels anywhere in the entire element frame and treats their ratio as the text/background contrast. Those extrema need not be the foreground glyph and its actual adjacent background; another icon, border, antialiasing pixel or unrelated region can make the ratio exceed 4.5:1 and cause the audit finding to be suppressed. Use a defensible foreground/background sampling method or do not suppress the system contrast finding; add controlled low-contrast/high-contrast fixtures proving the exemption cannot false-pass.

### ATLAS-TEST-055 — macOS accessibility audit does not wait for or assert the intended first screen
**Severity: P2 — OPEN.**

Evidence: the UI test waits a fixed eight seconds after window existence, then asserts only that `app.staticTexts` is non-empty before running the audit. The app's startup/“starting” state can satisfy that assertion; a slow Core/onboarding transition can therefore leave the test auditing a transient screen while reporting that the first owner screen passed. Replace the fixed sleep with a bounded wait for a stable, expected screen/state (and assert the required owner/onboarding marker) before capturing the screenshot and running the audit. Preserve a timeout failure with useful diagnostics.


### ATLAS-APP-056 — Activity screen omits the Core attention feed
**Severity: P2 — OPEN.**

Evidence: `app/Sources/AtlasApp/Screens.swift` (not in repo since 20 Dec 2026) `ActivityView.body` (blob `9b5ad87b6b762201a33b4af4737b2ff655145deb`, inspected at PR head `ea2ba5acd92237e3b2f2cc583f04ad47f45c06e9`), together with `AppModel.loadAttention()` and `ActivityItem.fromAttention()`. The Core attention feed is loaded into `model.attention`; Home combines `model.activity + model.attention` for “Needs your attention”. ActivityView instead constructs its list from `ActivityFeed.merged(model.activity)` alone, so Core-generated attention items (currently calendar-conflict risks) are absent from the Activity screen despite its subtitle promising “what needs your decision”. Merge both feeds with the existing deduplication rule and test that an attention-only item appears in Activity without duplicating a matching event.


### ATLAS-APP-057 — Approval terminal state has no explicit in-sheet completion action; dismissal needs UI verification
**Severity: P3 — POTENTIAL / VERIFY.**

Evidence: `app/Sources/AtlasApp/Components.swift` (not in repo since 20 Dec 2026) `ApprovalSheet` (blob `0e52e88c6833ca04e3f34d2c241163fc4b44d15b`), `app/Sources/AtlasApp/Shell.swift` (not in repo since 20 Dec 2026) `RootView.approvalBinding` (blob `f2b033590dc4dab646078f0c359dd61a92b18399`), and `app/Sources/AtlasKit/Approval.swift` (not in repo since 20 Dec 2026) `ApprovalFlow.declined()` (blob `7ce1093ebee791911cec3444f4409644d88c24fc`). Decline changes the flow to `.declined`; the sheet then renders only a static “Declined. Nothing was done.” notice. The sheet exposes no explicit Done/Close callback, and the RootView binding dismisses only when its item is set to nil. The only explicit pending-state cancel shortcut is attached to Decline, whose state transition is no longer available after decline. The platform may still provide a standard sheet dismissal affordance; this source inspection alone does not prove the user is trapped. Verify with a macOS UI test that declined/completed/failed/expired/invalidated states can be dismissed and the app remains usable; add an explicit in-sheet Done/Close action if the platform does not provide a reliable route.


### ATLAS-VOICE-057 — speech-engine startup failure leaves the input tap and request uncleared
**Severity: P2 — OPEN.**

Evidence: `app/Sources/AtlasApp/Speech.swift` (not in repo since 20 Dec 2026), `SystemSpeech.start(partial:finished:)` (blob `67c6f119059be0b3f939710249857f9786683d4a`, inspected at PR head `9af6e7a25a1c3e29b0fa0f986f9c245933d3dc0e`). The method installs an audio input tap and stores the recognition request before calling `engine.start()`. If `engine.start()` throws, it calls `finished(.failure(.interrupted))` but does not remove the installed tap or clear `request`/`task` through `teardown()`. This leaves partially initialized audio-capture state after a failed start and makes retries depend on later cleanup. Call teardown on the catch path and add a test using an injectable audio-engine/start failure seam to assert tap/request cleanup and successful retry.




### ATLAS-CORE-062 — CoreClient accepts a successful task response with no task ID
**Severity: P2 — OPEN.**

Evidence: `app/Sources/AtlasKit/CoreClient.swift` (not in repo since 20 Dec 2026), `ask(question:scope:)` (blob `c5d6748a0c8ebe148619da72608f8871fc80a28b`, inspected at PR head `cb472a1e9b9b6572f501e9391473fd3344ec83c0`). A successful HTTP response whose JSON object omits `task_id` or supplies a non-string value is converted to the empty string and returned as if submission succeeded. The caller then stores/polls/cancels an invalid task identifier rather than surfacing a malformed Core response. Related required fields also silently default: `state()` maps a missing state to `failed`, `passage()` maps a missing text field to an empty string (which AppModel can display as available evidence), and `attention()`/`devices()` map missing collection fields to empty lists. Require contract-valid task IDs, states, passage text and collection fields; throw a controlled invalid-response error instead of presenting malformed success as valid empty data. Add malformed-200-response tests for each required field.

### ATLAS-FIN-063 — zero spending delta is described as “more”
**Severity: P3 — OPEN.**

Evidence: `app/Sources/AtlasKit/Finance.swift` (not in repo since 20 Dec 2026), `FinanceOutcome.from(_:) ` (blob `5da7d8dc16fb79e4a1cfd225811f72f23d79f7fd`, inspected at PR head `cb472a1e9b9b6572f501e9391473fd3344ec83c0`). The comparison direction is selected only by `delta.hasPrefix("-")`; a zero delta therefore produces “€0.00 more than the month before”. Handle zero as “the same as” (or omit the direction) and cover zero/negative-zero cases in FinanceTests.


### ATLAS-PAIR-065 — duplicate pairing query parameters crash invite parsing
**Severity: P2 — OPEN.**

Evidence: `app/Sources/AtlasKit/Pairing.swift` (not in repo since 20 Dec 2026), `PairingInvite.parse(_:) ` (blob `ffcac447acf9c701962d5ca237d2ba9f72bfbad0`, inspected at PR head `b7e60221178607ceca873fe83c30fb858cee7a45`). Query items are converted with `Dictionary(uniqueKeysWithValues:)`. Swift traps if the invite contains duplicate parameter names (for example, two `code` parameters), so malformed/untrusted QR or pasted invite text can terminate the phone app instead of returning “not an Atlas pairing code”. Reject duplicate names explicitly before building the dictionary; add duplicate-code/fingerprint/address regression cases. This applies to repeated `code`, `fp` or `addr` query items, not only duplicate `code`.

### ATLAS-PHONE-064 — a paired phone can report “online” when no transport exists
**Severity: P2 — OPEN.**

Evidence: `app/Sources/AtlasKit/PhoneEngine.swift` (not in repo since 20 Dec 2026) (blob `f1beb87d001f0daafd8e3bc3b841dc476ba12215`, inspected at PR head `b7e60221178607ceca873fe83c30fb858cee7a45`). Initial `link` is set to `.online` solely because a vault entry exists. If `transportFor(device.address)` returns nil, `records()` returns unavailable and `sync()` returns offline without changing `link`; `ask()` likewise returns not-paired/local failure without updating the link. A paired but unreachable phone can therefore continue presenting a stale online state. Set the link to offline when transport construction fails and distinguish “paired” from “currently online”; add a no-transport test for records/sync/ask.


### ATLAS-HTTP-066 — remote response size limit is checked after the body is fully buffered
**Severity: P2 — OPEN.**

Evidence: `app/Sources/AtlasKit/HTTPTransport.swift` (not in repo since 20 Dec 2026) and `app/Sources/AtlasKit/Transport.swift` (not in repo since 20 Dec 2026) (blobs `42e491ccda9d4f516332564e30926d19a95d3f89` and `9cace9872487c2bc3a1cd439e60c3fdcf4eb27ef`, inspected at PR head `33c0301905addc059aef0b63098c7987738e1327`). `RemoteHTTP.maxReply` is checked only after `URLSession.dataTask` has accumulated the complete response in memory; a remote endpoint can therefore send an arbitrarily large body before the 4 MB check runs. The Unix socket transport also appends response chunks without any cap. Enforce a streaming byte limit while receiving (cancel immediately when exceeded) in both transports, and test a body larger than the limit without buffering it all.

### ATLAS-VOICE-067 — repeated taps while permission is pending can start multiple dictation sessions
**Severity: P2 — OPEN.**

Evidence: `app/Sources/AtlasKit/Voice.swift` (not in repo since 20 Dec 2026), `VoiceSession.toggle()` (blob `7ce1093ebee791911cec3444f4409644d88c24fc`, inspected at PR head `33c0301905addc059aef0b63098c7987738e1327`). The method guards only `state.isListening`; while state is `.asking`, another tap starts another asynchronous permission request. Each granted callback independently sets listening and calls `input.start`, so delayed permission callbacks can launch overlapping recognition sessions. Make asking/listening a single-flight state (and define cancellation/late-callback behavior); add a delayed permission fake test that taps repeatedly and proves only one start occurs.


## Exact-head Swift client and transport review — 2026-11-24

### ATLAS-TEST-069 — end-to-end tests delete real Atlas Keychain items on the developer Mac
**Severity: P1 — OPEN (destructive test isolation failure).**

Evidence: `app/Tests/AtlasKitTests/EndToEndTests.swift` (not in repo since 20 Dec 2026) and `app/Tests/AtlasKitTests/PhoneTests.swift` (not in repo since 20 Dec 2026) (blobs `c9285731aa996a43e0148aa774049a7c69931f03` and the current PhoneTests blob at the same review head `6d975573b63456c7702c573fdb58fb8fe95a11b7`). Both test suites invoke `/usr/bin/security delete-generic-password -s <service>` for production Atlas service names (including task-store, designation-store, finance/health and record/index stores) before and after tests. These are not scoped to a test keychain or test-specific service namespace. When a developer runs the E2E tests locally with `ATLAS_CI_PYTHON` set, the tests can delete the actual Atlas secrets/keys from that Mac's Keychain, potentially making existing encrypted data unreadable.

This also affects `core/tests/test_macos_native.py` (not in repo since 20 Dec 2026) (blob `589f78ba21f45a3e892f7b39e1857c73356119c0`): `test_the_task_store_key_provider_provisions_reads_and_never_replaces_the_real_item` unconditionally deletes production `atlas-task-key`, and the designation-anchor round-trip test unconditionally deletes `atlas-designation-anchor`. In addition, `test_the_production_core_starts_enrols_indexes_withdraws_stops_and_restarts_on_a_real_mac` checks and cleans only six `KEY_NAMES` plus the anchor, but `host.KEY_NAMES` (blob `7c0620c7deadadc0065c86283aec40f519dd04d4`) provisions Finance/Health record and index keys and per-native-domain index keys too. Those extra fixed `atlas-*` items are neither preflighted nor deleted, so a local run can reuse existing production keys or leave new ones behind. Use an isolated temporary Keychain/search list or a dedicated test service namespace; prove pre-existing production service items survive every native test. Inline review comments **6046505559** posted.

### ATLAS-DOC-070 — checked-in XcodeGen project says it is not checked in
**Severity: P3 — OPEN.**

Evidence: `app/xcode/project.yml` (not in repo since 20 Dec 2026) (blob `e9a540c146e1dd3b8a2f3614b637407f727bb643`, re-read at PR head `98e333b9904bf6906a9211f81524feb6234f2bf4`). Its opening comment says “nothing here is hand-edited or checked in”, but this YAML file is itself tracked in the repository and is a PR changed path. Correct the wording to say the file is generated by XcodeGen and should not be edited manually, while acknowledging that the generated specification is committed.


### ATLAS-PHONE-072 — an in-flight read can repopulate the phone cache after Unpair
**Severity: P1 — OPEN (privacy/data-erasure race).**

Evidence: `ios/AtlasPhone/PhoneModel.swift` (not in repo since 20 Dec 2026) (`unpair()` and detached `load(_:)`, blob `4c03781d402d8f1ce7cb150d16f0245694f5061a`) and `app/Sources/AtlasKit/PhoneEngine.swift` (not in repo since 20 Dec 2026) (`unpair()`, `records(_:)`, `remember(_:_:)`, blob `f1beb87d001f0daafd8e3bc3b841dc476ba12215`), inspected at PR head `13f7904d6c8e04b63c0e91149d8df0876658fc21`. PhoneModel runs reads in `Task.detached`. If a read is in flight while the owner taps Unpair, `engine.unpair()` clears the vault, queue and all cache files, but the already-running `records()` call can still return and call `remember()`, writing the owner's records back to the cache after unpair completed. This violates the explicit guarantee that unpair erases all offline data. Serialize engine operations or use a pairing-generation token checked before every cache write; cancel/invalidate outstanding reads and test a delayed records response completing after unpair, asserting every cache remains erased.

### ATLAS-TEST-071 — iOS accessibility contrast exemption has the same false-pass flaw
**Severity: P2 — OPEN.**

Evidence: `ios/AtlasPhoneUITests/AccessibilityAuditTests.swift` (not in repo since 20 Dec 2026), `measuredContrast(_:_:)` and the `.contrast` exemption (blob `0fc5d4bee166b95ee258a64cf8f6d91d44300c09`, inspected at PR head `13f7904d6c8e04b63c0e91149d8df0876658fc21`). It calculates contrast from the lightest and darkest pixels anywhere in the element frame, not the actual text foreground and adjacent background. An unrelated pixel can make a low-contrast control pass and suppress the system audit finding. Use a defensible text/background measurement or do not suppress the issue; add controlled low-contrast/high-contrast fixtures.


### ATLAS-OFFLINE-071 — corrupted offline queue data is silently treated as an empty queue
**Severity: P1 — OPEN.**

Evidence: `app/Sources/AtlasKit/OfflineSync.swift` (not in repo since 20 Dec 2026), `OfflineQueue.init(store:)` (blob `d489f50d22fbd235407a0bd88279f2262c036208`). If the persisted queue bytes cannot decode as `[QueuedOperation]`, `try?` converts the error to nil and the initializer substitutes `[]`. The phone then reports zero pending changes; the next enqueue/persist can overwrite the corrupt original bytes. A crash/partial write or storage corruption can therefore silently discard queued offline edits with no recovery notice. Preserve the original bytes and expose a blocking/recovery state on decode failure; never present corruption as an empty queue or overwrite it automatically. Add malformed/truncated queue and subsequent-enqueue tests.


### ATLAS-BENCH-073 — ingest benchmark misreports peak RSS on macOS
**Severity: P3 — OPEN.**

Evidence: `core/bench/ingest.py`, `measure()` (blob `dee08e35145e8b166897f960800e9d3897fea5c1`, inspected at PR head `3412885e218f65665dd8023325800c226e612201`). It divides `resource.getrusage(...).ru_maxrss` by 1024 for every platform. macOS reports `ru_maxrss` in bytes while Linux reports KiB, so the emitted `peak_rss_mb` is approximately 1024 times too large on macOS. Normalize units by platform (or use a portable memory measurement) and add platform-specific tests/documentation.

### ATLAS-DOC-074 — Core README describes a much older, featureless repository snapshot
**Severity: P2 — OPEN.**

Evidence: `core/README.md` (blob `2c533cfaae18f64d60d318f9597ed98beb2ff97a`, inspected at PR head `3412885e218f65665dd8023325800c226e612201`). It says the Core has no ingestion, search or Mail reading, no real model, no Swift/SwiftUI, no remote/iOS access and no actions. The current PR/repository contains document and Mail ingestion/search, model/worker code, the Swift app, remote phone transport/iOS client and action/connector infrastructure. This is a material mismatch for the Core's entry-point documentation; rewrite it to describe the current repository and clearly distinguish implemented, test-covered, and not-yet-accepted capabilities.


### ATLAS-RECORD-072 — malformed record rows are silently dropped and can appear as an empty result
**Severity: P2 — OPEN.**

Evidence: `app/Sources/AtlasKit/Records.swift` (not in repo since 20 Dec 2026), `RecordsOutcome.from(_:) ` (blob `2a0c22aca0ad8f25574a251886ab3983abab80ac`). The parser uses `compactMap` to discard any record missing a required `id`, `title`, `date` or `version`, then returns `.empty` when no valid rows remain. A malformed non-empty Core response can therefore be presented as “No records yet”; a mixed response silently hides the malformed records without a partial-state warning. Validate the complete response and return a visible unavailable/partial state when any row is malformed; add all-invalid and mixed-validity response tests.


### ATLAS-CLIENT-076 — reference client accepts invalid task IDs and leaks transport exceptions
**Severity: P2 — OPEN.**

Evidence: `core/client/atlas_client.py` (blob `2abc2310aef2d9d4c489b1f26d83697c4a9945ec`, all 348 lines inspected at PR head `91a33a8d36f8403daa2cee42b1e6d719659c7548`). `ask()` returns `str(record["task_id"])` without checking that the value is a non-empty string; a JSON null becomes the literal task ID `"None"`, and malformed responses are accepted as successful submissions. In addition, `_json()` catches network failures only while sending/getting response headers; exceptions raised while reading the response body are not translated into the documented user-safe `ClientError`, so raw OSError/http.client exceptions can escape the reference client. Validate the task ID and normalize read-time transport failures; add malformed-task and mid-body disconnect tests. This is the same malformed-task-response class as ATLAS-CORE-062 in the Swift client.

### ATLAS-DOC-075 — contract module comment says API 1.1 is not served although runtime advertises it
**Severity: P3 — OPEN.**

Evidence: `core/src/atlas_core/contracts.py` (blob `a872b9eb7ad117a48d27a9ff44fd0dd7ba3b35cc`, inspected at PR head `91a33a8d36f8403daa2cee42b1e6d719659c7548`). The `VERSIONS` comment says 1.1 “is not among” the served versions, but `core/tests/test_contracts_frozen.py` asserts `SUPPORTED_VERSIONS == ("1.0", "1.1")` and `API_VERSION == "1.0"`. Correct the comment to distinguish supported versions from the default version.


### ATLAS-ACT-074 — an action with multiple approval effects is shown as only one category
**Severity: P2 — OPEN.**

Evidence: `core/src/atlas_core/actions.py`, `ActionSpec.category` (blob `0a690d3300ea62a8b4ac1e41605786e654bc665b`). When an action declares more than one approval-requiring effect, `category` returns `min(found)` and the `Outcome` exposes only that one integer category. For example, an action declaring both `external_send` and `spend` is presented as category 1 (external send) and omits the money-spending consequence from the owner approval preview. Reject multi-category specs until the approval contract/UI can show every consequence, or return and render the complete category set. Add a multi-effect action test that proves no consequence is hidden.

### ATLAS-ACT-075 — unknown actions and invalid undo attempts bypass the audit log
**Severity: P2 — OPEN.**

Evidence: `core/src/atlas_core/actions.py`, `ActionGateway.propose()` and `undo()` (blob `0a690d3300ea62a8b4ac1e41605786e654bc665b`). `propose()` returns `Outcome("refused", "unknown_action")` directly when no spec exists, without calling `_log`. `undo()` also returns directly for unknown IDs, already-undone actions and non-reversible actions. This contradicts the module's “every outcome is appended” audit guarantee and leaves rejected action/undo attempts invisible. Add content-safe audit entries for these refusals (hash or fixed code rather than untrusted free text) and tests proving the chain records them without logging payload content.


### ATLAS-MAIL-079 — unreadable Mail entries and subfolders are silently omitted from coverage
**Severity: P2 — OPEN (false-complete coverage).**

Evidence: `core/src/atlas_core/macos.py`, `EmlxMailbox._candidates()` and `_scan()` (blob `5cef615a78be156c1edfff73936b2e6eea11d325`, inspected at PR head `910f7fa02390c7c3a24abc215374343d27d22217`), together with `core/src/atlas_core/mail.py`, `MailIndex._list_bounded()` and `coverage()` (blob `ac47c347a655db553e2a3f7372c137af94bc5a3f`). The adapter catches an `OSError` from `os.scandir` and substitutes an empty directory, and catches an `OSError` opening any candidate file and simply continues. Those entries never reach MailIndex as malformed/failed rows, and the ListPage interface carries no indication that a subtree or candidate was skipped. MailIndex can consequently set `scan_state=done`, `scan_cut_off=0`, and report `complete=true` despite unreadable messages/subfolders. Surface identity-free skipped-entry counts or a partial-scan signal to MailIndex so coverage cannot claim complete when an item was omitted due to an access/read error; keep deliberate symlink/FIFO rejection safe and test unreadable file and nested directory cases.


### ATLAS-EGRESS-077 — DNS resolution is outside the egress timeout
**Severity: P2 — patch implemented, independent verification pending.**

One deadline covers every hop. DNS timeouts return a redacted unavailable result, and a fixed resolver limit caps outstanding system calls. The transport connects directly to the validated IP, verifies TLS for the original hostname and aborts the socket at the deadline. The synthetic tests cover stalled DNS, remaining redirect time and interruption at TLS, headers and body. No real Internet evidence is claimed.

Evidence: `core/src/atlas_core/egress.py`, `_resolve()`, `public_address()` and `EgressGateway._check_url()` (blob `0aa66a988a73b027ac1aa762da00bf60d6d533ae`). The configured request timeout is passed to the transport, but the real resolver calls blocking `socket.getaddrinfo()` without a deadline before the transport is invoked (and resolves again inside `UrllibTransport`). A slow or stalled DNS lookup can therefore hold the task beyond the advertised timeout indefinitely. Use a bounded resolver/deadline and ensure the same total deadline covers DNS, connect, TLS and body reads; add a stalled-resolver test.

### ATLAS-EGRESS-078 — text truncation at 200,000 characters is not reflected in the truncation flag
**Severity: P2 — patch implemented, independent verification pending.**

The response reports when the extracted-text cap is exceeded. `test_the_truncation_flag_reports_the_extracted_text_limit` checks HTML and plain text at and above the limit, below the byte cap.

Evidence: `core/src/atlas_core/egress.py`, `EgressGateway._get()` (blob `0aa66a988a73b027ac1aa762da00bf60d6d533ae`). `truncated` is set only when the raw response body exceeds `MAX_BYTES` (512 KiB), but the returned `WebDocument.text` is independently sliced to 200,000 characters. A text/html or text/plain response whose body is under 512 KiB but whose extracted text exceeds 200,000 characters is silently truncated while `WebDocument.truncated` remains false. Set the flag when either byte or extracted-text cap truncates, and test a body in the 200k–512k range.

### ATLAS-EGRESS-079 — malformed URL ports escape as raw ValueError instead of a typed refusal
**Severity: P2 — patch implemented, independent verification pending.**

`test_malformed_destinations_are_typed_refusals_before_dns` checks direct requests and redirects. A malformed destination produces a redacted typed refusal before DNS or a request to that destination.

Evidence: `core/src/atlas_core/egress.py`, `EgressGateway._check_url()` (blob `0aa66a988a73b027ac1aa762da00bf60d6d533ae`). Accessing `urlsplit(url).port` raises `ValueError` for non-numeric or out-of-range ports. That exception is not converted to `Denied`, so a malformed model/owner-supplied URL bypasses the gateway's typed refusal contract and can fail the task through an unhandled exception. Catch URL parsing/port errors and return a content-free `destination_not_allowed` refusal; test non-numeric, negative and >65535 ports and malformed IPv6 brackets.

### ATLAS-BACKUP-080 — restore drill deletes a pre-existing empty scratch directory
**Severity: P2 — OPEN.**

Evidence: `core/src/atlas_core/backup.py`, `run_restore_drill()` (blob `3b415da1c4572dcb88bfed8ba926c9fd50841fd2`). `restore_backup()` deliberately permits an existing empty target and leaves it in place; `run_restore_drill()` then unconditionally calls `shutil.rmtree(report.target)`. If the owner supplied an existing empty scratch directory, the drill deletes that directory even though it did not create it. Track whether the drill created the target and remove only that directory; add a test that an existing empty scratch folder survives a successful drill.

### ATLAS-BACKUP-081 — malformed manifest/key-bundle structures can escape as unhandled exceptions
**Severity: P2 — OPEN.**

Evidence: `core/src/atlas_core/backup.py`, `_load_manifest()`, `verify_backup()` and `recover_keys()` (blob `3b415da1c4572dcb88bfed8ba926c9fd50841fd2`). `_load_manifest` checks only that top-level `files` and `kdf` are dictionaries; it does not validate each file entry or required KDF fields. A syntactically valid JSON manifest with a list/string file entry reaches `entry.get(...)` and raises `AttributeError`; a decrypted JSON key bundle that is a list reaches `bundle.items()` and raises `AttributeError`. These malformed backups should return a content-free `BackupError`/`VerifyResult`, not crash the caller. Validate the complete manifest schema, allow-listed relative filenames, entry types and key-bundle schema; test malformed nested types and non-dict bundles.

### ATLAS-BACKUP-082 — restored plain files are not reverified after copying
**Severity: P2 — OPEN.**

Evidence: `core/src/atlas_core/backup.py`, `restore_backup()`, `_copy_state()` and `_check_copies()` (blob `3b415da1c4572dcb88bfed8ba926c9fd50841fd2`). Restore verifies every source file and the manifest MAC before copying, but after the copy `_check_copies()` reopens and checks only the databases. The plain files `clients.json` (not in repo since 20 Dec 2026) and `actions-audit.jsonl` are copied later and never compared with their manifest size/hash at the destination. A backup modified between initial verification and copy can therefore place an unverified client registry/audit file into the restored Core. Rehash every copied file at the destination (or copy from pinned, already-verified descriptors) before provisioning keys; add a deterministic swap-between-verify-and-copy test.


### ATLAS-CONN-083 — HTTP connector allow-list trusts a `.ts.net` suffix instead of the resolved private address
**Severity: P2 — OPEN (bearer-token egress boundary).**

Evidence: `core/src/atlas_core/connector_transport.py`, `_private()`/`permitted()` (blob `145f57c3635cacbbc469d27dfc3208400d90aeaf`, inspected at PR head `65575952ae9f0dba25d0482a492141a563bf8eeb`). Plain HTTP is permitted for any hostname ending in `.ts.net` without resolving it and verifying that every returned address is in Tailscale's shared address range. The request is then resolved by urllib at connection time and carries `Authorization: Bearer <token>`. If a `.ts.net` name resolves to a public address (including due to a poisoned or misconfigured resolver), the bearer token is sent over cleartext to that public destination. Resolve and pin the destination; allow HTTP for a Tailscale name only when all resolved addresses are in `100.64.0.0/10`, or require HTTPS.

### ATLAS-CONN-084 — connector HTTP requests inherit ambient proxy settings
**Severity: P2 — OPEN (credential routing).**

Evidence: `core/src/atlas_core/connector_transport.py`, `request()` (same blob, inspected at PR head `65575952ae9f0dba25d0482a492141a563bf8eeb`). `urllib.request.build_opener(_NoRedirect)` retains urllib's default `ProxyHandler`, so `HTTP_PROXY`/system proxy environment settings can route a connector request through an ambient proxy rather than directly to the owner-entered private endpoint. For explicitly permitted plain-HTTP local/private connectors, the proxy can observe the bearer token and request body. Use an explicit proxy policy (prefer direct/no-proxy for private connector endpoints, or require explicit trusted proxy configuration) and test with hostile proxy environment variables.

### ATLAS-CONN-085 — failed connector re-authentication does not revoke previously enabled actions
**Severity: P2 — OPEN (authority-state mismatch).**

Evidence: `core/src/atlas_core/connectors.py`, `ConnectorHub.link()` (blob `48ffecf9c8b46a23c892137f444fcdedf4c75399`, inspected at PR head `65575952ae9f0dba25d0482a492141a563bf8eeb`). The `unauthorised` branch sets health to `unauthorised` and returns a `not_connected` response, but does not call `_apply()`/`ActionGateway.revoke_connector()`. If a connector was already enabled, a failed re-link leaves its action authority active while the API tells the owner it is not connected. Route every non-`ok` verdict through the same revocation path, and add a test that first connects successfully, then re-links with a rejected credential and proves all actions are refused without network traffic.

### ATLAS-CORE-083 — Core.close closes stores after a timed join even if the worker is still active
**Severity: P1 — OPEN.**

Evidence: `core/src/atlas_core/app.py`, `Core.close()` and `_work()` (blob `6d653f5cedde2697b7184c83e0cec4922b8a17d9`). `close()` sets the stop event and joins each worker thread for only five seconds, but it does not check `thread.is_alive()` before closing indexes, task store, edits store and designation DB. A worker can be inside `service.run()` (local model inference) or an index scan longer than five seconds; close then closes its SQLite stores underneath it. The worker can subsequently access closed connections or lose task state. Shutdown must drain/cancel work safely and must not close dependencies while any worker/request still uses them; add a deterministic blocked-worker shutdown test.

### ATLAS-CORE-084 — Core construction failure releases the folder lock but does not close partially opened stores
**Severity: P2 — OPEN.**

Evidence: `core/src/atlas_core/app.py`, `Core.__init__()` and `_build()` (blob `6d653f5cedde2697b7184c83e0cec4922b8a17d9`). If `_build()` raises after opening `DesignationStore`, indexes or `TaskStore`, `__init__` only calls `_release_lock()` and rethrows. It does not close already-created SQLite connections or injected closers. The registered purge callbacks capture `self`, so a partially built object can retain cycles/resources after construction fails; a retry can encounter locked databases or leaked resources. Track construction stages and close every successfully opened resource in reverse order on failure; test an injected failure after each open stage and immediate successful rebuild.


### ATLAS-ACT-089 — connector revocation blocks new proposals but not undo handlers
**Severity: P2 — OPEN (revocation bypass).**

Evidence: `core/src/atlas_core/actions.py`, `ActionGateway.revoke_connector()`, `propose()` and `undo()` (blob `0a690d3300ea62a8b4ac1e41605786e654bc665b`, inspected at PR head `e970ec315257fe33722cb86c123bb61f639a6bfc`). `propose()` refuses actions whose `spec.connector` is in `_revoked`, but `undo()` retrieves the completed `_Done` and invokes `done.spec.undo()` without checking connector revocation. A connector can therefore be revoked after an action, yet the owner's later Undo can still call the connector's external undo handler. Refuse/defer connector-backed undo while revoked (or require a fresh successful connector check) and add a test that completes a connector action, revokes it, then proves the undo handler is not called.

### ATLAS-MAIL-088 — EMLX adapter materializes the entire mailbox before the paged index can apply its work bound
**Severity: P2 — OPEN.**

Evidence: `core/src/atlas_core/macos.py`, `EmlxMailbox._candidates()` and `_scan()` (blob `5cef615a78be156c1edfff73936b2e6eea11d325`), together with `core/src/atlas_core/mail.py`, `MailIndex._list_bounded()` (blob `ac47c347a655db553e2a3f7372c137af94bc5a3f`). The index advertises bounded paging/work and caps admitted messages, but the first `list_page(None, limit)` calls `_scan()`, which walks every directory, opens every `.emlx`, stores every identity in `found`, then sorts/materializes the entire mailbox in `_cache` before returning page one. `MAX_LIST_WORK` therefore does not bound filesystem traversal or adapter memory. A very large Mail store can consume unbounded memory and block the Core worker before MailIndex's limits take effect. Stream bounded candidates/pages or impose an explicit adapter-level file/work cap and return a partial-scan signal; add a large synthetic mailbox test that proves memory/work is bounded.


### ATLAS-EGRESS-091 — stale saved passage text is omitted from the research taint set when its source changes
**Severity: P1 — patch implemented, independent verification pending.**

The task store discards passage text at terminal state while preserving evidence references. Research now requires the original grant and exact passage version and refuses when either is unavailable. Integration tests in `test_research.py` cover edits, deletion, re-grant and withdrawal after the last passage read through the signed API with a synthetic transport.

Original evidence: `core/src/atlas_core/service.py`, `TaskService.research()` (blob `cad7623e0be574dda9e683c95c7ca461a2c1c588`, inspected at PR head `a9cda6704be9740f28c5c19c0e88fe4352220515`), and `core/src/atlas_core/egress.py`, `TaintSet.add()`/`leaks()` (blob `0aa66a988a73b027ac1aa762da00bf60d6d533ae`). The task checkpoint stores each exact passage text in `passage["text"]`—the same text the model saw. `research()` instead calls `resolve(evidence, d.sources)` to re-read the current source and `continue`s when the source changed or disappeared. A changed source makes `resolve()` raise `CitationError`, so the old saved passage text is not fingerprinted at all. The owner can then submit a research query containing that old private passage, and the egress gate will not detect it (unless the query also matches the question or another saved passage). Fingerprint the saved passage text unconditionally, and separately revalidate the current source/grant; never discard taint because a citation no longer resolves. Add a test that changes a document after a task completes and proves a query repeating the original saved passage is refused before transport is called.

### ATLAS-CORE-092 — read endpoints do not revalidate permission after reading and before returning content
**Severity: P1 — FIXED IN SOURCE, TEST EVIDENCE RECORDED 20 Dec 2026.** Each read path now checks the grant again before delivery: `service.py` `finance_summary` and `health_summary` run `policy.revalidate` after the read (lines ~1608–1730); `_gated_search` runs `permitted()` after the last material read (~1477–1505); `passage` re-checks `self.answer(task_id)` before returning the text (~1869–1897). Tests run 20 Dec 2026: `tests/test_finance_entry.py`, `test_finance_currency.py`, `test_api_v11.py`, `test_health.py`, `test_health_csv.py`, `test_evidence_answer.py`, `test_domains.py`: 206 passed, including `test_finance_entry.py::test_month_evidence_withdrawal_during_aggregation_withholds_every_source`, `test_finance_currency.py::test_archive_withdrawal_after_projection_withholds_all_counts_and_rows`, `test_api_v11.py::test_memory_source_withdrawn_during_preview_is_not_delivered`. `docs/REQUIREMENTS.md` UC-L19 is still **Partly built**; this audit does not change requirement status. The 2026-11-25 claim of architect passes was not confirmed (no architect is active).

Evidence: `core/src/atlas_core/service.py`, `finance_summary()`, `health_summary()`, `library_search()` and `passage()` (blob `cad7623e0be574dda9e683c95c7ca461a2c1c588`). The task pipeline and `answer()` revalidate grants at later boundaries, but these API read paths do not. Finance/Health decide once, then read records and return them without revalidating the same grant; Library Search revalidates before each source read but not after retrieval/before returning excerpts; `passage()` checks permission in `answer()` and then resolves/returns the citation text without a final check. A concurrent owner revoke (or token expiry during a slow read) can therefore complete before the response is sent while the endpoint still returns the just-read sensitive content. Revalidate the exact grant identity/ceiling and token expiry immediately before returning any content; on failure return denied/withheld. Add deterministic tests that revoke during each read/resolve and assert no data reaches the response.

### ATLAS-CONTRACT-107 — open object maps bypass the API 1.1 free-text contract guard

**Severity: P2 — OPEN (contract/test assurance gap).**

Evidence at PR #8 source head `caa7afd5b44ec12b02a096f9d1e556bb79d85224`: `core/contracts/atlas-contracts.1.1.delta.schema.json` (blob `bc607243b07a4c4e67b28d5f4fedfbff072b23e0`) defines `ActionRequest.properties.payload`, `ActionOutcome.properties.result` and `exact_payload`, `SyncRequest.properties.ops.items.properties.payload`, and `RecordList.properties.records.items.properties.fields` as bare `{"type":"object"}` schemas. With no `additionalProperties: false` or schema for additional values, JSON Schema accepts arbitrary nested keys and arbitrary strings in those maps. `core/tests/test_contracts_v11.py` (blob `b0feb79cf71002907fcad345ce0a7c47ab06defa`, lines 466–496) claims only `PassageText.text` and `ResearchResult.text` can carry free text, but `new_string_fields()` scans only explicit `type: string` nodes and does not detect open object maps; its test therefore passes despite these unconstrained payload/result/record maps. This does not prove the values are logged or leave the owner-only API; it means the contract and test do not enforce the stated boundary. Define closed action/domain-specific shapes, or explicitly classify each intentionally open map, document its owner-only/no-logging semantics and add tests that demonstrate the allowed content boundary.

### ATLAS-OPENAPI-108 — API 1.1 OpenAPI metadata and authentication semantics are stale/inconsistent

**Severity: P2 — OPEN (client contract ambiguity).**

Evidence at PR #8 head `ee874de3bfc3a3780cb0d52136d1ffd0b8541c42`: `core/contracts/openapi-1.1.yaml` (blob `b88d2dadaa258f9c3fde590ac67ae34e632ae156`) says in `info.summary` (line 6) that the Core still serves 1.0 only, while `core/src/atlas_core/api.py` selects 1.1 when requested and `core/tests/test_contracts_frozen.py` asserts `SUPPORTED_VERSIONS == ("1.0", "1.1")`. Its description (line 19) says all `x-atlas-status` operations are specification-only and no route serves them, while the per-operation annotations and current runtime identify served endpoints. More importantly, the root-level `security: SignedRequest` applies to `/v1/enrol` and `/v1/devices/pair`, although both summaries say they are unsigned and `CoreApi` routes them before signature verification (first-owner bootstrap and offer-code device pairing). These two operations need explicit `security: []` overrides and accurate security descriptions. Existing OpenAPI tests validate syntax, path/operation parity and version headers but do not test these descriptions or operation-level security exceptions. Review comments **6046224427** and **6046226450** were posted. No runtime exploit is asserted; the current defect is ambiguous/inaccurate client contract documentation.

### ATLAS-DOC-109 — storage ADR omits live stores and describes an unimplemented LaunchAgent as current

**Severity: P2 — OPEN (architecture/documentation drift).**

Evidence at PR #8 head `aa37ebe9a6034efc2b5cf295dd66fdfde31fc72a`: `core/docs/ADR_STORAGE_KEYS.md` (blob `e058e71359348f3b2bf88a38dde70382bd131e92`) lists only a subset of the Keychain inventory. `core/src/atlas_core/host.py` `KEY_NAMES` also provisions `edits-store`, `finance-records`, `finance-index`, `health-records`, `health-index` and per-native-domain index keys (with `model-record` loaded separately); the ADR does not account for these. Its backup inventory says tasks, client registry and own edits are backed up, but `core/src/atlas_core/backup.py` `DB_FILES` also includes `finance-records.db` and `health-records.db`, and `PLAIN_FILES` includes `actions-audit.jsonl` alongside `clients.json` (not in repo since 20 Dec 2026). Finally, the ADR says the Core starts as a user LaunchAgent, while `core/src/atlas_core/launchagent.py` (not in repo since 20 Dec 2026) only creates plist bytes and explicitly does not install/load it; the current macOS app starts the Core child through Swift `CoreLauncher`. Reconcile the key inventory, backup scope and actual launch lifecycle, or clearly label the LaunchAgent as an unintegrated proposal. Review comments **6046267112** and **6046268750** posted. No runtime acceptance is claimed.

### ATLAS-DOC-094 — document scan limits do not bound directory count or one-directory listing size
**Severity: P2 — OPEN.**

Evidence: `core/src/atlas_core/documents.py`, `Scanner._listing()` and `walk()` (blob `6c8bdb788464024da2cea39e6f74218ca07ce0c0`). `MAX_FILES` is enforced against `len(found)`, but subdirectories are queued without incrementing that count. A tree with arbitrarily many empty directories can grow `queue` without ever reaching the file cap. In addition, `_listing()` materializes and sorts every entry in one directory before `walk()` checks the cap. A single directory with millions of entries can therefore exhaust memory/time despite the advertised 20,000-file bound. Count directories and entries against one global traversal budget and stop incrementally before materializing an unbounded listing; add deep/wide empty-directory and huge-single-directory tests.

### ATLAS-DOC-095 — the designated root's parent path is not descriptor-pinned
**Severity: P2 — OPEN.**

Evidence: `core/src/atlas_core/documents.py`, `Scanner.__init__()` and `_open_dir()` (blob `6c8bdb788464024da2cea39e6f74218ca07ce0c0`). The scanner resolves the root once to an absolute path, but every walk/read later calls `os.open(self.root, _DIR_FLAGS)` by pathname. `O_NOFOLLOW` protects only the final root component; the kernel still follows symlinks in parent components. If a parent of the designated root is swapped for a symlink after initialization, the next root open can follow that link outside the originally designated tree, despite the code's claim that every component is opened no-follow. Pin the root directory descriptor at construction (or walk from a pinned ancestor with no-follow on every component) and use it for every traversal; add a parent-component swap race test.

### ATLAS-CONN-110 — reversible connector undo can silently no-op and report success

**Severity: P2 — OPEN (false-success / undo integrity).**

Evidence at PR #8 head `a4d36a741c494cbd5de8556d19d4bbdcccb5d130`: `core/src/atlas_core/connectors.py` (blob `48ffecf9c8b46a23c892137f444fcdedf4c75399`), `_spec()` lines 257–271. The catalogue marks `control_device` and other reversible actions as `local_reversible`, but the `undo` callback only calls the adapter when `credentials is not None` and `result["previous"]` is a dict; otherwise it returns normally. `ActionGateway.undo()` then marks the action `undone`, writes a successful `done/undone` audit event and returns `Outcome("done", "undone")`. `RestProfileAdapter.act()` accepts any HTTP 200 response with `{"done": true}` and does not require a `previous` object for reversible effects. Thus a malformed/contract-violating service response or a disconnected connector can yield a false successful undo with no compensation. Require and validate the previous state before reporting a reversible action as done, and make unavailable credentials/compensation a content-free undo failure. Add tests for missing/non-object previous state and disconnect-before-undo. Inline review comment **6046323774** posted.

### ATLAS-DOC-111 — connector profile overstates plug-in scope and omits the actual HTTP allow-list

**Severity: P2 — OPEN (integration contract ambiguity).**

Evidence at PR #8 head `a4d36a741c494cbd5de8556d19d4bbdcccb5d130`: `core/docs/CONNECTOR_PROFILE.md` (blob `f3e7c70ec60738cf27830eac95b6a16d7a38872a`) says any service implementing the three calls can be connected with no Atlas change, but the current `connectors.json` contains six fixed catalogue entries and `ConnectorHub.install()` only replaces an adapter for an existing id; there is no user-defined catalogue registration. The profile also says plain HTTP is allowed only for loopback/private-range/`.local`, while `connector_transport._private()` additionally accepts `100.64.0.0/10` and any `.ts.net` suffix. The `.ts.net` suffix path is already an unsafe open issue (ATLAS-CONN-083) because the destination is not resolved/pinned before a bearer token is sent; ambient proxy inheritance is ATLAS-CONN-084. Clarify that the profile applies to existing catalogue entries and document only the intended safe HTTP policy, with `.ts.net` excluded until ATLAS-CONN-083 is fixed. Inline comments **6046321515** and **6046323774** posted.

### ATLAS-DOC-112 — API 1.1 path-delta count is ambiguous/inaccurate

**Remediation note (2026-11-25):** `core/docs/CONTRACT_1_1.md` now distinguishes the original three WP3.1 paths from the later 1.1 additions and gives the current 39-vs-7 snapshot. The review thread remains open pending reviewer confirmation; the test-name mismatch is not changed here.

**Severity: P2 — OPEN (contract documentation/test naming).**

Evidence at PR #8 head `e2c815ea7d0597e57c5f0025439fa20657b02f1c`: `core/docs/CONTRACT_1_1.md` (blob `13651ecbfa946848abdc0ebcda86b6528a0f0968`), line 17, and `core/tests/test_contracts_v11.py` (blob `b0feb79cf71002907fcad345ce0a7c47ab06defa`), line 566, say there are “three new paths”. The current `openapi-1.1.yaml` has 39 path keys compared with seven in frozen 1.0, and `NEW_PATHS` enumerates 32 additive path keys. If “three” means only a stage-specific WP3.4 subset relative to the earlier WP3.1 draft, the comparison baseline is not stated. State the baseline explicitly and rename the test to match the 32-path assertion. Review comment **6046362327** posted. No runtime issue is asserted.


### ATLAS-DOC-113 — egress guide overstates the network boundary and privacy guarantees

**Remediation note (2026-11-25):** `core/docs/EGRESS_GATEWAY.md` now records the six network-capable module purposes, actual question/passage fingerprinting, residual 1–3-character/paraphrase risk, ATLAS-EGRESS-091 stale-passage gap, DNS deadline and truncation-flag gaps. The code defects remain open; the review thread is not resolved here.

**Severity: P2 — OPEN (security documentation drift).**

Evidence at PR #8 head `0ae2763983b8e67965d1da99fd441b1e844328bb`: `core/docs/EGRESS_GATEWAY.md` (blob `b74e6de4f904f4b96011bb3b81e6dc3b24998252`) says only `egress`, `transport` and `confinement` may import network-capable modules, but `core/tests/test_architecture.py` explicitly permits six modules: those three plus `connector_transport`, `relay` and `browser_engine`. Its taint description is stale: current `TaintSet.add()` fingerprints two-word runs and all 4+ letter words from both question and passages, not just passages plus capitalised question names. Further, `service.research()` skips saved passages whose source no longer resolves (ATLAS-EGRESS-091), so “every private passage” overstates the current guarantee. The guide says truncation is flagged, but `WebDocument.truncated` misses the 200,000-character output slice when the response body is under 512 KiB (ATLAS-EGRESS-078). Finally, the guide says the real transport avoids a second DNS lookup; `UrllibTransport.get()` performs another resolution, validates the returned address, then connects to that exact address. Review comments **6046411754** and **6046414937** posted. No real-network test is claimed.


### ATLAS-DOC-114 — G-O19 designation note presents superseded WP3.3 status as current

**Remediation note (2026-11-25):** `core/docs/G_O19_DESIGNATION.md` is now explicitly a historical WP3.3 record and links to current Mail/API/Keychain evidence. The historical rollback text is not a current rollback instruction.

**Severity: P2 — OPEN (security/rollback documentation accuracy).**

Evidence at PR #8 head `7f774e52a803864f72714cd4034bb1852f1578f2`: `core/docs/G_O19_DESIGNATION.md` still says no Mail adapter exists, no API 1.1 route is served, owner-facing consent state is not served, and the Keychain anchor/key provider is not implemented. Current code contradicts these statements: `macos.EmlxMailbox` exists and is wired by `host.py`; `api.py` serves the consent/index routes and `test_consent_api.py` covers them; `macos.KeychainAnchor` is injected by `host.py`, with a real-Keychain round-trip test in `test_macos_native.py` (not in repo since 20 Dec 2026). The real Apple Mail store and real TCC behaviour remain unverified, and the current CI run is queued, so do not overstate those. The document's rollback section instructs deletion of designation/access modules even though later app, host, API, consent and source-adapter code now depends on them. Preserve the WP3.3 record but label it as a historical snapshot and explicitly mark its rollback steps as superseded. Inline comments posted on lines 3, 33, 36 and 41. No tests run.

### ATLAS-DOC-115 — enrolment guide falsely says Swift launcher/client were never built or run

**Remediation note (2026-11-25):** `core/docs/ENROLMENT.md` now distinguishes hosted macOS end-to-end coverage of `CoreLauncher`/`CoreClient` from the still-unverified owner-facing KeyStore/Get Started/TCC walkthrough. The exact-head CI result remains pending.

**Severity: P2 — OPEN (verification-status documentation).**

Evidence at PR #8 head `7f774e52a803864f72714cd4034bb1852f1578f2`: `core/docs/ENROLMENT.md` (blob `c3882f0f96a9dc1f0478c125df8f32f594f3f54d`), lines 3, 7, 15 and 20, says the Swift side is unverified/unbuilt/never compiled or run and that `CoreClient.enrolSelf` was never run. However `app/Tests/AtlasKitTests/EndToEndTests.swift` (not in repo since 20 Dec 2026) (blob `c9285731aa996a43e0148aa774049a7c69931f03`) exercises the real Swift `CoreLauncher` and `CoreClient` against the real Python Core over a Unix socket, including bootstrap enrolment, consent, restart and process lifecycle. `.github/workflows/ci.yml` (blob `1faee779b3512942c498268a41545d8869a13038`) runs `swift build` and `ATLAS_CI_PYTHON=... swift test` on macOS. Exact-head CI run **45476328993** is queued, so no pass is claimed. The guide should distinguish automated launcher/client integration from the still-unverified human UI walkthrough and app `KeyStore.identity`/Get Started flow. Review comment **6046452135** posted.


### ATLAS-DOC-116 — macOS provider evidence table contradicts itself and overstates exact-head CI status

**Severity: P2 — OPEN (platform verification evidence).**

Evidence at PR #8 head `09019411775c155342e3a5706c0f1a823830610d`: `core/docs/MACOS_PROVIDERS.md`, lines 3, 13 and 14. The opening paragraph claims exact-head macOS CI has passed Swift tests, the whole Core suite, real Keychain/production Core, sandbox and MLX, and the Swift launcher/client end-to-end. Yet the table says Swift launcher runtime is unverified and the whole Core is only verified on Linux with fake Keychain, with all Mac verification pending. It also says every Mac-specific part is exercised with a fake while claiming real Keychain/sandbox/MLX tests. The exact-head workflow run **45476623978 is queued**, not completed, so the current head cannot be called CI-verified. Reconcile each row to its exact test and completed run; separate synthetic tests, real hosted-macOS tests, and owner-Mac/TCC/Mail acceptance. Review comments **6046473151** posted. No tests run.


### ATLAS-DOC-117 — model-runtime verification table contradicts successful macOS CI evidence

**Severity: P2 — OPEN (platform verification documentation accuracy).**

Evidence at PR #8 head `6a637f1f7a8cf713508e6223eef330f088c51d35`: `core/docs/MODEL_RUNTIME.md`, table rows 13–14, says the Swift launcher is not verified at runtime and the whole Core is verified only on Linux with fake Keychain, with all Mac verification pending. This contradicts the opening paragraph and the actual test/CI evidence: `app/Tests/AtlasKitTests/EndToEndTests.swift` (not in repo since 20 Dec 2026) exercises the Swift `CoreLauncher` and `CoreClient` against the real Core; `core/tests/test_macos_native.py::test_the_production_core_starts_enrols_indexes_withdraws_stops_and_restarts_on_a_real_mac` exercises the production Core with the real Keychain; the macOS workflow runs both `swift test` and `pytest -q`. Historical run **45261698495** at `f287f69e4c6c24db90ed7f5e6442eb9253203da5` completed successfully with `macos` and `macos-mlx` jobs passing. The relevant worker, sandbox, isolated-engine, native-test, Swift-test and workflow blobs are identical to the reviewed head. The newest head's own CI run was still queued; no newest-head pass is asserted. Correct the table while retaining owner-Mac/TCC, real Mail, packaging, performance and model-quality limitations. Review comments **6046519871** posted. No tests run.


### ATLAS-DOC-118 — owner acceptance checklist has stale counts and misclassifies developer work as owner acceptance

**Remediation note (2026-11-25):** `core/docs/OWNER_ACCEPTANCE_CHECKLIST.md` now separates the non-least-privilege sandbox and remote-phone P1 blockers from owner-only actions, and no longer instructs the owner to install a LaunchAgent that is not integrated.

**Severity: P2 — OPEN (release gate accuracy).**

Evidence at PR #8 head `e8ad92dbf7e4a612598cd09aa6d6e9677d297b36`: `core/docs/OWNER_ACCEPTANCE_CHECKLIST.md` line 1 reports 82 no-findings, 53 findings-open, 52 in-review and 91 not-started; the current 278-row exact-head ledger counts 86 REVIEWED—NO FINDINGS, 64 REVIEWED—FINDINGS OPEN, 49 IN REVIEW and 79 NOT STARTED. Line 9 asks the owner to install a LaunchAgent, but `core/src/atlas_core/launchagent.py` (not in repo since 20 Dec 2026) explicitly only generates plist bytes/path and does not install/load it; the app currently owns the Core child process through `CoreLauncher`. Line 6 lists least-privilege macOS model isolation as an owner action although `MODEL_RUNTIME.md` and `sandbox.py` explicitly state the current allow-by-default profile is not least privilege. Line 13 presents the remote phone/relay path as built/tested with only owner setup remaining, despite open P1s ATLAS-RELAY-063 (no row in this register), ATLAS-IOS-051 (no row in this register)/053/061, ATLAS-DEV-041 (no row in this register) and the phone Photos scope bypass ATLAS-SEC-087 (no row in this register). Keep these developer/security blockers distinct from owner-only acceptance. Inline comments posted on lines 1, 6, 9 and 13. No tests run.


### ATLAS-DOC-119 — plug-in guide misstates configuration-only extension and browser availability

**Remediation note (2026-11-25):** `core/docs/PLUG_IN_GUIDE.md` now limits configuration-only setup to existing compatible catalogue entries and marks production web reading unavailable until the OS-confinement gate passes.

**Severity: P2 — OPEN (capability/extension documentation accuracy).**

Evidence at PR #8 head `f9c6d3bb19f45617cd7ef5f025c63d93bfc0bc34`: `core/docs/PLUG_IN_GUIDE.md`, lines 3 and 12. The opening says adding integrations changes configuration, not the app, but the same table requires a developer to add an `Adapter` for a vendor-specific API or add a bundled `connectors.json` catalogue entry; `ConnectorHub.install()` only replaces adapters for existing catalogue IDs and there is no user-defined catalogue registration (related ATLAS-DOC-111). The browser row says workflows are available through the Core, while `host.py::build_config()` sets `web_engine=None` in production and explicitly keeps web reading disabled pending OS-enforced browser-worker confinement. Clarify configuration-only support for existing profile-compatible catalogue entries, developer work for new integrations, and browser unavailability until the confinement gate is met. Review comments posted on lines 3 and 12. No tests run.


### ATLAS-DOC-120 — plug-in guide implies Health records can be imported through the Finance-only command

**Remediation note (2026-11-25):** `core/docs/PLUG_IN_GUIDE.md` now distinguishes Finance's legacy `transactions` importer from the empty Health store, for which no importer/HealthKit source exists.

**Severity: P2 — OPEN (capability documentation accuracy).**

Evidence at PR #8 head `a99cbba63f43051e666526ae1e5d311a3f94d578`: `core/docs/PLUG_IN_GUIDE.md`, line 9, groups Finance and Health under `maintenance import-finance` and says to import once. `core/src/atlas_core/maintenance.py` accepts only `backup`, `verify`, `drill`, `restore` and `import-finance`; that importer migrates only a legacy Finance database into the Finance record store. `host.py` creates an empty Health `RecordStore`, but there is no Health importer or HealthKit/native Health source: `macos_sources.DOMAINs` is only calendar/contacts/notes/photos, and `record_actions.py` registers only calendar/contacts/notes/travel. The guide must distinguish the available Finance migration from the not-yet-implemented Health ingestion path, rather than imply the Finance command imports Health. Review comment **6046594708** posted on line 9. No tests run.


### ATLAS-DOC-121 — programme audit's current-head snapshot and egress status are stale

**Remediation note (2026-11-25):** `core/docs/PROGRAMME_AUDIT.md` is explicitly a 2026-11-24 historical snapshot; its egress residual-risk wording and later Stage 4–8 chronology are now qualified. The live register is `docs/genesis/HANDOVER.md`.

**Severity: P2 — OPEN (programme status/acceptance evidence).**

Evidence at PR #8 head `80ad23a75f02e69f44fdfa32c7a0bf28d844953c`: `core/docs/PROGRAMME_AUDIT.md` lines 37, 42 and 48–50. The “current exact-head” snapshot still names `7eadbae...`, reports 82 no-findings / 53 findings-open / 52 in-review / 91 not-started and 65 threads (21 resolved, 44 unresolved, 43 outdated). The live 278-path ledger at this checkpoint is 86 REVIEWED—NO FINDINGS / 68 REVIEWED—FINDINGS OPEN / 47 IN REVIEW / 77 NOT STARTED (154 full-file dispositions); live threads are 109 total, 21 resolved, 88 unresolved and 43 outdated. Exact-head workflow run `45478752718` is queued, not passed. The discrepancy section says the egress private-name/short-phrase bypass is fixed, but ATLAS-SEC-014 remains partially addressed: the current code fingerprints 4+ letter words and two-word runs; 1–3-character identifiers and paraphrases remain outside the guarantee. The Stage 3 criterion-count paragraph also says “no Stage 4 work started” without dating it, although this PR now contains Stage 4–8 implementation; if that is a historical Stage 3 checkpoint, label it as such. Refresh the snapshot, qualify the egress residual risk, and distinguish historical Stage 3 status from current programme progress. Review comments **6046604381**, **6046644186** and **6046656168** posted on lines 37, 42 and 48. No tests run.


### ATLAS-DOC-122 — Stage 2 rollback note is presented as the current PR #8 rollback plan

**Remediation note (2026-11-25):** `core/docs/ROLLBACK.md` is now labelled as the historical Stage 2 package note and explicitly disclaims use as the current PR #8 data/Keychain rollback procedure.

**Severity: P2 — OPEN (data retention and recovery documentation).**

Evidence at PR #8 head `9468010f50b5910d11b16541fc283242c332327e`: `core/docs/ROLLBACK.md` lines 3–11 describes only the initial Core/task-store package: one `core/` directory, one CI job, one task store/key, no existing user data access, and rollback by deleting that store/key or reverting `core/`. Current PR #8 includes app/iOS, Mail and native-source ingestion/indexes, Finance/Health record stores, client registry, action audit, multiple Keychain keys, encrypted backup/restore and signed updater rollback. `backup.py` enumerates multiple DBs and plain files; `host.py` provisions multiple keys; `updater.py` has an independent install/rollback path. The note is a historical Stage 2 package plan, not a complete safe rollback/data-retention procedure for the current branch. Label it historical and link a current inventory plus backup/restore procedure. Review comments **6046622739** posted on lines 3 and 8. No tests run.


### ATLAS-DOC-123 — Stage 3 acceptance overstates Finance/Health source and grant-flow absence

**Remediation note (2026-11-25):** `core/docs/STAGE3_ACCEPTANCE.md` now records Settings/consent grant controls, Finance's limited legacy transaction importer, Health's missing importer/source, and the lack of real owner-data verification.

**Severity: P2 — OPEN (capability and acceptance evidence accuracy).**

Evidence at PR #8 head `4aca0701ae0cf06fe8e54d14c8e6d3719a08afce`: `core/docs/STAGE3_ACCEPTANCE.md`, lines 11 and 32. The consolidated limitation says no owner-facing Finance/Health grant flow exists, but the app has Finance/Health “Turn on” actions in `Screens.swift` (not in repo since 20 Dec 2026) which call `model.enable(sourceType:)`; these use the implemented owner-only, replay-protected `/v1/consent` API and `ConsentService`. Get Started itself only offers Documents/Mail, so that narrower statement is true. The same paragraph says no real Finance or Health data flows today: Finance has a legacy `maintenance import-finance` path into its encrypted record store, while Health has an empty encrypted store and no importer or HealthKit/native Health source. Clarify the distinction: grant UI/API exists outside Get Started; Finance legacy import exists; Health ingestion remains unimplemented; external/live Finance/Health source adapters remain deferred. Cross-link ATLAS-DOC-120 for the plug-in guide's Finance/Health import conflation. Review comment **6046711813** posted on line 32. No tests run.


### ATLAS-DOC-124 — Stage 3 handover presents an obsolete rollback scope and overstates current completion

**Severity: P2 — OPEN (rollback and programme status accuracy).**

Evidence at PR #8 head `9360bd1827dbe4cbf3ca592d65e3380eca81e2fe`: `core/docs/STAGE3_HANDOVER.md`, lines 20, 24, 40 and 44–46. The rollback paragraph says nothing outside `core/` and CI changed, but the current PR diff includes `app/`, `ios/`, `kit/`, `scripts/` and other paths; reverting commits is not a data-retention, Keychain, installed-version or mobile-state rollback plan (cross-link ATLAS-DOC-122). The Finance/Health statement repeats the inaccurate claim that no owner grant flow exists despite Settings/consent UI/API; Finance legacy import exists, Health ingestion does not (ATLAS-DOC-123). The current-status sentence says every Stage 3 criterion portion is implemented/tested, contradicting `STAGE3_ACCEPTANCE.md` where criteria 2, 7 and 8 remain PARTIAL with open P1/P2 findings. The egress gateway is also described as wired through the answer path, but it is a separate API 1.1 research operation whose untrusted result does not alter the task answer (ATLAS-DOC-019). Review comments **6046748574** posted on lines 20, 24, 40 and 44. No tests run.


### ATLAS-DOC-125 — Stage 3 threat traceability matrix has stale CI, Keychain and closure evidence

**Severity: P2 — OPEN (security evidence traceability).**

Evidence at PR #8 head `1d90fa14b63792fadbf47f0e96c70385104d5f94`: `core/docs/STAGE3_TRACEABILITY.md`, lines 3, 15, 17 and 27. T9 says the CI artefact scan is not built, but `core/tools/scan_artefacts.py`, `tests/test_artefact_scan.py` and the Core CI job implement and run it (with the real scope limited to the Core job's pytest log/JUnit artefacts). T11 marks the real Keychain wholly pending, but `test_macos_native.py` (not in repo since 20 Dec 2026) exercises `KeychainItems`/`KeychainAnchor` on the hosted macOS runner (successful run 45261698495; owner-Mac prompts/FileVault remain pending). The 2026-11-22 owner disposition says every testable criterion portion is implemented/tested, while the current acceptance matrix marks criteria 2, 7 and 8 PARTIAL due open findings. The evidence legend also uses R without defining it, and T8 describes separate untrusted research API output as answer-path integration (cross-link ATLAS-DOC-019). Review **6046785198** posted on lines 3, 14, 15, 17 and 27. No tests run.


### ATLAS-DOC-126 — WP3.1 v4 proposal is presented as unimplemented after its contract and runtime were implemented

**Remediation note (2026-11-25):** `core/docs/STAGE3_WP3_1_PROPOSAL.md` already carried an explicit historical/superseded notice and current authority links; `core/docs/CONTRACT_1_1.md` now clarifies the original three-path WP3.1 scope versus the later additive 1.1 path set.

**Severity: P2 — OPEN (implementation status and design traceability).**

Evidence at PR #8 head `611c25813d705b24cada415dfeb607c4e30cefbb`: `core/docs/STAGE3_WP3_1_PROPOSAL.md`, lines 3, 12, 41, 59 and 91. The document still says nothing is implemented and no code/tests will be written before this revision is reviewed; it says the Core only advertises 1.0, that consent/index routes are specification-only, that `api.py`/`service.py`/`identity.py` are unchanged, and that the later consent/identity, egress, Mail, model and client packages are future work. Current code/tests contradict those as current-state claims: the runtime supports 1.0 and 1.1; the production host serves owner-only consent/index routes; versioned signing, 1.1 OpenAPI/contracts and tests exist; and later packages are implemented. Preserve the v4 document as a historical WP3.1 proposal at base `975f3fc`, label the exact baseline/date, and link the current implementation/acceptance docs. Keep the original three-path list as WP3.1 scope only; current OpenAPI has later additive paths. Review **6046835690** posted on lines 3, 12, 41, 59 and 91. No tests run.


## Current PR #8 revalidation checkpoint — 2026-11-25

**Exact head inspected:** `5284191f013ff5f9b29a35ff237d19ead7e51ad3` on `genesis-stage2-foundation`. PR #8 is open/draft/unmerged with **283 changed paths**. Review API: **127 threads; 120 resolved; 7 unresolved** (6 outdated anchors, 1 current anchor). Exact-head CI run **45574340059** is queued; combined status is empty. No tests are claimed to have passed on this head yet.

### Findings patched in the current branch; exact-head CI/re-review still pending

| Finding | Current code/test change | Validation boundary |
|---|---|---|
| ATLAS-EXACT-106 | `Number.exact_decimal` now derives the decimal scale from the reduced denominator's powers of 2 and 5 and constructs the result using integer/string arithmetic; regression tests cover positive, negative and >28-significant-digit terminating fractions. | Patch and tests are in the branch; leave PARTIAL/OPEN until run 45574340059 passes the relevant Core jobs and the reviewer rechecks the exact head. |
| Connector reversible-action undo | `ConnectorHub._spec` requires object-valued `previous` before reporting a reversible action done; missing/malformed state returns `outcome_unknown`. Undo fails if credentials are gone, prior state is invalid or provider compensation is not confirmed. Tests cover missing/malformed state and disconnect-before-undo. | Patch/tests present; exact-head Core CI pending. This does not validate every vendor's compensation semantics or close `.ts.net`/proxy findings. |
| API 1.1 open object maps | The five maps are explicit `additionalProperties: true` allowlist entries with route-specific authority/no-log descriptions; a new test checks exact map paths, authority descriptions and unlogged semantics. Generated 1.1 schema was regenerated. | Patch/tests/schema generated; exact-head Core contract tests pending. Keep the review finding open until CI passes. |
| Native Keychain fixture | `test_macos_native.py` (not in repo since 20 Dec 2026) now preflights and cleans all `host.KEY_NAMES` items plus `model-record` and the designation anchor. | Patch is in branch; hosted macOS CI pending. It refuses to run if Atlas-named items already exist. |
| OpenAPI path-count test | Renamed the assertion to say “declared new paths” (32), not “three new paths”. | Name corrected; exact-head Core contract tests pending. |

### Remaining unresolved review threads

- Three sandbox threads remain deliberately open: the macOS profile is allow-by-default and is **not least privilege**, even though hosted tests verify denial of network, writes, private roots, arbitrary program execution and unapproved Mach services. Stage 3 criterion 11/F-11 remains PARTIAL/release-blocking; do not treat the hosted profile as accepted isolation.
- Four code/test threads are awaiting exact-head CI: ATLAS-EXACT-106, API 1.1 open-object-map boundary, connector reversible-action prior-state/undo behaviour, and full production Keychain test inventory.
- All other 120 review threads were replied to and resolved only after reconciling their specific findings against current code/tests or correcting the relevant historical/current documentation. A resolved thread is not a Stage acceptance or a release decision.

### Other open implementation/evidence findings remain

ATLAS-CORE-092 (read/revocation race), ATLAS-CORE-083/084 (shutdown and partial-construction cleanup), ATLAS-SEC-014/ATLAS-EGRESS-091/077/078/079 (bounded egress limitations), ATLAS-SEC-016 (browser worker not OS-confined), ATLAS-ACT-019 (Action Gateway execution state not durable across restart), ATLAS-CONN-025 (connector re-check exception path), currency precision/representation, app cancellation/undo UI, accessibility audit reliability, mobile offline/relay/pairing security, and all owner-Mac/final-stage gates remain in the historical defect register and require their own exact-head dispositions. Do not infer closure from the five patches above.


## App lifecycle, undo UX and accessibility test follow-up — 2026-11-25

- **ATLAS-APP-052:** `AppModel` now clears the previous task ID at submission start and uses `SubmissionCancellation` to queue Stop requests made before Core returns the new ID; the request is applied to that newly created task. `SubmissionCancellationTests` cover pre-ID Stop, new-submission ID reset and post-ID Stop. An AppModel-level integration test is still desirable; exact-head CI pending.
- **ATLAS-APP-053:** `AppModel.undoLast` now clears the undo handle only when Core explicitly returns `status=done`. Failure/transport errors preserve the retry affordance and show a plain-language message in RecordsView. `UndoConfirmation` has helper tests; exact-head CI pending.
- **ATLAS-TEST-054:** removed the unsafe darkest/lightest-pixel extrema contrast exemption entirely. Contrast findings now fail the system accessibility audit rather than being suppressed by unrelated pixels. Exact-head macOS UI CI pending.
- **ATLAS-TEST-055:** removed fixed `sleep(8)` and now waits (bounded) for the expected first-run Welcome or Home prompt before auditing. Exact-head macOS UI CI pending.


## Latest source/test patch snapshot — 2026-11-25

- Observed implementation/contract/UI-test/backup-doc head: `293e0ba40f0c56c8ea56d4d1941d1812c26db442`; 285 changed paths; exact-head CI run 45576933577 queued (16 jobs), no result yet.
- Additional source/test fixes after the earlier checkpoint: app Stop now records pending cancellation until the current task ID is returned; app Undo only clears after explicit Core success and preserves the retry handle/error otherwise; accessibility UI audit removed its unsafe pixel-extrema contrast exemption and waits for a stable Welcome/Home screen. Helper regression tests were added. `backup.py` module docstring now matches the actual five-store, public-client/audit, keys.enc inventory and excluded identity/device/connector state.
- ATLAS-APP-052/053 and ATLAS-TEST-054/055 remain pending exact-head CI and (for app behaviour) AppModel/owner-level validation. The app cancellation helper is tested but a full AppModel integration test is still desirable. The accessibility audit may now expose real contrast failures instead of masking them; any failures must be triaged, not re-exempted.


## Final current snapshot — 2026-11-25

- Source/test snapshot `35d41c800046ca3042991134f66bece7611191cc`; exact CI run `45577911258` queued, 16 jobs, all queued at last inspection. Latest PR head `2d40ecf5bed5efee16761c7b973ad058e70d1dec` is a documentation/instruction-only follow-on. No pass claimed.
- 285 changed paths; 127 review threads; 120 resolved, 7 unresolved (3 sandbox residuals, 4 code/test patches awaiting CI).
- Current matrices: PRD_CONFORMANCE.md, USE_CASE_CONFORMANCE.md and IMPLEMENTATION_CONFORMANCE.md. They do not certify every source/test path. Remaining findings listed in the register remain open unless a dated row explicitly says otherwise.


## Latest branch-head / CI boundary — 2026-11-25

- Latest observed PR head `3a366d80ef9d58bafd92e0fe12238a0f07424ba7`; behavior-bearing source/test snapshot `35d41c800046ca3042991134f66bece7611191cc`.
- CI run 45577911258 is queued (16 jobs, none started at last inspection). The sandbox.py comment clarification is included in the source/test snapshot; the only later source-path change is the backup.py module-docstring correction (no runtime logic/tests). Later commits are documentation/PR-body only. No runtime behaviour or tests changed after the queued snapshot. No pass is claimed.
- PR #8 remains open/draft/unmerged; 285 changed paths; 127 review threads (120 resolved, 7 unresolved). Keep the four code/test review findings open until CI completes and the exact source/tests are re-reviewed.

## Revalidation 2026-12-20 (test evidence for "source fix present" rows)

Run on 20 Dec 2026, HEAD of `genesis-stage2-foundation` after commit `f1afd6f3`, in `core/`: `PYTHONPATH=src python3 -m pytest -q -p no:cacheprovider tests/test_actions.py tests/test_connectors.py tests/test_connector_transport.py tests/test_connector_custody.py tests/test_connector_authority_reads.py tests/test_app.py tests/test_egress.py` → **221 passed**, 0 failed.

The rows below were labelled "source fix present, test pending". The named tests already exist and pass. The status is updated here; the main-register rows keep their 2026-11 text as the historical record.

| ID | Named test(s) | Result 20 Dec 2026 |
|---|---|---|
| ATLAS-ACT-089 (undo ignores connector revocation) | `tests/test_actions.py::test_a_revoked_connector_refuses_every_one_of_its_actions`; `::test_workflow_stop_never_compensates_through_a_revoked_connector` | passed |
| ATLAS-CONN-084 (connector requests inherit proxy environment) | `tests/test_connector_transport.py::test_local_provider_connection_pins_the_checked_address_and_ignores_proxy_environment` | passed |
| ATLAS-CONN-110 (reversible undo can no-op) | `tests/test_connectors.py::test_connector_undo_fails_closed_when_previous_state_or_credentials_are_unavailable` | passed |
| ATLAS-SEC-017 (connector grants before verdict) | `tests/test_connectors.py::test_only_a_positively_authenticated_check_lets_a_connector_act_and_any_later_failure_takes_that_authority` | passed |
| ATLAS-CORE-083 (close while a request may still run) | `tests/test_app.py::test_close_keeps_the_stores_and_the_lock_while_a_request_could_still_be_using_them` | passed |
| ATLAS-EGRESS-079 (malformed port raises a raw error) | `tests/test_egress.py::test_malformed_destinations_are_typed_refusals_before_dns` | passed |
| ATLAS-EGRESS-078 (truncation flag misses the cap) | `tests/test_egress.py::test_the_truncation_flag_reports_the_extracted_text_limit` | passed |

ATLAS-SEC-016, part fixed 20 Dec 2026: the browser worker no longer receives the caller's `PYTHONPATH`; it gets only this package's parent directory (`core/src/atlas_core/browser_engine.py`). Test: `tests/test_browser_worker_env.py::test_worker_environment_ignores_a_hostile_pythonpath` (passed with `tests/test_browser_engine.py`, 5 passed). 20 Dec 2026, second part: the worker now gets its own fresh, empty `HOME` (`tempfile.mkdtemp`), which is removed when the worker closes or fails to start; the owner's real `HOME` is never passed (`browser_engine.py` `WorkerBrowser.__init__`/`close`). Test `tests/test_browser_worker_env.py::test_worker_gets_a_fresh_private_home_that_is_removed_when_start_fails`: 2 passed. OS-level confinement of the worker (filesystem, network and process limits at the OS level) is still not implemented, so the row stays open for that part only.

ATLAS-CONN-083 (`.ts.net` accepted by suffix), decided 20 Dec 2026: the name check only allows plain HTTP. The address check still applies, and `tests/test_connector_transport.py::test_plain_bridge_requires_all_addresses_to_be_private_before_connect` (passed) refuses any non-private resolved address. Residual risk is low and recorded here; the owner may choose to remove the suffix.

ATLAS-CONN-085 (failed re-link leaves earlier authority in force): fixed 20 Dec 2026 in `core/src/atlas_core/connectors.py` `link()`: the `unauthorised` branch now revokes the gateway authority and invalidates reads. Test `tests/test_connectors.py::test_a_failed_relink_revokes_an_already_enabled_connector_at_once`: failed before the fix (`'failed' == 'refused'`), passes after. `tests/test_connectors.py`, `test_connector_authority_reads.py`, `test_connector_watch.py`, `test_connector_custody.py`, `test_actions.py`: 123 passed.

ATLAS-ACT-074 (multiple approval effects shown as one category), decided 20 Dec 2026: latent. Every shipped catalogue write (`core/src/atlas_core/connectors.json`) declares exactly one effect, so no shipped action is shown with a wrong category. The `category` contract is an owner decision (PRD 4.4). Row stays open as latent.

ATLAS-BACKUP-080 (restore drill deletes an owner's scratch directory): closed by test evidence on 20 Dec 2026. `core/src/atlas_core/backup.py` `run_restore_drill` refuses a non-empty or symlinked target and removes only its own `TemporaryDirectory`. Test `tests/test_backup.py::test_restore_drill_preserves_an_owner_supplied_directory_and_refuses_a_nonempty_one`: `tests/test_backup.py` 47 passed.

ATLAS-CORE-084 (partial construction leaves stores open): closed by test evidence on 20 Dec 2026. `core/src/atlas_core/app.py` `_close_partial` closes every store opened before a failure. Tests `tests/test_app.py` (the task store, designation store and index failure cases), `tests/test_recordstore_open.py` and `tests/test_task_store_open.py`: 20 passed.

ATLAS-EGRESS-077 (DNS resolution outside the egress timeout): closed by test evidence on 20 Dec 2026. `core/src/atlas_core/egress.py` `_resolve_before` shares one deadline, with a bounded resolver semaphore. Tests `tests/test_egress.py::test_stalled_dns_expires_without_sending_a_request`, `::test_public_budget_limits_requests_before_dns_and_expires_without_keeping_query_text`, `tests/test_web.py::test_shipping_web_request_does_not_send_after_owner_dies_during_dns`: 103 passed, 1 skipped across `tests/test_egress.py`, `tests/test_web.py`, `tests/test_mail_web.py`.

Still open: ATLAS-SEC-016 (OS-level confinement of the worker). This is the only open part of the 2026-11 source-level set, and it needs an OS sandbox proof, not a source change. ATLAS-CORE-092 is reopened (see the 2026-11-25 entry above).
Duplicate IDs: after the 20 Dec 2026 renumbering, ATLAS-UX-030 to 038 is the first UX block and ATLAS-UX-021 to 029 the second; ATLAS-DES-021 and ATLAS-DOC-020 hold the second-block rows that duplicated DES-020 and DOC-019. The remaining repeats (ACT-015, OPS-018, SEC-014, SEC-016, SEC-017, EXACT-106) are status records of their main-register row, not new findings.
