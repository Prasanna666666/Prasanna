# Requirements linkage audit

**Audit date:** 2026-12-29 (remediation pass 3; local Mail pipeline retired)  
**Branch:** `genesis-architecture`  
**Baseline:** requirements commit `36f6eb93d4e6f8aec5a7469d34f4bb428aed21f6`  
**Scope:** documentation links, requirement-to-architecture mapping, and discoverable implementation/test references. This is a repository inspection, not a claim that the requirements are implemented or verified.

## Authority and link rules

1. `requirements.md` is the canonical current product-behaviour and acceptance specification.
2. `genesis/DECISIONS.md` records owner decisions and open gates; it must be reconciled with the current requirements where a newer explicit owner requirement supersedes an earlier decision.
3. `genesis/TARGET_ARCHITECTURE.md` and the focused Genesis specifications describe the target design, not current implementation.
4. Code and executable tests establish implementation and verification status. Legacy test inventories and review records are evidence only for the exact code/head and test scope they describe.
5. `decisions.md`, `architecture.md`, `design.md`, `testing.md`, `coverage-matrix.md` and `reconciliation.md` are retained implementation-era records. They are not alternative current product specifications.

## Linkage matrix

| Current requirement area | Canonical requirement IDs | Target design links | Existing implementation/test pointers found | Linkage result |
|---|---|---|---|---|
| Product identity, unified assistant, evidence and approvals | R-APP-*; R-SEC-* | `genesis/PRD.md`; `genesis/TARGET_ARCHITECTURE.md`; `genesis/MEMORY_PRIVACY_KNOWLEDGE.md` | `atlas/src/atlas/assistant.py`; `atlas/tests/test_assistant.py`; `atlas/tests/test_assistant_safety.py` | Partial. Target documents link conceptually; implementation pointers are legacy and need requirement-level verification. |
| Mail retrieval, provider connectors, freshness and checkpoints | R-MAIL-01..05 | `genesis/PRD.md` §4.3a; `genesis/TARGET_ARCHITECTURE.md` §§8, 11, 14; `genesis/INGESTION_PIPELINE.md` §2 | `library/src/library/gmail.py`; `library/src/library/gmail_credentials.py`; `library/src/library/parser.py`; `library/src/library/rounds.py`; `library/src/library/batch.py`; `library/src/library/extraction.py`; `library/src/library/store.py`; `library/tests/test_gmail_readonly.py` | **Implementation gap remains.** Design docs now consistently specify provider retrieval/no-index. The old Apple Mail/export/local-walker modules and compose mount have been removed; parser, rounds, batch, extraction and database boundaries now reject local mailbox ingestion. Legacy Mail-derived database rows are excluded from local search, document listing, judging, matter grouping and status counts, but have not been erased. A first-pass Gmail API adapter now exists at `library/src/library/gmail.py`, including read-only scope construction, PKCE code exchange, Keychain token lifecycle hooks, transient message retrieval, and per-message/per-attachment safety callbacks. Local `.eml`, `.emlx`, `.mbox` ingestion is blocked in `batch.py` and `extraction.py`; the old Apple Mail export, local mailbox walker, bulk-mail policy and mailbox configuration modules/tests have been removed. The database ingestion boundary rejects `kind=email` and `area=mail` payloads. Still not integrated into the Atlas Settings/Connect flow: no configured Google OAuth client ID, local callback/UI, real Keychain run, concrete malware/content scanner implementation, or app-level Gmail invocation. Hourly/live dashboard refresh and bounded Gmail catch-up are not implemented or verified. Owner decision: Gmail only, `gmail.readonly`, Keychain; see R-MAIL-02, R-MAIL-09 and G-021. |
| Email and attachment safety | R-MAIL-06..07; R-SEC-04; R-SEC-06 | `genesis/TARGET_ARCHITECTURE.md` §7, §14; `genesis/PRD.md` §4.3a, §4.4; `genesis/STAGE-2-WORK-PACKAGE.md` §6 | `library/src/library/gmail.py`; `library/tests/test_gmail_readonly.py`; `atlas/tests/test_assistant_safety.py` | **Partial foundation only.** The Gmail adapter requires a safety callback and checks message content and each attachment independently before returning content; tests cover fail-closed behaviour. A concrete production scanner and Atlas call-site integration are still absent. |
| Document incremental indexing and settings | R-DOC-01..06 | `genesis/INGESTION_PIPELINE.md` §2; `genesis/TARGET_ARCHITECTURE.md` §§8–9 | `library/src/library/batch.py`; `library/src/library/reading.py`; `library/src/library/indexer.py`; `library/tests/test_pipeline.py`; `library/tests/test_readers.py` | **Implementation gap remains.** File parsing and photo scan exist, but the current Atlas UI has no discoverable Settings surface for auto-index enable/disable and incremental Index now. Incremental file-change and move/delete acceptance still need exact code/test evidence. |
| Photo incremental indexing and safe changes | R-PIC-01..04 | `genesis/INGESTION_PIPELINE.md` §2; `genesis/TARGET_ARCHITECTURE.md` §§8–9 | `images/src/images/indexing/runner.py`; `images/src/images/safety.py`; `images/tests/test_safety_export.py`; `library/src/library/indexer.py`; `library/src/library/pictures.py` | **Implementation gap remains.** Scanner and safe export code exist; the required auto-index setting and incremental Index now control are not mapped to a Settings UI or acceptance tests. |
| Dashboard automatic refresh and one Settings control | R-DASH-01..06 | `genesis/TARGET_ARCHITECTURE.md` §§3, 8; `genesis/PRD.md` §§4.1, 4.3 | `atlas/src/atlas/static/atlas.js`; `atlas/src/atlas/static/index.html`; `finance/src/finance/static/index.html`; `library/src/library/static/index.html`; `finance/tests/test_dashboard_labels.py` | **Implementation gap remains.** Atlas currently exposes a header-level “Read new files” control, not the required single Settings-level “Refresh all”. The inspected shell shows periodic health/home checks, not a verified source scheduler, last-success timestamps, live-open mail update or bounded refresh/backoff. |
| Security, local operation, audit and recovery | R-SEC-*; R-UX-* | `genesis/TARGET_ARCHITECTURE.md` §§6–9; `genesis/MEMORY_PRIVACY_KNOWLEDGE.md` | `kit/src/kit/db.py`; `kit/tests/test_db_safety.py`; `atlas/tests/test_assistant_safety.py`; `docs/security-deployment-review.md` | Partial. Existing security mechanisms/tests are documented, but they need mapping to each new acceptance criterion and current head. |
| Engineering quality and release evidence | R-ENG-* | `genesis/DELIVERY_PROTOCOL.md`; `genesis/HANDOVER.md` | `docs/testing.md`; `docs/reconciliation.md`; `.github/workflows/ci.yml` | Partial. Historical totals and CI results in these records are not proof for the new requirements or current head. |

