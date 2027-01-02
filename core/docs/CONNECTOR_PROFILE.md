# The Atlas connector profile

This profile applies to an existing integration ID in Atlas's fixed `connectors.json` catalogue. A compatible service/bridge can be configured for that supported entry from **Connections**; adding a new catalogue entry or a vendor-specific adapter requires a code/package change. The profile uses HTTP with JSON.

| Call | Purpose | Success | Atlas shows |
|---|---|---|---|
| `GET /atlas/v1/ping` | Is this the right service, and does it accept the token? | `200` | Connected. `401` or `403`: "did not accept the access token" (nothing is stored). Anything else or no answer: "did not answer" |
| `GET /atlas/v1/read/{scope}` | Read one scope the catalogue lists (for example `device_state`) | `200` and a JSON object | The data, marked with when it was fetched |
| `POST /atlas/v1/act/{action}` | Do one change the catalogue lists (for example `control_device`) | `200` and `{"done": true}`; reversible actions must also include an object-valued `previous` state | Done only when the response confirms success and, for reversible actions, supplies a usable compensation state. Missing/malformed `previous` is reported as `outcome_unknown`, not done |

Rules:
- Every request carries `Authorization: Bearer <token>` and `Content-Type: application/json`.
- A reversible action must return `"previous"`: the state it replaced (for example `{"light": "off"}`). The Core requires an object-valued `previous` state before it reports a reversible action as done. If the service may have acted but omits/malforms that state, Atlas reports `outcome_unknown`; it never claims the action is safely reversible. Undo also fails if credentials are unavailable or the provider does not confirm the compensating action. Regression coverage includes missing/malformed `previous` and disconnect-before-undo. This validates the failure boundary, not every vendor's compensation semantics.
- Prefer `https`. Plain `http` is accepted by the current implementation for loopback, private-range, `.local`, shared VPN address space and `.ts.net` names. The `.ts.net` shortcut is not DNS-resolved/pinned before a bearer token is sent and is tracked by ATLAS-CONN-083; ambient proxy inheritance is tracked by ATLAS-CONN-084. Do not use plain HTTP for `.ts.net` until both risks are closed. Redirects are never followed.
- A consequential message, file upload or physical-access action returning only `done: true` is unconfirmed. The linked bridge must provide its opaque `effect_reference`, an observed `effect_state` (`sent`, `uploaded`, or `unlocked` as appropriate), and `effect_binding`, the lowercase SHA-256 of the UTF-8 catalogue action name, one newline byte and the exact JSON request encoded with sorted keys, compact separators and ASCII escaping. Only report an observed downstream result, never merely an accepted request. Atlas checks that the exact link remains current and the bridge result matches the approved action and payload; this is provider evidence, not independent proof of a real message or device state. A legacy or ambiguous receipt is not automatically retried.
- Replies are limited to 1 MB; Atlas waits 15 seconds.
- The token is stored in the Mac's Keychain and is never shown, logged or put in an audit entry again.

What needs your approval is not decided by the service. It comes from the catalogue entry's effect for each action, which is the closed list in PRD 4.4: sending or publishing outside this device, spending money, an irreversible delete or overwrite, physical access or safety systems. Other actions do not prompt unless they fall within the exhaustive PRD §4.4 approval categories. Prompt-free does not itself prove that an action has a working undo; the connector's `previous` state and undo result must be validated.

After restart, existing links must pass a fresh authenticated check before they can act. For an older link with credentials but no undo binding, Atlas first stores a new binding in the same secret entry. If it cannot write the binding, the connector stays unverified and no action is sent.

### Home energy report

The Home and devices bridge may return one consumption series at
`GET /atlas/v1/read/energy`. Use a JSON object with `starts_at`, `ends_at`
and `intervals`. Every interval carries its own `starts_at`, `ends_at`,
integer nonnegative `energy_wh`, and `quality` (`measured` or `estimated`).
Times are ISO 8601 with an explicit UTC offset and whole seconds. Intervals
must not overlap and must fit within the report window. Atlas accepts at most
93 days and 2,500 intervals per report. Return one scope only; never sum device
estimates into a whole-home meter series. Atlas shows measured and estimated
consumption separately, plus unobserved elapsed time. It does not derive tariffs,
schedule changes or a live reading from this report.

## Optional revision-only watch

A linked service can opt in to supporting `GET /atlas/v1/read/watch_revision`. Respond with exactly `{"revision":"opaque-version-token"}`, using 8–120 letters, digits, dots, underscores or hyphens. Change the token when there is a material change to report; never place record content or user identifiers in it. Atlas keeps only a digest, establishes a baseline without an alert, and reports a change only after a later valid revision is different.

