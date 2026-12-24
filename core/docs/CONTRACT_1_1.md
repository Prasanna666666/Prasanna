# API 1.1: contract documentation (WP3.1 specification; WP3.4 implementation)

**Status:** specified and contract-tested in WP3.1; **implemented and served additively since WP3.4** (additively, per request): the Core advertises `1.0` and `1.1`, applies 1.1 only to a request that asks for exactly `1.1` and signs it (six-field message), echoes the version, serves coverage and the model descriptor in the answer, and serves `/v1/consent`, `/v1/consent/{grant_id}` (an enrolled OWNER client only; the signed request's nonce is the single-use request id) and `/v1/index/status`. 1.0 behaviour and files are unchanged. `newest_indexed` is always null (not tracked). The text below was written when the contract was specification-only; where it says "not served" it is historical. Approved scope: PR #8 comments 7051135695, 7051242604, 7051300100, 7051339291; proposal `STAGE3_WP3_1_PROPOSAL.md` (v4).



**Structured content maps (explicit exception, not evidence text):** API 1.1 deliberately permits JSON maps at `ActionRequest.payload`, `ActionOutcome.result`, `ActionOutcome.exact_payload`, `SyncRequest.ops[].payload` and `RecordList.records[].fields`. These are explicitly marked `additionalProperties: true` and allowlisted by `tests/test_contracts_v11.py`, with authority described on each schema. Action request/outcome maps are owner-client-only; sync payloads are accepted from the signed enrolled client for that sync request and remain subject to operation/domain policy; record fields are returned only to the owner or an enrolled paired member for fixed readable domains. All are untrusted structured content, not model evidence, and are never written to logs or audit records. Action audit records contain hashes only. The two separately modeled response text fields are `PassageText.text` and `ResearchResult.text`; do not mistake that list for every permitted content-bearing value.
## Files
| File | Role |
|---|---|
| `contracts/atlas-contracts.schema.json`, `contracts/openapi.yaml` | **API 1.0, frozen.** Byte-identical to the accepted baseline; their SHA-256 values are pinned in `tests/test_contracts_frozen.py`. |
| `contracts/atlas-contracts.1.1.delta.schema.json` | The 1.1 **source**: `x-overrides` (1.0 definitions it replaces), `x-additions` (new definitions) and their `$defs`. |
| `contracts/atlas-contracts.1.1.schema.json` | The 1.1 document: **generated** by `contracts.build_1_1(1.0 document, delta)` and committed so that OpenAPI references resolve; a test requires it to equal a fresh merge. Never edit it by hand. It keeps the 1.0 root metadata (including `$id`) as required, so it is distinguished by its file name. |
| `contracts/openapi-1.1.yaml` | The 1.1 OpenAPI document. |

## Version negotiation
- Request header `X-Atlas-Api-Version`. **Absent means 1.0.** `1.0` selects 1.0. `1.1` selects 1.1 only when `GET /v1/version` advertises it. Any other value (another version, empty, repeated, non-text) is refused with `unsupported_version`; nothing is guessed (`contracts.negotiate`, tested).
- **Echo.** In the 1.1 OpenAPI file only, every operation except `/v1/version` takes the optional `ApiVersion` parameter and every response carries `X-Atlas-Api-Version` with the version **applied**. A 1.1 client rejects a response whose echo is absent or different from the version it requested.
- **`/v1/version` is the exception:** it is the unversioned discovery call, never negotiated, never refused for its version header, has no echo, and answers `{api_version, supported}` as in 1.0.
- **Compatibility invariant (OpenAPI):** every 1.0 path and `operationId` is preserved. The only permitted differences on an existing operation are the `ApiVersion` parameter, the response echo header, the versioned error response, and schema references pointing at the 1.1 document. The original WP3.1 proposal added three contract paths (consent read, consent delete and index status). The current OpenAPI 1.1 contains later additive paths from WP3.4 and Stages 4–8 as well (175 paths and 187 operations in openapi-1.1.yaml; 7 paths in frozen 1.0); do not describe the three WP3.1 paths as the complete 1.1 delta. Each operation's `x-atlas-status` is the runtime authority.
- **Validation:** `contracts.validate(name, value)` means 1.0 and never applies a 1.1 requirement; `validate(name, value, version="1.1")` uses the 1.1 document.

## The merge (`contracts.build_1_1`)
A pure, deterministic operation. It deep-copies the 1.0 document, keeps its root metadata, replaces **only** the definitions named in `x-overrides`, adds the ones in `x-additions`, sorts the definition names and checks that every `$ref` resolves inside the document and every definition is a valid Draft 2020-12 schema. It raises on: a duplicate name; an override that 1.0 does not have; an addition that 1.0 already has; a name in both lists; a definition in neither list or a listed name without a definition; a dangling or foreign reference; an invalid schema. It never changes its input. A replaced `Locator` therefore applies wherever 1.0 references it (for example `EvidenceRef`).

## Contract diff (1.1 relative to 1.0)
| Type | Change |
|---|---|
| `Coverage` | new: state, searched, total or null, pending (closed categories), failed (closed reasons), as_of |
| `ModelDescriptor` | new: content-free `{model_id, role, runtime}` |
| `IndexStatus`, `ConsentRequest`, `ConsentState` | new (served since WP3.4) |
| `ModeState` | new: `GET`/`POST /v1/mode`, the owner's model mode (`default` or `research`); owner client only; in memory, resets to `default` on restart; the gateway reads it on every call (G-020: the deep tier only on the owner's selection) |
| `EnrolRequest`, `EnrolResponse` | new: `POST /v1/enrol`, first-run owner enrolment with a single-use `bootstrap_code` (see `ENROLMENT.md`) |
| `ComputeRequest`, `ComputeResult` | new (WP3.4 hardening): `POST /v1/compute`, a typed deterministic computation by code (arithmetic, convert, days_between, add_days, add_months, weekday); reads no source, never a model; a value with no finite decimal form is returned as an exact fraction with `exact: false` and a labelled `approximate` |
| `PassageText` | new (WP3.4 hardening): `{citation_index, text, evidence}`, the cited span for `GET /v1/tasks/{task_id}/citations/{index}`; fails closed (`source_denied` when a source is no longer permitted or changed, `not_found`, `conflict` for an unfinished task). Its `text` is source content by design: owner-only socket, never logged |
| `AnswerEnvelope` | replaced: 1.0 fields plus `coverage` (**required**) and `model` (optional), with the rules below |
| `Locator` | replaced: the four 1.0 kinds unchanged, three strict new kinds |
| `Limitation`, `ErrorCode`, `SafeEvent` | replaced: only values and fields added. WP3.4 hardening adds five routing values to `SafeEvent.reason_code` (`primary_model`, `deep_model`, `fallback_model`, `memory_fallback`, `model_refused`), emitted by the gateway on `model.routed` together with `role` and `model_id`; `SafeLog` now validates against 1.1 (a superset of 1.0) |

