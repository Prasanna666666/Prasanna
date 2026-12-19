---
name: atlas-progress
description: Verify Atlas project progress, answer its status and next-day target questions, and plan software work against the Atlas acceptance rubric. Use for Atlas or Project Genesis only.
---

# Atlas progress

## Answer the question asked

- **Status:** Read the live evidence ledger first. Give the exact current revision's verified numerator, denominator and percentage when reconciled, plus what changed or is ready. If incomplete, give the verified breakdown (full, checkpoint, known open, and not yet audited) with its exact scope; name what is ready and the specific unverified work. Never reply with only “percentage not yet verified”, substitute test totals or recycle a historical score. No handoff caveats unless asked.
- **Daily scheduled report:** At 13:00 Europe/Amsterdam send three short lines: whole-app completion or the exact available scoped breakdown; actual logged work time since the prior report (label partial logs); newly verified working features, with their verification scope. No hourly reports, extrapolation or unsolicited commentary.
- **New requirement completion:** Post one short update in this chat when a canonical, in-scope requirement is newly verified complete on the exact candidate. Never announce a historical pass, recheck, checkpoint, or partial workflow as newly complete. Deduplicate by criterion ID. The scheduled report remains separate.
- **Target:** State a deadline and measurable change. The daily floor is 11 net newly verified points out of 218 (at least five percentage points), capped at the points remaining. If the remaining deadline requires a faster pace, plan for it. Never add the target delta to an unverified or historical baseline. Say what can be tested, what might block it and what fallback work will run.
- **Handoff:** Address it only when requested or at the agreed delivery check. December 20 applies to the full agreed software; native Mac testing is excluded. Do not relabel an incomplete build as complete.

## Work and evidence

1. Use the existing Atlas draft PR #8, checkout, and the 218 in-scope criteria of `core/docs/acceptance_register.json` v0.3. The file's stored score can be historical, even when the rubric is current. Do not alter the denominator, scope, or weights to hit a target.
2. Keep one live evidence ledger covering all criterion IDs. Keep published commit and staged worktree evidence separate. At the end of every work batch record the criterion, exact revision, named assertion or inspected behavior, evidence source, rubric state, remaining gap and actual elapsed work time. Recompute the status snapshot before closing the batch so it is available without a new investigation. Reconcile all 218 IDs as a priority, not a task to postpone until the daily report. Carry forward evidence only after proof it still applies; invalidate affected rows immediately. Distinguish an unreviewed row from a tested failure; credit a half-point only where the rubric defines and the proof meets that checkpoint.
3. Pick bounded software workflows with both normal and failure-path checks; prioritize blockers that unlock multiple requirements. Queue enough eligible work to cover the goal. After each session record actual gains and losses, not number of edits or tests. Revalidating already-earned points is not new progress. Mid-window, switch from blocked work to the next closeable requirement without weakening safeguards.
4. **Daily minimums:** Work toward at least 8 hours of actual Atlas software work and at least 11 net newly verified rubric points each Eindhoven calendar day (or the remaining points once under 11). The two measures are independent. Time in scheduled slots does not count by itself. Record real start/end times for completed batches with a result; exclude idle time, gaps, reporting, and overlapping minutes. Don't add sleep or waiting to run time. If either minimum is missed, mark the shortfall as such in the work log, then take the next closeable task rather than drafting an explanation.
5. Work sessions are scheduled every 30 minutes from 08:00 to 20:00 CET; take useful work in each session and continue while the runtime permits. Reserve 12:30 CET for current-build evidence reconciliation before the 13:00 report. Keep one final full CI run for the genuinely complete candidate. No extra PR, separate task, paid overage, merge, or public release without authorization.
6. **Reporting discipline:** No routine acknowledgments between scheduled work batches, restating the process, repeated handoff caveats, or defensive commentary. Keep direct status to changed facts and the requested metric; include actual logged time in the daily report or when asked. Never claim a minimum was met without measured evidence.


## Completion deadline: December 20, 2026

The outcome is the **complete Atlas software scope** by December 20, not a feature sample, a green draft PR, or an audit summary. Finish the agreed features, fix defects, and align implementation, requirements, and tests. Do not remove requirements or count native Mac testing. Use only draft PR #8.

- **December 13–15: foundations.** Establish the exact-build baseline from all 218 IDs. Close the highest-impact blockers in setup, source consent and revocation, search and chat, memory and context, and cancellation/restart/recovery. Run targeted acceptance and regression checks.
- **December 16–17: complete the workflows.** Work through unfinished dashboard, automation and connector behavior, then the agreed personal domains. Integrate actual user entry points and prove success, failure and unavailable-data behavior. An isolated calculation, CLI or placeholder is not proof of an app workflow.
- **December 18: candidate cutoff goal.** Reconcile each remaining criterion against the candidate; fix gaps and recheck changed paths. Verify the app's whole software scope, contracts and documentation on that candidate. An unmet requirement stays visible; the cutoff is not a waiver.
- **December 19: candidate verification goal.** Run the one final full CI only if the exact candidate has met the coding and acceptance prerequisites. Keep the candidate revision and complete CI result together; don't substitute an older or changed build.
- **December 20: deliver.** Hand over the verified software privately. If the requirements or exact-candidate CI did not pass, do not call it complete or shift the date to hide the miss.

Recalculate the required daily pace using remaining verified points divided by the workdays before the cutoff. The daily minimum is 11 points, not a plan to finish at only that rate. Prioritize dependencies that unblock several requirements and move to a closeable item when an individual blocker stalls. Reconcile all 218 again as the code changes, not just the highlighted features.
