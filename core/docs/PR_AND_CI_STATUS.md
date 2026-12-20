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

**Hosted checks on `f78cd036`** (PR head at 20 Dec 2026, read after the push): `web` passed; the other 18 checks were still running or queued when read, including `core (3.11)`, `core (3.13)`, `kit`, `library`, `check`, `security`, `images`, `atlas`, `core-failure-paths`, `startup`, `app`, `ios`, `mac-ui`, `macos` and `macos-mlx`. Mac jobs are not gates (CLAUDE.md, 20 Dec). Results will be recorded here when they finish. No pass is claimed beyond `web`.

**Local full core suite:** a run started earlier on an older tree was at about 50% with no failures when last read. It is not exact-head evidence for `f78cd036` or later.

**Internet-binding guard:** `tests/test_devices.py` now has a narrow, checked exception for the three token-protected loopback bridges (`local_files_bridge`, `desktop_bridge`, `mail_bridge`). Each must bind only `127.0.0.1` on a port the Core chooses, with no hard-coded port, no `0.0.0.0`, no `AF_INET6`, no `connect`, and no `create_server`. The guard's other checks are unchanged. `tests/test_devices.py` passes locally: 11 passed.

**Local full core suite:** a run started earlier on a previous tree was still running when this was written; its result is not recorded here yet. The last complete recorded local run is in `core/docs/FULL_SUITE_LAST.txt` (4,041 passed, 1 failed on a stale tracker that has since been regenerated, 20 skipped). A new full run on the current commit will be recorded when it finishes; no pass is claimed for it until then.