### Coverage and limitations
`indexing_incomplete` is present **if and only if** `coverage.state` is `indexing`. `complete` requires empty `pending` and `failed`; `partial` requires something pending or failed and never carries `indexing_incomplete`.
| In `coverage` | Required in `limitations` | Converse (the limitation needs its cause) |
|---|---|---|
| `state = indexing` | `indexing_incomplete` | yes (the iff above) |
| `pending` has `attachments` | `attachment_pending` | yes |
| `pending` has `unsupported_source` | `source_unsupported` | yes |
| `pending` has `os_access` | `os_access_missing` | yes |
| `state = partial` and `pending` has `not_yet_indexed` | `partial_work` | no: Stage 2 uses `partial_work` for other partial work |
| `failed` is non-empty | `partial_work` | no (same reason) |
`searched = total` for `complete` cannot be expressed in a schema; it is an invariant for the coverage implementation package (pending test in `STAGE3_TRACEABILITY.md`).

### Library and model-unavailable search coverage

`LibraryResult` and `SearchOnlyResult` can add `coverage_limited: true` to an individual source when a listing limit or a provider window leaves some of the source undiscovered. The total is the count found within the available range, not a count of the full source. An owner-selected folder whose scanner reached a known maximum also reports `listing_limit` in Index Status and results; bounded provider windows with no exact item maximum omit it. Even if every found item was read, that source is incomplete and a no-match remains a partial no-match. If its grant is no longer valid, Atlas withholds the flag and counts.

