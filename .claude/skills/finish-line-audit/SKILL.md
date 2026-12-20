---
name: finish-line-audit
description: Use for any audit, review or cleanup of the Atlas repository that the owner asked to be line by line. Keeps the work going until every line of every listed file is read, linked, recorded and acted on, re-reads only changed files on later runs, and never ends a turn while listed files remain unread.
---

# Finish the line-by-line audit

## Goal (state this at the start of every audit turn)

Read line by line, word by word, requirement by requirement, function by function, feature by feature, stage by stage. Link code to requirements, identify gaps and redundancy, clean up code and docs, and report the final numbers. Do not stop before 100% of the task is complete. In scope:

- `core/src`, `core/tools`, `core/tests`, `kit/src`, `kit/tests`, `scripts/`.
- The current documents under `docs/` and `core/docs`. Historical records (`docs/legacy/`, `HISTORICAL_*`) are records, not targets.

Done means: every in-scope file has a line in `docs/AUDIT_2026-12-20.md` saying what was read (line count, read in full, and the content hash at the time), every defect found has a fix with a targeted regression test or an open-item entry with the reason it is not fixed, every doc has its requirement and code links checked, and the consolidated status report is current. Requirement links and counts are regenerated and checked after each change.

## Rules

0. **Do not divert.** The work is the audit above. Do not start new features, rewrites or unrelated refactors. A finding outside the audit goes into the audit file as an open item.
1. **Do not end the turn while in-scope files remain unread.** Ending a turn is allowed only when every in-scope file is recorded, or when the only remaining items are blocked by something only the owner or a Mac can do. Name the blocker in that case.
2. **Keep an ordered queue.** List the in-scope files in a fixed order (largest-risk first: authorization, storage, egress, sandbox, then the rest). Work through the queue in order. Record the position in the audit file after each file.
3. **Read in full.** Read each file in chunks of 250–400 lines until its last line. A grep or a sample does not count as reading. Note the line count read.
4. **Fix what is verified, test what is fixed.** For each defect: reproduce it or show it from the code, make the smallest fix, add a regression test, run that test and the nearest existing tests (targeted, not the whole suite per change), then commit with the required attribution.
5. **Do not stop for CI or long runs.** Start a long run in the background, continue reading the next file, and report the result when it arrives.
6. **Do not ask the owner mid-audit** unless the answer changes what files must be read. Decide within delegated authority, record the decision in the audit file, and continue.
7. **Keep the requirements in step.** Any change that affects a requirement row updates `docs/REQUIREMENTS.md`, then `python3 scripts/requirements_status.py --update` and `--check`, and `python3 scripts/code_map.py --update`.
8. **Report honestly.** State the exact files read, the exact tests run with counts, and what is still unread. Never describe an unread file as audited.

## Document-to-code linking (required for every doc)

Reading a document is not enough; each document must be linked to the code it describes.

1. For every line that names a requirement ID (`PRD-`, `UC-`, `CAL-`, `MAIL-`, `DSK-`, `BRW-`, `CON-`, `WEB-`, `SRC-`, `HLT-`, `G-`, and so on), confirm the ID exists in `docs/REQUIREMENTS.md` and record the document and row/section.
2. For every line that names a module, function, test file or script path, confirm the path exists (`ls` or `Glob`) and, for a function or class, that the name is defined there (`Grep`). Record a broken link as a defect.
3. For every status claim ("built", "implemented", "tested", "accepted", counts, dates), compare it with the matching `docs/REQUIREMENTS.md` row and with the code. A contradiction is a defect; fix the document or open an item with the evidence.
4. For every "Mac", "macOS", "Mac-only" or "unverified on Mac" statement, apply the 20 Dec 2026 owner rule: the Mac app is dropped, so remove such caveats where they describe in-scope behaviour, or mark the text as a dropped-path record. Owner decisions that remain are recorded as open items, not edited.
5. The link table is written in the audit file: one row per doc with the number of requirement IDs, paths and claims checked, and the result.

## Incremental re-runs (only changed files)

A re-run must not repeat work that is still valid.

1. Each queue row in `docs/AUDIT_2026-12-20.md` records a content hash (`sha256sum`) and the commit it was read at. Compute the hash of every in-scope file now.
2. A file whose hash matches its recorded hash is **unchanged**. Keep its recorded status and do not re-read it. Still re-check its links if a file it links to has changed, because a link can go stale without the doc changing.
3. A file whose hash differs, a new file, or a file whose linked targets changed is **changed**. Re-read it in full and update its row.
4. A deleted file is removed from the queue and the removal is logged.
5. The run log records: files checked, changed, new, deleted, and unchanged-and-skipped. The counts must add up to the queue size.

## Redundancy and gap report (required at the end of every full run)

1. **Redundancy:** list statements that appear in more than one document with different wording or different status, and code paths that duplicate each other. For each, name the canonical location (`docs/REQUIREMENTS.md` for status; the module for behaviour) and the duplicates to remove or point at it.
2. **Gaps:** list requirements with status Built or Partly built that have no test or code path, and code modules with no test or tool import (the code map lists these). For each, record the owner or the next action.
3. **Stale:** list docs that describe a dropped path as current without a banner.

## Consolidated status report (required at the end of every full run)

Report, with exact numbers and the command that produced each:

- REQUIREMENTS counts from `python3 scripts/requirements_status.py --check` (total, Built, Partly built, Not built, Blocked, Dropped, in scope).
- Queue counts from the audit file: source rows read in full, doc rows read in full, rows not started, rows changed on this run.
- Test runs actually executed in this run with pass, fail and skip counts, and the exit code of `requirements_status.py --verify` where it was run.
- Open items count and the owner-decision items, listed by name.
- Gates: `requirements_status.py --check` and `code_map.py --check` exit codes.

Never report a number that was not produced by a command in this run or recorded in the audit file with its date.

## Progress check before any pause

Before ending a turn, answer these in the audit file:

- Which in-scope files are still unread?
- Which files changed since the last run and which of those are re-read?
- Is any of them blocked? If yes, by what, and who can clear it?

If the first list is non-empty and nothing blocks it, keep working.

## Parallel agents

When several agents work on one queue:

- Each agent is given a disjoint set of files. No two agents edit the same file.
- Agents read and report findings with exact `file:line` evidence and proposed fixes. Only the main session writes the audit file, applies fixes and commits, so commits are serial and the audit file has one writer.
- Every agent's report states the files it read in full, with line counts. The main session checks those counts before recording a row as read.
