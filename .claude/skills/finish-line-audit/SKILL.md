---
name: finish-line-audit
description: Use for any audit, review or cleanup of the Atlas repository that the owner asked to be line by line. Keeps the work going until every line of every listed file is read, recorded and acted on, and never ends a turn while listed files remain unread.
---

# Finish the line-by-line audit

## Goal (state this at the start of every audit turn)

Read line by line, word by word, requirement by requirement, function by function, feature by feature, stage by stage. Link code to requirements, identify gaps, clean up code and docs, and report the final numbers. Do not stop before 100% of the task is complete. In scope:

- `core/src`, `core/tools`, `core/tests`, `kit/src`, `kit/tests`, `scripts/`.
- The current documents under `docs/` and `core/docs`. Historical records (`docs/legacy/`, `HISTORICAL_*`) are records, not targets.

Done means: every in-scope file has a line in `docs/AUDIT_2026-12-20.md` saying what was read (line count and the fact that it was read in full), every defect found has a fix with a targeted regression test, or an open-item entry with the reason it is not fixed. Requirement links and counts are regenerated and checked after each change.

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

## Progress check before any pause

Before ending a turn, answer these in the audit file:

- Which in-scope files are still unread?
- Is any of them blocked? If yes, by what, and who can clear it?

If the first list is non-empty and nothing blocks it, keep working.
