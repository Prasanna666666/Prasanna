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


### Follow-up findings and fixes (28 Dec 2026, later pass)

- Hosted Native apps run `52360005105` (head `6ba770c9`) reached a Mac build failure because `build_website_app.sh` was invoked directly but is not executable in Git. Fixed in `bbcbdbd0`: the workflow invokes it explicitly with `/bin/sh`. The replacement Native apps run `52364964812` and latest run `52365292818` are queued; no success is claimed yet.
- Hosted CI run `52364965089` (head `bbcbdbd0`) confirms lint, formatting, mypy, security, and core-failure-path checks passed. The Kit documentation gate still fails: 300 tracked source/test/script hashes are absent from the dated audit record, plus two Vulture findings for `quick_find` parameters in `core/tools/atlas_shell.py`. The shell functions now use the option: the root element records its state and the places dialog is omitted when disabled (commit `b2aecd9a`). The hash register remains an open repository-wide audit task; the test suite is skipped when this gate fails.
- The latest website launcher source (head `815959ff`) adds an explicit Foundation import and bounds each readiness request to two seconds; only HTTP responses below 400 count as ready.
- Latest hosted runs for `815959ff`: CI `52365292633` and Native apps `52365292818`; both queued when recorded. The M6 runtime check remains owner-device-only.


## Follow-up closure pass — 28 Dec 2026

- Fixed `CoreSupervisor.ensureRunning()`: it now attempts to install or refresh the per-user LaunchAgent before returning success for an already-answering Core socket. This closes the first-launch/login-start edge case where a manually started Core could be adopted without installing the login agent. Commit: `8ca331b1a9e3d2679e084988440de1e7fa171302`. Hosted macOS compilation is pending; no runtime claim is made.
- Rechecked CI run `52365292633`: security and core-failure-paths passed; Kit failed only at the audit hash check (300 tracked in-scope files have no current SHA-256 entry). Ruff, format, and mypy passed. Both Core Python matrix jobs were still running at the check time.
- CI run `52365215994` has the same 300-hash gate failure; security and core-failure-paths passed, Core matrix jobs still running at the check time.
- Native Apps run `52365292818` remains queued across its six macOS jobs. The CoreSupervisor fix should trigger a new Native Apps run.
- Hash remediation remains open. Do not copy stale hashes forward, mark unreviewed files as line-by-line reviewed, or weaken the gate. The correct closure is a reproducible current-hash snapshot plus a separate statement of review coverage.
- The M6 Mac runtime test remains owner-device-only and has not been performed. PR #8 remains untouched; this work stays on `ui4-website-app`.


### Correction to the 28 Dec follow-up review

- The proposed CoreSupervisor change in commit `8ca331b1a9e3d2679e084988440de1e7fa171302` was reverted in `ec2924668bccc6ab444d1f14471ab6acf39ac032` after inspecting `AtlasMacApp.swift` and the supervisor call path. The early socket return is intentional: the app connects to an already-running Core and only starts/loads the LaunchAgent when the socket is unavailable. Loading a KeepAlive LaunchAgent while a manually/website-started Core already owns the socket risks a duplicate Core and restart churn. No CoreSupervisor defect is claimed from this review.
- The 28 Dec hash-gate findings and the pending CI/M6 validations remain unchanged. The earlier note claiming the CoreSupervisor issue was fixed is superseded by this correction.
