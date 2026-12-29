# Requirements linkage audit

**Audit date:** 2026-12-29  
**Branch:** `genesis-architecture`  
**Purpose:** current-head requirement-to-code trace. This is not a release sign-off. Implementation and verification are deliberately reported separately.

## Status meanings

- **Implemented—not verified:** an executable code path exists, but current-head automated and/or end-to-end evidence is insufficient.
- **Partial:** a foundation exists but a material part of the requirement is absent.
- **Not implemented:** no matching executable path was found.
- **Verified:** current-head tests or recorded acceptance evidence prove the stated behaviour. A code symbol alone is not evidence.

## Current linkage matrix

| Requirement | Current code and tests | Implementation status | Verification status / remaining work |
|---|---|---|---|
| R-APP-01..05 unified assistant, evidence, traceability | `atlas/src/atlas/server.py`, `atlas/src/atlas/assistant.py`, `library/src/library/trace.py`; assistant and trace tests | Implemented in substantial part | Not fully verified end-to-end across every module and answer provenance. |
| R-MAIL-01 no mailbox content index | Local Mail ingestion removed; `library/src/library/batch.py`, `extraction.py`, `reading.py`, `store.py` reject/omit mail-derived ingestion; legacy rows are hidden, not purged | Implemented for active local ingestion paths | Repository-wide negative search and migration/rollback evidence still required. Existing historical DB rows remain on disk. |
| R-MAIL-02 Gmail read-only connector | `library/src/library/gmail.py`, `gmail_credentials.py`; `test_gmail_readonly.py` | Connector foundation implemented | OAuth app configuration, user consent and real Keychain operation are not verified; user performs account connection. |
| R-MAIL-03 on-demand Gmail retrieval | `library/tools.py::search_gmail` is published through `/api/tools` and `/api/tool`; it calls `client_from_keychain` and `search_messages` transiently | Assistant tool call path now implemented; no message-body persistence | Automated tool tests added. Real Keychain/OAuth connection and full assistant end-to-end retrieval remain unverified. |
| R-MAIL-04 hourly/live mail freshness | `atlas/static/atlas.js` hourly timer; `server.py::_refresh_dashboards` calls `upstreams.home()` | Partial: hourly home-card refresh exists, but not Gmail freshness | No provider-driven or polling mail update while dashboard is open; no verified mail last-success timestamp. |
| R-MAIL-05 Gmail checkpoint/catch-up | `gmail_checkpoint.py`, `gmail_sync.py`; `test_gmail_checkpoint.py`, `test_gmail_sync.py` | Sync coordinator implemented, including paginated history, deduplication and bounded recent-message recovery after expired history | Not integrated into Atlas scheduler or chat/dashboard. Recovery is bounded to recent mail; older-history gap must be explicitly surfaced before release. |
| R-MAIL-06..07 email and attachment safety | `gmail.py` checks each message and attachment; `gmail_safety.py` structural checks; tests cover fail-closed outcomes | Partial safety gate implemented | This is not a malware scanner or sandbox. Production-grade scanning, full hostile-file coverage and Atlas call-site enforcement remain unverified. Unsafe/uninspectable inputs must never be released. |
| R-MAIL-08..09 read-only/privacy/credentials | Gmail API scope is `gmail.readonly`; Keychain helper in `gmail_credentials.py` | Implemented in adapter | Real Mac Keychain, disconnect/revoke UX and end-to-end secret handling not verified. |
| R-DOC-01..02 shared intake and incremental updates | `library/reading.py`, `batch.py`, `store.py`, `indexer.py` | Incremental processing foundations implemented | Need acceptance tests for unchanged/new/changed/moved/deleted files and complete source reconciliation. |
| R-DOC-03..04 document auto setting and Index now | `library/preferences.py`, `library/web.py` routes `/api/settings/indexing`, `/api/index/documents`; hourly scheduler in `web.py`; Atlas Settings UI in `atlas/static/atlas.js` | Newly wired implementation present | Not verified. Need tests for persisted toggle, disable behaviour, incremental catch-up and UI/API integration. |
| R-DOC-05..07 fidelity/OCR/source preservation | `library/reading.py`, parser/extraction/store and safety modules | Existing implementation foundations | Requirement-wide fidelity, partial extraction and read-only original acceptance not fully mapped to current-head tests. |
| R-PIC-01..02 photo understanding/incremental scan | `images/indexing/runner.py`, `library/pictures.py`, `library/indexer.py` | Implemented in substantial part; photo worker now reloads persisted settings and runs hourly incremental catch-up when enabled | Not verified on current head; move/delete reconciliation and scan failure paths need acceptance coverage. |
| R-PIC-03 photo settings and Index now | `images/config.py`; `library/preferences.py`; `library/web.py`; Atlas Settings UI | Wired implementation present | Not verified. Photo drive configuration and worker availability must be tested. |
| R-PIC-04 safe photo changes | `images/safety.py`, change preparation/confirmation paths | Foundation exists | Full affected-item confirmation, undo and trash-only deletion need requirement-level acceptance evidence. |
| R-DASH-01..06 dashboard freshness | `atlas/static/atlas.js` has a 60-minute timer and one Settings Refresh all; `upstream.py::home` now returns per-module errors and a success timestamp only when all dashboard cards respond; `server.py::_refresh_dashboards` preserves that status | Partial | Failed/partial card refreshes no longer advance the timestamp; a regression test covers this. Timer still refreshes home cards only, not Gmail or every module's underlying live data; live mail updates, overlap control and backoff remain unverified. |
| R-FIN-01..03 Finance | Finance module and tests under `finance/` | Existing implementation | Full traceability and decimal-safe calculation acceptance need a current-head requirement map. |
| R-HEALTH-01, R-TRAVEL-01, R-MOD-01 | `health/`, `travel/`, shared module architecture | Existing implementation | Requirement-by-requirement safety, source fidelity and module-boundary verification remains. |
| R-SEC-01..09 security/privacy/resilience | Local service guards, signing, parser safety, encryption and confirmation code across modules | Partial implementation across domains | No current-head end-to-end security sign-off; Mac-specific and failure/recovery checks remain. |
| R-UX-01..05 Settings and one-click operation | Atlas shell/settings and startup/update scripts | Partial; indexing controls now wired into Settings | One-click update workflow and data/credential preservation require manual Mac acceptance. |
| R-ENG-01..05 engineering and tests | CI, package tests and current linkage document | Partial | Complete requirement-to-test map and all failure/hostile-input regression cases remain. |

