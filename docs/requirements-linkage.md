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
| R-MAIL-02 Gmail read-only connector | `library/gmail.py`, `gmail_credentials.py`, `gmail_service.py`; isolated `gmail` container in `library/docker-compose.yml`; host launcher transfers the Keychain refresh token as a Docker secret | Read-only Gmail API isolated from the offline Documents app; only the connector receives the token and internet access | OAuth app configuration, owner consent, Docker secret behaviour and real Keychain operation still require owner-assisted Mac acceptance. |
| R-MAIL-03 on-demand Gmail retrieval | `library/tools.py::search_gmail` -> `gmail_updates.search_gmail_messages` -> signed `/search` endpoint in `gmail_service.py` | Assistant retrieval now proxies through the isolated connector; each email and attachment passes the safety callback; content is returned transiently, never persisted | Unit tests cover tool output and proxy routing; real owner-connected assistant retrieval remains unverified. |
| R-MAIL-04 hourly/live mail freshness | `upstream.py::home` invokes the Gmail history endpoint during hourly Refresh all; Atlas exposes `/_atlas/api/gmail/updates`; `atlas.js` polls every 60 seconds only while the dashboard is open | Gmail updates are now connected to hourly refresh and open-dashboard polling; Documents card shows recent safe headers and a separate Gmail last-checked time | Owner-connected live behaviour, rate-limit/backoff behaviour and real Mac operation remain unverified. |
| R-MAIL-05 Gmail checkpoint/catch-up | `gmail_checkpoint.py`, `gmail_sync.py`, `gmail_updates.py`; `test_gmail_sync.py`, `test_gmail_updates.py` | Integrated into hourly dashboard refresh and 60-second open-dashboard polling; metadata-only cursor; pagination/deduplication; bounded 30-day recovery | Expired-history recovery is explicitly surfaced as a warning that older mail may be missing. Real provider outage/reconnect acceptance remains. |
| R-MAIL-06..07 email and attachment safety | `gmail.py` checks every email and each attachment independently; `gmail_safety.py` performs structural checks and mandatory ClamAV scanning in the deployed connector; `gmail_service.py` refuses startup without current definitions | Fail-closed structural + antivirus scanning is wired before any email/attachment content is released to chat or dashboard; scanner absence, stale definitions and scan errors block content | CI tests cover fail-closed policy; actual ClamAV image build, signature update and EICAR acceptance still require container-level verification. Unsupported/encrypted/uninspectable formats remain blocked. |
| R-MAIL-08..09 read-only/privacy/credentials | Gmail API scope is `gmail.readonly`; `library/scripts/up.sh` reads the refresh token from macOS Keychain and passes it as a Docker secret only to the connector; Documents calls the connector using platform HMAC | Token is not placed in Documents container environment, app database or source; message bodies are not written to disk | Owner connection, disconnect/revoke UX and real Keychain-to-Docker secret handoff remain unverified. |
| R-DOC-01..02 shared intake and incremental updates | `library/reading.py`, `batch.py`, `store.py`, `indexer.py` | Incremental processing foundations implemented | Need acceptance tests for unchanged/new/changed/moved/deleted files and complete source reconciliation. |
| R-DOC-03..04 document auto setting and Index now | `library/preferences.py`, `library/web.py` routes `/api/settings/indexing`, `/api/index/documents`; hourly scheduler in `web.py`; Atlas Settings UI in `atlas/static/atlas.js` | Newly wired implementation present | Not verified. Need tests for persisted toggle, disable behaviour, incremental catch-up and UI/API integration. |
| R-DOC-05..07 fidelity/OCR/source preservation | `library/reading.py`, parser/extraction/store and safety modules | Existing implementation foundations | Requirement-wide fidelity, partial extraction and read-only original acceptance not fully mapped to current-head tests. |
| R-PIC-01..02 photo understanding/incremental scan | `images/indexing/runner.py`, `library/pictures.py`, `library/indexer.py` | Implemented in substantial part; photo worker now reloads persisted settings and runs hourly incremental catch-up when enabled | Not verified on current head; move/delete reconciliation and scan failure paths need acceptance coverage. |
| R-PIC-03 photo settings and Index now | `images/config.py`; `library/preferences.py`; `library/web.py`; Atlas Settings UI | Wired implementation present | Not verified. Photo drive configuration and worker availability must be tested. |
| R-PIC-04 safe photo changes | `images/safety.py`, change preparation/confirmation paths | Foundation exists | Full affected-item confirmation, undo and trash-only deletion need requirement-level acceptance evidence. |
| R-DASH-01..06 dashboard freshness | `atlas/static/atlas.js` has the 60-minute global timer, one Settings Refresh all and a 60-second Gmail poll while the dashboard is open; `upstream.py::home` includes transient Gmail history and per-module success/error state | Partial across all data sources; Gmail is now wired to hourly and open-dashboard freshness | Gmail last-check time and expired-history warning are displayed; failed refreshes do not advance the global success timestamp. Other modules' live-source refresh, overlap control and backoff still need verification. |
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

1. Complete owner-assisted Mac acceptance for OAuth consent, Keychain retrieval, Docker-secret handoff and the isolated connector's Google access.
2. Build and exercise the dedicated Gmail image with fresh ClamAV definitions; verify clean-file acceptance, EICAR detection, stale-signature refusal and fail-closed scanner errors.
3. Complete end-to-end tests for the 60-second open-dashboard Gmail polling, hourly Refresh all, rate limiting, connector outage and recovery; verify the Gmail last-check time changes only after success.
4. Finish document/photo preference API and Settings tests, including disable/enable behaviour and incremental catch-up.
5. Complete requirement-level acceptance for document/photo move/delete reconciliation and all dashboard data sources.
6. Complete manual Mac checks for Keychain, OAuth callback, startup/update preservation and one-click operation. Do not mark these verified before they are run on the owner's Mac.

**Current conclusion: linkage is more accurate, but release audit is NOT CLEAN.** Existing code must be reused; do not duplicate Gmail sync, the hourly timer, the global refresh button, or the incremental scanners.