## Conflicts found

### C-01 — Legacy owner-decision log conflicts with current Mail requirements — RESOLVED IN DOCUMENTATION

`docs/decisions.md` still says Atlas is offline, reads mail from Apple Mail exports / `.mbox` / `.emlx`, walks local mailbox folders, and reads mail with the same bulk “Update” operation as documents and pictures. It also describes copying/storing whole email content. These statements conflict with R-MAIL-01..05 and R-MAIL-08..09. **Documentation remediation completed:** `docs/decisions.md` is retained as historical evidence and explicitly marked non-authoritative. Do not use it to implement current Mail behaviour.

### C-02 — Genesis first-slice Mail design conflicts with current Mail requirements — RESOLVED IN DOCUMENTATION

`genesis/PRD.md` §4.3a and `genesis/TARGET_ARCHITECTURE.md` §§11, 14 describe local Mail retrieval, separate default-deny source designation, and exclusion of attachment contents until G-O18 is resolved. `genesis/DECISIONS.md` G-O18/G-O19 repeats those gates. The current requirements instead require authorised provider connectors, no mailbox content index, and a safety gate for every attachment before any permitted processing. **Documentation remediation completed:** PRD, target architecture, ingestion pipeline, decision register, Stage 2 package and handover now use the current provider/no-index/per-attachment-safety requirements. Historical G-O18/G-O19 references are explicitly superseded. The legacy local-Mail code path has since been retired; Gmail app integration remains open.

