# Handover to GPT: audit completion (21 Dec 2026)

Status: current. This file supersedes the audit-status statements in `docs/genesis/HANDOVER.md` for the audit, and it is the entry point for review.

## State
- Branch `genesis-stage2-foundation`, PR #8 (draft, unmerged). Last source-affecting commit: `7ae1c410` (test-only nit fixes and redundant-import removals after it are test-only). Commits after this section was written are docs or test-only; check `git log` for the live head.
- Do not merge, mark ready, or claim Stage 3 / Stages 4–8 acceptance. Stage 3 F-11 (sandbox least privilege) stays release-blocking.
- Mac app dropped (20 Dec 2026). Hosted macOS CI is not a gate.

## Gates (run 21 Dec 2026, on this head)
| Gate | Result |
|---|---|
| `python3 scripts/code_map.py --check` | exit 0 |
| `python3 scripts/requirements_status.py --check` | exit 0; 219 rows: Built 176, Partly built 0, Not built 0, Blocked 37, Dropped 6; in scope 213, Built 176 |
| `core/tests/test_requirements.py` | 1 passed |
| `requirements_status.py --verify` (every Built row's evidence) | **Still running** when this handover was written (started 21 Dec 2026, about 16:19 UTC). No result yet. Not a pass. |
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
