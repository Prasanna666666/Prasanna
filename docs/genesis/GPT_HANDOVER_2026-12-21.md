# Handover to GPT: audit completion (21 Dec 2026)

Status: dated snapshot (21 Dec 2026). Its counts are superseded: the current counts are the Counts block in `docs/REQUIREMENTS.md` (22 Dec 2026: 225 rows; 177 Built; 0 Partly built; 0 Not built; 32 Blocked; 16 Dropped; 209 in scope). This file supersedes the audit-status statements in `docs/genesis/HANDOVER.md` for the audit, and it is the entry point for review.

## State
- Branch `genesis-stage2-foundation`, PR #8 (draft, unmerged). Last source-affecting commit: `7ae1c410` (test-only nit fixes and redundant-import removals after it are test-only). Commits after this section was written are docs or test-only; check `git log` for the live head.
- Do not merge, mark ready, or claim Stage 3 / Stages 4–8 acceptance. Stage 3 F-11 (sandbox least privilege) stays release-blocking.
- Mac app dropped (20 Dec 2026). Hosted macOS CI is not a gate.

## Gates (run 21 Dec 2026, on head `fb93102f`)
| Gate | Result |
|---|---|
| `python3 scripts/code_map.py --check` | exit 0 |
| `python3 scripts/requirements_status.py --check` | exit 0; 219 rows: Built 176, Partly built 0, Not built 0, Blocked 37, Dropped 6; in scope 213, Built 176 |
| `core/tests/test_requirements.py` | 1 passed |
| `python3 scripts/requirements_status.py --verify` (every Built row's evidence) | exit 0; no failed rows in the run output; in scope 214, Built 177 (the run started before `ef278f4`; no code changed after it) |
| Nine test files read in this pass (`test_speech`, `test_browser_worker_env`, `test_recommendation`, `test_scale_lookups`, `test_start_launcher`, `test_undo_owner_loss`, `test_search_index`, `test_api`, `test_evidence_answer`) | 170 passed, exit 0 |

## Audit coverage
- Live in-scope files (`core/src`, `core/tools`, `core/tests`, `kit/src`, `kit/tests`, `scripts`, `.py`/`.sh` tracked by git): **512**.
- Every one of the 512 has a content hash recorded in `docs/AUDIT_2026-12-20.md` (checked by script, 0 unrecorded).
- The earlier "112" and "111" figures were a queue from a previous pass and do not match the tree. The 512 figure is the reconciled count.
- In this pass: 11 files had no recorded hash and were read in full; 3 changed files were re-read (`backup_schedule.py`, `document_worker.py`, `atlas_mail_web.py`). No defect in any of them; no product code changed in this pass.
- Product defects found and fixed in earlier passes are listed in `## Findings` and `## Finding status` of the audit file.

## Findings: final status
| # | Status | Where |
|---|---|---|
| 1 | Fixed | `ActionSpec.category` reports the most severe category; test in `test_actions.py` |
| 2 | Kept (decided) | Mac bundle functions in `host.py`; `DECISIONS.md` |
| 3 | Fixed | `ollama` and `host.docker.internal` removed from `kit/src/kit/llm.py` |
| 4 | Kept (decided) | Keychain wording; `DECISIONS.md` |
| 6 | Fixed (SEC-06 Built) | Website cache is sealed by `core/tools/atlas_cache_box.py`; tests pass (37 passed, 2 skipped) |
| 9 | Fixed | Stale macOS wording in `sandbox.py`, `relay.py` (docstring only) |
| 11 | Fixed | `mail_search` refuses a missing id with `bad_message` |
| 13 | Kept (decided) | macOS confinement probes are live on the Core's platform; fail closed on Linux |
| 17 | Closed | Owner option 1; `status_unproven` added |

Other findings are fixed with regression tests as listed in the audit file.

## Open items for review
1. **SEC-06:** Built (not blocked). Nothing open.
2. **A-27 (decided, flagged):** Apple Mail (MAIL-07, PRD-4-05) and desktop (DSK-01, DSK-02) connectors remain Built with their tests, flagged as Mac-facing. No row dropped; owner may reverse.
3. **Pre-migration snapshots:** nothing is deleted automatically. Disk use grows with each legacy import. Owner sets retention (`DECISIONS.md`).
4. **HANDOVER.md (A-28):** long dated log; needs restructuring, not patching. This file is the current pointer until that is done.
5. **INGESTION_PIPELINE.md and INTELLIGENCE_AND_PERFORMANCE.md (A-29):** banners added; owner review of their status is still needed.
6. **Test-only nits:** fixed in `7ae1c410` and the commit after it (redundant local imports, a dead timer line, a literal log line, stale `WEB_SEARCH_REQUIREMENTS.md` citations now pointing at `docs/REQUIREMENTS.md` rows). No behaviour change.

## CI
- Hosted CI for the current heads was **queued** when this section was last updated. **No pass is claimed.**
- Earlier `core (3.11)` and `core (3.13)` failures on older heads (`36cf9054`, `9ff7e360`, `4f9d669e`, `214615d9`, `8edc3a2b`, `e3675edd`, `a102174d`, `6d2f95aa`, `cb59293c`, `e0296aa2`, `d43a0728`, `4107c5ab`, `600527551f`) all came from one cause: `ruff format --check` flagged `tests/test_maintenance.py`. The current head passes that check locally, and `53459ea0` was the commit that formatted it.
- Next reviewer action: read the check-runs for the live head and the `--verify` result, and record both. Until then the review has no CI evidence.

## Where to look
- Requirements (source of truth): `docs/REQUIREMENTS.md`; regenerate counts with `scripts/requirements_status.py --update`.
- Decisions: `docs/genesis/DECISIONS.md`.
- Audit log and queue: `docs/AUDIT_2026-12-20.md`.
- Code map: `docs/CODE_MAP.md`; regenerate with `scripts/code_map.py --update`.

## Attribution
Commits in this pass end with the required `Co-Authored-By` and `Claude-Session` lines.

## Review close-out (on d43a072, 21 Dec 2026)

Responding to the consolidated review and the DSK-02 addendum. Each item lists the change and its regression.

| Review item | Change | Regression / check |
|---|---|---|
| 1 Upload can overwrite a file (P1) | `Site.add` creates the file exclusively; a name already in the folder gets 409 and the original bytes stay | `test_an_upload_of_a_name_already_in_the_folder_is_refused_and_the_original_is_kept` (`test_atlas_web_security.py`); fails on the old code, passes on the fix |
| 2 Travel form rejects a completed form (P1) | Blank Entry, Diet and Access are `not_checked`; they are labeled selects; any other value is refused before the Core is asked | `test_an_ordinary_completed_form_with_blank_checks_is_a_contract_valid_request` (validated against the 1.1 `TripCompareRequest`), plus two more in `test_travel_web.py` |
| 3 Launch path does not connect the Core (P1) | Scope stated accurately in README; owner decision recorded | `DECISIONS.md` (21 Dec 2026, finding 3). Not built end to end. Open for the owner |
| 4 CI gates fail (P1) | `ruff format` applied to `test_maintenance.py`, `atlas_travel_web.py`, `scripts/code_map.py`, `scripts/requirements_status.py`; SIM117 fixed in `atlas_web.py`; mypy fixed in `source_watch.py` | Local with the repo's pinned tools: `ruff check .` passes, `ruff format --check .` 517 files already formatted, `mypy src` no issues in 170 files |
| 5 README and scope claims are stale (P2) | README lists the screens that exist, with a verified install and launch (new virtualenv, 21 Dec 2026); PRD-4-00 row no longer cites the deleted Spaces test | README procedure run; `requirements_status.py --check` exit 0 |
| 6 Phone navigation hides Quick Find (P2) | A "More" button in the phone bottom bar opens the quick-find list of every destination | `test_on_a_phone_every_destination_opens_from_the_bottom_bar` (browser, 390 px, focus identity asserted) |
| Addendum: DSK-02 window binding | Typing passes the approved window to the native call, which raises it and refuses with `window_not_focused` unless it is the front window | `test_typing_is_bound_to_the_approved_window_not_whatever_has_focus`, `test_the_typing_script_checks_the_approved_window_before_it_types` (mocked `osascript`). Residual: a focus change between the check and the keystroke is not excluded |

Not done here: the review's request for a browser-to-signed-Core walkthrough (item 3), and the skill file attached to the review comment, which was not applied.

## Completion report (DELIVERY_PROTOCOL section 4.C)

1. **Summary and rationale.** Documentation and traceability gate added (`scripts/doc_gate.py`, five checks, run in the core and kit CI jobs). Recommended paths taken for the open items (decisions in `DECISIONS.md`, section "Recommended paths applied"). Two gate defects found and fixed: the Mac check matched its own pattern (`f8a67c09`), and a missing vulture was reported as a pass (`fb93102f`). No product behaviour changed in this pass except the approval-category docstring, which states the existing rule.
2. **Branch, commit, PR, changed paths.** Branch `genesis-stage2-foundation`; head `fb93102f`; PR #8, draft, unmerged, `mergeable_state` unstable. Commits since `7ae1c410`: `306a9461`, `117ade9b`, `6b753d48`, `f8a67c09`, `e5acbfec`, `afe4585d`, `fb93102f`. 45 files changed since `7ae1c410` (348 insertions, 81 deletions).
3. **Requirement IDs satisfied and deviations.** DSK-02, DOC-02, PRD-Q06, CORE-01 (new row, Built, 59 passed). Legacy IDs cited in code were remapped to current rows (UC-040, UC-L19, SRC-07, SEC-05). Deviation: none recorded. Open decisions are in section 3 of the audit file, not decided here.
4. **Exact commands, environment, results** (container, Python 3.11 venv, run 21 Dec 2026):
   - `python3 scripts/doc_gate.py --check`: exit 0; all five checks 0.
   - `python3 scripts/code_map.py --check`: exit 0.
   - `python3 scripts/requirements_status.py --check`: exit 0.
   - `core/tests/test_requirements.py`: 1 passed.
   - `test_requirements.py`, `test_actions.py`, `test_architecture.py`: 84 passed.
   - 11 touched test files plus `test_requirements.py`: 355 passed.
   - `ruff check .`, `ruff format --check .`: pass.
   - `mypy src` (core): pass.
   - `requirements_status.py --verify`: exit 0 (see the gates table).
5. **CI links and status.** Head `fb93102f`: core (3.11, 3.13), core-failure-paths, security and kit runs queued at the time of writing. Earlier run `6b753d48` failed in `kit` on the Mac self-match; fixed in `f8a67c09`. No pass is claimed for any head in this pass.
6. **Benchmarks.** None in this pass.
7. **Security, privacy, migration.** No new data paths. The news catalogue is marked `sources_checked: false`: its publisher URLs were not checked, because the environment's network policy refuses those hosts. Migration: none.
8. **Known limitations and residual risks.**
   - Sandbox F-11 (least privilege) stays release-blocking; needs a macOS run outside this repo.
   - Browser-worker OS confinement open (a legacy ID from the deleted acceptance register; the current row is SEC-04 in `docs/REQUIREMENTS.md`, Blocked. It needs a sandbox profile proven on the platform that runs it.
   - News stories are not verified against publishers.
   - CI for `fb93102f` not yet complete.
9. **Rollback.** Revert the commits listed in item 2 in reverse order. The gate is additive; reverting `6b753d48` removes it from CI.
10. **Documentation updated.** `docs/REQUIREMENTS.md` (DSK-02, DOC-02, PRD-Q06, CORE-01, and "outside this device" wording), `docs/AUDIT_2026-12-20.md` (hash records and batch entries), `docs/genesis/DECISIONS.md`, `docs/genesis/TARGET_ARCHITECTURE.md` section 11 (stages 3 and 7), `docs/genesis/ADR-G-O12-MAC-DISTRIBUTION.md` (superseded), `CLAUDE.md` (enforcement section and recommended-path rule).

## Readiness to hand over

Ready for review of the documentation and gate work. Not ready for acceptance: CI for the head is queued, `--verify` passed (exit 0, see gates table), and F-11 and the browser-worker confinement item (SEC-04) remain open. Do not treat this as Stage 3 acceptance.

## Review follow-up (PR #8 comments, 21 Dec 2026)

- **Owner review rule acknowledged.** Commit `ef278f4` (owner) adds `.claude/skills/end-to-end-review/SKILL.md` and the strict independent-review rule in `CLAUDE.md`. This branch includes it. The rule requires a line-by-line file ledger, a requirement ledger and feature checks through their entry points, with exact-head evidence. This handover does not claim that review. Its independent-review status is recorded by the reviewer, not here.
- **Open findings carried into the close-out** (from the owner's review and the follow-up comment):
  1. Browser-to-signed-Core onboarding and a cited answer from the normal launch path: open.
  2. Desktop typing checks the front-window name, but a focus change between the check and the keystroke is not excluded. Native two-window behaviour is not verified.
  3. F-11 (sandbox least privilege): open, release-blocking, needs a macOS run.
  4. The review-skill patch that the handover earlier listed as unrecoverable: now present in `ef278f4`.
- **Fixed, with targeted checks reported by the reviewer:** upload collision, Travel defaults, mobile navigation, setup wording, local formatting and type failures.
- **Not done here:** no reply has been posted on the PR. The reviewer's 104-test follow-up run is their evidence, not this branch's.