### C-03 — Genesis documentation authority is not connected to the new canonical requirements — RESOLVED

`genesis/README.md` calls the Genesis directory the single authoritative target specification but does not link `docs/requirements.md`. `docs/README.md` lists both sets without defining the precedence at requirement level. **Documentation remediation completed:** Genesis README and docs index now identify `docs/requirements.md` as the canonical product-behaviour source and link this audit.

### C-04 — Existing architecture describes mail indexing and bulk mailbox ingestion — DOCS RESOLVED; LEGACY CODE PATHS RETIRED

`docs/architecture.md` describes `mailread` and `bulkmail` as the Mail path. The inspected implementation files confirm Apple Mail export and a local `.emlx` folder walk. **Documentation remediation completed:** `docs/architecture.md` and `docs/design.md` now carry an explicit legacy/evidence notice. The active local-mail path has now been removed from parser CLI, round orchestration, batch extraction, reader helpers, Docker mounts and startup scripts. Legacy mail-derived DB rows are hidden from current local retrieval but remain on disk pending a verified backup-and-migration plan.

### C-05 — Existing test report is not a current acceptance map — DOCS CLARIFIED; ACCEPTANCE GAP REMAINS

`docs/testing.md` reports historical package totals and lists mail/attachment parser tests. It does not map R-MAIL-01..09, R-DASH-01..06, or the new document/photo settings requirements to tests that prove those behaviours. **Documentation remediation completed:** `docs/testing.md` now labels these counts and parser tests as historical evidence, not current requirement acceptance. A current-head requirement test map is still required.

## Remediation status after pass 1

**Documentation conflicts:** 5 of 5 addressed in the canonical/legacy documentation layer. The Genesis specs now point to the current requirements and no longer treat G-O18/G-O19 as active mail gates.

**Implementation conflicts:** Mail ingestion is now blocked and old mail rows are hidden from local retrieval; a Gmail adapter foundation and tests have been added. Gmail still lacks Settings/Connect UI, native Keychain bridge, configured Google OAuth client, production safety scanner, and live/hourly freshness/checkpoint integration. Document/photo Settings, dashboard scheduler/timestamps, and single Settings-level Refresh all remain open.

## Required follow-through

1. Integrate the Gmail adapter into Atlas through a Settings/Connect flow and a native host-side Keychain bridge; configure a Google OAuth desktop client and local callback.
2. Supply and wire a concrete production safety scanner. The adapter must remain fail-closed for every message and every attachment.
3. Implement Gmail history checkpoint/catch-up and dashboard hourly/live refresh with last-success timestamps and the single Settings-level Refresh all control.
4. Inventory legacy mail-derived database rows and prepare an encrypted backup, verified migration and rollback before any purge.
4. Trace R-DOC and R-PIC settings and incremental behaviour to exact controls, scheduler/job code and tests.
5. Trace R-DASH through scheduler, event/poll mechanism, timestamps, error state and the single Settings-level Refresh all control.
6. Add a generated or maintained requirement-to-code-to-test matrix with separate implementation and verification states. Do not mark a requirement Verified without current-head evidence.
7. Re-run focused tests and CI only after implementation changes. Mac-only acceptance remains separate until actually run on the Mac.

## Audit conclusion

**Linkage audit: NOT CLEAN — legacy local Mail paths retired; Gmail integration and dashboard work remain open.** The code now blocks local mailbox ingestion and hides legacy mail rows from local retrieval. The Gmail API adapter is a fail-closed foundation, not an integrated Atlas feature. No OAuth, native Keychain, production safety-scanner, live-refresh or Mac acceptance has been verified.

## Remediation pass 2 — Gmail-only Mail boundary

**Owner decision:** Gmail only, recorded as G-021. The canonical requirements require Google OAuth with `gmail.readonly`; refresh-token storage is macOS Keychain only.

