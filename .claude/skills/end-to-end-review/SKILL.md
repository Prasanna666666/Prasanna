---
name: end-to-end-review
description: Review Atlas independently at an exact revision, from requirements and implementation to the running product, and finish with one evidence-backed PR verdict and handoff.
---

# Atlas end-to-end review

## Strict completion rule

Review every in-scope file line by line, every requirement against its exact
wording and evidence, and every feature through its available entry points.
Record the reviewed lines, requirement disposition and feature behavior in
the ledger. Continue until the entire requested review is complete. If an
external dependency blocks a specific check, record the blocker and complete
all independent work. Never count an inventory or another reviewer's audit
as an independent reread.

## Set the review scope

1. Pin the PR head, base and product surface. Read the current handover, owner decisions, requirements, delivery gates and first-run instructions. Keep historical release statements tied to their revisions.
2. Record the review boundary before starting. Include active source, tests, tools, configuration and documentation. Identify generated, binary, historical and dropped content in the inventory.
3. Keep the candidate unchanged during independent review. Assign verified defects to the implementer in the consolidated handoff.

## Review every item in scope

1. Create a file ledger with the path, line count, content hash, reviewed line ranges, evidence and disposition. Read active files line by line. On incremental reviews, carry forward this reviewer's own previous review only when its hash and relevant dependencies match. Label inherited evidence and actually unread ranges.
2. Create a requirement ledger with one row per requirement. Check the exact wording, implementation entry point, cited tests, user-visible behavior and remaining proof. Code or fixture coverage alone earns no credit for a missing product entry point. Keep implementation, execution, review and release approval distinct.
3. Read active product docs word by word. Check links, commands, labels, scope, counts and completion claims against the implementation. Record contradictions with exact references.
4. Start from the documented setup on the exact candidate. With synthetic data, exercise each applicable gesture and workflow through its normal entry point. Include keyboard and pointer navigation, empty and populated states, permission refusal, cancellation, failure, recovery and restart. For each gesture record the expected and observed behavior, platform and whether the path used a fixture, a real local service or a live integration.
5. Run exact-head checks and record the command, environment, counts, skips and exit status. Verify hosted job status independently. Leave blocked or unexecuted checks visible with the prerequisite that would resolve them.

## Close in one pass

1. Post one structured PR review with the exact revision, scope and verdict. Rank findings by user impact. For each finding cite a path and line, affected requirements, observed behavior and the smallest acceptance check for a fix.
2. Rate the current product separately for usefulness, capability and readiness. Explain what it does well, what users cannot yet accomplish and which evidence supports the rating.
3. Send one explicit handoff to the implementer when requested. Ask for one response with the fix SHA, focused regressions and any remaining blockers. Reserve follow-up for changed lines and the agreed acceptance checks.
4. Before closing, check the ledgers for unread lines, requirements without dispositions, untested gestures and unsupported claims. State any concrete blockers and do not claim independent coverage beyond the recorded evidence.
