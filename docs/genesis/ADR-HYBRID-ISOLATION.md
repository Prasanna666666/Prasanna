# ADR — Owner-approved hybrid isolation for private Atlas (24 Dec 2026)

**Status: accepted design direction, not implemented or independently qualified.** Owner explicitly approved the hybrid privacy architecture, original Docker/Ollama stack removed in Genesis; present Mac worker confinement is not sufficient without actual qualification. No source changes, credentials, real owner Mac access or live external operation authorized by this decision. See [REQUIREMENTS.md](../REQUIREMENTS.md), [purpose and agent contract](PURPOSE_LED_UI_AUDIT.md), [network policy](INTERNET_AND_NETWORK_POLICY.md), [test matrix](ACCEPTANCE_TEST_MATRIX.md).

## Decision and boundary

- Native Mac private Core owns encrypted personal stores, owner grants and durable task/action/receipt state; FileVault is host baseline, app-level encrypted sensitive stores and OS-protected keys remain separate from workers. External original documents/photos remain in authorized storage; no silent copying or migration.
- Native isolated local MLX / qualified inference worker uses selected local model with explicit scoped evidence supplied by Core; no hardcoded agent-per-phrase, no unrestricted file/network or connector credential access. Shared service is independent of page; background and interactive tasks use the same permissioned gateway, foreground priority.
- Internet-facing/untrusted research/browser/parser workers use a separate container/VM or equivalent verified boundary appropriate for platform; private datastore not broadly available to them, no unrestricted access. Typed, narrowly scoped gateway validates approved operation and necessary fields, treats external content as untrusted evidence. Sensitive prompts/files/records stay in private Core; owner-authorized account/action sends only necessary fields. Public official/reputable sources preferred; never conflate reputation with authority. No hidden hosted model/analytics.
- Native clients connect only via designated private authenticated encrypted enrolled-device channel, revoke/stop and actual receipts. Data/model/internal interfaces not public. Normal host startup after login, FileVault/manual unlock and offline limitations explicitly disclosed. No assumption of continuous access while host unavailable.
- Routine low-risk reversible operations governed by owner-selected scope; material/irreversible/external acts require approved exact effect, no silent destruction or broad disclosure. Owner can inspect source/what was searched or sent, stop/pause/revoke, restore where supported. No perfect-security promise.

## Why hybrid

