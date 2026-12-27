# Test plan, commands and expected outputs — historical Linux test snapshot

**Snapshot note (2026-11-25):** This file records an earlier Linux-only test environment and run. It is not the current repository-wide CI inventory: hosted macOS Swift/Core/Keychain/sandbox/MLX jobs and the app build/launch job were added later. The Mac app is dropped (20 Dec 2026). For the historical macOS record see `MACOS_PROVIDERS.md`; current status is in `STAGE3_ACCEPTANCE.md` and live PR workflow results. The tests described here still use synthetic data unless explicitly stated otherwise.

All data is synthetic (invented sentinels in `tests/conftest.py`); no test needs real owner data or network access. Environment of the recorded run: Python 3.13.18 in a Linux container, pytest 9.2.0, ruff 0.17.5, mypy 2.4.1, sqlcipher3-binary 0.6.0, jsonschema 4.26.0, openapi-spec-validator 0.9.0. NOT run: any Swift/Xcode build, anything on a Mac, anything against a real model or real mail/documents.

## Commands (from `core/`)
| What | Command | Expected |
|---|---|---|
| Install | `pip install -e "../kit[secure]" -e ".[dev]"` | no error |
| Lint / format / types | `ruff check . && ruff format --check . && mypy src` | `All checks passed!`, files already formatted, `Success: no issues found` |
| All tests | `python -m pytest -q -p no:cacheprovider` | a pass with no failures; count is per run (3631 collected in core, 20 Dec 2026) |
| One criterion | `python -m pytest -q -k "policy"` etc. | per file |
| Overhead benchmark | `python bench/overhead.py --runs 300 --json` | JSON report (see BENCHMARK.md) |
| Legacy suites unaffected | `cd ../kit && python -m pytest -q` (and `library`, `finance`, `atlas`, `images`) | same counts as before this branch (165, 299, 701, 111, 100) |

## Fixtures
Documents (two pages, a Dutch+Japanese text), a mail (headers/body parts), an attachment, a Finance record and a Health record, each carrying a unique sentinel string; a stub retriever (returns the first passages of the asked source type; can misbehave), a stub model (answers from the first passage; modes: `unavailable`, `bad_quote`, `stale`, `not_retrieved`, `extra_figure`, `no_citation`, `dates`), a controllable clock, an in-memory grant source.

## WP3.2 document index
`tests/test_documents.py` (55 tests, synthetic files in a temp folder): extraction and exact locators, explicit unsupported/corrupt/oversized/link outcomes, newest-first and coverage truthfulness, a six-boundary crash matrix (`DocumentIndex.hook`: `scan:begin`, `scan:mid`, `doc:before`, `doc:extracted`, `doc:mid_commit`, `doc:after_commit`) that must converge to the clean-run index, idempotency, cancellation, disk pressure, slicing, changed/deleted sources, purge, encryption at rest, and the end-to-end path through the unchanged gate. Design and limits: `WP3_2_DOCUMENTS.md`.

## G-O19 designation and access gate
`tests/test_designation.py` (109 tests, synthetic, a deterministic fake OS-permission provider and a fake rollback anchor): default deny on a fresh install and after a restart, Documents-only / Mail-only / neither / declined choices, designable types, single-use request ids, OS evidence (absent, denied, stale, future-dated, wrong type, provider failure, loss after grant), withdrawal, expiry, revoke and regrant identity, purge failure and retry, crash atomicity (`DesignationStore.hook`), fifteen tamper/downgrade cases, whole-database snapshot restores and two-phase anchor failures (prepare refused, finish refused, process death before/after the commit, restore against an unfinished withdrawal or enable) that must withhold every grant or complete a recorded restriction, audited OS-observation and purge-completion events (snapshot restore, tampering, forged but correctly hashed events, purge died or unrecorded), one-transaction withdrawal crash points, open-counting boundary tests (consent withdrawn or OS permission lost at `doc:before`, between path components, before the file open), a no-folder-byte-touched matrix over consent x OS state, and withdrawal during a task at the search, model and between-document boundaries. Design and limits: `G_O19_DESIGNATION.md`.

## WP3.3 mail index (synthetic)
`tests/test_mail.py` (98 tests, synthetic messages, `InMemoryMailbox`, the fake OS provider and fake anchor): stored-field headers vs body with exact `message_part` locators, forged sender/date in a body, malformed/smuggled/oversized/mismatched records, a leaky adapter and zero attachment access, changed/deleted messages, default deny and independent grants over the real `SourceAccess`, OS evidence faults, revocation at `scan:begin`/`msg:before`/between pages/mid-listing (a blocking adapter)/between a read and its write/search/model, paged and bounded listing with newest-first admission and no early stop (over the cap, out of date order, a sorted prefix ending at a page boundary then a newer message on the next page, the same inside the last page, beyond the work bound, oversized pages), malformed listing identities/entries/pages (None, integer, float, bytes, list, unsupported object, mistyped fields, wrong page shapes, an exploding adapter, endless empty pages, duplicates), hostile instructions end to end, a six-boundary crash matrix, idempotency, cancellation, slices, redaction and encryption at rest. Design and limits: `WP3_3_MAIL.md`.

## Stage 3 additions (WP3.4 to WP3.7)
`test_models.py` (signed manifest, import/load verification), `test_intelligence.py` (routing, fallback, one resident model, scheduler, degradation order), `test_mlx_runtime.py` (adapter against a FAKE library), `test_api_v11.py` (1.1 serving, signed version, coverage), `test_exact.py`, `test_isolated.py` (the model worker cannot open a network socket), `test_enrolment.py` (first-run owner enrolment), `test_macos.py` (Keychain items and anchor, folder-permission probe, Apple Mail reader, host assembly), `test_launcher.py` (a real child-process Core, the private one-time code hand-off, launch to enrol to consent), `test_app.py` (a whole Core built by the composition root, on the socket), `test_search_index.py` (term-index equivalence with ranking everything), `test_retention.py` (scrub, purge, concurrency), `test_evals.py` (set locked by hash; `python evals/harness.py`), `test_client.py` (end to end over the real socket with `client/atlas_client.py`), `test_reliability.py` (crash matrix over the real stack, disk pressure, load, hostile input, redaction), `test_stage3_acceptance.py` (traceability). Benchmarks: `python bench/ingest.py --json` (synthetic, developer-machine, labelled). Design notes: `WP3_5_CLIENT.md`, `WP3_6_RELIABILITY.md`, `STAGE3_ACCEPTANCE.md`, `STAGE3_HANDOVER.md`.

## Fault injection
`FaultInjector` crashes the pipeline the first time it passes a named boundary: `before|mid|after` x `retrieved|drafted|verified`, plus `before:final` (10 boundaries). After each crash the test builds a new service on the same encrypted store (a restart), runs `recover()` and expects one completed task, one answer, at most one repeated step. Retry budget 0 -> `failed/needs_attention`; a task stuck before it was queued -> `needs_attention`.

## Redaction (sentinel scan)
Everything the Core can write (event sink, Python logging at DEBUG, stdout, stderr) is captured in success, each failure mode, denied, cancelled, expired, hostile-retriever, crash-and-retry and 500 paths; none of nine sentinels (question, passage, subject, address, file name, attachment, Finance, Health, secret key) may appear, and every event line must use only SafeEvent keys.

## Criteria to tests
See `TRACEABILITY.md` (checked by a test).
