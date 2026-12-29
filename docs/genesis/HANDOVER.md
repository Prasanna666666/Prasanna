# Atlas — current handover

> **Historical record (21 Dec 2026):** the requirement and defect IDs in this document (MAC-, S3-, STAGE-3, PRD-2-, NEW-, SEC-0nn, DOC-0nn) belong to the acceptance and defect registers that were deleted. They are kept as a record and are not current requirements. Current status: `docs/REQUIREMENTS.md`.

> **Current review status: [ACCEPTANCE_TEST_MATRIX.md](ACCEPTANCE_TEST_MATRIX.md). This handover and the older GPT handover are dated evidence only.**

> **Owner decision (21 Dec 2026):** this is a dated record. Current status is in `docs/REQUIREMENTS.md`; the live PR is #8. Entries below the first section keep their dates and head SHAs as history, not as current state (audit A-28).

## Current restart point

- **PR:** [PR #8](https://github.com/Prasanna666666/Prasanna/pull/8), branch `genesis-stage2-foundation`. It is the only PR: draft and unmerged. Do not open another PR, merge, accept a stage or authorise a release from this file.
- **Counts:** not copied here. Generate them with `python3 scripts/requirements_status.py --check`, which reads `docs/REQUIREMENTS.md`. Independent acceptance counts come only from [ACCEPTANCE_TEST_MATRIX.md](ACCEPTANCE_TEST_MATRIX.md).
- **Owner-only blockers (outside this repository):**
  - Project licence: `core/` and `kit/` declare no licence; owner decision open (see [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md)).
  - Gemma licence files: the Gemma licence text and terms were not archived, and the model manifest needs the licence file and its hash before import (see [THIRD_PARTY_NOTICES.md](../../THIRD_PARTY_NOTICES.md)).
  - Release signing: Developer ID signing and notarisation need the owner's certificate and a target Mac.
- **Verification commands** (repository root unless noted):
  - `python3 scripts/doc_gate.py --check`
  - `python3 scripts/code_map.py --check`
  - `python3 scripts/requirements_status.py --check`
  - Core tests, from `core/` after `pip install -e "../kit[secure]" -e ".[dev]"`: `python -m pytest -q -p no:cacheprovider` (includes `tests/test_requirements.py`).
- **Dated checkpoints:** the 25 Nov to 11 Dec 2026 checkpoints and work logs are kept verbatim in [HANDOVER_HISTORY.md](HANDOVER_HISTORY.md). They are records, not current instructions.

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


Dated sections (the 25 Nov 2026 PR facts and historical next work, the 25 Nov to 11 Dec 2026 checkpoints and work logs, and the 6 to 11 Dec 2026 development and package records) are kept verbatim in [HANDOVER_HISTORY.md](HANDOVER_HISTORY.md).
### Explicitly unaccepted / unverified

At minimum, the PR's own delivery statement of 25 Nov 2026 identified these outstanding items. The Mac app and its Mac-only items (Developer ID signing and notarisation, self-contained install, real TCC prompts, the Mail store on a Mac, target-Mac Keychain and LOCAL_PEERCRED checks) were dropped with the Mac app on 20 Dec 2026, so they are no longer release gates. The remaining items still apply: selected production model injection and evaluation; target-Mac performance/resource measurements; real owner-machine sandbox and real-Internet egress exercise plus owner decision to enable public search; human UI/accessibility walkthrough; real TCC prompts and Mail store; Developer ID signing/notarisation; self-contained install; and target-Mac Keychain/LOCAL_PEERCRED and lifecycle/recovery verification. Do not convert these into completed claims without new exact evidence.

The existence of iOS source files does not prove secure worldwide access, offline sync or release readiness. The existence of automation modules does not prove broad real-world app coverage or safe end-to-end execution.
## Change-control rules

- `TARGET_ARCHITECTURE.md` §11 is the sole delivery roadmap.
- `PRD.md` is the product/behaviour authority; `UI_UX_SPECIFICATION.md` is the visual and interaction authority; `DECISIONS.md` records owner decisions; `DELIVERY_PROTOCOL.md` governs collaboration and acceptance.
- `USE_CASE_REGISTER.md` owns scenario and integration coverage. Other documents link to it rather than maintaining competing inventories.
- `core/docs/*` records implementation contracts, technical design, tests and stage evidence. It must not silently redefine product intent.
- When code and a target document differ, record the exact difference and classify it. Do not silently weaken the product requirement to fit existing code.
- Preserve historical review evidence, decisions, commit references and user data. Correct current summaries without rewriting history.
- Every material claim includes a path, exact commit, test/evidence and limitations. If evidence is absent, say **unverified**.

## Current state (20 Dec 2026)
- **One requirements source (owner direction, 20 Dec 2026):** `docs/REQUIREMENTS.md` is the only requirements document. Counts are generated from it by `scripts/requirements_status.py`. The acceptance register, tracker, conformance matrices and status files were deleted as redundant.
- Live PR and hosted CI status: `core/docs/PR_AND_CI_STATUS.md`.
- The internet-binding guard (`tests/test_devices.py`) now has a narrow, checked exception for the three token-protected loopback bridges. It requires each to bind only `127.0.0.1` on a Core-chosen port. The guard's other checks are unchanged.
- Open: the rows formerly numbered R21–R34 (PRD addendum, `genesis/PRD.md` (not in repo since 20 Dec 2026)) are now the MAIL, DSK, BRW, CON, WEB and SRC rows in `docs/REQUIREMENTS.md`. They are built and tested here on synthetic data. The acceptance register that scored them was deleted on 20 Dec 2026.