Docker Desktop normally runs Linux containers on Mac; Docker Model Runner itself uses native isolated inference on macOS. Native MLX benefits from Apple Silicon unified memory and GPU access. A separated VM/container for internet-facing work can add a boundary, but container alone is neither encryption nor proof of least privilege. Native private storage and worker isolation must be qualified on the actual target rather than silently abandoning original safeguards. Select an implementable container/VM or genuinely equivalent verified boundary without unapproved paid dependency; document deployment, key/credential custody, Apple runtime permissions, memory/resource load and startup/restore implications. References: [Docker Mac platform](https://docs.docker.com/faqs/platform/), [Docker Model Runner](https://docs.docker.com/ai/model-runner/), [Apple App Sandbox](https://developer.apple.com/documentation/security/app-sandbox), [MLX unified memory](https://ml-explore.github.io/mlx/build/html/usage/unified_memory.html).

## Evidence required

Test normal benign permitted synthetic worker tasks, typed minimal public query plus private local synthesis, actual scopes, state/receipts and recovery; qualify exact target Mac worker boundaries, encrypted store/key access and actual native local model, signed/reliable update and restore, private remote-client enrollment/normal allowed path/revocation. Distinguish fixture evidence from physical platform/application qualification. No adversarial/exploit reproduction or real owner data in reviewer workflow. Design acceptance does not constitute implementation security or release acceptance.


## Current developer evidence and limitations (e8ca1b1, not accepted target qualification)

# Implementation snapshot: hybrid privacy isolation

**Date:** 24 December 2026 · **Status:** decided by the owner (hybrid, [purpose-led audit](PURPOSE_LED_UI_AUDIT.md), "Owner-approved hybrid Mac isolation architecture"; PR #8 comments 8037102059 and 8037161271). Only the first boundary (section 5) is built. **This is not an accepted isolation guarantee.** Stage 3 F-11 stays release-blocking.

Related: [TARGET_ARCHITECTURE.md](TARGET_ARCHITECTURE.md) sections 1, 10 and 20, [INTERNET_AND_NETWORK_POLICY.md](INTERNET_AND_NETWORK_POLICY.md).

## 1. Decision and reasons

- **Private Core and private data: native on the owner's Mac.** Keychain holds the store keys, and Core is the only component that opens stores.
- **Model inference: native MLX in its own worker process.** Apple unified memory and Metal are not available to an ordinary Linux container, so containing the model in Docker would lose the runtime the product is built around.
- **Network-facing and untrusted-content workers (browser, research fetch, parsers): a second boundary** with no view of private stores or credentials. The target is a container or VM, or an equivalently verified OS sandbox. Until one is built and qualified, they are separate processes with the limits in section 5.
- **Not chosen: everything in Docker.** On macOS, containers run in a Linux VM. That gives no Keychain or Metal, and it neither encrypts private data nor by itself proves isolation. No paid product is required.
- **Trade-off:** a VM or container for the workers adds memory, start-up time, an image to update and a second thing that can fail. A native sandbox profile costs less but has not been verified least-privilege on any Mac.

## 2. Data, access and keys

| Data | Where it lives | Who may access it | Keys |
|---|---|---|---|
| Tasks, designation, document and mail indexes, memory, owner edits, Finance and Health records, photo metadata | Core data folder, SQLCipher-encrypted stores | Core only | Keychain on macOS; the photo and draft keys are derived from stored keys |
| Owner's original files and Apple Mail | Where the owner keeps them | Core reads; the document parser gets bytes only, never a path | OS permissions; FileVault |
| Core identity key, device list, web host list | Core data folder, mode 0600 | Core only | File permissions only |
| Connector and sign-in secrets | Keychain (connectors); encrypted session passes (sites) | Core; the browser worker receives the session state of the one signed-in site it is driving | Keychain |
| Model weights, prompt, answer | Model folder; model worker memory | Model worker: the prompt it is given and the staged model folder | Signed model manifest |
| Public page and feed bytes | Memory, during one request | Egress gateway (Core), then the parser worker | None |

Hosts without Keychain (Linux development, synthetic data) take the database key from `ATLAS_DB_KEY_FILE` or `ATLAS_DB_KEY`; an unkeyed store there is not encrypted. The production Core factory refuses to build outside macOS.

## 3. Component access and network exposure

| Component | Private stores | Network | Listens on |
|---|---|---|---|
| Core | Yes (sole owner) | Outbound only through the egress gateway, connector transport and pairing/relay paths | A private Unix socket; device access as in the remote-access design |
| Local website | No direct store contract; calls Core | None of its own intended | 127.0.0.1 only |
| Model worker | None | Denied (Linux seccomp; macOS profile refused until verified, so the worker does not start there) | Pipe |
| Document parser | None intended; bytes in, checked result out | Denied on Linux; refused on macOS until verified | Pipe |
| Public-content parser | None intended (section 5) | Denied on Linux; **not denied on macOS** | Pipe |
| Browser worker | None intended; scrubbed environment, empty temporary home | Yes, restricted by the browser engine's host list and pinned addresses, not by the OS | Pipe |
| Public fetch (`IsolatedTransport`) | None; on Linux no file outside the interpreter and package folders (Landlock) | Public HTTPS to the address the Core checked; the Core allows the send after the connection | Pipe |

## 4. Failure and recovery

- A parser that crashes, times out, exceeds its limits or replies outside the typed shape: the request is refused (`parser_unavailable` for a page, an internal error for a feed). Core never parses that content itself as a fallback. Nothing is stored, so the owner retries.
- Linux worker without a working seccomp filter: it exits before reading content, or Core rejects its reply.
- Model or document worker that cannot be confined: it is not started; source access and search stay available.
- Core stop, restart or lost Keychain access: Core does not open stores without keys. Backup, key restore and device re-pairing follow the existing Stage 4 procedures; the parser holds no state to restore.
- A container or VM that will not start (when built): web and untrusted parsing become unavailable and are reported as such. It must not fall back to unconfined execution.

## 5. First boundary built: the public-content parser

`core/src/atlas_core/public_parser.py`. Public HTML (text, publication time, form outline) and RSS/Atom feeds, fetched or imported from a file the owner chose, are parsed in a fresh process for each item.

- Environment: `PYTHONPATH` (the package and `defusedxml` only), `PYTHONNOUSERSITE`, `PYTHONDONTWRITEBYTECODE`. Working folder `/`, no inherited descriptors, no shell.
- Channel: one fixed JSON header and the bytes in; one JSON reply out, size-bounded and checked field by field.
- Linux: the worker denies itself all sockets and every file outside the interpreter and package folders (Landlock), and caps memory, CPU, file writes and core dumps before reading.
- Tests: `core/tests/test_public_parser.py` (run on Linux).

## 5A. Second boundary built (26 December 2026, PRD-4-17)

Equivalent verified boundary chosen: the operating system's own kernel sandbox (Linux: Landlock and seccomp), not a container or VM (DECISIONS.md, 26 December 2026). Each worker confines itself before it reads any request or untrusted byte; a failure ends it without a reply and the Core never does the work itself instead.

| Worker | Files readable | Writable | Network |
|---|---|---|---|
| Public fetch (`fetch_worker.py`, new: the fetch no longer runs inside Core) | interpreter, system libraries and certificates, this package | nothing | TCP connect to port 443 only, no listen (Landlock ABI 4), IPv4/IPv6 sockets only (no local socket to Core) |
| Public-content parser | interpreter, system data, this package and `defusedxml` | nothing | none |
| Document parser | interpreter, system data, this package and its parsing libraries | nothing | none |
| Browser worker | interpreter, system data, this package, Playwright and the browser install | its own temporary home and shared memory | not restricted by the OS; engine host list and pinned addresses |
| Model worker | interpreter, system data, the staged model | nothing | none |

The fetch request is typed: one URL, the address Core resolved and checked, a byte limit and a time limit. Core re-checks permission between connection and send. Tests: `core/tests/test_worker_boundaries.py` (run on Linux, with a local TLS server standing in for the public site).

This supersedes the Linux statements in sections 3 and 5 that file reads are unconfined and that the public fetch runs inside Core.

**macOS:** `sandbox.mac_worker_candidate_profile` is a deny-by-default candidate for the fetch and parser workers. It is not launched by default and is not qualified; `test_worker_boundaries.py` holds its Mac qualification test, skipped elsewhere. The browser worker has no macOS candidate yet: a Chromium profile has to be written against a real Mac run.

## 6. Not isolated, not verified

- **File reads.** On Linux the model, public parser, document, public fetch and browser workers apply a Landlock allow-list and cannot read the Core's stores or keys (26 Dec 2026). On macOS no worker has a verified file boundary: code execution in one of them could read any file that user can read.
- **No container or VM exists yet.**
- **macOS:** the public-content parser is only a separate process with a scrubbed environment: no network denial and no file restriction. This keeps public reading working and is no weaker than the in-Core parsing it replaces. The model and document workers remain refused until a least-privilege profile is verified on a Mac. Nothing here has been run on the owner's Mac.
- **Still inside Core:** redirect handling, decoding of JSON and plain text from web and connector providers, mail parsing, and the other parsers not listed in section 5.
- **Browser worker:** Chromium's own sandbox and the engine's host checks are relied on; on Linux Atlas adds only a file boundary (section 5A), no network boundary, and it can be started with `no_sandbox`.
- **Output is still untrusted.** A compromised parser can return false text within the typed shape. It gains no authority, but the text may be wrong.
- No adversarial testing or independent review of this boundary has been done.

## 7. Next steps

1. Linux filesystem confinement and the isolated public fetch are built (section 5A; done 26 December 2026). Filesystem confinement on macOS is still open for every worker.
2. macOS: run and complete the deny-by-default candidates on the target Mac (or use a VM); write one for the browser worker.
3. Qualify on the target Mac with synthetic data: keys, worker profiles, failure and recovery.
