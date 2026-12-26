# Stage 2 candidate evidence: S2-01-evidence-v1

This is a narrow evidence revision for S2-01, not a new scoring baseline, a waiver, or an approval of a candidate. The owner confirmed it on 19 December 2026 for the two Finance and Health assertions retired by G-021. No product permission or scoring weight changes.

## Archive and carry-forward

- Preserve the original architect verdict on [`5821022`](https://github.com/Prasanna666666/Prasanna/pull/8#issuecomment-7047659436) and its original green exact-head run. Preserve all 105 named historical test bodies and fixtures at that commit. Do not list original failures, fixture incompatibilities, or replaced test names as passing current tests.
- G-021 was [the owner decision](https://github.com/Prasanna666666/Prasanna/pull/8#issuecomment-7049796870) permitting exactly authorized Finance or Health input to the local model. The two old blanket denials can be replaced only with the proof below. This approval does not authorize removal of any other original behavior or proof.
- Use the exact candidate head and tested merge, the file identities (including test fixtures), and named JUnit outcomes from both hosted Core jobs. Require every applicable parameter case, with no failures or skips in the mapped suite. An unchanged function body with a different fixture is not itself proof of unchanged behavior.
- For every adaptation outside those two denials, retain the original invariant and show that the changes preserve it. Any uncovered original assertion requires a separate decision and leaves the gate open. Examples to check independently: no unsupported API version can access data, the original 1.0 contracts and actual response/error semantics remain compatible, and no existing database is written or opened outside an explicitly authorized store or isolated maintenance step.
- Record independent acceptance on that exact head before claiming completion. The historical accepted commit, independent candidate verdict and owner approval of the evidence rule are distinct.

## Candidate crosswalk to check before accepting the unchanged obligations

This table is a review checklist, not a verdict or an exception to the rule.

| Adaptations | Invariant the reviewer must verify on both hosted matrices |
| --- | --- |
| The historical model/token, gated retrieval, narrow context, sensitivity, revocation and truncation tests now supply trusted source labels to the current constructors. | Same expired, cross-scope, misbound and revoked authorities fail closed; source sensitivity is proven by the authoritative store, never inferred from caller claims; truncation and partial work remain visible. Review fixture inputs as well as assertions, including the same positive controls. |
| The architecture test includes the new signed reply module and forbids direct access to more private modules. | Request and transport edges still cannot open storage, make authorization decisions or invoke the model. Confirm the new module really handles reply proof rather than any forbidden operation. |
| The benchmark collects extra samples and measures additional signed routes. | At least the original benchmark paths, environment disclosure and percentile evidence are still required; additional samples are not a substitute. |
| The task key test explicitly selects the test's environment-backed key source. The storage inventory has grown to include separate, owned stores and explicit maintenance boundaries. | A different app's database key is not accepted. The expanded static connector inventory pins scope/path/key; actual runtime canaries verify separate keys and unchanged neighboring databases. Migration reads the explicit legacy source without changing its bytes; backup and restore do not follow a reference outside managed paths or overwrite owner files. Architectural changes do not waive these original boundaries. |
| Version discovery now advertises 1.1 along with 1.0; the old 1.0-only response cannot be asserted verbatim. | Original 1.0 schemas are byte-identical; 1.0 still defaults and signed 1.0 routes retain their original response and error behavior; unsupported versions fail before protected reads. Document the additive discovery difference separately; this checklist does not approve any unreviewed compatibility change. |
| The malformed framing test retains the hostile inputs and rejection behavior; account for its fixture or parameter metadata rather than treating name equality as proof. | Every original case must be represented in hosted named results and retain rejection and recovery behavior. A cloud workstation that cannot open the test socket is not proof of a server failure or success. |

## Replacement proof for the two historical denials

| Original archive case | Required current proof |
| --- | --- |
| `test_finance_and_health_never_enter_context_evidence_answer_or_logs_even_with_a_grant` | In a real signed Ask path, Finance and Health are omitted from automatic scope. When explicitly requested with current exact-domain owner grants, each is separately attributable and citations prove the answer. Missing, expired, wrong-purpose, revoked, cross-domain or insufficient-sensitivity grants cannot produce retrieval, model input, answer evidence, log output or event content. Evidence from a permitted restricted task cannot be sent to a public connector. |
| `test_a_finance_only_request_searches_nothing_and_says_so` | A Finance-only or Health-only task without the matching valid owner grant cannot start a protected read or reach the model; a valid single-domain request may read that scope and no other. Withdrawal during a task must stop the next protected read and prevent delivery of withdrawn content or citations, including work already in progress. |

Use the real policy and signed request entry point with synthetic records. Do not imply real account, production model, or target-device validation. Until scope, test evidence and independent review are complete, S2-01 remains open.