### Code changes made on this branch

- Added `library/src/library/gmail.py`: Google OAuth URL/code exchange with PKCE, refresh-token lifecycle entry points, Gmail API message-ID lookup, on-demand full-message retrieval, provider history cursor/history-list methods for incremental catch-up, and a mandatory injected safety callback. The message is not returned unless its email safety check and every attachment safety check pass. Uninspectable attachments fail closed. Message/attachment content is returned in memory only.
- Added `library/src/library/gmail_credentials.py` and the optional `gmail` dependency for macOS Keychain-backed refresh-token storage. It refuses non-macOS credential backends.
- Blocked `.eml`, `.emlx`, `.mbox` and content-detected email/mailbox files in `library/src/library/batch.py`; `library/src/library/extraction.py` also refuses email and mailbox extraction.
- Added a second guard in `library/src/library/store.py`: email-kind and `area=mail` handovers are rejected instead of entering the local knowledge database.
- Removed the legacy Apple Mail export CLI, Apple Mail exporter, local mailbox walker, bulk-mail filtering module, mailbox configuration, email extraction helpers, and tests whose assertions required mailbox indexing.
- Removed the old mail-scope lifecycle from `library/src/library/reading.py`; changing local OCR/parser settings no longer invokes `store.forget_mail` or deletes existing mail-derived records.
- Added `library/tests/test_gmail_readonly.py` and updated parser, whole-read, judging, filing, casebook, status and Docker tests to assert that local mail ingestion is rejected.

### Still open — do not mark Gmail complete

1. **Atlas app integration is not present yet.** There is no Settings/Connect Gmail UI, local OAuth callback route, state/verifier lifecycle, or Atlas service invocation of the adapter.
2. A real Google OAuth desktop client ID and consent-screen configuration have not been supplied/configured. No Google account has been authorised.
3. The current library service runs in the container; macOS Keychain access must be bridged through a native host-side component. The Keychain helper is not yet connected to that host/container boundary.
4. The adapter requires a concrete production safety implementation. The callback is mandatory and fail-closed, but this branch does not yet supply or wire the malware/content/hostile-instruction scanner. No email or attachment may be exposed until that integration exists.
5. The hourly/live dashboard refresh, durable Gmail history checkpoint/catch-up, last-success timestamp and single Settings-level `Refresh all` are not implemented or verified.
6. Existing mail-derived rows may remain in a user's prior local database. This pass deliberately did not erase them or run a migration without a verified backup/rollback procedure. They must be inventoried and migrated safely before release.
7. CI for the latest branch head is queued; no passing test result has been observed. No Mac/Keychain/OAuth integration test has been run.

**Result:** legacy local Mail ingestion is now blocked in the code paths changed here, and the Gmail adapter is a fail-closed foundation. Gmail is **not yet an integrated, tested Atlas feature**. Document/photo Settings and dashboard refresh requirements remain separate open implementation work.
## Remediation pass 3 — local Mail pipeline retirement

- Replaced the parser round orchestrator with a local-documents-only pipeline; removed the parser `--mail` option and all `mailread`/`bulkmail` imports.
- Removed Apple Mail Docker compose overlay and startup wiring; updated deployment tests to assert the overlay is absent.
- Removed Mail status rows and attachment-ingestion counters from reader status. The UI status API now reports local Documents and Photos only.
- Removed the Mail-copy filing capability from the assistant tool schema, confirmation workflow and filing module; only reversible local document moves remain.
- Excluded legacy mail rows from `store` search sources, document listing, direct document lookup, counts, category suggestions, ready cursors, judging, matter grouping, open matters and status tallies. Legacy mail rows are hidden, not deleted.
- Updated whole-read, parser, judging, casebook and Docker tests to assert the local-only pipeline. CI has been triggered for successive branch pushes, but all observed runs are queued; no passing result has been observed.
- Existing DB mail-derived rows and case summaries are not physically purged. The local-only casebook rebuild excludes them; a separate encrypted backup/verified migration is still required before deletion.