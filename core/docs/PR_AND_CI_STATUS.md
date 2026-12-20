# PR and hosted CI status

Source: the GitHub API, read on 20 Dec 2026. Each row is for the commit named; a later commit has its own checks.

**Pull request #8** (`genesis-stage2-foundation`, draft, open, not merged): 907 changed files, 238 review comments, latest head `2206ca7c`.
Stays draft and unmerged (CLAUDE.md).

**Hosted checks on `356383b5`** (the commit before the last lint and bridge fixes): 18 checks. Results at the time of reading:
- `web`: passed.
- `kit`: failed (copied function bodies across the three bridges; fixed in `5e62c3b4`).
- `core (3.11)`: failed (lint, ruff 0.15.6: an unused `noqa` and a justification for `subprocess`; fixed in `97ceb38c`).
- 15 checks were still running or queued (`core (3.13)`, `check (3.11)`, `check (3.13)`, `library`, `security`, `images`, `atlas`, `core-failure-paths`, and the Mac jobs `macos`, `macos-mlx`, `mac-ui`, `app`, `ios`, `startup`). Hosted Mac jobs are not gates (CLAUDE.md, 20 Dec).

**Hosted checks on `2206ca7c`:** not started when read.

**Local full core suite:** a new run was started on the current commit; its result will be recorded here when it finishes. The last complete local run before these fixes: 4,120 passed, 3 failed, 20 skipped.
