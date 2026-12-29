# Requirements linkage audit

**Audit date:** 2026-12-29  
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
| Mail retrieval, provider connectors, freshness and checkpoints | R-MAIL-01..05 | `genesis/PRD.md`; `genesis/TARGET_ARCHITECTURE.md`; `genesis/INGESTION_PIPELINE.md` | `library/src/library/applemail.py`; `library/src/library/mailread.py`; `library/src/library/bulkmail.py`; `library/tests/test_applemail.py`; `library/tests/test_mail.py` | **Contradiction / gap.** Discovered code is Apple Mail export and local mailbox walking, not the required live provider-connector retrieval. No verified hourly/live refresh or bounded provider catch-up path was identified in this pass. |
| Email and attachment safety | R-MAIL-06..07; R-SEC-04; R-SEC-06 | `genesis/TARGET_ARCHITECTURE.md` §7, §14; `genesis/PRD.md` §4.3a, §4.4 | `library/src/library/mailread.py`; `library/tests/test_readers_mail_attachments.py`; `library/tests/test_mail.py`; `atlas/tests/test_assistant_safety.py` | **Not linked to acceptance evidence.** Existing tests show attachment extraction and assistant safeguards, but the inspected references do not prove every email and each attachment independently pass a safety gate before every form of use. |
| Document incremental indexing and settings | R-DOC-01..06 | `genesis/INGESTION_PIPELINE.md`; `genesis/TARGET_ARCHITECTURE.md` | `library/src/library/indexer.py`; `library/tests/test_pipeline.py`; `library/tests/test_readers.py`; settings/UI paths require a dedicated inspection | Partial. Existing document ingestion is visible; current requirement-specific auto-index setting, incremental manual catch-up and move/delete reconciliation are not yet mapped to exact code and tests. |
| Photo incremental indexing and safe changes | R-PIC-01..04 | `genesis/INGESTION_PIPELINE.md`; `genesis/TARGET_ARCHITECTURE.md` | `images/src/images/indexing/runner.py`; `images/src/images/safety.py`; `images/tests/test_safety_export.py`; `library/src/library/indexer.py` | Partial. Photo scan and safety code exist; exact settings semantics and incremental-only acceptance still require a focused test/code trace. |
| Dashboard automatic refresh and one Settings control | R-DASH-01..06 | `genesis/TARGET_ARCHITECTURE.md` §3, §8; `genesis/PRD.md` §4.3 | `atlas/src/atlas/static/index.html`; `finance/src/finance/static/index.html`; `library/src/library/static/index.html`; `finance/tests/test_dashboard_labels.py` | **Not linked / likely gap.** No exact scheduler, last-success timestamp, live-open update or single global Settings control was identified from the discovered paths. |
| Security, local operation, audit and recovery | R-SEC-*; R-UX-* | `genesis/TARGET_ARCHITECTURE.md` §§6–9; `genesis/MEMORY_PRIVACY_KNOWLEDGE.md` | `kit/src/kit/db.py`; `kit/tests/test_db_safety.py`; `atlas/tests/test_assistant_safety.py`; `docs/security-deployment-review.md` | Partial. Existing security mechanisms/tests are documented, but they need mapping to each new acceptance criterion and current head. |
| Engineering quality and release evidence | R-ENG-* | `genesis/DELIVERY_PROTOCOL.md`; `genesis/HANDOVER.md` | `docs/testing.md`; `docs/reconciliation.md`; `.github/workflows/ci.yml` | Partial. Historical totals and CI results in these records are not proof for the new requirements or current head. |

## Conflicts found

### C-01 — Legacy owner-decision log conflicts with current Mail requirements

`docs/decisions.md` still says Atlas is offline, reads mail from Apple Mail exports / `.mbox` / `.emlx`, walks local mailbox folders, and reads mail with the same bulk “Update” operation as documents and pictures. It also describes copying/storing whole email content. These statements conflict with R-MAIL-01..05 and R-MAIL-08..09. The file is retained as historical evidence and is explicitly marked non-authoritative; do not use it to implement current Mail behaviour.

### C-02 — Genesis first-slice Mail design conflicts with current Mail requirements

`genesis/PRD.md` §4.3a and `genesis/TARGET_ARCHITECTURE.md` §§11, 14 describe local Mail retrieval, separate default-deny source designation, and exclusion of attachment contents until G-O18 is resolved. `genesis/DECISIONS.md` G-O18/G-O19 repeats those gates. The current requirements instead require authorised provider connectors, no mailbox content index, and a safety gate for every attachment before any permitted processing. These must be reconciled explicitly; the older G-O18 attachment exclusion must not be silently treated as the current attachment-safety design.

### C-03 — Genesis documentation authority is not connected to the new canonical requirements

`genesis/README.md` calls the Genesis directory the single authoritative target specification but does not link `docs/requirements.md`. `docs/README.md` lists both sets without defining the precedence at requirement level. This creates two apparent sources of truth.

### C-04 — Existing architecture describes mail indexing and bulk mailbox ingestion

`docs/architecture.md` describes `mailread` and `bulkmail` as the Mail path. The inspected implementation files confirm Apple Mail export and a local `.emlx` folder walk. Those references are useful only as current/legacy implementation evidence and must not be presented as the target design.

### C-05 — Existing test report is not a current acceptance map

`docs/testing.md` reports historical package totals and lists mail/attachment parser tests. It does not map R-MAIL-01..09, R-DASH-01..06, or the new document/photo settings requirements to tests that prove those behaviours. The totals must not be carried forward as completion counts.

## Required follow-through

1. Reconcile C-01..C-04 in canonical Genesis docs and add direct links to `requirements.md`; retain the old implementation records with a clear historical/evidence label.
2. Update the Genesis first-slice scope and decision gates to reflect the current provider-connector, no-mail-index, attachment-safety requirements. Preserve only source authorisation/read-only constraints that remain compatible.
3. Trace each R-MAIL requirement through connector, safety gate, retrieval, dashboard refresh and test code. Remove Apple Mail export/local mailbox scan and mailbox-index paths if they are no longer used by any explicitly retained feature.
4. Trace R-DOC and R-PIC settings and incremental behaviour to exact controls, scheduler/job code and tests.
5. Trace R-DASH through scheduler, event/poll mechanism, timestamps, error state and the single Settings-level Refresh all control.
6. Add a generated or maintained requirement-to-code-to-test matrix with separate implementation and verification states. Do not mark a requirement Verified without current-head evidence.
7. Re-run focused tests and CI only after implementation changes. Mac-only acceptance remains separate until actually run on the Mac.

## Audit conclusion

**Linkage audit: NOT CLEAN.** The repository has useful target architecture and historical implementation evidence, but its active documentation is contradictory and its current code references visibly retain the old Apple Mail export/local mailbox ingestion design. The current requirement set is not yet traceably linked to verified implementation and tests. No implementation is marked complete by this audit.