This watcher is off for each new linked account. The owner explicitly starts it and sets cadence and daily budget in Settings. Disconnecting or replacing a link clears the baseline and disarms the watcher; in-flight responses from the previous link are discarded. An unsupported or unresponsive provider is not treated as a data change. This path does not send anything to a person, fetch underlying records or exercise write scopes.

## Exact travel quote preview

The optional travel read scope `booking_preview` returns `{"offers":[...]}` with at most 50 offers. Atlas shows only the unique ID its owner chose. Each offer is exactly an `id`, a `provider` identifier and a plain-text `itinerary`, `currency`, integer `total_minor` for all `travellers`, `fees_included`, an offset-bearing `expires_at`, `refund_policy` (`nonrefundable`, `unknown`, or `refundable`), `refund_fee_minor` for the whole party and offset-bearing `refund_before`. For unknown/non-refundable terms, the last two fields are null. The provider must report every fee as included for Atlas to show the price. Duplicate IDs, malformed terms, and expired quotes never become payable offers. The preview does not invoke `book` or send a payment.

An approved `travel.book` call now receives the exact normalized offer shown in the approval, only after Atlas has checked that the provider still reports that offer. The provider must itself atomically verify the offer, expiry, full amount, currency, passenger count, refund terms and quote single-use before performing any booking. Successful replies carry `done: true`, the exact `quote_id`, a `booking_reference`, integer `paid_minor` and `currency`. An unconfirmed reply is marked unknown and must be reconciled rather than retried. Providers that do not honor this exact-booking contract should not expose this write.

### Thermostat observations and reversible targets

A typed home bridge may return `devices` from `GET /atlas/v1/read/device_state`.
Each entry has an opaque `id`, unique changing `version`, `mode` (`heating`,
`off`, or `unknown`), `target_tenths_c` (50–350), and zoned `observed_at`.
Atlas allows a change only for a confirmed heating-mode observation at most five
minutes old. It re-reads that device and requires both the same target and
version before attempting a write.

`POST /atlas/v1/act/set_heating_target` is a compare-and-set operation on one
`id`. The bridge must reject the change unless `version` and
`expected_tenths_c` still match atomically, then apply `target_tenths_c`.
Success returns `done: true`, `id`, a fresh `version`, the applied
`target_tenths_c`, and `previous_tenths_c`. Atlas reconstructs undo from
that typed receipt, not an arbitrary previous payload. Undo is another
compare-and-set on the exact post-change version. An unconfirmed receipt does
not authorize retry or undo. No schedule, mode, power, door or alarm is changed
by this operation. Synthetic signed integration checks do not establish real
vendor support.

The energy report may include up to eight `devices` entries (each with
`id` and interval samples for the same report window) and up to 93 `comfort`
observations. Comfort points use zoned observation time, temperature in tenths
of °C, humidity in tenths of a percent and measured/estimated quality. Device
series are never added to or allocated from the whole-home series. Missing
time remains missing, and comfort points are never interpolated.

### GitHub issue metadata

The optional **GitHub issues** connection is a separate, read-only vendor adapter. Choose one GitHub repository and a fine-grained token limited to that repository's Issues read capability. Core validates the exact repository address locally and sends only a fixed GraphQL query and typed variables to the GitHub API using the direct HTTPS transport. The checkpoint checks the returned repository identity and refuses partial-error payloads. GraphQL uses POST for reads; the adapter has no mutation or crossing to another repository. See [GitHub's GraphQL authentication and query guide](https://docs.github.com/en/graphql/guides/forming-calls-with-graphql).

The Work panel reads at most 30 recently updated issue titles, states and dates. It explicitly reports more available results and shortened titles. It does not retrieve bodies, comments, code or assignees, and sends no local project text. It keeps no offline issue cache, does not index the response, and never enables a write capability. Only the authenticated Mac owner can request the report. Changed or revoked links withhold late replies. Portable tests simulate the GitHub response; this does not certify that a real token, organization policy or native release has been accepted.

### Explicit offline credential custody

The owner can protect one currently linked HTTPS connector as a separate
encrypted file. A normal app backup still excludes live connector credentials.
Offline inspection authenticates the exact file and shows only its integration
and host. Reconnection requires the owner to type the exact saved HTTPS
endpoint and confirm one credential check before a fresh link can be issued.
An existing link is never overwritten; failed verification, changed archive or
lost owner access cannot store a link. The old link, permission generations and
action approvals are never recreated. The check does not read provider records
or dispatch any provider action.