### Locator kinds
| Kind | Required | Optional | Refused |
|---|---|---|---|
| `page`, `block`, `message_part`, `span_only` (1.0) | as in 1.0 | `quoted` on `message_part` only | any 1.1-only field other than that |
| `header_field` | `header` (`from`, `to`, `date`, `subject`, `message_id`), `authenticity` = `claimed` | none | everything else |
| `attachment_part` | `attachment_id` | `page` or `block` | everything else |
| `sheet_cell` | `sheet`, `cell` (A1 notation) | none | everything else |
`sheet` is the **index** of the sheet, never its name, because names are content of the owner and a locator must stay content-free. A header value is what the message says about itself (claimed, not authenticated).

### SafeEvent reason codes (a closed vocabulary in 1.1)
In 1.0 `SafeEvent.reason_code` is any lowercase slug. **In 1.1 it is an enumeration**, so the event taxonomy is controlled and a content-like value cannot appear. The list is justified by where each value comes from; a new reason is a contract change, not a free-form string. Tightening applies to 1.1 only; 1.0 keeps its pattern (tested).
| Event | Values | Origin |
|---|---|---|
| `policy.decision` | `granted`, `nothing_requested`, `unknown_source_type`, `restricted_domain`, `deferred_decision`, `no_grant`, `grant_revoked`, `grant_expired`, `sensitivity_exceeds_grant` | every reason `policy.py` returns (a test scans the source for them) |
| `task.recovered` | `requeued`, `needs_attention` | `tasks.py` recovery |
| `answer.verified` | `verified`, `partially_verified`, `unverified`, `failed` | the `Verification.status` values |
| `egress.decision` | `allowed`, `not_a_typed_tool`, `leak_check`, `url_not_permitted`, `private_address`, `redirect_blocked`, `length_cap`, `header_not_allowed`, `host_not_allowed`, `provider_disabled`, `budget_exceeded` | `INTERNET_AND_NETWORK_POLICY.md` §10.1 (typed tools, leak check, URL, address, redirect, length and header rules), §10.3 (host allowlists), §10.4 (provider off until activated), §10.6 (budgets) |
The enumeration is one list shared by all events; the tests check that every value is accepted, that an unknown slug and content-like values (a file-like name, a path, an amount, a capitalised or spaced string, a non-string) are refused, and that every event the running Core emits in an answered and in a denied task validates against it.

## Signing (specification; the Core does not enforce it in WP3.1)
The applied version is part of the signed message for 1.1. LF is 0x0A; all fields are UTF-8; there is no trailing newline; a verifier refuses any field containing CR or LF.
- **1.0, unchanged:** `METHOD_UPPERCASE LF target LF timestamp LF nonce LF lowercase_hex(SHA-256(body))` (five fields).
- **1.1:** `1.1 LF METHOD_UPPERCASE LF target LF timestamp LF nonce LF lowercase_hex(SHA-256(body))` (six fields; the literal text `1.1` first).
The verifier builds the message from the version it **applies**, so stripping or changing the header on a request signed for 1.1, or adding `1.1` to one signed for 1.0, gives a different message and the signature fails. A six-field message can never equal a five-field one because no field contains LF. `/v1/version` keeps the 1.0 signing and has no version field. Enforcement belongs to the separately reviewed identity package.

**Known-answer vectors** (inputs: method `post`, target `/v1/tasks?after=0`, timestamp `1700000000`, nonce `abcdefgh12345678`, body `{"a":1}`; SHA-256 of the body `015abd7f5cc57a2dd94b7590f04ad8084273905ee33ec5cebeae62276a97f862`):
- 1.0 message (hex): `504f53540a2f76312f7461736b733f61667465723d300a313730303030303030300a616263646566676831323334353637380a30313561626437663563633537613264643934623735393066303461643830383432373339303565653333656335636562656165363232373661393766383632`
- 1.1 message (hex): `312e310a504f53540a2f76312f7461736b733f61667465723d300a313730303030303030300a616263646566676831323334353637380a30313561626437663563633537613264643934623735393066303461643830383432373339303565653333656335636562656165363232373661393766383632`
`tests/test_contracts_v11.py` checks both against a test-local reference function, and that the 1.0 message equals `identity.canonical`.

