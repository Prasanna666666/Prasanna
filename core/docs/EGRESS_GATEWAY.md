# Egress gateway for public research (Stage 3, `egress.py`)

Requirement: STAGE-3-EXECUTION-PLAN.md ("Public Internet research through the Core egress gateway when useful, using synthetic fixtures in CI and never sending private owner data to public search") and
INTERNET_AND_NETWORK_POLICY.md sections 1-3, 7, 8. Status: **implemented and tested with synthetic fixtures; exposed through the separate API 1.1 research operation behind two explicit gates, both OFF by default; not integrated into ordinary answer generation; never run against the real Internet; public search stays disabled until the final-stage gates (F-11) pass.**

## What it enforces
- **Controlled network boundaries.** The architecture test currently permits seven network-capable modules for distinct purposes: `egress` (public research), `transport` (local Unix socket), `confinement` (negative sandbox probes), `connector_transport` (owner-addressed integrations), `relay` (paired-device channel) `browser_engine` (isolated page reading) and `provider_mail_loopback` (one fixed 127.0.0.1 OAuth callback receiver for explicit desktop mail sign-in; no outbound connection). These are not interchangeable egress paths. Model modules cannot open network connections directly (`tests/test_architecture.py::test_only_the_egress_gateway_and_the_local_transport_can_open_a_network_connection`).
- **Typed operations:** `search(query, taint)` and `fetch(url, taint)`. Both refuse with a code (`Denied.code`) and send nothing when a check fails.
- **Historical synthetic path only.** A task's `TaintSet` stores fingerprints, not the text: 4-word and 2-word runs from the question and the exact versions and spans of retrieved passages, and individual words of 4+ letters from both (excluding a fixed English/Dutch stop-word list). It also fingerprints identifier-like tokens containing digits or `@`, and proper-name-like words. This deliberately over-refuses queries sharing private content words. A query or URL (including host, path, query and fragment) matching those fingerprints is refused (`private_content_in_request`); e-mail addresses, long numbers and identifier-like tokens are refused (`identifier_in_request`); and a task whose scope/context contains Finance or Health data may not use the network (`restricted_context`, G-021). **Residual gap:** 1–3-character private terms and paraphrases are not guaranteed caught (ATLAS-SEC-014). If a passage can no longer be reconstructed or its original grant is no longer valid, `TaskService.research()` refuses before calling the gateway. Finished tasks retain the evidence references and discard passage text as before (ATLAS-EGRESS-091).
- **Destination.** HTTPS only, no credentials, port 443, every resolved address public (no loopback, private, link-local, reserved, multicast or shared address space); every redirect hop is checked again, at most 3 redirects. Malformed destinations return the content-free `destination_not_allowed` refusal before resolution or transport (ATLAS-EGRESS-079). The gateway validates all DNS answers and passes a selected public address to the transport. The transport connects to that address and verifies TLS using the original hostname. A single monotonic deadline covers DNS, connection, TLS, headers, body reads and redirects. A bounded pool limits outstanding DNS calls because system resolution can outlive a timed-out request (ATLAS-EGRESS-077).
- **Content is untrusted data.** Text types only (HTML, plain text, JSON); scripts and styles are dropped from HTML; response bytes and extracted text are bounded. The `truncated` flag reports either the 512 KiB response-byte cap or the 200,000-character cap on extracted text (ATLAS-EGRESS-078). Returned as `WebDocument` with URL, domain, retrieval time and content hash, `trust="untrusted"`, `authority="none"`. Instruction-like text is flagged (`instruction_like_text`), never obeyed: nothing the document says can cause another request, add a source, a tool, a grant or an action.
- **Audit** (`AuditRecord`): host, purpose, data class, time, status, byte count. Never a query, URL path, header or content; a refusal records that something was refused, not what.

## Not built / not verified
- **Standalone only in shipping configuration.** `POST /v1/web/search` accepts a newly entered public query from the current local owner when an external provider is explicitly enabled. The body contains only `query`: no task ID, record, answer, citation or source context. Ask cards use this same route and do not prefill the query. A query manually typed by the owner is not compared against private records. The legacy `POST /v1/tasks/{id}/research` keeps its API 1.1 compatibility shape but refuses before opening task context or sending anything, even with a provider enabled. Only in-process synthetic tests enable the older taint branch; neither Settings nor the shipping host can do so. The result remains untrusted and separate from any local answer. A provider change invalidates in-flight work all the way through reply serialization, even if the same address is then re-enabled.
- `UrllibTransport` has no passing real-Internet qualification receipt; the search provider URL is configuration (the default is a placeholder). The app does not fetch robots.txt or crawl links. A rolling local budget permits at most 20 requests per host per minute, including redirects, and an HTTP 429 pauses that host for a minute. The same quota covers standalone search, page reading and RSS in the packaged Core, survives a provider settings change, and never retries on its own. Publication time is shown only when supported metadata provides it.
- **Normalisation.** Before every check the text is read as a receiver would: percent-escapes undone (also when applied twice), full-width and compatibility forms folded, accents removed, camelCase and underscores split into words. A URL is checked as a whole: host labels, path, query and fragment, and every redirect hop. Tests: `tests/test_egress.py` (encodings, host, fragment).
- **Over-refusal by design.** In the historical synthetic task-research path, a query or URL that shares any non-stopword of 4+ letters or any two-word run with the task question or a resolvable private passage is refused. This can block research on the same topic. Not detected: paraphrases and 1–3-character terms. A missing, edited or withdrawn original passage blocks task research entirely. The shipping path cannot activate task-attached research.
- Approval for uploads/sends is outside this gateway: it has no operation that sends owner content anywhere.

Tests: `tests/test_egress.py` (public query with provenance and a redacted audit; private content, identifiers and restricted context refused before anything is sent; destinations; redirects; response types, bounds and
instruction-like text; private names (any case) and two-word phrases in queries and URL paths/queries; network failure without error text; fingerprints not text; mutation-checked by disabling the taint check).

Public HTTPS qualification is opt-in: run
`ATLAS_TEST_REAL_PUBLIC_EGRESS=1 pytest -q tests/test_web.py -k real_public_egress`
from Core on a host with public DNS and HTTPS. It uses only an isolated fixture
state and the fixed reserved example page (no personal data, tokens, or free-text
query). It proves the default refusal, explicit site grant, paired-client
refusal, real TLS fetch returning untrusted text, and refusal after removing the
grant. It does not activate or exercise a real search-provider account. A DNS
or TLS failure is an unqualified run, not a passing offline substitute.

The owner-only page read can opt in to a static form outline. It comes from the
same checked public HTTPS response and makes no follow-up request. Atlas returns
bounded generic field types and required indicators only, not form destinations,
names, values, hidden fields, scripts or action authority. The model and public
search providers never receive this outline. Old clients and feed reads do not
request it. Unsupported and incomplete markup does not become an executable form.

The Web view can separately hand the original user-entered address to the user's
default browser after a foreground confirmation. It checks the current allowed
site and exact displayed address again and never opens a form action or link found
in the response. The user's browser owns that session; Atlas does not fill or
submit its forms.


## Release qualification

The signed distribution workflow runs the packaged Core's fixed HTTPS canary before publication. It uses
a disposable, credential-free profile with no private sources or model task. It verifies that a read is
denied initially, a paired phone is denied, the owner can explicitly permit one GET to the reserved
example domain, and removal prevents further GETs. An unexpected host, more than one GET, unresolved
DNS, failed TLS, or an unexpected response blocks publication. The canary does not enable public
search, retain installed settings, or substitute portable fixtures for real HTTPS evidence.
