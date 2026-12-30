# Native app parity: confirmed implementation gap

Status: implementation inventory; parity is not signed off.
Branch: `genesis-stage2-foundation`.

## What is already built

The website/Core already contains working feature modules and Core API routes for the following. These are not features to rebuild:

| Capability | Existing website/Core implementation |
|---|---|
| Memory | `atlas_memory_web.py`; Core `/v1/memory/*`, privacy/source/deletion routes |
| Practice | `atlas_practice_web.py`; Core `GET/POST /v1/practice` |
| Goals | `atlas_goal_web.py`, `atlas_goals_web.py`; Core `/v1/goals*` and preview |
| Calendar | `atlas_calendar_web.py`; Core calendar preview, local target and resolve-time routes |
| Household | `atlas_household_web.py`, `atlas_week_web.py`; Core `/v1/household/week`, `/projects`, energy-room routes |
| Attachments | `atlas_attach_web.py`, `atlas_attachment_web.py`; Core selected/mailbox attachment review routes |
| Photos | `atlas_photos.py`, `atlas_photo_curator.py`; duplicates, places, curator, trash, changes and image workflows |
| Health | Health summary, dossier, history, imports, readings, goals and medication workflows |
| Finance | Finance summary, review, bank statement import, portfolio, archive and reconciliation workflows |
| Travel | Travel research, trip packet, packing import, comparison and booking preview workflows |
| Actions | Core approvals, tasks, task activity, review and action-gateway workflows |
| Voice | Voice capture, recognition, playback and speech modules |
| Desktop | Desktop session, windows and screen modules |
| Connections | Source, provider-mail, connector and adapter workflows |

The Core API definitions are in `core/src/atlas_core/api.py`. The website dispatch is in `core/tools/atlas_web.py`.

## Native coverage already present

| Native capability | macOS | iPhone | Evidence |
|---|---|---|---|
| Chat / Home | Implemented | Implemented | Native Chat/Home screens and task client |
| Today | Implemented | Implemented | Shared Core page |
| Mail | Implemented | Implemented | Dedicated native Mail screens |
| Documents | Implemented | Implemented | Native document screens and library client |
| Photos summary | Implemented | Implemented | Native page screen |
| Health summary | Implemented | Implemented | Native page screen |
| Travel summary | Implemented | Implemented | Native page screen |
| Finance summary | Implemented | Implemented | Native page screen |
| Home & Energy summary | Implemented | Implemented | Native page screen |
| Activity / approvals | Implemented | Implemented | Native Activity screens and approval client |
| Settings / sources | Implemented | Implemented | Shared settings sections and source client |
| Investments summary | Conditional | Not exposed | Mac only when owner Core reports a portfolio; owner-only |
| Desktop session API client | API client present | API client present | Native Core client has desktop session/window methods; native UI workflow not established |
| Conversation history API client | API client present | API client present | Native Core client has history search; parity of full website history UI not established |
| Connections API client | API client present | API client present | Native client lists sources/connectors; full connection management parity not established |

The native summary pages are not proof of complete parity with each website sub-workflow.

## Confirmed native workflow gaps

These are the concrete gaps to build or finish. The website/Core feature exists; the native app does not yet expose a matching complete workflow in the inspected UI/client:

1. Memory: shared Core client now has typed owner-gated search, remember, correct, expiry, deletion-gateway, deletion-audit and source-inspection contracts (30 Dec 2026); complete Mac/iPhone UI, review states and end-to-end parity remain open.
2. Practice: native practice/rehearsal state and interaction.
3. Goals: goal list/progress, create/change and preview workflow.
4. Calendar: calendar planning/preview, local calendar targets and create flow.
5. Household: week plan, projects and energy-room management.
6. Attachment review: selected/mailbox attachment discovery, preview, ask/scan and close/review.
7. Photos: duplicates, places, curator, trash, changes and selected-image actions beyond the summary page.
8. Health: history, dossier, imports, readings, goals and medication workflows beyond the summary page.
9. Finance: review, statement import/reconciliation, portfolio and archive workflows beyond the summary page.
10. Travel: trip packet, packing import, research, comparison and booking-preview workflows beyond the summary page.
11. Actions: complete task activity/action workflows beyond the current approvals/activity surface.
12. Voice: complete capture, review and playback workflow parity.
13. Desktop: native session, window selection and screen workflow UI.
14. Connections: complete connector setup, check, disconnect and adapter management.

“Gap” here means missing or incomplete native workflow exposure, not missing website/Core implementation. The list must be refined against exact native UI call paths as each workflow is implemented.

## Permission and architecture rules

- All native operations must use the existing signed Core API. No mock data, second index, parallel connector or bypass around Core authorization.
- The iPhone is a paired device. Memory, practice, goals, household, connector administration, portfolio, backup and other owner-only routes must remain owner-only unless the Core explicitly permits paired access.
- Keep the website/Core as the source of truth. Do not duplicate business logic in Swift.
- Preserve source grants, audit logging, deletion approval gates, exact-version checks and revocation behavior.
- Do not add empty placeholder screens or controls that do not invoke a real Core workflow.

## Shared-code architecture

The required single-source architecture and migration rules are documented in [`SHARED_NATIVE_ARCHITECTURE.md`](SHARED_NATIVE_ARCHITECTURE.md). **Correction from direct source inspection (30 Dec 2026):** the iOS project references `../shared/AtlasCoreShared` and `../../apps/AtlasClient`; it does not reference a package rooted under `native/macos`. The shared package product is `AtlasCoreShared`, while its Swift target/module remains `AtlasMacClient` for compatibility. The previous claim that the iOS dependency itself was rooted under `native/macos` was stale. Remaining architecture work is module-name cleanup, auditing overlapping responsibilities between `AtlasCoreShared` and `AtlasRemoteKit`, and passing shared tests and both app builds. Do not interpret this correction as full architecture sign-off.

## Verification status

- This inventory is based on source inspection, not runtime acceptance.
- Mac build: not confirmed passing.
- iPhone build: not confirmed passing.
- Core tests: not confirmed passing.
- Screen-by-screen screenshot review: not complete.
- Mac physical-device verification remains out of the current count.

Full parity is complete only when each listed workflow has a real native UI on the permitted platform(s), uses the existing Core contract, has regression coverage, and passes the final builds and acceptance review.
