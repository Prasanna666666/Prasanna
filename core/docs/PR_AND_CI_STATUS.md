# PR and hosted CI status

> **Superseded snapshot (21 Dec 2026):** this file is a dated record of hosted CI and PR state read on 20 Dec 2026. It is not current. Counts come from `docs/REQUIREMENTS.md` (`python3 scripts/requirements_status.py`); PR and CI state comes from the live PR and the workflow run list, not from this file.

Source: the GitHub API, read on 20 Dec 2026. Each row is for the commit named; a later commit has its own checks.

**Pull request #8** (`genesis-stage2-foundation`, draft, open, not merged): 907 changed files, 238 review comments, head `2206ca7c` at the 2026-11 read. The live head is whatever `gh api repos/Prasanna666666/Prasanna/pulls/8` returns; it was `43f026f3` when the 20 Dec 2026 audit read it.
Stays draft and unmerged (CLAUDE.md).

**Hosted checks on `356383b5`** (the commit before the last lint and bridge fixes): 18 checks. Results at the time of reading:
- `web`: passed.
- `kit`: failed (copied function bodies across the three bridges; fixed in `5e62c3b4`).
- `core (3.11)`: failed (lint, ruff 0.15.6: an unused `noqa` and a justification for `subprocess`; fixed in `97ceb38c`).
- 15 checks were still running or queued (`core (3.13)`, `check (3.11)`, `check (3.13)`, `library`, `security`, `images`, `atlas`, `core-failure-paths`, and the Mac jobs `macos`, `macos-mlx`, `mac-ui`, `app`, `ios`, `startup`). Hosted Mac jobs are not gates (CLAUDE.md, 20 Dec).

**Hosted checks on `2206ca7c`:** not started when read.

**Hosted checks on `19877426`** (PR #8 head `198774265`, read 20 Dec 2026 right after the push): all 18 checks pending when read. This commit fixes the mypy errors that failed `core (3.11)` on `f78cd036`. No pass is claimed for it yet.

**Hosted checks on `f78cd036`** (PR head at 20 Dec 2026, read after the push): `web` passed; the other 18 checks were still running or queued when read, including `core (3.11)`, `core (3.13)`, `kit`, `library`, `check`, `security`, `images`, `atlas`, `core-failure-paths`, `startup`, `app`, `ios`, `mac-ui`, `macos` and `macos-mlx`. Mac jobs are not gates (CLAUDE.md, 20 Dec). Results will be recorded here when they finish. No pass is claimed beyond `web`.

**Local full core suite:** run on tree `f78cd036`: 4,122 passed, 1 failed (the device guard, since fixed in `0bb1ca9a`), 20 skipped. It is not exact-head evidence for `19877426`.

**Failures on `f78cd036`:** `core (3.11)` failed on 12 mypy errors in new mail, browser, site-session and loopback bridge code (fixed in `19877426`, where mypy passes on 158 files). `security` also failed; its cause is not yet identified from the logs, so it is open.

**Internet-binding guard:** `tests/test_devices.py` now has a narrow, checked exception for the three token-protected loopback bridges (`local_files_bridge`, `desktop_bridge`, `mail_bridge`). Each must bind only `127.0.0.1` on a port the Core chooses, with no hard-coded port, no `0.0.0.0`, no `AF_INET6`, no `connect`, and no `create_server`. The guard's other checks are unchanged. `tests/test_devices.py` passes locally: 11 passed.



## Website launcher follow-up (28 Dec 2026)

This entry records the separate `ui4-website-app` branch; it does not change or claim a result for PR #8.

- Branch head: `6ba770c9ee6f0a6f1626d530933315e73c8ca3b6`.
- Changes include the separate no-Terminal Website app, installer integration, website setup guide, CI build/artifact step, corrected process-tree parsing, and a readiness probe before enabling **Open Website**.
- Mac installer step labels now consistently read 1 of 10 through 10 of 10.
- Source review confirms the existing website launcher passes `--open`, so it opens the browser after the local server starts; the native wrapper waits for an HTTP response before enabling its manual Open button.
- Latest hosted runs for this head: CI `52360005094` and Native apps `52360005105`. Both were queued at the time of this record. No compilation or test pass is claimed until these runs complete.
- Runtime verification on the owner's M6 Mac remains outstanding; it cannot be performed by hosted CI.
