# Atlas Core

Atlas Core is the owner-controlled local service behind the single Atlas application. It is a modular Python Core with a versioned signed API, Unix-socket transport for the local macOS client, SQLite/SQLCipher stores, source designation and policy gates, durable tasks/evidence, local model runtime adapters and bounded integration services.

This README describes the current repository layout; it is not an acceptance statement. Product intent is in ../docs/genesis/PRD.md and ../docs/genesis/TARGET_ARCHITECTURE.md. Current requirement status is in ../docs/REQUIREMENTS.md; the restart point is ../docs/genesis/HANDOVER.md.

## Main implementation areas

- contracts/: frozen API 1.0 plus additive API 1.1 JSON Schema and OpenAPI contracts.
- src/atlas_core/: Core composition, API/transport, identity/enrolment, policy/designation/access, task pipeline, evidence/coverage, document and Mail indexing, Finance/Health record domains, deterministic calculations, actions/approvals/audit, connectors, devices/sync/relay, browser research boundary, local model runtime, backup/restore and signed updater.
- client/: Python reference client and user-facing status catalogue.
- tests/: unit, integration, fault-injection, privacy, boundary and platform-provider tests. CI (.github/workflows/ci.yml) runs on Ubuntu with synthetic data only; owner-Mac, real Keychain, real Mail, model and network validation are not covered by CI.
- docs/: technical contracts, provider/runtime evidence, acceptance records, developer reports and historical package snapshots.
- bench/ and evals/: synthetic overhead/ingestion measurements and proposed evaluation thresholds. These are not target-Mac model performance results.

## Web and app tasks (UC-061, UC-062): legacy route

The `/do` page ("Web and app tasks") is a legacy route. It is still served for existing users and tests, but it has no entry in the website's sidebar or quick find (`core/tools/atlas_shell.py`). The Spaces screen and the Tasks navigation entry were removed from the website by owner decision (21 Dec 2026; [DECISIONS.md](../docs/genesis/DECISIONS.md)). The page runs a task in the local browser or in one TextEdit or Notes window. Both are off by default. Start the website with `ATLAS_BROWSER_TASKS=1` and, with the Core connected and the Internet switch on, the owner can start a browser task; `ATLAS_DESKTOP_TASKS=1` turns on desktop tasks. Sending a form and every desktop click or type waits for the owner's approval of the exact payload. The plan comes from the installed local model through the Core's owner-only `POST /v1/task-plan`, which returns a plan only after checking it; with no model, or a plan that fails the checks, fixed rules over the owner's form fields are used and the page says so.

## Important current boundaries

- API 1.0 remains frozen/default; API 1.1 is served additively when explicitly negotiated.
- Documents and Mail bodies are supported read paths. Attachment review requires explicit selection and its separate scope; ordinary Mail search does not automatically open attachments. Real Apple Mail store validation remains unverified.
- Finance and Health have separate stores, grants and deterministic summaries. The legacy Finance importer covers supported transactions, budgets, statements, payslips, goals, holdings and archived documents; unmappable rows are not silently carried over. HealthKit is not implemented.
- Public research is a separate API 1.1 operation behind two off-by-default gates. It is not ordinary answer generation and is not a general no-private-egress guarantee.
- Browser reading is off in the production host until its worker confinement is accepted. Native macOS app automation and broad vendor integrations are not implemented.
- The offline maintenance helper supports backup, verification, rehearsal, restore and old export checks. Mac Settings exposes backup policy and verification and checks selected old exports. No complete owner-Mac restore drill is verified.
- Stage 3 is NOT ACCEPTED. Stage 4–8 work is present by owner direction but is not architect-reviewed or accepted. The PR is not release-ready.

## Development and tests

From core/:

```sh
pip install -e "../kit[secure]" -e ".[dev]"
ruff check .
ruff format --check .
mypy src
python -m pytest -q -p no:cacheprovider
```

Run platform-specific checks through the repository CI workflow. Do not claim a test pass without the exact commit, workflow run, job and conclusion. A Linux run does not prove macOS Keychain, TCC, FileVault, owner-Mac or real Mail behaviour.

## Recovery and rollback

The current branch-wide rollback and recovery boundaries are documented in docs/BRANCH_ROLLBACK_AND_RECOVERY.md. The older docs/ROLLBACK.md is a historical Stage 2 package note, not a current recovery procedure.

### Preview a holdings snapshot offline

In Finance, choose an Atlas snapshot JSON file (up to 64 KiB) for a one-time
preview. The owner-only signed Core route returns the dated allocation without
placing holdings in chat history, the index or logs. For a terminal preview,
run `python -m atlas_core.investment_preview < snapshot.json` in the local Core
environment. The preview prints holdings details only to the caller's standard
output. It does not import, store or send holdings, contact a broker, or move money.

The input is Atlas JSON, not a broker export. For example, an invented position
worth €12.34 on 12 December:

```json
{
  "version": 1,
  "priced_on": "2026-12-12",
  "positions": [
    {"position_id": "lot-1", "account_id": "demo", "pie_id": "pie-a", "instrument_id": "FUND-X", "currency": "EUR", "value_minor": 1234}
  ],
  "target_bps": {"FUND-X": 10000}
}
```

Use one valuation date, stable IDs for each position within an account, and the
same instrument ID for equivalent holdings across pies. Exact duplicate positions
are counted once; conflicting duplicates are refused. Targets are optional and
must total 10,000 basis points if provided. A mixed-currency preview returns
currency subtotals but no combined value or percentages. The preview reflects
the supplied date and values, not live prices or performance. The file is never
rewritten; malformed snapshots are refused without echoing their contents.