## What WP3.1 does not do
No consent, grant or revoke behaviour, owner-interactive enforcement, replay state, OS-access discovery, indexing, parsing, egress, model adapter, Mail processing, owner data, Mac-only work or new dependency; no change to the 1.0 files or to the runtime.

### Pending approval previews and decision history

`GET /v1/actions/pending` lists up to 30 unexpired current previews with only an
action kind, opaque approval reference and expiry. `POST /v1/actions/pending/review`
takes exactly that reference and retrieves the same payload originally proposed.
It never grants the approval or runs the action. The existing grant and execution
calls still require an explicit owner decision and the same exact payload. Approval
recovery is refused after link replacement or permission loss; expiry and decline
make the draft unavailable.

`POST /v1/actions/decisions` searches the approval state, action and opaque
reference in the durable audit/approval journals (up to 50 matching rows, with
truncation disclosed). The approval search never returns the payload or the outcome
of the provider's action. Action receipts report that separately.

### Exact booking and purchase quote currencies

The bridge quotes total and cancellation amounts in the named currency's own
minor units. The Mac displays only the exact, known units for EUR, USD, GBP, INR,
CAD, AUD and CHF (two places), JPY and KRW (zero), and BHD, KWD and OMR (three).
An unknown currency prevents quote review rather than asking the owner to approve
an ambiguous amount. This applies to connected quotes, not legacy Finance table
storage. The signed action still binds the original amount, currency and terms.

### Book an exact quote and save a private calendar entry

Travel's booking workflow first reviews one provider quote and the owner's
separate calendar dates, title and optional note. The signed review binds both
the exact payload and the current travel link; editing the dates, changing the
quote or replacing the link requires another review. The preview does not book
or save any records. The owner approves the charge in a separate action. Atlas
writes the local records only after the provider confirms the same amount and
currency. An unclear provider reply is never retried, and the same supplier
quote identity cannot send a second charge under a different plan. A confirmed
booking with an unsuccessful local follow-up is reported as such, never canceled
or described as rolled back.

### Authenticated JSON replies to a paired phone

A phone may request `x-atlas-reply-proof: v1` on a signed API 1.1 request.
Complete JSON responses include `x-atlas-reply-core-key` and
`x-atlas-reply-signature` (base64 Ed25519 public key and signature). The signed
message is newline-joined ASCII: `atlas-core-reply/v1`, method, exact target,
client ID, request nonce, lowercase hex request SHA-256, HTTP status, applied
version, lowercase hex response SHA-256. The phone pins the public key's
fingerprint from the verified pairing exchange and checks the proof before
processing data or a refusal. An unsigned, changed or unexpected reply gives no
authority to wipe cached data or apply state changes. This does not encrypt
body data; the network still needs HTTPS or an owner-controlled encrypted VPN.


### Saved-memory Settings pages

Send `settings_page: true` to `POST /v1/memory/search` for one Settings page. The response includes `next_cursor` only when a further page is available. Repeat the same query and optional category with that cursor. A correction, deletion, expiry or Core restart invalidates old cursors; changing filters starts a new search. Atlas rechecks source authority before disclosing each page. The Settings cursor never applies to Ask previews or paired devices.

### Goals and facts proposed from feedback

| Route | Request → reply | Meaning |
|---|---|---|
| `GET /v1/goals` | `GoalList` | Goals with counted progress and the one step to take next, with reasons from a closed list |
| `POST /v1/goals/save` | `GoalSaveRequest` → `Goal` | A new goal with a priority and optional milestones |
| `POST /v1/goals/change` | `GoalChangeRequest` → `Goal` | One change against `expected_version`; a stale version is a conflict |
| `POST /v1/memory/propose` | `FactProposalRequest` → `FactProposal` | Proposes a fact from feedback on one ordinary answer; saves nothing |
| `POST /v1/memory/propose/decide` | `FactProposalDecision` → `FactProposalOutcome` | The owner accepts or declines it; a proposal is used once |

A goal's `goal_id` is a memory ID: correct, expire and delete it through the
`/v1/memory` routes. Evidence is named by task, citation index and exact source
version, never by text. A temporary task is refused by every one of these
writes. `provenance.from_feedback` marks a fact accepted from feedback. All are
additive to 1.1; no free-text field was added to the allow-list.