## Specific corrections to earlier audit claims

1. Gmail history sync is **not absent**. `gmail_sync.py` and its tests already implement history pagination, deduplication, cursor advancement after successful consumption, and bounded recovery after an expired cursor. The missing part is the Atlas invocation/scheduling path and honest reporting of the bounded recovery window.
2. The hourly Atlas timer and the single Settings-level Refresh all button are **already present**. The timer calls the refresh endpoint; the endpoint currently reloads home cards only. This is not equivalent to hourly Gmail or all-source dashboard freshness.
3. The Gmail safety callback is **not a production antivirus scanner**. `gmail_safety.py` performs structural/type/size and prompt-injection checks and fails closed for unsupported formats. It does not establish malware-free content.
4. The document and photo scanner foundations and persisted photo `auto_scan` setting predate this pass. New wiring adds indexing preferences, API routes, Settings controls, incremental Index now actions, hourly document catch-up and hourly photo catch-up. These new paths remain unverified until tests pass.
5. Gmail connection/OAuth consent remains the owner's action. No credentials or account connection are requested or performed by this audit.

## Obsolete paths and preserved data

- Mailbox content indexing, bulk mailbox scans and Apple Mail folder walking are not current requirements.
- A fixed 5 AM-only workflow is obsolete. The current requirement is hourly freshness and bounded catch-up; no 5 AM dependency should be introduced.
- Manual individual-dashboard refresh controls are obsolete. There is one global Settings Refresh all action.
- Routine full document/photo re-indexing is obsolete. Manual and scheduled catch-up must remain incremental.
- Existing legacy Mail-derived database rows are hidden from current local retrieval but have not been physically deleted. Do not purge them without an encrypted backup, verified migration and rollback.

## Remaining implementation and verification work

1. Connect the existing Gmail sync coordinator to scheduled/dashboard retrieval without creating a mailbox index; the on-demand assistant retrieval tool is now wired. Keep user OAuth connection separate.
2. Add explicit UI/reporting for expired-history recovery coverage so a 30-day bounded recovery cannot imply that older mail was caught up.
3. Complete real hourly and open-dashboard freshness for all relevant data sources, including Gmail, with last-success time, failure/stale state, deduplication and backoff. The home-card refresh now reports partial failures and does not advance success timestamps on failure.
4. Add automated tests for the new document/photo preferences APIs, Atlas Settings controls, hourly scheduling, disable/enable behaviour and incremental catch-up.
5. Add requirement-level regression coverage for document/photo move/delete reconciliation, Gmail safety, and dashboard freshness.
6. Complete manual Mac checks for Keychain, OAuth callback, startup/update preservation and one-click operation. Do not mark these verified before they are run on the owner's Mac.

**Current conclusion: linkage is more accurate, but release audit is NOT CLEAN.** Existing code must be reused; do not duplicate Gmail sync, the hourly timer, the global refresh button, or the incremental scanners.